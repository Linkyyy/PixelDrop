"""Resolve platform caption tracks and export UTF-8 SubRip without FFmpeg."""
import html
import json
import re
from urllib.parse import urlsplit

import requests

from media_engine import MediaError, _extract

LANGUAGES = {"ja": "日语", "zh": "中文", "en": "英语"}
MAX_BYTES = 4 * 1024**2
FORMATS = ("srt", "vtt", "json3", "json")
CAPTION_HOSTS = (
    "youtube.com", "googlevideo.com", "bilibili.com", "hdslb.com", "bilivideo.com",
    "vimeo.com", "vimeocdn.com", "twimg.com", "tiktok.com", "tiktokcdn.com",
    "tiktokcdn-us.com", "tiktokv.com",
)


def _tracks(info, language):
    candidates = []
    for source in ("subtitles", "automatic_captions"):
        for code, variants in (info.get(source) or {}).items():
            code = code.lower().replace("_", "-")
            # Bilibili marks generated captions as ai-zh etc. inside manual tracks.
            automatic = source == "automatic_captions" or code.startswith("ai-")
            code = code.removeprefix("ai-")
            if code.split("-")[0] != language:
                continue
            for track in variants:
                ext = track.get("ext")
                if ext in FORMATS:
                    priority = (automatic, not code.endswith("-orig"), code != language,
                                code.count("-"), FORMATS.index(ext))
                    candidates.append((priority, track))
    for priority, track in sorted(candidates, key=lambda item: item[0]):
        yield track, priority[0]


def _read_track(track, headers):
    if track.get("data") is not None:
        data = track["data"]
        if len(data) > MAX_BYTES:
            raise ValueError("oversized caption")
        return data
    url = track["url"]
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+", host) or not any(
            host == domain or host.endswith("." + domain) for domain in CAPTION_HOSTS):
        raise ValueError("unexpected caption source")
    # Never forward cookies/authorization between hosts or follow arbitrary redirects.
    headers = {k: v for k, v in (track.get("http_headers") or headers or {}).items()
               if k.lower() in ("user-agent", "referer")}
    with requests.get(url, headers=headers, timeout=10, allow_redirects=False, stream=True) as response:
        if response.status_code != 200:
            raise ValueError("caption unavailable")
        body = bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise ValueError("oversized caption")
        return body.decode("utf-8-sig")


# VTT may omit hours and append cue alignment/position settings.
_TIME = r"(?:\d{1,3}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
_TIMING = re.compile(rf"^({_TIME})\s+-->\s+({_TIME})(?:[ \t].*)?$")


def _seconds(stamp):
    h, m, s = ("0:" + stamp.replace(",", ".")).split(":")[-3:]
    return int(h) * 3600 + int(m) * 60 + float(s)


def _cues(text, ext):
    if ext in {"json", "json3"}:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("invalid subtitle data")
        for cue in data.get("body", []):  # Bilibili JSON
            yield float(cue["from"]), float(cue["to"]), cue["content"]
        for cue in data.get("events", []):  # YouTube JSON3
            if cue.get("segs") and cue.get("dDurationMs"):
                start = cue["tStartMs"] / 1000
                yield start, start + cue["dDurationMs"] / 1000, "".join(s["utf8"] for s in cue["segs"])
        for cue in data.get("utterances", []):  # TikTok JSON
            yield cue["start_time"] / 1000, cue["end_time"] / 1000, cue["text"]
        return

    for block in re.split(r"\n[ \t]*\n", text.lstrip("\ufeff").replace("\r\n", "\n")):
        lines = block.strip().splitlines()
        for index, line in enumerate(lines[:2]):
            if match := _TIMING.match(line):
                payload = "\n".join(lines[index + 1:])
                yield _seconds(match[1]), _seconds(match[2]), payload
                break


def _timecode(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{ms // 1000:02},{ms % 1000:03}"


def _srt(text, ext, automatic):
    output = []
    last_line = ""
    last_end = -1
    for start, end, raw in _cues(text, ext):
        if not 0 <= start < end < 360000:
            continue
        lines = html.unescape(re.sub(r"<[^<>\n]*>", "", raw)).strip().splitlines()
        # YouTube's rolling VTT repeats the previous line under the next cue.
        if automatic and ext == "vtt" and lines and start <= last_end + .1 and lines[0] == last_line:
            lines.pop(0)
        if not lines:
            continue
        last_line, last_end = lines[-1], end
        timing = f"{_timecode(start)} --> {_timecode(end)}"
        output.append(f"{len(output) + 1}\n{timing}\n" + "\n".join(lines) + "\n\n")
    if not output:
        raise ValueError("no valid cues")
    return "".join(output).encode("utf-8")


def get_captions(url: str, languages: tuple[str, ...]) -> tuple[str, dict[str, tuple[bytes, bool]]]:
    """Return title and available SRT tracks, with an automatic-caption flag per track."""
    if not languages or any(not isinstance(lang, str) or lang not in LANGUAGES for lang in languages):
        raise MediaError("请选择日语、中文或英语字幕。")
    # These flags enable Bilibili's subtitle lookup and YouTube's translated tracks.
    info = _extract(url, writesubtitles=True, writeautomaticsub=True, skip_download=True,
                    ignore_no_formats_error=True)
    tracks = {}
    failed = False
    for language in dict.fromkeys(languages):
        for index, (track, automatic) in enumerate(_tracks(info, language)):
            if index >= 3:
                break
            try:
                text = _read_track(track, info.get("http_headers"))
                tracks[language] = (_srt(text, track["ext"], automatic), automatic)
                break
            except (requests.RequestException, ValueError, KeyError, TypeError, OverflowError):
                failed = True
    if not tracks:
        if failed:
            raise MediaError("字幕文件读取失败，请稍后重试或选择其他语言。")
        names = "、".join(LANGUAGES[lang] for lang in languages)
        raise MediaError(f"未找到可公开下载的{names}字幕，可能需要登录或视频未提供该语言。")
    return info.get("title") or "视频", tracks
