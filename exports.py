"""Shared export options and subtitle packaging for both API entry points."""
from dataclasses import dataclass
from io import BytesIO
import re
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException

from captions import LANGUAGES, get_captions
from media_engine import AUDIO_BITRATES

MEDIA_TYPES = {
    "mp4": "video/mp4", "mp3": "audio/mpeg",
    "srt": "application/x-subrip", "zip": "application/zip",
}


@dataclass(frozen=True)
class Options:
    kind: str = "video"
    height: int = 0
    bitrate: int = 192
    language: str = "all"

    def __post_init__(self):
        if self.kind not in ("video", "audio", "subtitle", "speech"):
            raise HTTPException(400, "不支持的下载类型")
        if type(self.height) is not int or self.height not in (0, 360, 480, 720, 1080, 1440, 2160):
            raise HTTPException(400, "不支持的画质")
        if type(self.bitrate) is not int or self.bitrate not in AUDIO_BITRATES:
            raise HTTPException(400, "不支持的音频比特率")
        if self.language not in ("all", *LANGUAGES):
            raise HTTPException(400, "请选择日语、中文或英语字幕")

    @classmethod
    def from_request(cls, data):
        return cls(data.get("kind", "video"), data.get("height", 0),
                   data.get("bitrate", 192), data.get("language", "all"))


def safe_title(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)[:80].strip(". ") or "视频"


@dataclass
class SubtitleFile:
    title: str
    extension: str
    content: bytes
    summary: str


def subtitle_file(url, language):
    requested = tuple(LANGUAGES) if language == "all" else (language,)
    title, tracks = get_captions(url, requested)
    title = safe_title(title)
    names = []
    files = {}
    for code in requested:
        if code in tracks:
            srt, auto = tracks[code]
            names.append(LANGUAGES[code] + ("（自动）" if auto else ""))
            files[f"{title}.{code}" + (".auto" if auto else "")] = srt
    summary = "、".join(names)
    if language != "all":
        name, srt = next(iter(files.items()))
        return SubtitleFile(name, "srt", srt, summary)

    missing = [LANGUAGES[code] for code in requested if code not in tracks]
    if missing:
        summary += " · 未获取到" + "、".join(missing)
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for name, srt in files.items():
            archive.writestr(name + ".srt", srt)
    return SubtitleFile(title + ".subtitles", "zip", buffer.getvalue(), summary)
