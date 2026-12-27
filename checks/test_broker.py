"""Offline payment boundary checks. No real credentials or paid requests."""
import importlib.util
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("broker", Path(__file__).resolve().parents[1]/"src/fal_broker.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


class TestBroker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_limit(self):
        self.assertEqual(len(set(b.TAGS)), 8)
        self.assertLessEqual(len(b.TAGS)*b.CAP, 264)
        with self.assertRaises(b.Stop):
            b.reserve(self.root, "pilotA", "k", "api")

    def test_uncertain_no_post(self):
        b.reserve(self.root, "pilotK", "k", "api")
        for mode in ("api", "mcp"):
            with self.assertRaises(b.Stop):
                b.reserve(self.root, "pilotK", "k", mode)

    def test_network_allowlist(self):
        with patch.object(b, "HTTPSConnection", side_effect=AssertionError):
            for url in ("https://fal.media/file", "https://queue.fal.run.invalid",
                        "http://queue.fal.run", "https://api.fal.ai@invalid.example"):
                with self.assertRaises(b.Stop):
                    b.network(url, "dummy")

    def test_resume_and_receipt(self):
        path, rec = b.reserve(self.root, "pilotK", "k", "api")
        calls = []
        root = b.QUEUE + "kling/v4.5-preview/requests/request1234"
        clip = b"0000ftypisom8888"
        def fake(url, secret=None, payload=None):
            if payload:
                calls.append(payload)
                return dict(request_id="request1234", status_url=root+"/status", response_url=root)
            if url == root+"/status":
                return dict(status="COMPLETED")
            if url == root:
                return dict(video=dict(url="https://v3.fal.media/file.mp4"))
            self.assertIsNone(secret)
            return clip
        with patch.object(b, "network", fake):
            for _ in range(2):
                out = b.fetch_api(path, rec, "dummy", b"picture", "test")
                b.deliver(self.root, rec, out)
                path, rec = b.reserve(self.root, "pilotK", "k", "api")
        self.assertEqual(calls, [dict(duration=5, resolution="480p", prompt="test",
                                     start_image_url="data:image/png;base64,cGljdHVyZQ==")])
        self.assertNotIn(b"dummy", (self.root/"receipt.json").read_bytes())
        self.assertEqual((self.root/"clip.mp4").read_bytes(), clip)
        with self.assertRaises(b.Stop):
            b.deliver(self.root, rec, clip+b"x")


if __name__ == "__main__":
    unittest.main()
