import json
import subprocess
import tempfile
import threading
import unittest
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.extractor.youtube import YoutubeIE
from yt_dlp.utils import DownloadError

import media_engine as media


URL = "https://www.youtube.com/watch?v=abcdefghijk"


class LocalFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.percent = []

    def progress(self, percent, stage):
        self.assertTrue(stage)
        self.percent.append(percent)

    @contextmanager
    def serve_samples(self):
        handler = partial(LocalFiles, directory=str(self.directory))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()

    def assert_mp3(self, path, bitrate):
        result = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)
        ])
        streams = json.loads(result)["streams"]
        self.assertEqual(path.suffix, ".mp3")
        self.assertEqual(len(streams), 1)
        self.assertEqual(streams[0]["codec_name"], "mp3")
        self.assertEqual(int(streams[0]["bit_rate"]), bitrate * 1000)
        self.assertGreater(float(streams[0]["duration"]), 0.4)
        self.assertEqual(self.percent, sorted(self.percent))
        self.assertEqual(self.percent[-1], 100)

    def assert_mp4(self, path, height):
        result = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
        ])
        metadata = json.loads(result)
        self.assertIn("mp4", metadata["format"]["format_name"])
        video, audio = metadata["streams"]
        self.assertEqual((video["codec_name"], video["height"], video["pix_fmt"]),
                         ("h264", height, "yuv420p"))
        self.assertEqual(audio["codec_name"], "aac")
        self.assertEqual(self.percent, sorted(self.percent))
        self.assertEqual(self.percent[-1], 100)

    def test_convert_webm_and_reduce_height(self):
        source = self.directory / "input.webm"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:duration=0.5",
            "-f", "lavfi", "-i", "sine=duration=0.5", "-c:v", "libvpx-vp9", "-c:a", "libopus",
            str(source),
        ], check=True)
        result = media.transcode_video(source, 90, self.directory, self.progress, lambda: False)
        self.assert_mp4(result, 90)

    def test_local_split_download_with_real_merger(self):
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:duration=0.5",
            "-f", "lavfi", "-i", "sine=duration=0.5", "-map", "0:v", "-c:v", "libx264",
            str(self.directory / "video.mp4"), "-map", "1:a", "-c:a", "aac",
            str(self.directory / "audio.m4a"),
        ], check=True)
        with self.serve_samples() as base:
            # Only replace the platform response. yt-dlp selection, downloads, and FFmpeg are real.
            info = {
                "id": "abcdefghijk", "title": "中文样片", "duration": 0.5,
                "formats": [
                    {"url": f"{base}/video.mp4", "vcodec": "avc1", "acodec": "none", "height": 90},
                    {"url": f"{base}/audio.m4a", "vcodec": "none", "acodec": "mp4a"},
                ],
            }
            titles = []
            with patch.object(YoutubeIE, "_real_extract", return_value=info):
                self.assertEqual(media.inspect_video(URL)["heights"], [90])
                result = media.download_video(URL, 720, self.directory, self.progress,
                                              lambda: False, on_title=titles.append)
        self.assertEqual(titles, ["中文样片"])
        self.assert_mp4(result, 90)

    def test_extract_mp3_from_local_video_at_each_bitrate(self):
        source = self.directory / "clip.mkv"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:duration=0.5",
            "-f", "lavfi", "-i", "sine=sample_rate=16000:duration=0.5",
            "-c:v", "libx264", "-c:a", "aac", str(source),
        ], check=True)
        for bitrate in (128, 192, 320):
            with self.subTest(bitrate=bitrate):
                self.percent.clear()
                dest = self.directory / str(bitrate)
                dest.mkdir()
                result = media.transcode_audio(source, bitrate, dest, self.progress, lambda: False)
                self.assert_mp3(result, bitrate)

    def test_audio_download_prefers_standalone_and_falls_back_to_combined(self):
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:duration=0.5",
            "-f", "lavfi", "-i", "sine=duration=0.5", "-map", "1:a", "-c:a", "aac",
            str(self.directory / "track.m4a"), "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-c:a", "aac", str(self.directory / "mixed.mp4"),
        ], check=True)
        with self.serve_samples() as base:
            combined = {"url": f"{base}/mixed.mp4", "vcodec": "avc1", "acodec": "mp4a"}
            standalone = {"url": f"{base}/track.m4a", "vcodec": "none", "acodec": "mp4a"}
            for formats, ext in [([combined, standalone], "m4a"), ([combined], "mp4")]:
                with self.subTest(source=ext):
                    self.percent.clear()
                    dest = self.directory / ext
                    dest.mkdir()
                    titles = []
                    info = {"id": "abcdefghijk", "title": "音乐样片", "formats": formats}
                    with patch.object(YoutubeIE, "_real_extract", return_value=info):
                        result = media.download_audio(URL, 192, dest, self.progress,
                                                      lambda: False, on_title=titles.append)
                    self.assertEqual(titles, ["音乐样片"])
                    self.assertTrue((dest / f"source.{ext}").is_file())
                    self.assert_mp3(result, 192)

    def test_reject_silent_video_and_invalid_bitrate(self):
        source = self.directory / "silent.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:duration=0.5",
            "-c:v", "libx264", str(source),
        ], check=True)
        with self.assertRaisesRegex(media.MediaError, "音轨"):
            media.transcode_audio(source, 192, self.directory, self.progress, lambda: False)
        with patch("media_engine._extract") as extract:
            with self.assertRaisesRegex(media.MediaError, "码率"):
                media.download_audio(URL, 500, self.directory, self.progress, lambda: False)
            with self.assertRaises(media.Cancelled):
                media.download_audio(URL, 192, self.directory, self.progress, lambda: True)
            extract.assert_not_called()

    def test_reject_live_and_long_videos(self):
        for data in ({"is_live": True}, {"duration": media.MAX_DURATION + 1}):
            info = {"id": "abcdefghijk", "title": "拒绝下载", "url": "https://example.org/v.mp4", **data}
            with patch.object(YoutubeIE, "_real_extract", return_value=info):
                with self.assertRaisesRegex(media.MediaError, "直播|时长"):
                    media.inspect_video(URL)

    def test_platform_extractors_without_generic_fallback(self):
        def fixture(extractor, url):
            return {"id": "1", "title": extractor.ie_key(), "url": "https://example.org/v.mp4"}

        examples = {
            URL: "Youtube",
            "https://www.bilibili.com/video/BV13x41117TL/": "BiliBili",
            "https://x.com/abc/status/123": "Twitter",
            "https://vimeo.com/123456": "Vimeo",
            "https://www.tiktok.com/@tester/video/1234567890123456789": "TikTok",
            "https://vm.tiktok.com/ZMTest/": "TikTokVM",
        }
        with patch.object(InfoExtractor, "extract", autospec=True, side_effect=fixture):
            for url, expected in examples.items():
                self.assertEqual(media.inspect_video(url)["title"], expected)
            with self.assertRaises(media.MediaError):
                media.inspect_video("https://example.org/v.mp4")

    def test_proxy_block_is_a_network_error(self):
        error = DownloadError("Proxy failed: 403 Forbidden")
        with patch("media_engine.YoutubeDL.extract_info", side_effect=error):
            with self.assertRaisesRegex(media.MediaError, "网络"):
                media.inspect_video(URL)

    def test_short_url_must_expand_to_bilibili_video(self):
        with patch("media_engine.requests.get") as get:
            headers = get.return_value.__enter__.return_value.headers = {}
            headers["Location"] = "https://www.bilibili.com/video/BV13x41117TL/?p=2&share=anything"
            self.assertEqual(media._resolve_short_link("https://b23.tv/example"),
                             "https://www.bilibili.com/video/BV13x41117TL?p=2")
            headers["Location"] = "https://example.org/video/BV13x41117TL"
            with self.assertRaises(media.MediaError):
                media._resolve_short_link("https://b23.tv/example")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_refuse_invalid_upload_and_cancel_before_download(self):
        with self.assertRaises(media.Cancelled):
            media.download_video(URL, 0, self.directory, self.progress, lambda: True)
        invalid = self.directory / "fake.mp4"
        invalid.write_bytes(b"ffconcat version 1.0\nfile other.mp4\n")
        with self.assertRaises(media.MediaError):
            media.transcode_video(invalid, 0, self.directory, self.progress, lambda: False)
        self.assertFalse((self.directory / "converted.mp4").exists())
