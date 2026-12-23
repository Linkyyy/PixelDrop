"""Single public video extraction and local MP4 or MP3 conversion."""

import json
import logging
import math
import os
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from yt_dlp import YoutubeDL
from yt_dlp.utils import YoutubeDLError

from bilibili import BiliVideoError, PublicBiliBiliIE, server_limited

MAX_DURATION = 7200
MAX_BYTES = 2 * 1024**3
AUDIO_BITRATES = (128, 192, 320)
# Do not accept manifests or playlists that could load other network or local files.
LOCAL_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
               "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,flv,ogg,asf,aac,mp3,flac,wav"]
Progress = Callable[[float, str], None]
Cancellation = Callable[[], bool]


class MediaError(Exception):
    """A message that can be shown to the user without leaking URLs or logs."""


class BiliDirectError(MediaError):
    """The browser can request the same public video from its own network."""

    def __init__(self, source):
        super().__init__("B 站暂时限制了服务器访问，请稍后重试。")
        self.source = source


class Cancelled(Exception):
    pass


def _check_cancel(cancelled):
    if cancelled():
        raise Cancelled()


def _resolve_short_link(url):
    if urlsplit(url).hostname != "b23.tv":
        return url
    # Do not enable yt-dlp's generic URL downloader just to follow a short link.
    try:
        with requests.get(url, timeout=12, stream=True, allow_redirects=False) as response:
            target = urlsplit(response.headers.get("Location", ""))
    except (requests.RequestException, ValueError) as exc:
        raise MediaError("无法连接 B 站短链接服务，请粘贴视频的 BV 号或完整网址。") from exc
    video = re.fullmatch(r"/(?:s/)?video/(BV[A-Za-z0-9]{10}|av[0-9]+)/?", target.path, re.I)
    if target.hostname not in {"www.bilibili.com", "m.bilibili.com", "bilibili.com"} or not video:
        raise MediaError("无法展开 B 站短链接，请粘贴视频的 BV 号或完整网址。")
    part = parse_qs(target.query).get("p", [""])[0]
    suffix = f"?p={part}" if re.fullmatch("[1-9][0-9]{0,4}", part) else ""
    return f"https://www.bilibili.com/video/{video[1]}{suffix}"


def _check_size(size):
    if size > MAX_BYTES:
        raise MediaError("视频超过 2 GB，请降低画质或选择较短的视频。")


def _check_media(info, *, incomplete=False):
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise MediaError("暂不支持直播或尚未开始的视频。")
    if (info.get("duration") or 0) > MAX_DURATION:
        raise MediaError("视频时长超过 2 小时，请选择较短的视频。")
    if info.get("has_drm") is True:
        raise MediaError("不支持受 DRM 保护的视频。")
    _check_size(info.get("filesize") or 0)


def _public_error(error, *, bilibili=False):
    reason = str(error).lower()
    if "geo-restricted" in reason or "not available in your country" in reason:
        return "视频已下架或在服务器所在地区不可用。"
    if "rate limit" in reason or "429" in reason or "too many requests" in reason:
        return "平台暂时限制了请求频率，请稍后再试。"
    if "timed out" in reason or "proxy" in reason or "connect" in reason:
        return "服务器无法连接视频平台，请检查网络或稍后重试。"
    if "private" in reason or "login" in reason or "sign in" in reason:
        return "平台要求登录或验证身份，请使用无需登录的公开视频链接。"
    if "drm" in reason:
        return "不支持受 DRM 保护的视频。"
    if bilibili:
        if server_limited(error):
            return "B 站暂时限制了服务器访问，请稍后重试。已有文件可用「本地转换」。"
        if "no video formats" in reason or "requested format" in reason:
            return "B 站未返回可下载的音视频流，请确认视频可公开播放。"
        if "initial state" in reason or "invalid play info" in reason:
            return "B 站页面缺少播放信息，请稍后重试。"
    if "403" in reason or "forbidden" in reason:
        return "平台拒绝了访问，请确认视频公开可用或稍后重试。"
    if bilibili:
        return "未能从 B 站读取视频，请确认可在未登录时观看，或稍后重试。"
    return "获取视频失败，请确认链接有效且视频可公开访问。"


def _extract(url, *, download=False, **options):
    settings = {
        "allowed_extractors": ["youtube", "bilibili", "vimeo", "twitter", "tiktok", r"vm\.tiktok"],
        "noplaylist": True,
        "playlist_items": "1",
        "match_filter": _check_media,
        "format": "bv*+ba/b/bv",
        "socket_timeout": 15,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 1,
        "skip_unavailable_fragments": False,
        "js_runtimes": {"node": {}, "deno": {}},
        "compat_opts": ["no-certifi"] if os.getenv("SSL_CERT_FILE") else [],
        "cachedir": False,
        "quiet": True,
        "logger": logging.Logger("yt_dlp", level=logging.CRITICAL),
        **options,
    }
    url = _resolve_short_link(url)
    bilibili = urlsplit(url).hostname == "www.bilibili.com"
    extractor = None
    try:
        with YoutubeDL(settings) as ydl:
            # Platform subtitles need the original extractor's subtitle lookup.
            if bilibili and not settings.get("writesubtitles"):
                extractor = PublicBiliBiliIE(url)
                ydl.add_info_extractor(extractor)
            info = ydl.extract_info(url, download=download)
    except BiliVideoError as exc:
        raise MediaError(str(exc)) from exc
    except (YoutubeDLError, OSError, requests.RequestException) as exc:
        if extractor and server_limited(exc):
            source = extractor.direct_source()
            _check_media(source)
            raise BiliDirectError(source) from exc
        raise MediaError(_public_error(exc, bilibili=bilibili)) from exc
    if info and "entries" in info:
        info = next(iter(info["entries"]), None)
    if not info:
        raise MediaError("未找到可下载的视频。")
    return info


def inspect_video(url: str) -> dict:
    info = _extract(url)
    heights = {
        int(f["height"]) for f in info.get("formats", [])
        if f.get("height") and f.get("vcodec") != "none" and not f.get("has_drm")
    }
    return {
        "title": info.get("title") or "视频",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "heights": sorted(heights, reverse=True),
    }


def _check_bitrate(bitrate):
    if type(bitrate) is not int or bitrate not in AUDIO_BITRATES:
        raise MediaError("请选择 128、192 或 320 kbps 的音频码率。")


def _download_source(url, directory, progress, cancelled, on_title, *, height=0, audio_only=False):
    _check_cancel(cancelled)
    label = "音频" if audio_only else "视频"
    progress(1, f"正在获取{label}")
    sizes = {}
    downloaded = 0

    def validate(info, *, incomplete=False):
        _check_cancel(cancelled)
        _check_media(info)
        formats = info.get("formats")
        if audio_only and formats and all(f.get("acodec") == "none" for f in formats):
            raise MediaError("视频中没有可提取的音轨。")
        if not incomplete and on_title and info.get("title"):
            on_title(info["title"])

    def on_download(event):
        nonlocal downloaded
        _check_cancel(cancelled)
        name = event.get("filename")
        sizes[name] = event.get("downloaded_bytes") or sizes.get(name, 0)
        total = event.get("total_bytes") or event.get("total_bytes_estimate")
        _check_size(max(sum(sizes.values()), event.get("total_bytes") or 0))
        fraction = min(sizes[name] / total, 1) if total else int(event["status"] == "finished")
        # A separate audio stream follows video-only formats.
        stream = event.get("info_dict") or {}
        if not audio_only and stream.get("vcodec") == "none":
            fraction = 0.9 + fraction * 0.1
        elif stream.get("acodec") == "none":
            fraction *= 0.9
        downloaded = max(downloaded, fraction)
        progress(3 + 74 * downloaded, f"正在下载{label}")

    # Prefer a standalone audio track so MP3 jobs need not fetch the full video.
    options = {"format": "ba/b", "format_sort": ["abr", "+size"]} if audio_only else {
        "format_sort": [f"height:{height}" if height else "height", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mkv",
    }
    info = _extract(
        url, download=True, outtmpl=str(directory / "source.%(ext)s"),
        format_sort_force=True, progress_hooks=[on_download], match_filter=validate, **options,
    )
    _check_cancel(cancelled)
    downloads = info.get("requested_downloads") or []
    if not downloads or not downloads[0].get("filepath"):
        raise MediaError(f"{label}下载未完成，请稍后重试。")
    return Path(downloads[0]["filepath"])


def download_video(url: str, height: int, directory: Path, progress: Progress,
                   cancelled: Cancellation, on_title: Callable[[str], None] | None = None) -> Path:
    source = _download_source(url, directory, progress, cancelled, on_title, height=height)
    return transcode_video(source, height, directory,
                           lambda value, stage: progress(78 + 0.22 * value, stage), cancelled)


def download_audio(url: str, bitrate: int, directory: Path, progress: Progress,
                   cancelled: Cancellation, on_title: Callable[[str], None] | None = None) -> Path:
    _check_bitrate(bitrate)
    source = _download_source(url, directory, progress, cancelled, on_title, audio_only=True)
    return transcode_audio(source, bitrate, directory,
                           lambda value, stage: progress(78 + 0.22 * value, stage), cancelled)


def _measure_duration(source):
    # Streamed WebM/MKV files can omit duration. Scan packet timestamps without decoding.
    scan = subprocess.run([
        "ffmpeg", "-nostdin", "-nostats", "-v", "error", "-progress", "pipe:1",
        *LOCAL_INPUT, "-i", str(source), "-map", "0:V:0?", "-map", "0:a:0?",
        "-c", "copy", "-f", "null", "-",
    ], capture_output=True, timeout=30, check=True)
    times = re.findall(rb"out_time_us=(\d+)", scan.stdout)
    return max((int(value) for value in times), default=0) / 1_000_000


def _probe(source, audio_only):
    probe = subprocess.run([
        "ffprobe", "-v", "error", *LOCAL_INPUT, "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,pix_fmt:"
        "stream_disposition=attached_pic:stream_side_data=rotation",
        "-of", "json", str(source),
    ], capture_output=True, timeout=20, check=True)
    data = json.loads(probe.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    if audio_only and not audio:
        raise MediaError("视频中没有可提取的音轨。")
    if not audio_only and (not video or not video.get("width") or not video.get("height")):
        raise MediaError("文件中没有有效的视频轨道。")
    duration = float(data.get("format", {}).get("duration", 0)) or _measure_duration(source)
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError("无法确定视频时长。")
    _check_media({"duration": duration})
    return video, audio, duration


def _convert(command, duration, progress, cancelled, kind):
    # Read FFmpeg progress independently so cancellation also works on Windows pipes.
    def read_progress(pipe):
        for line in pipe:
            if match := re.match(rb"out_time_us=(\d+)", line):
                progress(min(99, int(match[1]) / duration / 10000), f"正在转换 {kind}")

    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        reader = threading.Thread(target=read_progress, args=(proc.stdout,))
        reader.start()
        try:
            while proc.poll() is None:
                _check_cancel(cancelled)
                try:
                    proc.wait(timeout=.3)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
            reader.join()
        if proc.returncode:
            raise MediaError(f"{kind} 转换失败，请尝试其他设置或视频。")


def _mp4_options(video, audio, height):
    rotation = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)
    original = video["width"] if rotation % 180 else video["height"]
    output = min(height or original, original) // 2 * 2
    copy_video = (video.get("codec_name") == "h264" and video.get("pix_fmt") == "yuv420p"
                  and original == output and video["width"] % 2 == 0)
    options = ["-map", "0:V:0", "-map", "0:a:0?"]
    if copy_video:
        options += ["-c:v", "copy"]
    else:
        options += ["-vf", f"scale=-2:{output}", "-c:v", "libx264", "-threads", "2",
                    "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "21"]
    if audio.get("codec_name") == "aac":
        options += ["-c:a", "copy"]
    else:
        options += ["-c:a", "aac", "-b:a", "160k"]
    return options + ["-movflags", "+faststart"]


def _transcode(source, directory, progress, cancelled, *, height=0, bitrate=None):
    """The caller owns an isolated working directory for each conversion."""
    _check_cancel(cancelled)
    audio_only = bitrate is not None
    kind = "MP3" if audio_only else "MP4"
    progress(0, f"正在转换 {kind}")
    target = directory / f"converted.{kind.lower()}"
    try:
        _check_size(source.stat().st_size)
        video, audio, duration = _probe(source, audio_only)
        command = [
            "ffmpeg", "-nostdin", "-v", "error", "-progress", "pipe:1",
            "-filter_threads", "2", "-threads", "2", *LOCAL_INPUT,
            "-i", str(source), "-map_metadata", "-1", "-map_chapters", "-1",
        ]
        if audio_only:
            command += ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame",
                        "-b:a", f"{bitrate}k", "-ar", "44100"]
        else:
            command += _mp4_options(video, audio, height)
        # FFmpeg can exit successfully at the file-size limit. Reject any such partial output.
        command += ["-fs", str(MAX_BYTES + 1), "-n", str(target)]
        _convert(command, duration, progress, cancelled, kind)
        _check_size(target.stat().st_size)
    except FileNotFoundError as exc:
        raise MediaError("缺少视频源文件或 FFmpeg 组件。") from exc
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise MediaError("无法处理该视频，请检查文件格式。") from exc
    _check_cancel(cancelled)
    progress(100, "转换完成")
    return target


def transcode_video(source: Path, height: int, directory: Path, progress: Progress,
                    cancelled: Cancellation) -> Path:
    return _transcode(source, directory, progress, cancelled, height=height)


def transcode_audio(source: Path, bitrate: int, directory: Path, progress: Progress,
                    cancelled: Cancellation) -> Path:
    _check_bitrate(bitrate)
    return _transcode(source, directory, progress, cancelled, bitrate=bitrate)
