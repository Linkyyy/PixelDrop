"""PixelDrop: single-process conversion queue with short-lived downloads."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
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
from sources import video_url

STATIC = Path(__file__).parent / "static"
TTL = 30 * 60
UPLOAD_LIMIT = 512 * 1024**2
HEIGHTS = {0, 2160, 1440, 1080, 720, 480, 360}
MAX_JOBS = 6
MAX_STORED = 32
log = logging.getLogger("uvicorn.error")


@dataclass
class Job:
    directory: Path
    height: int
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
        self.title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)[:80].strip(". ") or "视频"

    def run(self, url=None):
        try:
            if self.stop.is_set():
                raise media.Cancelled()
            args = self.height, self.directory, self.progress, self.stop.is_set
            if url:
                result = media.download_video(url, *args, on_title=self.set_title)
            else:
                result = media.transcode_video(self.directory / "upload", *args)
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
    response.headers["Content-Security-Policy"] = "default-src 'self'; object-src 'none'; base-uri 'none'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def reserve(height: int) -> Job:
    if height not in HEIGHTS:
        raise HTTPException(400, "不支持的画质")
    if sum(j.state == "working" for j in jobs.values()) >= MAX_JOBS or len(jobs) >= MAX_STORED:
        raise HTTPException(429, "当前任务较多，请稍后重试")
    if shutil.disk_usage(app.state.root).free < 4 * 1024**3:
        raise HTTPException(503, "服务器存储空间不足，请稍后重试")
    job = Job(Path(tempfile.mkdtemp(dir=app.state.root)), height)
    jobs[job.key] = job
    return job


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
    height = data.get("height", 0)
    if type(height) is not int:
        raise HTTPException(400, "不支持的画质")
    try:
        url = video_url(data["url"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    job = reserve(height)
    app.state.pool.submit(job.run, url)
    return {"id": job.key}


@app.post("/api/uploads", status_code=202)
async def upload(request: Request, height: int = 0):
    if int(request.headers.get("content-length", "0")) > UPLOAD_LIMIT:
        raise HTTPException(413, "本地视频不能超过 512 MB")
    job = reserve(height)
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
                stage=job.stage, size=job.size, expires=job.expires)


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
        super().__init__(job.result, media_type="video/mp4", filename=job.title + ".mp4")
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
        raise HTTPException(409, "视频尚未准备好")
    return Download(job)


app.mount("/", StaticFiles(directory=STATIC, html=True))
