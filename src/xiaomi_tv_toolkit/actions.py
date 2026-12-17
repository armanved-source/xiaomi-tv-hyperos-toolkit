"""High-level safe operations: audit, debloat/restore, system tuning, voice fix, launcher pin, TorrServe."""

from __future__ import annotations

import json
import re
import shlex
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .adb import ADBClient, DeviceInfo
from .github_releases import download_apk, resolve_latest_github_apk
from .profiles import (
    DISABLE_BACK_HOME_WHITELIST_KEY,
    DNS_PRESETS,
    KATNISS_PACKAGE,
    KATNISS_RECOGNITION_SERVICE,
    LAUNCHER_BLOAT_PACKAGES,
    OFFICIAL_GITHUB_APPS,
    PROJECTIVY_ACCESSIBILITY,
    PROJECTIVY_HOME_ACTIVITY,
    PROJECTIVY_PACKAGE,
    PROTECTED_PACKAGES,
    SAFETY_REPLACEMENTS,
    SHORT_POWER_ACTION_KEY,
    SHORT_POWER_ACTION_SCREEN_OFF,
    STANDBY_WHITELIST_PACKAGES,
    STOCK_LAUNCHER_PACKAGE,
    STR_KILL_DEFAULT_SYSTEM_APPS,
    STR_KILL_WHITELIST_KEY,
    STR_KILL_WHITELIST_PACKAGES,
    TELEMETRY_BLOAT_PACKAGES,
    TORRSERVE_4K_PRESET,
    VOICE_PERMISSION_TARGETS,
)

_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")
_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*$")
_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]*$")


@dataclass(frozen=True)
class DebloatResult:
    disabled: list[str]
    failed: list[tuple[str, str]]
    skipped_missing: list[str]
    skipped_safety_guard: list[tuple[str, str]]
    backup_file: Path | None


def validate_hostname(host: str) -> str:
    cleaned = host.strip()
    if not _HOSTNAME_RE.match(cleaned):
        raise ValueError(f"Invalid Private DNS hostname: {host!r}")
    return cleaned


def validate_timezone(tz: str) -> str:
    cleaned = tz.strip()
    if not _TIMEZONE_RE.match(cleaned) or len(cleaned) > 64:
        raise ValueError(f"Invalid IANA timezone: {tz!r}")
    return cleaned


def _shell_ok(rc: int, stdout: str, stderr: str) -> bool:
    if rc != 0:
        return False
    combined = f"{stdout}\n{stderr}".lower()
    return not any(tok in combined for tok in ("securityexception", "exception", "failure [", "unknown package"))


def get_voice_status(adb: ADBClient) -> dict[str, object]:
    """Inspect current voice recognition service and RECORD_AUDIO grants."""
    service = adb.shell("settings get secure voice_recognition_service")
    installed = adb.list_packages("-e")
    katniss_installed = KATNISS_PACKAGE in installed
    katniss_mic = False
    if katniss_installed:
        dump = adb.shell(f"dumpsys package {KATNISS_PACKAGE} | grep RECORD_AUDIO")
        katniss_mic = "RECORD_AUDIO: granted=true" in dump
    return {
        "voice_recognition_service": service,
        "katniss_installed": katniss_installed,
        "katniss_mic_granted": katniss_mic,
    }


def save_backup(adb: ADBClient, info: DeviceInfo, backup_dir: Path) -> Path | None:
    """Save current enabled/disabled bloat state and system settings before mutating."""
    if adb.dry_run:
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    safe_ip = info.target.replace(":", "_")
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = backup_dir / f"backup_{safe_ip}_{ts}.json"
    rc_bh, val_bh, _ = adb.shell_result(f"settings get global {DISABLE_BACK_HOME_WHITELIST_KEY}")
    rc_pa, val_pa, _ = adb.shell_result(f"settings get system {SHORT_POWER_ACTION_KEY}")
    rc_sw, val_sw, _ = adb.shell_result(f"settings get system {STR_KILL_WHITELIST_KEY}")
    payload = {
        "timestamp_utc": ts,
        "target": info.target,
        "model": info.model,
        "device": info.device,
        "build_id": info.build_id,
        "cpu_abi": info.cpu_abi,
        "home_activity": info.home_activity,
        "timezone": info.timezone,
        "locale": info.locale,
        "private_dns_mode": info.private_dns_mode,
        "private_dns_specifier": info.private_dns_specifier,
        "anim_scales": list(info.anim_scales),
        "enabled_accessibility_services": adb.shell("settings get secure enabled_accessibility_services"),
        "disable_back_home_whitelist": val_bh.strip() if rc_bh == 0 else "null",
        "mitv_short_power_action": val_pa.strip() if rc_pa == 0 else "null",
        "str_killbackgroud_pkg_white_list": val_sw.strip() if rc_sw == 0 else "null",
        "disabled_packages": sorted(adb.list_packages("-d")),
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def _ensure_alternative_ime_enabled(adb: ADBClient) -> None:
    """Ensure a replacement TV keyboard (e.g. LeanKey) is enabled before disabling stock IME."""
    imes = adb.shell("ime list -a -s").splitlines()
    for ime in imes:
        ime_clean = ime.strip()
        if "leankey" in ime_clean.lower():
            q_ime = shlex.quote(ime_clean)
            adb.shell_result(f"ime enable {q_ime}", mutate=True)
            adb.shell_result(f"ime set {q_ime}", mutate=True)
            return


def debloat_device(
    adb: ADBClient,
    include_launcher: bool = True,
    include_telemetry: bool = True,
    disable_stock_launcher: bool = False,
    backup_dir: Path | None = None,
) -> DebloatResult:
    """Safely disable Chinese bloatware via `pm disable-user --user 0` with replacement guards."""
    enabled_pkgs = adb.list_packages("-e")
    target_list: list[str] = []
    if include_launcher:
        target_list.extend(LAUNCHER_BLOAT_PACKAGES)
    if disable_stock_launcher:
        target_list.append(STOCK_LAUNCHER_PACKAGE)
    if include_telemetry:
        target_list.extend(TELEMETRY_BLOAT_PACKAGES)

    candidates = [p for p in dict.fromkeys(target_list) if p not in PROTECTED_PACKAGES and _PACKAGE_RE.match(p)]

    backup_file: Path | None = None
    if backup_dir is not None:
        info = adb.get_device_info()
        backup_file = save_backup(adb, info, backup_dir)

    disabled: list[str] = []
    failed: list[tuple[str, str]] = []
    skipped_missing: list[str] = []
    skipped_guard: list[tuple[str, str]] = []

    for pkg in candidates:
        if pkg not in enabled_pkgs:
            skipped_missing.append(pkg)
            continue

        required_alts = SAFETY_REPLACEMENTS.get(pkg)
        if required_alts and not any(alt in enabled_pkgs for alt in required_alts):
            reason = f"requires one of {', '.join(required_alts)} installed first"
            skipped_guard.append((pkg, reason))
            continue

        if pkg == "com.sohu.inputmethod.sogou.tv":
            _ensure_alternative_ime_enabled(adb)

        rc, out, err = adb.shell_result(f"pm disable-user --user 0 {shlex.quote(pkg)}", mutate=True)
        if _shell_ok(rc, out, err):
            disabled.append(pkg)
        else:
            failed.append((pkg, (err or out or f"rc={rc}").strip()))

    if disabled:
        adb.shell_result("pm trim-caches 500M", mutate=True)

    return DebloatResult(
        disabled=disabled,
        failed=failed,
        skipped_missing=skipped_missing,
        skipped_safety_guard=skipped_guard,
        backup_file=backup_file,
    )


def restore_device(adb: ADBClient, backup_file: Path | None = None) -> dict[str, object]:
    """Re-enable toolkit-disabled packages, unpin Projectivy Accessibility/HOME, and reset DNS/animations."""
    backup_data: dict[str, object] | None = None
    if backup_file is not None:
        try:
            parsed = json.loads(backup_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Could not read backup file {backup_file}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"Invalid backup file {backup_file}: expected a JSON object")
        backup_data = parsed

    disabled_pkgs = adb.list_packages("-d")
    managed = list(dict.fromkeys((STOCK_LAUNCHER_PACKAGE, *LAUNCHER_BLOAT_PACKAGES, *TELEMETRY_BLOAT_PACKAGES)))

    # If a backup snapshot is given, avoid re-enabling packages that were already disabled before toolkit ran
    prior_disabled: set[str] = set()
    if backup_data and isinstance(backup_data.get("disabled_packages"), list):
        prior_disabled = {str(p) for p in backup_data["disabled_packages"]}

    re_enabled: list[str] = []
    failed: list[tuple[str, str]] = []
    for pkg in managed:
        if pkg in disabled_pkgs and pkg not in prior_disabled:
            rc, out, err = adb.shell_result(f"pm enable {shlex.quote(pkg)}", mutate=True)
            if _shell_ok(rc, out, err):
                re_enabled.append(pkg)
            else:
                failed.append((pkg, (err or out or f"rc={rc}").strip()))

    # Remove Projectivy AccessibilityService while keeping VoiceAccessibilityService and others intact
    cur_acc = adb.shell("settings get secure enabled_accessibility_services").strip()
    services = [s for s in cur_acc.split(":") if s and s != "null" and s != PROJECTIVY_ACCESSIBILITY]
    if services:
        adb.shell_result(
            f"settings put secure enabled_accessibility_services {shlex.quote(':'.join(services))}",
            mutate=True,
        )
    else:
        adb.shell_result("settings delete secure enabled_accessibility_services", mutate=True)

    # Restore HOME role back to stock launcher when re-enabled
    enabled_now = adb.list_packages("-e") | set(re_enabled)
    if "com.mitv.tvhome" in enabled_now:
        adb.shell_result("cmd role clear-role-holders --user 0 android.app.role.HOME", mutate=True)
        adb.shell_result("cmd role add-role-holder --user 0 android.app.role.HOME com.mitv.tvhome", mutate=True)

    # Restore animations & Private DNS (preferring backup snapshot values if available)
    anim_vals = ["1.0", "1.0", "1.0"]
    if backup_data and isinstance(backup_data.get("anim_scales"), list) and len(backup_data["anim_scales"]) == 3:
        anim_vals = [str(v) if str(v) not in ("", "null") else "1.0" for v in backup_data["anim_scales"]]
    for key, val in zip(
        ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"), anim_vals
    ):
        if re.match(r"^\d+(?:\.\d+)?$", val):
            adb.shell_result(f"settings put global {key} {val}", mutate=True)

    dns_mode = "opportunistic"
    dns_spec = ""
    if backup_data:
        bm = str(backup_data.get("private_dns_mode") or "")
        bs = str(backup_data.get("private_dns_specifier") or "")
        if bm in ("off", "opportunistic", "hostname"):
            dns_mode = bm
        if bs and bs != "null":
            dns_spec = bs
    if dns_mode == "hostname" and dns_spec and _HOSTNAME_RE.match(dns_spec):
        adb.shell_result("settings put global private_dns_mode hostname", mutate=True)
        adb.shell_result(f"settings put global private_dns_specifier {shlex.quote(dns_spec)}", mutate=True)
    else:
        adb.shell_result(f"settings put global private_dns_mode {dns_mode if dns_mode != 'hostname' else 'opportunistic'}", mutate=True)
        adb.shell_result("settings delete global private_dns_specifier", mutate=True)

    # Restore HyperOS sleep/standby settings and Doze/appops overrides
    prev_back_home = ""
    if backup_data is not None and backup_data.get("disable_back_home_whitelist") is not None:
        prev_back_home = str(backup_data.get("disable_back_home_whitelist")).strip()
    if prev_back_home and prev_back_home != "null" and re.match(r"^[A-Za-z0-9_.,:-]+$", prev_back_home):
        adb.shell_result(
            f"settings put global {DISABLE_BACK_HOME_WHITELIST_KEY} {shlex.quote(prev_back_home)}",
            mutate=True,
        )
    else:
        adb.shell_result(f"settings delete global {DISABLE_BACK_HOME_WHITELIST_KEY}", mutate=True)

    if backup_data is not None and "mitv_short_power_action" in backup_data:
        raw_pa = backup_data.get("mitv_short_power_action")
        prev_power_action = "" if raw_pa is None else str(raw_pa).strip()
        if prev_power_action in ("-1", "0", "1", "2"):
            adb.shell_result(
                f"settings put system {SHORT_POWER_ACTION_KEY} {prev_power_action}",
                mutate=True,
            )
        else:
            adb.shell_result(f"settings delete system {SHORT_POWER_ACTION_KEY}", mutate=True)
    else:
        adb.shell_result(f"settings delete system {SHORT_POWER_ACTION_KEY}", mutate=True)

    prev_str_wl = ""
    if backup_data is not None and backup_data.get(STR_KILL_WHITELIST_KEY) is not None:
        prev_str_wl = str(backup_data.get(STR_KILL_WHITELIST_KEY)).strip()
    prev_str_pkgs = [p.strip() for p in prev_str_wl.split(",") if p.strip()]
    if (
        prev_str_wl
        and prev_str_wl != "null"
        and prev_str_pkgs
        and all(_PACKAGE_RE.match(p) for p in prev_str_pkgs)
    ):
        adb.shell_result(
            f"settings put system {STR_KILL_WHITELIST_KEY} {shlex.quote(','.join(prev_str_pkgs))}",
            mutate=True,
        )
    else:
        adb.shell_result(f"settings delete system {STR_KILL_WHITELIST_KEY}", mutate=True)

    for pkg in STANDBY_WHITELIST_PACKAGES:
        if _PACKAGE_RE.match(pkg) and (pkg in enabled_now or adb.dry_run):
            q_pkg = shlex.quote(pkg)
            adb.shell_result(f"dumpsys deviceidle whitelist -{q_pkg}", mutate=True)
            adb.shell_result(f"appops set {q_pkg} RUN_IN_BACKGROUND default", mutate=True)
            adb.shell_result(f"appops set {q_pkg} RUN_ANY_IN_BACKGROUND default", mutate=True)
            if pkg == PROJECTIVY_PACKAGE:
                adb.shell_result(f"appops set {q_pkg} SYSTEM_ALERT_WINDOW default", mutate=True)

    return {
        "re_enabled": re_enabled,
        "failed": failed,
        "used_backup": str(backup_file) if backup_file else None,
    }


def _is_private_dns_validated(dumpsys_output: str, host: str) -> bool:
    """Return True only when an interface in `dumpsys connectivity` validates Private DNS for `host`."""
    pattern = re.compile(
        rf"PrivateDnsServerName:\s*{re.escape(host)}\s+ValidatedPrivateDnsAddresses:\s*\[([^\]]+)\]"
    )
    for match in pattern.finditer(dumpsys_output):
        if match.group(1).strip():
            return True
    return False


def configure_private_dns(adb: ADBClient, dns_host_or_preset: str) -> tuple[bool, str]:
    """Configure Private DNS over TLS and auto-revert if Android does not validate DoT on port 853."""
    raw = DNS_PRESETS.get(dns_host_or_preset.lower().strip(), dns_host_or_preset.strip())
    host = validate_hostname(raw)

    prev_mode = adb.shell("settings get global private_dns_mode").strip()
    prev_spec = adb.shell("settings get global private_dns_specifier").strip()

    adb.shell_result("settings put global private_dns_mode hostname", mutate=True)
    adb.shell_result(f"settings put global private_dns_specifier {shlex.quote(host)}", mutate=True)
    if adb.dry_run:
        return True, f"[dry-run] would configure Private DNS = {host}"

    time.sleep(3.0)
    conn = adb.shell("dumpsys connectivity | grep -E 'PrivateDnsServerName|ValidatedPrivateDnsAddresses'")
    if _is_private_dns_validated(conn, host):
        return True, f"Private DNS validated: {host}"

    # Auto-rollback cleanly so TV internet is never left broken
    if prev_mode == "hostname" and prev_spec and prev_spec != "null" and _HOSTNAME_RE.match(prev_spec):
        adb.shell_result("settings put global private_dns_mode hostname", mutate=True)
        adb.shell_result(f"settings put global private_dns_specifier {shlex.quote(prev_spec)}", mutate=True)
        return False, f"Private DNS {host} failed DoT validation; reverted to {prev_spec}"

    fallback_mode = prev_mode if prev_mode in ("off", "opportunistic") else "opportunistic"
    adb.shell_result(f"settings put global private_dns_mode {fallback_mode}", mutate=True)
    adb.shell_result("settings delete global private_dns_specifier", mutate=True)
    return False, f"Private DNS {host} failed DoT validation; reverted to {fallback_mode}"


def optimize_system(
    adb: ADBClient,
    anim_scale: float = 0.5,
    timezone_name: str | None = None,
    dns_preset: str | None = None,
) -> dict[str, str]:
    """Tune animations, optional timezone, and optional validated Private DNS."""
    if not (0.0 <= anim_scale <= 2.0):
        raise ValueError(f"Animation scale must be between 0.0 and 2.0 (got {anim_scale})")

    report: dict[str, str] = {}
    scale_str = f"{anim_scale:.1f}"
    for key in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
        adb.shell_result(f"settings put global {key} {scale_str}", mutate=True)
    report["animations"] = f"set to {scale_str}x"

    if timezone_name:
        tz = validate_timezone(timezone_name)
        adb.shell_result(f"service call alarm 3 s16 {shlex.quote(tz)}", mutate=True)
        report["timezone"] = f"set to {tz}"

    if dns_preset:
        ok, msg = configure_private_dns(adb, dns_preset)
        report["private_dns"] = f"{'OK' if ok else 'REVERTED'}: {msg}"

    return report


def pin_projectivy_home(adb: ADBClient, enable_accessibility: bool = True) -> dict[str, str]:
    """Set Projectivy Launcher as default HOME and optionally enable its AccessibilityService safely."""
    enabled_pkgs = adb.list_packages("-e")
    if PROJECTIVY_PACKAGE not in enabled_pkgs and not adb.dry_run:
        return {"status": "skipped", "reason": f"{PROJECTIVY_PACKAGE} is not installed"}

    adb.shell_result("cmd role clear-role-holders --user 0 android.app.role.HOME", mutate=True)
    adb.shell_result(f"cmd role add-role-holder --user 0 android.app.role.HOME {PROJECTIVY_PACKAGE}", mutate=True)
    adb.shell_result(f"cmd package set-home-activity --user 0 {PROJECTIVY_HOME_ACTIVITY}", mutate=True)

    result: dict[str, str] = {"home": PROJECTIVY_HOME_ACTIVITY}
    if enable_accessibility:
        rc, current, _err = adb.shell_result("settings get secure enabled_accessibility_services")
        if rc != 0:
            result["accessibility"] = "skipped (could not read current services)"
            return result
        services = [s for s in current.split(":") if s and s != "null" and "/" in s]
        if PROJECTIVY_ACCESSIBILITY not in services:
            services.append(PROJECTIVY_ACCESSIBILITY)
        merged = ":".join(services)
        adb.shell_result(
            f"settings put secure enabled_accessibility_services {shlex.quote(merged)}",
            mutate=True,
        )
        adb.shell_result("settings put secure accessibility_enabled 1", mutate=True)
        result["accessibility"] = merged
    return result


def fix_hyperos_standby(
    adb: ADBClient,
    set_screen_off: bool = True,
    whitelist_packages: tuple[str, ...] = STANDBY_WHITELIST_PACKAGES,
    str_whitelist_packages: tuple[str, ...] = STR_KILL_WHITELIST_PACKAGES,
    backup_dir: Path | None = None,
) -> dict[str, object]:
    """Prevent HyperOS 3 from resetting custom launchers and killing background apps on sleep/STR."""
    backup_file: Path | None = None
    if backup_dir is not None:
        info = adb.get_device_info()
        backup_file = save_backup(adb, info, backup_dir)

    failed: list[tuple[str, str]] = []

    rc, out, err = adb.shell_result(
        f"settings put global {DISABLE_BACK_HOME_WHITELIST_KEY} disable",
        mutate=True,
    )
    if not _shell_ok(rc, out, err):
        failed.append((DISABLE_BACK_HOME_WHITELIST_KEY, (err or out or f"rc={rc}").strip()))

    power_action_result = "unchanged"
    if set_screen_off:
        rc, out, err = adb.shell_result(
            f"settings put system {SHORT_POWER_ACTION_KEY} {SHORT_POWER_ACTION_SCREEN_OFF}",
            mutate=True,
        )
        if _shell_ok(rc, out, err):
            power_action_result = f"set to {SHORT_POWER_ACTION_SCREEN_OFF} (screen-off sleep)"
        else:
            power_action_result = "failed"
            failed.append((SHORT_POWER_ACTION_KEY, (err or out or f"rc={rc}").strip()))

    enabled_pkgs = adb.list_packages("-e")

    # Merge existing STR kill whitelist with installed target packages + Xiaomi default entry
    rc_sw, cur_sw, _ = adb.shell_result(f"settings get system {STR_KILL_WHITELIST_KEY}")
    str_wl_entries: list[str] = []
    if rc_sw == 0:
        for raw_pkg in cur_sw.strip().split(","):
            tok = raw_pkg.strip()
            if tok and tok != "null" and _PACKAGE_RE.match(tok) and tok not in str_wl_entries:
                str_wl_entries.append(tok)
    for pkg in str_whitelist_packages:
        if _PACKAGE_RE.match(pkg) and (pkg in enabled_pkgs or adb.dry_run) and pkg not in str_wl_entries:
            str_wl_entries.append(pkg)
    for sys_pkg in STR_KILL_DEFAULT_SYSTEM_APPS:
        if _PACKAGE_RE.match(sys_pkg) and sys_pkg not in str_wl_entries:
            str_wl_entries.append(sys_pkg)

    str_wl_value = ",".join(str_wl_entries)
    rc_sw_put, out_sw_put, err_sw_put = adb.shell_result(
        f"settings put system {STR_KILL_WHITELIST_KEY} {shlex.quote(str_wl_value)}",
        mutate=True,
    )
    if not _shell_ok(rc_sw_put, out_sw_put, err_sw_put):
        failed.append((STR_KILL_WHITELIST_KEY, (err_sw_put or out_sw_put or f"rc={rc_sw_put}").strip()))
        str_wl_result: list[str] = []
    else:
        str_wl_result = str_wl_entries

    whitelisted: list[str] = []
    for pkg in whitelist_packages:
        if not _PACKAGE_RE.match(pkg):
            continue
        if pkg not in enabled_pkgs and not adb.dry_run:
            continue
        q_pkg = shlex.quote(pkg)
        rc, out, err = adb.shell_result(f"dumpsys deviceidle whitelist +{q_pkg}", mutate=True)
        if not _shell_ok(rc, out, err):
            failed.append((f"{pkg} (deviceidle)", (err or out or f"rc={rc}").strip()))
            continue

        ops = ["RUN_IN_BACKGROUND", "RUN_ANY_IN_BACKGROUND"]
        if pkg == PROJECTIVY_PACKAGE:
            ops.append("SYSTEM_ALERT_WINDOW")

        pkg_ok = True
        for op in ops:
            rc_op, out_op, err_op = adb.shell_result(f"appops set {q_pkg} {op} allow", mutate=True)
            if not _shell_ok(rc_op, out_op, err_op):
                pkg_ok = False
                failed.append((f"{pkg} ({op})", (err_op or out_op or f"rc={rc_op}").strip()))

        if pkg_ok:
            whitelisted.append(pkg)

    return {
        "disable_back_home_whitelist": "disable" if not any(k == DISABLE_BACK_HOME_WHITELIST_KEY for k, _ in failed) else "failed",
        "short_power_action": power_action_result,
        "str_kill_whitelist": str_wl_result,
        "whitelisted": whitelisted,
        "failed": failed,
        "backup_file": str(backup_file) if backup_file else None,
    }


def fix_voice_search(adb: ADBClient) -> dict[str, object]:
    """Grant RECORD_AUDIO to Katniss and TV apps, and configure Katniss as voice recognition service."""
    enabled_pkgs = adb.list_packages("-e")
    granted: list[str] = []
    failed: list[tuple[str, str]] = []
    missing: list[str] = []

    if KATNISS_PACKAGE in enabled_pkgs or adb.dry_run:
        adb.shell_result(
            f"settings put secure voice_recognition_service {shlex.quote(KATNISS_RECOGNITION_SERVICE)}",
            mutate=True,
        )

    for pkg in VOICE_PERMISSION_TARGETS:
        if pkg in enabled_pkgs or adb.dry_run:
            rc, out, err = adb.shell_result(
                f"pm grant {shlex.quote(pkg)} android.permission.RECORD_AUDIO",
                mutate=True,
            )
            adb.shell_result(f"appops set {shlex.quote(pkg)} RECORD_AUDIO allow", mutate=True)
            if _shell_ok(rc, out, err):
                granted.append(pkg)
            else:
                failed.append((pkg, (err or out or f"rc={rc}").strip()))
        else:
            missing.append(pkg)

    return {
        "katniss_present": KATNISS_PACKAGE in enabled_pkgs,
        "granted_record_audio": granted,
        "failed": failed,
        "not_installed": missing,
    }


def install_official_apps(
    adb: ADBClient,
    app_keys: list[str],
    cache_dir: Path,
) -> list[tuple[str, bool, str]]:
    """Download and install official open-source GitHub releases matching the TV CPU ABI."""
    info = adb.get_device_info()
    cpu_abi = info.cpu_abi or "armeabi-v7a"
    results: list[tuple[str, bool, str]] = []

    for key in app_keys:
        app = OFFICIAL_GITHUB_APPS.get(key)
        if not app:
            results.append((key, False, f"unknown app key '{key}'"))
            continue

        try:
            asset = resolve_latest_github_apk(app, cpu_abi=cpu_abi)
            if not asset:
                results.append((key, False, f"no compatible APK for {cpu_abi} in latest release of {app.repo}"))
                continue

            if adb.dry_run:
                results.append((key, True, f"[dry-run] would install {asset.filename} ({asset.tag}) for {cpu_abi}"))
                continue

            apk_path = download_apk(asset, cache_dir=cache_dir)
            ok, msg = adb.install_apk(apk_path, replace=True)
            results.append((key, ok, f"{asset.tag} ({asset.filename}): {msg}"))
        except Exception as exc:
            results.append((key, False, f"failed to fetch/install {app.repo}: {exc}"))

    return results


def optimize_torrserve(
    adb: ADBClient,
    local_port: int = 18090,
    remote_port: int = 8090,
    preset: dict[str, object] | None = None,
) -> tuple[bool, str]:
    """Optimize TorrServe settings via its local HTTP API over ADB port forwarding."""
    updates = preset or TORRSERVE_4K_PRESET
    if adb.dry_run:
        return True, f"[dry-run] would apply TorrServe preset: {updates}"

    forwarded = False
    base_url = f"http://127.0.0.1:{local_port}"
    try:
        adb.forward(local_port, remote_port)
        forwarded = True

        req_get = urllib.request.Request(
            f"{base_url}/settings",
            data=json.dumps({"action": "get"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req_get, timeout=5) as resp:
            current = json.loads(resp.read().decode("utf-8"))

        current.update(updates)
        req_set = urllib.request.Request(
            f"{base_url}/settings",
            data=json.dumps({"action": "set", "sets": current}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req_set, timeout=5) as resp:
            resp.read()

        version = "unknown"
        try:
            with urllib.request.urlopen(f"{base_url}/echo", timeout=3) as resp:
                version = resp.read().decode("utf-8", errors="ignore").strip() or "unknown"
        except Exception:
            pass

        cache_mb = int(current["CacheSize"]) // (1024 * 1024)
        return (
            True,
            f"TorrServe ({version}) tuned: Cache={cache_mb}MB, Preload={current['PreloadCache']}%, "
            f"ReadAhead={current['ReaderReadAHead']}%, Responsive={current['ResponsiveMode']}, "
            f"Connections={current['ConnectionsLimit']}",
        )
    except Exception as exc:
        return False, f"TorrServe not reachable on TV port {remote_port}: {exc}"
    finally:
        if forwarded:
            adb.remove_forward(local_port)
