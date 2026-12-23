"""Offline safety checks for the licensing preparation tool, not application tests."""
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("readiness", ROOT / "scripts/prepare-release-readiness.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".release-build").mkdir(exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=ROOT / ".release-build")
        self.cache = Path(self.directory.name)
        self.setting = patch.object(tool, "CACHE", self.cache)
        self.setting.start()
        self.data = b"Synthetic public source fixture, no executable code."
        self.item = {"label": "test", "url": "https://static.crates.io/crates/example/example.crate",
                     "local_file": "fixture.source", "bytes": len(self.data),
                     "sha256": hashlib.sha256(self.data).hexdigest()}

    def tearDown(self):
        self.setting.stop()
        self.directory.cleanup()

    def test_allowed_origins_only(self):
        tool.validate_url(self.item["url"])
        for url in ("http://static.crates.io/a", "https://evil.example/a", "https://user:pass@ffmpeg.org/a", "https://ffmpeg.org:444/a", "file:///a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                tool.validate_url(url)

    def test_missing_source_default_never_uses_network(self):
        with patch.object(tool.urllib.request, "build_opener") as network:
            with self.assertRaises(FileNotFoundError):
                tool.checked_file(self.item, False)
            network.assert_not_called()

    def test_existing_hash_checked_without_network(self):
        (self.cache / self.item["local_file"]).write_bytes(self.data)
        with patch.object(tool.urllib.request, "build_opener") as network:
            self.assertEqual(tool.checked_file(self.item, False).read_bytes(), self.data)
            network.assert_not_called()

    def test_mismatch_preserved_even_if_fetch_allowed(self):
        path = self.cache / self.item["local_file"]
        path.write_bytes(b"corrupt")
        with patch.object(tool.urllib.request, "build_opener") as network:
            with self.assertRaises(ValueError):
                tool.checked_file(self.item, True)
            network.assert_not_called()
        self.assertEqual(path.read_bytes(), b"corrupt")

    def test_path_escape_rejected(self):
        for name in ("../escape", "..\\escape", "..", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                tool.checked_file(dict(self.item, local_file=name), False)

    def test_bad_download_not_written(self):
        opener = Mock()
        opener.open.return_value = io.BytesIO(b"wrong")
        with patch.object(tool.urllib.request, "build_opener", return_value=opener):
            with self.assertRaises(ValueError):
                tool.checked_file(self.item, True)
        self.assertFalse((self.cache / self.item["local_file"]).exists())

    def test_download_verified_before_write(self):
        opener = Mock()
        opener.open.return_value = io.BytesIO(self.data)
        with patch.object(tool.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(tool.checked_file(self.item, True).read_bytes(), self.data)

    def test_redirect_to_unexpected_origin_rejected(self):
        with self.assertRaises(ValueError):
            tool.SourceRedirect().redirect_request(None, None, 302, "Found", {}, "https://unexpected.example/source")

    def test_companion_output_cannot_escape_or_replace_release_root(self):
        self.assertEqual(tool.companion_destination(ROOT / "release-artifacts/new-private-companion"),
                         (ROOT / "release-artifacts/new-private-companion").resolve())
        for path in (ROOT / "release-artifacts", ROOT / ".release-build/not-a-release", ROOT / "release-artifacts/../README.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                tool.companion_destination(path)


if __name__ == "__main__":
    unittest.main()
