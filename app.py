"""PixelDrop: single-process conversion queue with short-lived downloads."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import logging
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import time
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import media_engine as media
from api.convert import convert as convert_stream
from exports import MEDIA_TYPES, Options, safe_title, subtitle_file
from sources import video_url

STATIC = Path(__file__).parent / "static"
TTL = 30 * 60
UPLOAD_LIMIT = 512 * 1024**2
MAX_JOBS = 6
MAX_STORED = 32
log = logging.getLogger("uvicorn.error")


@dataclass
class Job:
    directory: Path
    options: Options
    extension: str = "mp4"
    summary: str = ""
    key: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    stop: threading.Event = field(default_factory=threading.Event)
    title: str = "视频"
    state: str = "working"
    percent: float = 0
    stage: str = "正在排队"
    result: Path | None = None
    size: int = 0
    expires: float = 0
    readers: int = 0

    def progress(self, percent, stage):
        self.percent = round(percent, 1)
        self.stage = stage

    def set_title(self, name):
        self.title = safe_title(name)

    def convert(self, url):
        opts = self.options
        if opts.kind == "subtitle":
            self.progress(5, "正在获取字幕")
            sub = subtitle_file(url, opts.language)
            self.title, self.extension, self.summary = sub.title, sub.extension, sub.summary
            path = self.directory / ("captions." + sub.extension)
            path.write_bytes(sub.content)
            return path

        audio = opts.kind == "audio"
        self.extension = "mp3" if audio else "mp4"
        args = opts.bitrate if audio else opts.height, self.directory, self.progress, self.stop.is_set
        if url:
            download = media.download_audio if audio else media.download_video
            return download(url, *args, on_title=self.set_title)
        transcode = media.transcode_audio if audio else media.transcode_video
        return transcode(self.directory / "upload", *args)

    def run(self, url=None):
        try:
            if self.stop.is_set():
                raise media.Cancelled()
            result = self.convert(url)
            if self.stop.is_set():
                raise media.Cancelled()
            self.result = result
            self.size = result.stat().st_size
            self.progress(100, "转换完成")
            state = "ready"
        except media.Cancelled:
            state, self.stage = "cancelled", "已取消"
        except media.MediaError as exc:
            state, self.stage = "failed", str(exc)
        except Exception:
            log.exception("Conversion failed")
            state, self.stage = "failed", "处理视频失败，请稍后重试"

        for path in self.directory.iterdir():
            if path != self.result and path.is_file():
                with suppress(OSError):
                    path.unlink(missing_ok=True)
        # Publish the terminal state only once the download and expiry are available.
        self.expires = time.time() + (TTL if state == "ready" else 60)
        self.state = state



# The event loop owns the registry. Worker threads only update their own job.
jobs: dict[str, Job] = {}


async def expire_jobs():
    while True:
        await asyncio.sleep(15)
        for key, job in list(jobs.items()):
            if job.expires and job.expires <= time.time() and not job.readers:
                del jobs[key]
                await asyncio.to_thread(shutil.rmtree, job.directory, True)


@asynccontextmanager
async def lifespan(app):
    with tempfile.TemporaryDirectory(prefix="pixeldrop-") as root, ThreadPoolExecutor(2) as pool:
        app.state.pool = pool
        app.state.root = root
        cleanup = asyncio.create_task(expire_jobs())
        try:
            yield
        finally:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup
            for job in jobs.values():
                job.stop.set()
            jobs.clear()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method in {"POST", "DELETE"} and request.headers.get("x-pixeldrop") != "1":
        return JSONResponse({"detail": "无效的请求"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' "
        "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/ "
        "https://cdn.jsdelivr.net/npm/@ffmpeg/core@0.12.10/dist/; worker-src 'self' blob:; "
        "connect-src 'self' https://cdn.jsdelivr.net https://huggingface.co "
        "https://*.huggingface.co https://*.hf.co "
        "https://api.bilibili.com https://bilivideo.com https://*.bilivideo.com "
        "https://bilivideo.cn https://*.bilivideo.cn https://hdslb.com https://*.hdslb.com "
        "https://upos-hz-mirrorakam.akamaized.net; object-src 'none'; base-uri 'none'"
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def reserve(options: Options) -> Job:
    if options.kind == "speech":
        raise HTTPException(400, "语音识别请使用 /api/convert")
    if sum(j.state == "working" for j in jobs.values()) >= MAX_JOBS or len(jobs) >= MAX_STORED:
        raise HTTPException(429, "当前任务较多，请稍后重试")
    if options.kind != "subtitle" and shutil.disk_usage(app.state.root).free < 4 * 1024**3:
        raise HTTPException(503, "服务器存储空间不足，请稍后重试")
    job = Job(Path(tempfile.mkdtemp(dir=app.state.root)), options)
    jobs[job.key] = job
    return job


@app.post("/api/convert")
def speech(request: Request, data: dict):
    if data.get("kind") != "speech":
        raise HTTPException(400, "此接口仅用于语音识别")
    return convert_stream(request, data)


@app.post("/api/jobs", status_code=202)
async def create(request: Request):
    if int(request.headers.get("content-length", "0")) not in range(1, 32769):
        raise HTTPException(413, "请粘贴单个视频链接")
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(400, "请求格式有误") from None
    if not isinstance(data, dict) or not isinstance(data.get("url"), str):
        raise HTTPException(400, "请粘贴视频链接")
    options = Options.from_request(data)
    try:
        url = video_url(data["url"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    job = reserve(options)
    app.state.pool.submit(job.run, url)
    return {"id": job.key}


@app.post("/api/uploads", status_code=202)
async def upload(request: Request, height: int = 0, kind: str = "video", bitrate: int = 192):
    if kind == "subtitle":
        raise HTTPException(400, "请粘贴在线视频链接以下载字幕")
    if int(request.headers.get("content-length", "0")) > UPLOAD_LIMIT:
        raise HTTPException(413, "本地视频不能超过 512 MB")
    job = reserve(Options(kind, height, bitrate))
    job.set_title(Path(unquote(request.headers.get("x-file-name", "视频"))).stem)
    try:
        total = 0
        with (job.directory / "upload").open("wb") as dest:
            async for chunk in request.stream():
                total += len(chunk)
                if total > UPLOAD_LIMIT:
                    raise HTTPException(413, "本地视频不能超过 512 MB")
                await asyncio.to_thread(dest.write, chunk)
        if total == 0:
            raise HTTPException(400, "文件为空，请重新选择视频")
        app.state.pool.submit(job.run)
    except BaseException:
        del jobs[job.key]
        shutil.rmtree(job.directory, ignore_errors=True)
        raise
    return {"id": job.key}


def lookup(key):
    job = jobs.get(key)
    if not job or (job.expires and job.expires <= time.time()):
        raise HTTPException(404, "文件已过期或任务不存在，请重新转换")
    return job


@app.get("/api/jobs/{key}")
async def status(key: str):
    job = lookup(key)
    return dict(id=key, state=job.state, title=job.title, progress=job.percent,
                stage=job.stage, size=job.size, expires=job.expires,
                extension=job.extension, summary=job.summary)


@app.delete("/api/jobs/{key}")
async def cancel(key: str):
    job = lookup(key)
    job.stop.set()
    if job.expires:
        job.expires = time.time()
    return {"id": key}


class Download(FileResponse):
    """Keep the file alive during transfers, including partial range requests."""

    def __init__(self, job):
        super().__init__(job.result, media_type=MEDIA_TYPES[job.extension],
                         filename=f"{job.title}.{job.extension}")
        self.job = job

    async def __call__(self, scope, receive, send):
        self.job.readers += 1
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.job.readers -= 1


@app.get("/api/jobs/{key}/file")
async def download(key: str):
    job = lookup(key)
    if job.state != "ready":
        raise HTTPException(409, "文件尚未准备好")
    return Download(job)


app.mount("/", StaticFiles(directory=STATIC, html=True))
