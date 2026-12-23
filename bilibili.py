"""Anonymous Bilibili videos, using yt-dlp for format selection and downloads."""

import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.utils import ExtractorError, float_or_none, int_or_none


class BiliVideoError(Exception):
    """Public reason to stop extraction instead of trying another source."""


def server_limited(exc):
    """Only a server access rejection, never a viewer/account restriction."""
    reason = str(exc).lower()
    if re.search(r"login|sign in|private|supporter|restricted|drm|paid|rate limit|too many requests|\b429\b", reason):
        return False
    return bool(re.search(r"http error (?:412|418)\b|(?:video info: |bilibili api error \()-?(?:352|412)\b", reason))


def _cdn_url(value):
    if not isinstance(value, str) or len(value) > 8192:
        return None
    if value.startswith("//"):
        value = "https:" + value
    if value.startswith("http://"):
        value = "https://" + value[7:]
    if re.fullmatch(r"https://(?:(?:[a-z0-9-]+\.)*(?:bilivideo\.(?:cn|com)|hdslb\.com)"
                    r"|upos-hz-mirrorakam\.akamaized\.net)/[^\s\\]+", value, re.I):
        return value


def _public_tracks(items, *, combined=False):
    """Project tracks onto browser fields only. Never copy request headers or cookies."""
    tracks = []
    if not isinstance(items, list):
        return tracks
    for row in items:
        if not isinstance(row, dict) or any(row.get(k) for k in ("has_drm", "is_drm", "drm", "drm_type")):
            continue
        url = _cdn_url(row.get("baseUrl") or row.get("base_url") or row.get("url"))
        backups = row.get("backupUrl") or row.get("backup_url") or []
        backups = [u for v in backups if (u := _cdn_url(v))] if isinstance(backups, list) else []
        if not url and backups:
            url = backups.pop(0)
        if not url:
            continue
        track = {key: row[key] for key in ("id", "width", "height", "bandwidth", "size")
                 if isinstance(row.get(key), int)}
        if isinstance(row.get("codecs"), str):
            track["codecs"] = row["codecs"][:64]
        track["url" if combined else "baseUrl"] = url
        track["backup_url" if combined else "backupUrl"] = backups[:1]
        tracks.append(track)
    return tracks


class PublicBiliBiliIE(BiliBiliIE):
    """Prefer the two public JSON responses over parsing the desktop web page."""

    def __init__(self, url):
        super().__init__()
        parts = urlsplit(url)
        video_id = parts.path.rstrip("/").split("/")[-1]
        number = int_or_none(parse_qs(parts.query).get("p", ["1"])[0])
        if not number or not 1 <= number <= 99999:
            raise BiliVideoError("此视频没有该分 P，请检查链接中的 p 参数。")
        self._source = {"id": video_id, "part": number, "stage": "view"}
        self._play = None

    @classmethod
    def ie_key(cls):
        # Replace just this extractor on the current YoutubeDL instance.
        return BiliBiliIE.ie_key()

    def direct_source(self):
        """State for this request only, returned only after a recoverable failure."""
        source = dict(self._source)
        if source["stage"] == "media" and self._play:
            play = self._play
            dash = play.get("dash") or {}
            data = {"dash": {kind: _public_tracks(dash.get(kind)) for kind in ("video", "audio")}}
            if isinstance(play.get("timelength"), int):
                data["timelength"] = play["timelength"]
            if len(play.get("durl") or []) == 1:
                data["durl"] = _public_tracks(play["durl"], combined=True)
            # If the original had audio, don't hand off a silent video when
            # every audio URL was rejected. Let the device request a fresh pair.
            if data.get("durl") or (data["dash"]["video"] and (not dash.get("audio") or data["dash"]["audio"])):
                source["play"] = data
        return source

    def _api(self, path, video_id, query, headers):
        response = self._download_json(
            f"https://api.bilibili.com/x/{path}", video_id, query=query, headers=headers)
        code = response.get("code") if isinstance(response, dict) else None
        if code in (-101, -403, -10403):
            raise BiliVideoError("B 站未开放此视频的匿名播放，请确认无需登录即可观看。")
        if code == -404:
            raise BiliVideoError("B 站未找到该视频，请检查 BV 号或视频是否已下架。")
        if code in (-799, -429, 429):
            raise BiliVideoError("B 站请求过于频繁，请稍后重试。")
        if code != 0 or not isinstance(response.get("data"), dict):
            raise ExtractorError(f"Bilibili API error ({code})")
        return response["data"]

    def _public_video(self, url):
        video_id, number = self._source["id"], self._source["part"]
        query = {"bvid": video_id} if video_id.startswith("BV") else {"aid": video_id[2:]}
        headers = {"Referer": url, "Origin": "https://www.bilibili.com"}
        view = self._api("web-interface/view", video_id, query, headers)
        bvid = view.get("bvid")
        if not isinstance(bvid, str) or not re.fullmatch(r"BV[A-Za-z0-9]{10}", bvid):
            return None
        rights = view.get("rights") or {}
        if view.get("is_upower_exclusive") or rights.get("pay") or rights.get("ugc_pay"):
            raise BiliVideoError("暂不支持付费或充电专属视频。")
        if rights.get("is_stein_gate") or view.get("redirect_url"):
            return None

        pages = view.get("pages") or [view]
        if not isinstance(pages, list):
            return None
        if number > len(pages):
            raise BiliVideoError("此视频没有该分 P，请检查链接中的 p 参数。")
        page = pages[number - 1]
        cid = int_or_none(page.get("cid")) if isinstance(page, dict) else None
        if not cid or cid < 1:
            return None
        title = view.get("title") or bvid
        if len(pages) > 1:
            title += f' P{number} {page.get("part") or ""}'
        self._source.update(stage="play", id=bvid, cid=cid, title=str(title)[:80])
        duration = int_or_none(page.get("duration"))
        if duration and duration > 0:
            self._source["duration"] = duration
        play = self._api("player/playurl", bvid, {
            "bvid": bvid, "cid": cid, "fnval": 16, "fnver": 0, "qn": 64,
        }, headers)
        if any(play.get(k) for k in ("is_preview", "is_drm", "has_drm", "is_pay", "need_login")):
            raise BiliVideoError("暂不支持仅提供试看或受 DRM 保护的视频。")
        # Let the built-in extractor handle multi-file FLV rather than returning
        # a truncated first segment. DASH and single-file MP4 work on Vercel.
        if len(play.get("durl") or []) > 1:
            return None
        formats = self.extract_formats(play)
        if not any(f.get("vcodec") != "none" and f.get("url") for f in formats):
            return None
        self._play = play
        return {
            "id": f"{bvid}_p{number}", "title": title, "formats": formats,
            "duration": float_or_none(play.get("timelength"), scale=1000) or int_or_none(page.get("duration")),
            "http_headers": headers,
        }

    def _real_extract(self, url):
        blocked = None
        try:
            info = self._public_video(url)
        except ExtractorError as exc:
            # A public API may be unavailable while the normal watch page works.
            # Respect explicit access restrictions and rate limits.
            if getattr(exc.cause, "status", None) in (401, 403, 429) or re.search(
                    r"http error (401|403|429)\b|rate limit|too many requests", str(exc), re.I):
                raise
            if server_limited(exc):
                blocked = exc
            info = None
        if not info:
            if not blocked:
                self._source["stage"] = "page"
            self._play_error = None
            try:
                info = super()._real_extract(url)
            except ExtractorError as exc:
                if blocked and exc.orig_msg == "Unable to extract initial state":
                    raise blocked from exc
                raise
            if not info.get("formats") and not info.get("_type") and (self._play_error or blocked):
                raise self._play_error or blocked
        self._source["stage"] = "media"
        return info

    def _download_playinfo(self, *args, fatal=True, **kwargs):
        # Capture upstream business codes and HTTP errors even for optional
        # queries, so existing playable page data can still be used.
        try:
            return super()._download_playinfo(*args, fatal=True, **kwargs)
        except (ExtractorError, IndexError) as exc:
            if fatal:
                raise
            self._play_error = exc if isinstance(exc, ExtractorError) else ExtractorError("Invalid play info")
            return None
