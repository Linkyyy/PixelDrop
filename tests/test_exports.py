from io import BytesIO
import time
import unittest
from unittest.mock import patch
from urllib.parse import unquote
from zipfile import ZipFile

from fastapi.testclient import TestClient

import app
from api import convert
from media_engine import MediaError

URL = "https://youtu.be/abcdefghijk"
SRT = "1\n00:00:01,000 --> 00:00:02,000\nこんにちは\n\n".encode()


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.local = self.enterContext(TestClient(app.app))
        self.cloud = self.enterContext(TestClient(convert.app))
        for client in (self.local, self.cloud):
            client.headers.update({"X-PixelDrop": "1"})

    def local_result(self, **params):
        request = self.local.post("/api/jobs", json={"url": URL, **params})
        path = "/api/jobs/" + request.json()["id"]
        for _ in range(100):
            data = self.local.get(path).json()
            if data["state"] != "working":
                return data, self.local.get(path + "/file")
            time.sleep(.01)
        self.fail("job timeout")

    def test_three_language_bundle_shows_missing_tracks(self):
        tracks = {"ja": (SRT, False), "en": (SRT.replace("こんにちは".encode(), b"Hi"), True)}
        params = dict(kind="subtitle", language="all")
        with patch("exports.get_captions", return_value=("../样片", tracks)) as fetch:
            local, file = self.local_result(**params)
            fetch.assert_called_once_with("https://www.youtube.com/watch?v=abcdefghijk", ("ja", "zh", "en"))
            cloud = self.cloud.post("/api/convert", json={"url": URL, **params})
        self.assertEqual(local["summary"], unquote(cloud.headers["X-Summary"]))
        self.assertIn("未获取到中文", local["summary"])
        self.assertIn("英语（自动）", local["summary"])
        for result in (file, cloud):
            self.assertEqual(result.headers["content-type"], "application/zip")
            with ZipFile(BytesIO(result.content)) as archive:
                self.assertEqual(archive.namelist(), ["_样片.ja.srt", "_样片.en.auto.srt"])
                self.assertEqual(archive.read("_样片.ja.srt"), SRT)

    def test_single_srt_and_missing_track(self):
        params = dict(kind="subtitle", language="ja")
        with patch("exports.get_captions", return_value=("片名", {"ja": (SRT, False)})):
            info, local = self.local_result(**params)
            cloud = self.cloud.post("/api/convert", json={"url": URL, **params})
        self.assertEqual(info["extension"], "srt")
        self.assertIn("片名.ja.srt", unquote(local.headers["content-disposition"]))
        self.assertEqual(cloud.headers["X-Extension"], "srt")
        self.assertEqual(cloud.content, SRT)
        self.assertEqual(local.content, SRT)
        with patch("exports.get_captions", side_effect=MediaError("无字幕")):
            info, local = self.local_result(**params)
            cloud = self.cloud.post("/api/convert", json={"url": URL, **params})
        self.assertEqual(info["state"], "failed")
        self.assertEqual(local.status_code, 409)
        self.assertEqual(cloud.status_code, 422)

    def test_audio_response_and_preferred_format(self):
        def native(url, bitrate, directory, progress, cancelled, on_title):
            self.assertEqual(bitrate, 192)
            on_title("样片")
            path = directory / "converted.mp3"
            path.write_bytes(b"mp3")
            return path

        with patch("app.media.download_audio", side_effect=native):
            info, file = self.local_result(kind="audio")
        self.assertEqual(info["extension"], "mp3")
        self.assertEqual(file.headers["content-type"], "audio/mpeg")
        self.assertIn("样片.mp3", unquote(file.headers["content-disposition"]))
        with patch("api.convert._extract", side_effect=MediaError("无音频")) as extract:
            response = self.cloud.post("/api/convert", json={"url": URL, "kind": "audio"})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(extract.call_args.kwargs["format"], "ba/b")

    def test_reject_unknown_options(self):
        for client, path in ((self.local, "/api/jobs"), (self.cloud, "/api/convert")):
            for params in ({"kind": "unknown"}, {"kind": "audio", "bitrate": 16},
                           {"kind": "subtitle", "language": "xx"}):
                self.assertEqual(client.post(path, json={"url": URL, **params}).status_code, 400)
        self.assertEqual(self.local.post("/api/uploads?kind=subtitle", content=b"foo").status_code, 400)
