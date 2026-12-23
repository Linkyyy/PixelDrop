import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api import convert


class FunctionTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(TestClient(convert.app))
        self.client.headers.update({"X-PixelDrop": "1"})
        self.data = {"url": "https://youtu.be/abcdefghijk", "height": 720}

    def test_stream_layout_and_cleanup(self):
        def fake_extract(url, **options):
            self.assertEqual(url, "https://www.youtube.com/watch?v=abcdefghijk")
            self.assertEqual(options["format_sort"][0], "height:720")
            self.directory = Path(options["outtmpl"]).parent
            tracks = []
            for name in ("video", "audio"):
                path = self.directory / name
                path.write_bytes(name.encode())
                tracks.append({"filepath": str(path)})
            return {"requested_downloads": tracks, "title": "样片"}

        with patch.object(convert, "_extract", side_effect=fake_extract):
            response = self.client.post("/api/convert", json=self.data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Video-Bytes"], "5")
        self.assertEqual(response.headers["X-Total-Bytes"], "10")
        self.assertEqual(response.content, b"videoaudio")
        self.assertFalse(self.directory.exists())

    def test_track_order_and_fallback(self):
        common = {"protocol": "https", "vcodec": "avc1", "acodec": "aac"}
        audio = dict(common, vcodec="none")
        video = dict(common, acodec="none")
        self.assertEqual(list(convert.select_tracks({"formats": [audio, common, video]})), [video, audio])
        self.assertEqual(list(convert.select_tracks({"formats": [common, video]})), [common])
        self.assertEqual(list(convert.select_tracks({"formats": [video]})), [video])

    def test_no_arbitrary_links_or_invalid_heights(self):
        for data in ({"url": "http://localhost/video"}, dict(self.data, height=42)):
            self.assertEqual(self.client.post("/api/convert", json=data).status_code, 400)

    def test_combined_limit(self):
        def too_large(url, **options):
            for name in ("video", "audio"):
                options["progress_hooks"][0]({"filename": name, "downloaded_bytes": convert.MAX_INPUT // 2 + 1})
        with patch.object(convert, "_extract", side_effect=too_large):
            response = self.client.post("/api/convert", json=self.data)
        self.assertEqual(response.status_code, 422)
        self.assertIn("128 MB", response.json()["detail"])
