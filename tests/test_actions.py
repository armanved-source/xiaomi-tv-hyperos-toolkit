"""Unit tests for safe debloat guards, restore, DNS validation/rollback, launcher pin, and voice fix."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from xiaomi_tv_toolkit.actions import (
    configure_private_dns,
    debloat_device,
    fix_voice_search,
    optimize_system,
    pin_projectivy_home,
    restore_device,
    validate_hostname,
    validate_timezone,
)
from xiaomi_tv_toolkit.adb import ADBError, _safe_extract_zip
from xiaomi_tv_toolkit.cli import main as cli_main
from xiaomi_tv_toolkit.profiles import (
    KATNISS_PACKAGE,
    PROJECTIVY_ACCESSIBILITY,
    PROJECTIVY_PACKAGE,
    PROTECTED_PACKAGES,
)


class FakeADB:
    def __init__(
        self,
        enabled: set[str],
        disabled: set[str] | None = None,
        dry_run: bool = False,
        accessibility: str = "com.xiaomi.voicecontrol/com.xiaomi.voicecontrol.VoiceAccessibilityService",
        dns_dumpsys: str = "PrivateDnsServerName: common.dot.dns.yandex.net ValidatedPrivateDnsAddresses: [77.88.8.1]",
        fail_packages: set[str] | None = None,
    ) -> None:
        self.target = "192.168.0.19:5555"
        self.dry_run = dry_run
        self._enabled = set(enabled)
        self._disabled = set(disabled or set())
        self._accessibility = accessibility
        self._dns_dumpsys = dns_dumpsys
        self._fail_packages = set(fail_packages or set())
        self.mutated_commands: list[str] = []

    def list_packages(self, flag: str = "") -> set[str]:
        if flag == "-e":
            return set(self._enabled)
        if flag == "-d":
            return set(self._disabled)
        return self._enabled | self._disabled

    def shell_result(self, command: str, timeout: int = 25, mutate: bool = False) -> tuple[int, str, str]:
        if mutate:
            if self.dry_run:
                return 0, f"[dry-run] {command}", ""
            self.mutated_commands.append(command)
            if command.startswith("pm disable-user --user 0 "):
                pkg = command.split()[-1].strip("'\"")
                if pkg in self._fail_packages:
                    return 1, "", "SecurityException: denied"
                self._enabled.discard(pkg)
                self._disabled.add(pkg)
            elif command.startswith("pm enable "):
                pkg = command.split()[-1].strip("'\"")
                self._disabled.discard(pkg)
                self._enabled.add(pkg)
            elif command.startswith("pm grant "):
                pkg = command.split()[2].strip("'\"")
                if pkg in self._fail_packages:
                    return 1, "", "SecurityException: Package does not request RECORD_AUDIO"
            elif command.startswith("settings put secure enabled_accessibility_services "):
                self._accessibility = command.split("enabled_accessibility_services ", 1)[1].strip("'\"")
            return 0, "Success", ""

        if command == "settings get secure enabled_accessibility_services":
            return 0, self._accessibility, ""
        if command == "settings get global private_dns_mode":
            return 0, "opportunistic", ""
        if command == "settings get global private_dns_specifier":
            return 0, "null", ""
        if command == "ime list -a -s":
            return 0, "org.liskovsoft.leankeykeyboard.pro/com.google.leanback.ime.LeanbackImeService", ""
        if "dumpsys connectivity" in command:
            return 0, self._dns_dumpsys, ""
        return 0, "", ""

    def shell(self, command: str, timeout: int = 25, mutate: bool = False, check: bool = False) -> str:
        rc, out, err = self.shell_result(command, timeout=timeout, mutate=mutate)
        if check and rc != 0:
            raise ADBError(err or out)
        return out


class ActionsTests(unittest.TestCase):
    def test_safety_guard_blocks_disabling_stock_launcher_without_replacement(self) -> None:
        adb = FakeADB(
            enabled={
                "com.mitv.tvhome",
                "com.sohu.inputmethod.sogou.tv",
                "com.xiaomi.mitv.tvpush.tvpushservice",
                *PROTECTED_PACKAGES,
            }
        )
        res = debloat_device(adb, disable_stock_launcher=True)  # type: ignore[arg-type]
        guarded = {pkg for pkg, _ in res.skipped_safety_guard}
        self.assertIn("com.mitv.tvhome", guarded)
        self.assertIn("com.sohu.inputmethod.sogou.tv", guarded)
        self.assertIn("com.xiaomi.mitv.tvpush.tvpushservice", res.disabled)
        for prot in PROTECTED_PACKAGES:
            self.assertNotIn(prot, res.disabled)

    def test_debloat_keeps_stock_launcher_enabled_by_default(self) -> None:
        adb = FakeADB(enabled={PROJECTIVY_PACKAGE, "com.mitv.tvhome", "com.xiaomi.mitv.upgrade"})
        res = debloat_device(adb)  # type: ignore[arg-type]
        self.assertNotIn("com.mitv.tvhome", res.disabled)
        self.assertIn("com.xiaomi.mitv.upgrade", res.disabled)

    def test_debloat_enables_leankey_ime_and_restore_undoes_launcher_and_accessibility(self) -> None:
        adb = FakeADB(
            enabled={
                PROJECTIVY_PACKAGE,
                "org.liskovsoft.leankeykeyboard.pro",
                "com.mitv.tvhome",
                "com.sohu.inputmethod.sogou.tv",
                "com.xiaomi.mitv.upgrade",
            }
        )
        res = debloat_device(adb, disable_stock_launcher=True)  # type: ignore[arg-type]
        self.assertEqual(res.skipped_safety_guard, [])
        self.assertIn("com.mitv.tvhome", res.disabled)
        self.assertTrue(any(c.startswith("ime enable ") for c in adb.mutated_commands))

        pin_projectivy_home(adb, enable_accessibility=True)  # type: ignore[arg-type]
        self.assertIn(PROJECTIVY_ACCESSIBILITY, adb._accessibility)

        restored = restore_device(adb)  # type: ignore[arg-type]
        self.assertIn("com.mitv.tvhome", restored["re_enabled"])
        self.assertIn("com.xiaomi.mitv.upgrade", restored["re_enabled"])
        self.assertNotIn(PROJECTIVY_ACCESSIBILITY, adb._accessibility)
        self.assertIn("VoiceAccessibilityService", adb._accessibility)
        self.assertTrue(any("com.mitv.tvhome" in c and "add-role-holder" in c for c in adb.mutated_commands))

    def test_restore_respects_backup_prior_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bfile = Path(tmp) / "backup.json"
            bfile.write_text(
                json.dumps(
                    {
                        "disabled_packages": ["com.xiaomi.tweather"],
                        "anim_scales": ["1.0", "0.0", "1.0"],
                        "private_dns_mode": "off",
                        "private_dns_specifier": "null",
                    }
                ),
                encoding="utf-8",
            )
            adb = FakeADB(enabled=set(), disabled={"com.xiaomi.tweather", "com.mitv.tvhome"})
            res = restore_device(adb, backup_file=bfile)  # type: ignore[arg-type]
            self.assertIn("com.mitv.tvhome", res["re_enabled"])
            self.assertNotIn("com.xiaomi.tweather", res["re_enabled"])

    def test_pin_projectivy_preserves_existing_voice_accessibility(self) -> None:
        adb = FakeADB(enabled={PROJECTIVY_PACKAGE})
        res = pin_projectivy_home(adb, enable_accessibility=True)  # type: ignore[arg-type]
        self.assertIn("VoiceAccessibilityService", res["accessibility"])
        self.assertIn(PROJECTIVY_ACCESSIBILITY, res["accessibility"])

    @patch("xiaomi_tv_toolkit.actions.time.sleep", return_value=None)
    def test_private_dns_auto_reverts_when_dot_validation_fails(self, _mock_sleep: object) -> None:
        adb = FakeADB(
            enabled=set(),
            dns_dumpsys="PrivateDnsServerName: example.com ValidatedPrivateDnsAddresses: []",
        )
        ok, msg = configure_private_dns(adb, "example.com")  # type: ignore[arg-type]
        self.assertFalse(ok)
        self.assertIn("reverted", msg.lower())
        self.assertIn("settings put global private_dns_mode opportunistic", adb.mutated_commands)
        self.assertIn("settings delete global private_dns_specifier", adb.mutated_commands)

    @patch("xiaomi_tv_toolkit.actions.time.sleep", return_value=None)
    def test_private_dns_validates_on_multi_interface_output(self, _mock_sleep: object) -> None:
        multi = (
            "PrivateDnsServerName: common.dot.dns.yandex.net ValidatedPrivateDnsAddresses: []\n"
            "PrivateDnsServerName: common.dot.dns.yandex.net ValidatedPrivateDnsAddresses: [77.88.8.1,77.88.8.8]"
        )
        adb = FakeADB(enabled=set(), dns_dumpsys=multi)
        ok, _ = configure_private_dns(adb, "yandex")  # type: ignore[arg-type]
        self.assertTrue(ok)

    def test_shell_injection_validators_reject_malicious_inputs(self) -> None:
        with self.assertRaises(ValueError):
            validate_timezone("Europe/Moscow; reboot")
        with self.assertRaises(ValueError):
            validate_hostname("dns.google; id")
        adb = FakeADB(enabled=set())
        with self.assertRaises(ValueError):
            optimize_system(adb, timezone_name="Europe/Moscow && id")  # type: ignore[arg-type]

    def test_fix_voice_reports_failed_grants_honestly(self) -> None:
        adb = FakeADB(
            enabled={KATNISS_PACKAGE, "org.smarttube.stable"},
            fail_packages={"org.smarttube.stable"},
        )
        res = fix_voice_search(adb)  # type: ignore[arg-type]
        self.assertIn(KATNISS_PACKAGE, res["granted_record_audio"])
        self.assertNotIn("org.smarttube.stable", res["granted_record_audio"])
        self.assertEqual(len(res["failed"]), 1)

    def test_dry_run_executes_zero_mutations_and_install_adb_respects_dry_run(self) -> None:
        adb = FakeADB(
            enabled={PROJECTIVY_PACKAGE, "com.mitv.tvhome", "com.xiaomi.mitv.tvpush.tvpushservice"},
            dry_run=True,
        )
        debloat_device(adb)  # type: ignore[arg-type]
        self.assertEqual(adb.mutated_commands, [])
        self.assertEqual(cli_main(["--dry-run", "install-adb"]), 0)

    def test_safe_extract_zip_blocks_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / "evil.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("../escape.txt", "boom")
            out_dir = Path(tmp) / "dest"
            out_dir.mkdir()
            with zipfile.ZipFile(zpath) as zf:
                with self.assertRaises(ADBError):
                    _safe_extract_zip(zf, out_dir)


if __name__ == "__main__":
    unittest.main()
