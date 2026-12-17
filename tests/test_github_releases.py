"""Unit tests for GitHub release ABI matching and APK validation."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from xiaomi_tv_toolkit.github_releases import _safe_filename, is_valid_apk, select_apk_for_abi


class GitHubReleasesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.smarttube_urls = [
            "https://github.com/yuliskov/SmartTube/releases/download/32.97s/SmartTube_stable_32.97_arm64-v8a.apk",
            "https://github.com/yuliskov/SmartTube/releases/download/32.97s/SmartTube_stable_32.97_armeabi-v7a.apk",
            "https://github.com/yuliskov/SmartTube/releases/download/32.97s/SmartTube_stable_32.97_universal.apk",
            "https://github.com/yuliskov/SmartTube/releases/download/32.97s/SmartTube_stable_32.97_x86.apk",
        ]

    def test_select_arm64_for_98_inch_finch(self) -> None:
        chosen = select_apk_for_abi(self.smarttube_urls, cpu_abi="arm64-v8a", abi_aware=True)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertTrue(chosen.endswith("arm64-v8a.apk"))

    def test_select_v7a_for_75_inch_freeguy(self) -> None:
        chosen = select_apk_for_abi(self.smarttube_urls, cpu_abi="armeabi-v7a", abi_aware=True)
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertTrue(chosen.endswith("armeabi-v7a.apk"))

    def test_never_picks_arm64_for_32bit_tv_even_when_abi_aware_false(self) -> None:
        only_incompatible = [
            "https://github.com/org/app/releases/download/1.0/App-arm64-v8a-release.apk",
            "https://github.com/org/app/releases/download/1.0/App-x86-release.apk",
        ]
        self.assertIsNone(select_apk_for_abi(only_incompatible, cpu_abi="armeabi-v7a", abi_aware=False))

    def test_safe_filename_sanitizes_separators(self) -> None:
        self.assertNotIn("\\", _safe_filename("v1:0/..\\bad", "app.apk"))
        self.assertNotIn(":", _safe_filename("v1:0", "app.apk"))

    def test_is_valid_apk_rejects_html_and_accepts_valid_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.apk"
            bad.write_bytes(b"<html>mirror redirect</html>" * 3000)
            self.assertFalse(is_valid_apk(bad))

            good = Path(tmp) / "good.apk"
            with zipfile.ZipFile(good, "w") as zf:
                zf.writestr("AndroidManifest.xml", b"A" * 60_000)
            self.assertTrue(is_valid_apk(good))


if __name__ == "__main__":
    unittest.main()
