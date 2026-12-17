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
    fix_hyperos_standby,
    fix_voice_search,
    optimize_system,
    pin_projectivy_home,
    restore_device,
    save_backup,
    validate_hostname,
    validate_timezone,
)
from xiaomi_tv_toolkit.adb import ADBError, DeviceInfo, _safe_extract_zip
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
        fail_substrings: set[str] | None = None,
        back_home_whitelist: str = "null",
        short_power_action: str = "2",
        str_kill_whitelist: str = "null",
    ) -> None:
        self.target = "192.168.0.19:5555"
        self.dry_run = dry_run
        self._enabled = set(enabled)
        self._disabled = set(disabled or set())
        self._accessibility = accessibility
        self._dns_dumpsys = dns_dumpsys
        self._fail_packages = set(fail_packages or set())
        self._fail_substrings = set(fail_substrings or set())
        self._back_home_whitelist = back_home_whitelist
        self._short_power_action = short_power_action
        self._str_kill_whitelist = str_kill_whitelist
        self.mutated_commands: list[str] = []

    def get_device_info(self) -> DeviceInfo:
        return DeviceInfo(
            target=self.target,
            model="MiTV-MFTR0",
            device="freeguy",
            android_version="14",
            build_id="OS3.0.101.0.UFTMATV",
            cpu_abi="armeabi-v7a",
            timezone="Europe/Moscow",
            locale="ru",
            home_activity="com.mitv.tvhome/.MainActivityUserMode",
            private_dns_mode="opportunistic",
            private_dns_specifier="null",
            anim_scales=("1.0", "1.0", "1.0"),
            ram_total_mb=3769,
            ram_used_mb=2000,
            swap_used_mb=0,
        )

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
            if any(sub in command for sub in self._fail_substrings):
                return 1, "", "SecurityException: denied"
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
        if command == "settings get global disable_back_home_whitelist":
            return 0, self._back_home_whitelist, ""
        if command == "settings get system mitv.short.power.action":
            return 0, self._short_power_action, ""
        if command == "settings get system str_killbackgroud_pkg_white_list":
            return 0, self._str_kill_whitelist, ""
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

    def test_fix_hyperos_standby_applies_settings_and_whitelists_installed_apps(self) -> None:
        adb = FakeADB(
            enabled={PROJECTIVY_PACKAGE, "ru.yourok.torrserve"},
            str_kill_whitelist="com.example.existing",
        )
        res = fix_hyperos_standby(adb)  # type: ignore[arg-type]
        self.assertEqual(res["disable_back_home_whitelist"], "disable")
        self.assertEqual(res["failed"], [])
        self.assertIn("settings put global disable_back_home_whitelist disable", adb.mutated_commands)
        self.assertIn("settings put system mitv.short.power.action 0", adb.mutated_commands)
        self.assertEqual(
            res["str_kill_whitelist"],
            ["com.example.existing", PROJECTIVY_PACKAGE, "ru.yourok.torrserve", "com.xiaomi.mitv.light"],
        )
        self.assertIn(
            f"settings put system str_killbackgroud_pkg_white_list com.example.existing,{PROJECTIVY_PACKAGE},ru.yourok.torrserve,com.xiaomi.mitv.light",
            adb.mutated_commands,
        )
        self.assertIn(PROJECTIVY_PACKAGE, res["whitelisted"])
        self.assertIn("ru.yourok.torrserve", res["whitelisted"])
        self.assertTrue(any("SYSTEM_ALERT_WINDOW allow" in c and PROJECTIVY_PACKAGE in c for c in adb.mutated_commands))
        self.assertFalse(any("SYSTEM_ALERT_WINDOW" in c and "ru.yourok.torrserve" in c for c in adb.mutated_commands))

        # Uninstalled package is skipped cleanly (both Doze and STR whitelist)
        adb_only_proj = FakeADB(enabled={PROJECTIVY_PACKAGE})
        res2 = fix_hyperos_standby(adb_only_proj)  # type: ignore[arg-type]
        self.assertEqual(res2["whitelisted"], [PROJECTIVY_PACKAGE])
        self.assertEqual(res2["str_kill_whitelist"], [PROJECTIVY_PACKAGE, "com.xiaomi.mitv.light"])
        self.assertFalse(any("ru.yourok.torrserve" in c for c in adb_only_proj.mutated_commands))

    def test_fix_hyperos_standby_reports_appops_and_setting_failures(self) -> None:
        adb = FakeADB(
            enabled={PROJECTIVY_PACKAGE, "ru.yourok.torrserve"},
            fail_substrings={"RUN_ANY_IN_BACKGROUND", "disable_back_home_whitelist", "str_killbackgroud_pkg_white_list"},
        )
        res = fix_hyperos_standby(adb)  # type: ignore[arg-type]
        self.assertEqual(res["disable_back_home_whitelist"], "failed")
        self.assertEqual(res["str_kill_whitelist"], [])
        self.assertEqual(res["whitelisted"], [])
        self.assertGreaterEqual(len(res["failed"]), 4)

        # deviceidle failure skips appops for that package and fails CLI with exit code 1
        adb_idle_fail = FakeADB(
            enabled={PROJECTIVY_PACKAGE},
            fail_substrings={"deviceidle whitelist"},
        )
        with patch("xiaomi_tv_toolkit.cli._connect_or_exit", return_value=adb_idle_fail):
            rc = cli_main(["standby-fix", "192.168.0.19", "--no-backup"])
        self.assertEqual(rc, 1)
        self.assertFalse(any("appops set" in c for c in adb_idle_fail.mutated_commands))

    def test_fix_hyperos_standby_respects_keep_power_action_and_dry_run(self) -> None:
        adb = FakeADB(enabled={PROJECTIVY_PACKAGE})
        res = fix_hyperos_standby(adb, set_screen_off=False)  # type: ignore[arg-type]
        self.assertEqual(res["short_power_action"], "unchanged")
        self.assertFalse(any("mitv.short.power.action" in c for c in adb.mutated_commands))

        dry_adb = FakeADB(enabled={PROJECTIVY_PACKAGE}, dry_run=True)
        fix_hyperos_standby(dry_adb)  # type: ignore[arg-type]
        self.assertEqual(dry_adb.mutated_commands, [])

    def test_save_backup_and_restore_hyperos_standby_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            adb = FakeADB(
                enabled={PROJECTIVY_PACKAGE},
                back_home_whitelist="custom_wl",
                short_power_action="null",
                str_kill_whitelist="com.example.a,com.xiaomi.mitv.light",
            )
            bpath = save_backup(adb, adb.get_device_info(), Path(tmp))  # type: ignore[arg-type]
            self.assertIsNotNone(bpath)
            saved = json.loads(bpath.read_text(encoding="utf-8"))  # type: ignore[union-attr]
            self.assertEqual(saved["disable_back_home_whitelist"], "custom_wl")
            self.assertEqual(saved["mitv_short_power_action"], "null")
            self.assertEqual(saved["str_killbackgroud_pkg_white_list"], "com.example.a,com.xiaomi.mitv.light")

            # Restore from backup with non-null back_home, valid STR whitelist, and "null" power_action
            adb_r1 = FakeADB(enabled={PROJECTIVY_PACKAGE})
            restore_device(adb_r1, backup_file=bpath)  # type: ignore[arg-type]
            self.assertIn("settings put global disable_back_home_whitelist custom_wl", adb_r1.mutated_commands)
            self.assertIn("settings delete system mitv.short.power.action", adb_r1.mutated_commands)
            self.assertIn(
                "settings put system str_killbackgroud_pkg_white_list com.example.a,com.xiaomi.mitv.light",
                adb_r1.mutated_commands,
            )
            self.assertIn(f"dumpsys deviceidle whitelist -{PROJECTIVY_PACKAGE}", adb_r1.mutated_commands)
            self.assertIn(f"appops set {PROJECTIVY_PACKAGE} SYSTEM_ALERT_WINDOW default", adb_r1.mutated_commands)

            # Restore from backup with integer 0 power_action and invalid STR whitelist (falls back to delete)
            bfile_zero = Path(tmp) / "zero.json"
            bfile_zero.write_text(
                json.dumps(
                    {
                        "disabled_packages": [],
                        "disable_back_home_whitelist": "null",
                        "mitv_short_power_action": 0,
                        "str_killbackgroud_pkg_white_list": "bad;reboot",
                    }
                ),
                encoding="utf-8",
            )
            adb_r2 = FakeADB(enabled=set())
            restore_device(adb_r2, backup_file=bfile_zero)  # type: ignore[arg-type]
            self.assertIn("settings delete global disable_back_home_whitelist", adb_r2.mutated_commands)
            self.assertIn("settings put system mitv.short.power.action 0", adb_r2.mutated_commands)
            self.assertIn("settings delete system str_killbackgroud_pkg_white_list", adb_r2.mutated_commands)

            # Restore without backup deletes all three standby settings cleanly
            adb_r3 = FakeADB(enabled=set())
            restore_device(adb_r3)  # type: ignore[arg-type]
            self.assertIn("settings delete global disable_back_home_whitelist", adb_r3.mutated_commands)
            self.assertIn("settings delete system mitv.short.power.action", adb_r3.mutated_commands)
            self.assertIn("settings delete system str_killbackgroud_pkg_white_list", adb_r3.mutated_commands)

            # Invalid or missing backup JSON raises ValueError cleanly (CLI exits 1 without traceback)
            bad_json = Path(tmp) / "array.json"
            bad_json.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                restore_device(adb_r3, backup_file=bad_json)  # type: ignore[arg-type]
            with patch("xiaomi_tv_toolkit.cli._connect_or_exit", return_value=adb_r3):
                self.assertEqual(cli_main(["restore", "192.168.0.19", "--from-backup", str(Path(tmp) / "missing.json")]), 1)

    def test_setup_skip_standby_fix_flag(self) -> None:
        adb = FakeADB(enabled={PROJECTIVY_PACKAGE})
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("xiaomi_tv_toolkit.cli._default_work_dir", return_value=Path(tmp)),
            patch("xiaomi_tv_toolkit.cli._connect_or_exit", return_value=adb),
            patch("xiaomi_tv_toolkit.cli.fix_hyperos_standby") as mock_sb,
            patch("xiaomi_tv_toolkit.actions.time.sleep", return_value=None),
        ):
            rc = cli_main(["setup", "192.168.0.19", "--apps", "--skip-standby-fix", "--skip-torrserve"])
        self.assertEqual(rc, 0)
        mock_sb.assert_not_called()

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
