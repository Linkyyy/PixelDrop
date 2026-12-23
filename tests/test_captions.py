import json
import unittest
from unittest.mock import patch

from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.extractor.youtube import YoutubeIE

import captions
from media_engine import MediaError


URL = "https://www.youtube.com/watch?v=abcdefghijk"
VTT = "WEBVTT\r\n\r\ncue-id\r\n00:01.001 --> 00:03.215 align:start\r\n<c>Hello</c> &amp; welcome!\r\n"
SRT = "1\n00:00:01,001 --> 00:00:03,215\n你好！\n\n"


class CaptionTests(unittest.TestCase):
    def test_creator_tracks_preferred_and_languages_resolved_in_one_lookup(self):
        metadata = {"id": "abcdefghijk", "title": "样片",
                    "subtitles": {
                        "zh-Hans": [{"ext": "srt", "data": SRT}],
                        "en-US": [{"ext": "vtt", "data": VTT}],
                    },
                    "automatic_captions": {
                        "zh": [{"ext": "vtt", "data": VTT}],
                        "ja-en": [{"ext": "vtt", "data": VTT.replace("Hello", "こんにちは")}],
                    }}
        # Exercise yt-dlp's metadata processing without downloading any video.
        with patch.object(YoutubeIE, "_real_extract", return_value=metadata) as extract:
            title, tracks = captions.get_captions(URL, ("ja", "zh", "en"))
        extract.assert_called_once()
        self.assertEqual(title, "样片")
        self.assertEqual(tracks["zh"], (SRT.encode(), False))
        self.assertEqual(tracks["en"], (SRT.replace("你好！", "Hello & welcome!").encode(), False))
        self.assertIn("こんにちは", tracks["ja"][0].decode())
        self.assertTrue(tracks["ja"][1])

    def test_bilibili_ai_track_and_partial_results(self):
        info = {"id": "BV13x41117TL", "title": "字幕测试", "subtitles": {
            "ai-zh": [{"ext": "srt", "data": SRT}],
            "danmaku": [{"ext": "xml", "url": "https://comment.bilibili.com/123.xml"}],
        }}
        with patch.object(BiliBiliIE, "_real_extract", return_value=info):
            _, tracks = captions.get_captions("https://www.bilibili.com/video/BV13x41117TL/", ("en", "zh"))
        self.assertEqual(tracks, {"zh": (SRT.encode(), True)})

    def test_bilibili_json(self):
        payload = {"body": [{"from": 1.001, "to": 3.215, "content": "你好！"}]}
        self.assertEqual(captions._srt(json.dumps(payload), "json", False), SRT.encode())

    def test_remote_vtt_with_fallback_and_no_forwarded_cookies(self):
        info = {"title": "example", "http_headers": {"Cookie": "ignored", "User-Agent": "test"},
                "automatic_captions": {"en-orig": [
                    {"ext": "srt", "data": "invalid"},
                    {"ext": "vtt", "url": "https://www.youtube.com/api/timedtext"},
                ]}}
        with patch("captions._extract", return_value=info) as extract, patch("captions.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [VTT.encode()]
            _, tracks = captions.get_captions(URL, ("en",))
        self.assertEqual(tracks["en"][0].decode(), SRT.replace("你好！", "Hello & welcome!"))
        self.assertTrue(extract.call_args.kwargs["writesubtitles"])
        self.assertTrue(extract.call_args.kwargs["writeautomaticsub"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_args.kwargs["headers"], {"User-Agent": "test"})

    def test_missing_or_unsupported_subtitle(self):
        with patch("captions._extract", return_value={}) as extract:
            with self.assertRaisesRegex(MediaError, "请选择"):
                captions.get_captions(URL, ("fr",))
            extract.assert_not_called()
            with self.assertRaisesRegex(MediaError, "未找到.*日语"):
                captions.get_captions(URL, ("ja",))

    def test_unsafe_track_is_not_fetched(self):
        info = {"subtitles": {"zh": [{"ext": "srt", "url": "https://youtube.com@127.0.0.1/test"}]}}
        with patch("captions._extract", return_value=info), patch("captions.requests.get") as get:
            with self.assertRaisesRegex(MediaError, "读取失败"):
                captions.get_captions(URL, ("zh",))
            get.assert_not_called()

    def test_reject_oversized_track(self):
        with patch("captions.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [b"x" * captions.MAX_BYTES, b"y"]
            with self.assertRaises(ValueError):
                captions._read_track({"url": "https://www.youtube.com/api/timedtext"}, {})
