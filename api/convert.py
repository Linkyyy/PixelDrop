"""Vercel entry point. One request owns its files. The browser does the muxing."""
from pathlib import Path
import tempfile
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from exports import MEDIA_TYPES, Options, safe_title, subtitle_file
from media_engine import BiliDirectError, MediaError, _extract
from sources import video_url

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
MAX_INPUT = 128 * 1024**2
TOO_LARGE = "视频超过在线版 128 MB 限制，请降低画质或选择较短的视频。"


def select_tracks(context):
    # yt-dlp orders from worst to best. Yield separate downloads to avoid requiring
    # a system FFmpeg executable in the serverless function.
    formats = [f for f in reversed(context["formats"])
               if f.get("protocol") in ("https", "http", "m3u8_native") and not f.get("has_drm")]
    audio = next((f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"), None)
    for video in formats:
        if video.get("vcodec") == "none":
            continue
        if video.get("acodec") != "none":
            yield video
            return
        if audio:
            yield video
            yield audio
            return
    if any(f.get("vcodec") != "none" for f in formats):
        yield next(f for f in formats if f.get("vcodec") != "none")
    else:
        raise MediaError("没有可用的视频流，请尝试其他链接。")


def select_speech(context):
    """Fetch a single small speech source. Decoding and recognition run in the browser."""
    direct = ("https", "http")
    formats = [f for f in context["formats"] if f.get("acodec") != "none"
               and f.get("protocol") in (*direct, "m3u8_native", "http_dash_segments")
               and not f.get("has_drm")]
    if not formats:
        raise MediaError("未找到可用于语音识别的音轨。")
    formats = [f for f in formats if (f.get("filesize") or 0) <= MAX_INPUT]
    if not formats:
        raise MediaError(TOO_LARGE)

    def rank(track):
        size = track.get("filesize") or track.get("filesize_approx") or float("inf")
        if track.get("vcodec") != "none":
            return (2, size, track.get("tbr") or float("inf"), track.get("height") or float("inf"))
        # Prefer the original language, then the lowest adequate bitrate for speech.
        rate = track.get("abr") or track.get("tbr") or 96
        return (0 if track["protocol"] in direct else 1, -(track.get("language_preference") or 0),
                rate < 48, rate if rate >= 48 else -rate, size)

    yield min(formats, key=rank)


def fetch_tracks(url, options, directory):
    sizes = {}

    def check_size(event):
        sizes[event["filename"]] = event.get("total_bytes") or event.get("downloaded_bytes") or 0
        if sum(sizes.values()) > MAX_INPUT:
            raise MediaError(TOO_LARGE)

    audio = options.kind in ("audio", "speech")
    selector = {"audio": "ba/b", "speech": select_speech}.get(options.kind, select_tracks)
    height = options.height
    sort = ["abr", "+size"] if audio else [
        f"height:{height}" if height else "height", "vcodec:h264", "acodec:aac",
    ]
    info = _extract(
        url, download=True, format=selector,
        outtmpl=str(directory / "%(autonumber)s.%(ext)s"),
        format_sort=sort, format_sort_force=True, fixup="never", progress_hooks=[check_size],
    )
    paths = [Path(f["filepath"]) for f in info.get("requested_downloads", []) if f.get("filepath")]
    if not paths or len(paths) > (1 if audio else 2) or any(not p.is_file() for p in paths):
        raise MediaError("视频下载失败，请稍后重试。")
    return safe_title(info.get("title") or "视频"), paths


class TrackResponse(StreamingResponse):
    """Stream both tracks and remove temporary files even if the client disconnects."""

    def __init__(self, temp, title, paths):
        self.temp = temp
        sizes = [p.stat().st_size for p in paths]
        if sum(sizes) > MAX_INPUT:
            raise MediaError(TOO_LARGE)

        def chunks():
            for path in paths:
                with path.open("rb") as stream:
                    while chunk := stream.read(256 * 1024):
                        yield chunk

        super().__init__(chunks(), media_type="application/octet-stream", headers={
            "Cache-Control": "private, no-store",
            "X-Title": quote(title[:80]),
            "X-Video-Bytes": str(sizes[0]),
            "X-Total-Bytes": str(sum(sizes)),
        })

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.temp.cleanup()


@app.post("/api/convert")
def convert(request: Request, data: dict):
    if request.headers.get("x-pixeldrop") != "1":
        raise HTTPException(403, "无效的请求")
    options = Options.from_request(data)
    try:
        url = video_url(data.get("url") if isinstance(data.get("url"), str) else "")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if options.kind == "subtitle":
        try:
            sub = subtitle_file(url, options.language)
        except MediaError as exc:
            raise HTTPException(422, str(exc)) from None
        return Response(sub.content, media_type=MEDIA_TYPES[sub.extension], headers={
            "Cache-Control": "private, no-store",
            "X-Title": quote(sub.title),
            "X-Extension": sub.extension,
            "X-Summary": quote(sub.summary),
        })
    temp = tempfile.TemporaryDirectory()
    try:
        return TrackResponse(temp, *fetch_tracks(url, options, Path(temp.name)))
    except BiliDirectError as exc:
        temp.cleanup()
        return JSONResponse(
            {"detail": str(exc), "code": "bili_direct", "source": exc.source},
            status_code=422, headers={"Cache-Control": "private, no-store"},
        )
    except MediaError as exc:
        temp.cleanup()
        raise HTTPException(422, str(exc)) from None
    except Exception:
        temp.cleanup()
        raise
