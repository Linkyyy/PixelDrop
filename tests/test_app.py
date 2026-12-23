import subprocess
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient

import app
from sources import video_url


class LinkTests(unittest.TestCase):
    def test_share_urls(self):
        youtube = "https://www.youtube.com/watch?v=abcdefghijk"
        for value, expected in [
            ("https://youtu.be/abcdefghijk?si=ABC", youtube),
            ("https://m.youtube.com/shorts/abcdefghijk", youtube),
            (youtube + "&list=xyz", youtube),
            ("【样片】 https://m.bilibili.com/video/BV13x41117TL?p=2&share=xyz",
             "https://www.bilibili.com/video/BV13x41117TL/?p=2"),
            ("https://b23.tv/abc123", "https://b23.tv/abc123"),
            ("https://twitter.com/xyz/status/012?lang=en", "https://x.com/xyz/status/012"),
            ("https://player.vimeo.com/video/123456", "https://vimeo.com/123456"),
            ("https://vt.tiktok.com/abcd/", "https://vt.tiktok.com/abcd/"),
        ]:
            self.assertEqual(video_url(value), expected)

    def test_unsupported_or_unsafe_sources(self):
        for url in [
            "file:///dev/null", "http://127.0.0.1:1234/", "https://youtube.com@abc.com/watch?v=abcdefghijk",
            "https://youtube.com.evil.example/watch?v=abcdefghijk", "https://youtube.com/playlist?list=abc",
            "https://b23.tv/other/path", "https://www.bilibili.com/video/abc",
        ]:
            with self.assertRaises(ValueError):
                video_url(url)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(app.app))
        self.client.headers.update({"X-PixelDrop": "1"})

    def wait_for_job(self, path):
        for _ in range(100):
            data = self.client.get(path).json()
            if data["state"] != "working":
                return data
            time.sleep(.1)
        self.fail("job did not finish")

    def test_invalid_input_creates_no_jobs(self):
        self.assertEqual(self.client.post("/api/uploads", content=b"").status_code, 400)
        self.assertEqual(self.client.post("/api/jobs", json={"url": "bad"}).status_code, 400)
        self.assertEqual(self.client.post("/api/jobs", json={
            "url": "https://youtu.be/abcdefghijk", "height": 1234,
        }).status_code, 400)
        self.assertEqual(self.client.get("/api/jobs/absent/file").status_code, 404)
        self.assertFalse(app.jobs)

    def test_upload_file_download_and_expire(self):
        sample = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=128x72:d=0.5",
            "-c:v", "libx264", "-f", "matroska", "pipe:1",
        ])
        response = self.client.post("/api/uploads?height=360", headers={
            "X-File-Name": quote("测试样片.mkv"),
        }, content=sample)
        self.assertEqual(response.status_code, 202)
        path = "/api/jobs/" + response.json()["id"]
        result = self.wait_for_job(path)
        self.assertEqual(result["state"], "ready", result)
        self.assertGreater(result["expires"], time.time())
        self.assertEqual(result["title"], "测试样片")
        mp4 = self.client.get(path + "/file")
        self.assertEqual(mp4.headers["content-type"], "video/mp4")
        self.assertEqual(mp4.content[4:8], b"ftyp")
        self.assertEqual(len(mp4.content), result["size"])
        self.assertIn(quote("测试样片.mp4"), mp4.headers["content-disposition"])
        self.assertEqual(self.client.get(path + "/file", headers={"Range": "bytes=0-7"}).content, mp4.content[:8])
        self.client.delete(path)
        self.assertEqual(self.client.get(path + "/file").status_code, 404)

    def test_cancel_link(self):
        def wait(url, height, directory, progress, cancelled, on_title):
            for _ in range(100):
                if cancelled():
                    raise app.media.Cancelled()
                time.sleep(.01)
            raise AssertionError("no cancellation")

        with patch.object(app.media, "download_video", side_effect=wait):
            res = self.client.post("/api/jobs", json={"url": "https://youtu.be/abcdefghijk"})
            path = "/api/jobs/" + res.json()["id"]
            self.assertEqual(self.client.get(path + "/file").status_code, 409)
            self.client.delete(path)
            self.assertEqual(self.wait_for_job(path)["state"], "cancelled")
