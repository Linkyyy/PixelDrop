from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from fastapi.testclient import TestClient
from yt_dlp.extractor.youtube import YoutubeIE

import app
from api import convert
from media_engine import MediaError


class SpeechTests(unittest.TestCase):
    def test_prefer_small_speech_track_before_manifest_or_combined(self):
        audio = {"acodec": "opus", "vcodec": "none", "protocol": "https", "abr": 56}
        manifest = dict(audio, protocol="m3u8_native", abr=48)
        combined = dict(audio, vcodec="h264", filesize=1024)
        ignored = [dict(audio, has_drm=True), dict(audio, acodec="none"),
                   dict(audio, filesize=convert.MAX_INPUT + 1), dict(audio, protocol="file")]
        with self.assertRaises(MediaError):
            list(convert.select_speech({"formats": ignored}))

        def selected(*formats):
            return list(convert.select_speech({"formats": ignored + list(formats)}))

        self.assertEqual(selected(combined, manifest, dict(audio, abr=24), audio, dict(audio, abr=160)), [audio])
        self.assertEqual(selected(combined, manifest), [manifest])
        self.assertEqual(selected(dict(combined, filesize=2048), combined), [combined])

    def test_single_stream_on_both_servers(self):
        fetched = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fetched.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"audio")

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}"
            metadata = {
                "id": "abcdefghijk", "title": "语音", "duration": 1,
                "formats": [
                    {"url": base + "/video.mp4", "vcodec": "h264", "acodec": "aac"},
                    {"url": base + "/large.m4a", "vcodec": "none", "acodec": "aac", "abr": 192},
                    {"url": base + "/small.webm", "vcodec": "none", "acodec": "opus", "abr": 56},
                ],
            }
            try:
                for target in (convert.app, app.app):
                    with TestClient(target) as client, patch.object(YoutubeIE, "_real_extract", return_value=metadata):
                        data = {"url": "https://youtu.be/abcdefghijk", "kind": "speech"}
                        r = client.post("/api/convert", json=data, headers={"X-PixelDrop": "1"})
                        self.assertEqual(r.status_code, 200, r.text)
                        self.assertEqual(r.content, b"audio")
                        self.assertEqual(unquote(r.headers["X-Title"]), "语音")
                        self.assertEqual(r.headers["X-Video-Bytes"], "5")
                        self.assertEqual(r.headers["X-Total-Bytes"], "5")
            finally:
                server.shutdown()
        self.assertEqual(fetched, ["/small.webm", "/small.webm"])

    def test_no_speech_jobs_or_arbitrary_file_relay(self):
        with TestClient(app.app) as client:
            client.headers.update({"X-PixelDrop": "1"})
            args = {"kind": "speech", "url": "https://youtu.be/abcdefghijk"}
            self.assertEqual(client.post("/api/jobs", json=args).status_code, 400)
            self.assertEqual(client.post("/api/uploads?kind=speech", content=b"sample").status_code, 400)
            self.assertEqual(client.post("/api/convert", json=dict(args, kind="video")).status_code, 400)
            self.assertEqual(client.post("/api/convert", json=dict(args, url="file:///x")).status_code, 400)
