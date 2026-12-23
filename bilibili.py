"""Anonymous Bilibili videos, using yt-dlp for format selection and downloads."""

import re
from urllib.parse import parse_qs, urlsplit

from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.utils import ExtractorError, float_or_none, int_or_none


class BiliVideoError(Exception):
    """Public reason to stop extraction instead of trying another source."""


class PublicBiliBiliIE(BiliBiliIE):
    """Prefer the two public JSON responses over parsing the desktop web page."""

    @classmethod
    def ie_key(cls):
        # Replace just this extractor on the current YoutubeDL instance.
        return BiliBiliIE.ie_key()

    def _api(self, path, video_id, query, headers):
        response = self._download_json(
            f"https://api.bilibili.com/x/{path}", video_id, query=query, headers=headers)
        code = response.get("code") if isinstance(response, dict) else None
        if code in (-101, -403, -10403):
            raise BiliVideoError("B 站未开放此视频的匿名播放，请确认无需登录即可观看。")
        if code == -404:
            raise BiliVideoError("B 站未找到该视频，请检查 BV 号或视频是否已下架。")
        if code == -799:
            raise BiliVideoError("B 站请求过于频繁，请稍后重试。")
        if code != 0 or not isinstance(response.get("data"), dict):
            raise ExtractorError(f"Bilibili API error ({code})")
        return response["data"]

    def _public_video(self, url):
        parts = urlsplit(url)
        video_id = parts.path.rstrip("/").split("/")[-1]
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

        number = int_or_none(parse_qs(parts.query).get("p", ["1"])[0])
        pages = view.get("pages") or [view]
        if not isinstance(pages, list):
            return None
        if not number or not 1 <= number <= len(pages):
            raise BiliVideoError("此视频没有该分 P，请检查链接中的 p 参数。")
        page = pages[number - 1]
        cid = int_or_none(page.get("cid")) if isinstance(page, dict) else None
        if not cid:
            return None
        play = self._api("player/playurl", bvid, {
            "bvid": bvid, "cid": cid, "fnval": 16, "fnver": 0, "qn": 64,
        }, headers)
        if play.get("is_preview") or play.get("is_drm"):
            raise BiliVideoError("暂不支持仅提供试看或受 DRM 保护的视频。")
        # Let the built-in extractor handle multi-file FLV rather than returning
        # a truncated first segment. DASH and single-file MP4 work on Vercel.
        if len(play.get("durl") or []) > 1:
            return None
        formats = self.extract_formats(play)
        if not any(f.get("vcodec") != "none" and f.get("url") for f in formats):
            return None
        title = view.get("title") or bvid
        if len(pages) > 1:
            title += f' P{number} {page.get("part") or ""}'
        return {
            "id": f"{bvid}_p{number}", "title": title, "formats": formats,
            "duration": float_or_none(play.get("timelength"), scale=1000) or int_or_none(page.get("duration")),
            "http_headers": headers,
        }

    def _real_extract(self, url):
        try:
            info = self._public_video(url)
        except ExtractorError as exc:
            # A public API may be unavailable while the normal watch page works.
            # Respect explicit access restrictions and rate limits.
            if getattr(exc.cause, "status", None) == 429:
                raise
            info = None
        if info:
            return info
        self._play_error = None
        result = super()._real_extract(url)
        if self._play_error and not result.get("formats") and not result.get("_type"):
            raise self._play_error
        return result

    def _download_playinfo(self, *args, **kwargs):
        # yt-dlp treats nonzero business codes as optional here, but an HTTP
        # error on the same optional request can discard valid inline DASH data.
        try:
            return super()._download_playinfo(*args, **kwargs)
        except (ExtractorError, IndexError) as exc:
            if kwargs.get("fatal", True):
                raise
            self._play_error = exc if isinstance(exc, ExtractorError) else ExtractorError("Invalid play info")
            return None
