import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.utils import ExtractorError

from api.convert import app
from bilibili import PublicBiliBiliIE
from media_engine import inspect_video, MediaError
from sources import video_url

BV = "BV13x41117TL"
WATCH = f"https://www.bilibili.com/video/{BV}/"
VIEW = {"bvid": BV, "title": "测试视频", "pages": [{"cid": 11}, {"cid": 22, "part": "第二集"}]}


def playback(base):
    return {"timelength": 1000, "dash": {
        "video": [{"baseUrl": base + "/video.mp4", "codecs": "avc1.64001f", "height": 480,
                   "id": 32, "mimeType": "video/mp4"}],
        "audio": [{"baseUrl": base + "/audio.m4a", "codecs": "mp4a.40.2", "id": 30280,
                   "mimeType": "audio/mp4"}],
    }}


class BiliTests(unittest.TestCase):
    def test_mobile_links_and_bare_bv(self):
        for value in (BV, "  " + BV + "\n", "bv" + BV[2:], f"https://m.bilibili.com/s/video/{BV}"):
            self.assertEqual(video_url(value), WATCH)
        for value in (BV[:-1], BV + "/x", "https://invalid.example/" + BV):
            with self.assertRaises(ValueError):
                video_url(value)

    def test_b23_to_api_to_separate_tracks(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Referer"), self.headers.get("Range")))
                data = self.path.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        responses = [{"code": 0, "data": VIEW}, {"code": 0, "data": playback(base)}]
        with (patch("media_engine.requests.get") as get,
              patch.object(PublicBiliBiliIE, "_download_json", side_effect=responses) as api,
              patch.object(BiliBiliIE, "_real_extract", side_effect=AssertionError("unexpected page load")),
              TestClient(app) as client):
            get.return_value.__enter__.return_value.headers = {"Location": WATCH + "?p=2&share=foo"}
            r = client.post("/api/convert", json={"kind": "video", "url": "分享 https://b23.tv/sample1"},
                            headers={"X-PixelDrop": "1"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(api.call_args_list[0].kwargs["query"], {"bvid": BV})
            self.assertEqual(api.call_args_list[1].kwargs["query"]["cid"], 22)
            self.assertEqual(r.content, b"/video.mp4/audio.m4a")
            self.assertEqual(int(r.headers["X-Video-Bytes"]), len(b"/video.mp4"))
            self.assertEqual([r[0] for r in requests], ["/video.mp4", "/audio.m4a"])
            for path, referer, byte_range in requests:
                self.assertEqual(referer, WATCH.rstrip("/") + "?p=2")
                self.assertRegex(byte_range, r"^bytes=0-\d+$")

    def test_public_api_keeps_duration_and_preview_limits(self):
        for props, reason in [({"timelength": 7200001}, "时长"), ({"is_preview": 1}, "试看")]:
            play = dict(playback("https://example.org"), **props)
            responses = [{"code": 0, "data": VIEW}, {"code": 0, "data": play}]
            with (self.subTest(props=props),
                  patch.object(BiliBiliIE, "_download_json", side_effect=responses) as api,
                  self.assertRaisesRegex(MediaError, reason)):
                inspect_video("https://www.bilibili.com/video/av123/")
            self.assertEqual(api.call_args_list[0].kwargs["query"], {"aid": "123"})

    def test_embedded_player_survives_optional_http_error(self):
        # Real yt-dlp parsing. The anonymous API and optional WBI query both fail.
        state = {"videoData": dict(VIEW, aid=42, cid=11)}
        html = ("<script>window.__INITIAL_STATE__=" + json.dumps(state) + ";</script>"
                "<script>window.__playinfo__=" + json.dumps({"data": playback("https://example.org")}) + ";</script>")

        def response(url, *args, **kwargs):
            if url.endswith("/pagelist"):
                return {"data": []}
            if url.endswith("/v2"):
                return {"data": {}}
            raise ExtractorError("HTTP Error 412: Precondition Failed")

        with (patch.object(BiliBiliIE, "_download_webpage_handle", return_value=(html, SimpleNamespace(url=WATCH))),
              patch.object(BiliBiliIE, "_download_json", side_effect=response),
              patch.object(BiliBiliIE, "_get_wbi_key", return_value="test")):
            self.assertEqual(inspect_video(WATCH)["heights"], [480])

    def test_failures_are_actionable_and_do_not_fetch_restricted_media(self):
        for data, reason in [
            ({"code": -404}, "下架"), ({"code": -403}, "登录"),
            ({"code": -799}, "频繁"), ({"code": 0, "data": dict(VIEW, rights={"pay": 1})}, "付费"),
            ({"code": 0, "data": VIEW}, "分 P"),
        ]:
            with (self.subTest(reason=reason), patch.object(BiliBiliIE, "_download_json", return_value=data) as api,
                  patch.object(BiliBiliIE, "_real_extract") as page):
                with self.assertRaisesRegex(MediaError, reason):
                    inspect_video(WATCH + "?p=3")
                self.assertEqual(api.call_count, 1)
                page.assert_not_called()

    def test_watch_page_failure_distinguishes_rate_limit_and_parse_failure(self):
        for error, reason in [
            ("HTTP Error 412", "限制"), ("You have exceeded the rate limit", "频率"),
            ("Unable to extract initial state", "播放信息"), ("No video formats found", "音视频流"),
        ]:
            with (self.subTest(error=error), patch.object(BiliBiliIE, "_download_json", return_value={"code": -400}),
                  patch.object(BiliBiliIE, "_real_extract", side_effect=ExtractorError(error, expected=True))):
                with self.assertRaisesRegex(MediaError, reason):
                    inspect_video(WATCH)


class BiliRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(app))
        self.client.headers.update({"X-PixelDrop": "1"})

    def convert(self, url=WATCH, kind="video"):
        response = self.client.post("/api/convert", json={"url": url, "kind": kind})
        self.assertEqual(response.status_code, 422)
        return response

    def test_share_redirect_resolved_once_and_only_canonical_id_returned(self):
        with (patch("media_engine.requests.get") as get,
              patch.object(BiliBiliIE, "_download_json", side_effect=ExtractorError("HTTP Error 412")),
              patch.object(BiliBiliIE, "_real_extract", side_effect=ExtractorError("HTTP Error 418"))):
            get.return_value.__enter__.return_value.headers = {"Location": WATCH + "?p=2&secret=private"}
            response = self.convert("分享 https://b23.tv/sample1")
            get.assert_called_once()
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.json()["code"], "bili_direct")
        self.assertEqual(response.json()["source"], {"id": BV, "part": 2, "stage": "view"})
        self.assertNotIn("secret", response.text)

    def test_partial_metadata_reused_for_play_failure(self):
        for code in (-352, 352, -412):
            with (self.subTest(code=code), patch.object(BiliBiliIE, "_download_json", side_effect=[
                    {"code": 0, "data": VIEW}, {"code": code}]),
                  patch.object(BiliBiliIE, "_real_extract", side_effect=ExtractorError("HTTP Error 412"))):
                data = self.convert("https://www.bilibili.com/video/av123/?p=2", "speech").json()
                self.assertEqual(data["source"], {"id": BV, "part": 2, "stage": "play",
                                                   "cid": 22, "title": "测试视频 P2 第二集"})

    def test_page_failure_preserves_av_id(self):
        with (patch.object(BiliBiliIE, "_download_json", return_value={"code": -400}),
              patch.object(BiliBiliIE, "_real_extract", side_effect=ExtractorError("HTTP Error 412"))):
            data = self.convert("https://www.bilibili.com/video/av123/").json()
            self.assertEqual(data["source"], {"id": "av123", "part": 1, "stage": "page"})

    def test_cdn_failure_exposes_only_browser_media_fields(self):
        data = playback("https://cdn.bilivideo.com")
        data["dash"]["video"][0].update(
            http_headers={"Cookie": "secret"}, token="secret",
            backup_url=["https://evil.example/secret", "https://backup.bilivideo.cn/v.mp4"])
        with (patch.object(BiliBiliIE, "_download_json", side_effect=[
                {"code": 0, "data": VIEW}, {"code": 0, "data": data}]),
              patch("media_engine.YoutubeDL.process_info", side_effect=ExtractorError("HTTP Error 412"))):
            response = self.convert()
            source = response.json()["source"]
            self.assertEqual(source["stage"], "media")
            self.assertNotIn("secret", response.text)
            video = source["play"]["dash"]["video"][0]
            self.assertEqual(video["backupUrl"], ["https://backup.bilivideo.cn/v.mp4"])
            self.assertEqual(video["baseUrl"], "https://cdn.bilivideo.com/video.mp4")

    def test_not_applied_to_access_restrictions_or_other_platforms(self):
        for error in ("HTTP Error 429", "Login required", "geo-restricted", "DRM", "rate limit"):
            with (self.subTest(error=error), patch.object(BiliBiliIE, "_download_json", return_value={"code": -412}),
                  patch.object(BiliBiliIE, "_real_extract", side_effect=ExtractorError(error))):
                self.assertNotIn("source", self.convert().json())
        with patch("media_engine.YoutubeDL.extract_info", side_effect=ExtractorError("HTTP Error 412")):
            self.assertNotIn("source", self.convert(kind="subtitle").json())
            self.assertNotIn("source", self.convert("https://youtu.be/abcdefghijk").json())
