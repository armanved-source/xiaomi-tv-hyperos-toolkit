"""Command-line interface for xiaomi-tv-hyperos-toolkit."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .actions import (
    debloat_device,
    fix_hyperos_standby,
    fix_voice_search,
    get_voice_status,
    install_official_apps,
    optimize_system,
    optimize_torrserve,
    pin_projectivy_home,
    restore_device,
)
from .adb import ADBClient, ADBError, download_platform_tools
from .discovery import detect_local_subnets, scan_subnet
from .profiles import (
    DISABLE_BACK_HOME_WHITELIST_KEY,
    DNS_PRESETS,
    LAUNCHER_BLOAT_PACKAGES,
    OFFICIAL_GITHUB_APPS,
    SHORT_POWER_ACTION_KEY,
    STR_KILL_WHITELIST_KEY,
    TELEMETRY_BLOAT_PACKAGES,
)


def _default_work_dir() -> Path:
    return Path.home() / ".xiaomi-tv-toolkit"


def _connect_or_exit(args: argparse.Namespace) -> ADBClient:
    client = ADBClient(target=args.host, adb_path=args.adb, dry_run=args.dry_run)
    state = client.connect()
    if state == "unauthorized":
        print(
            f"[!] TV {client.target} is waiting for authorization.\n"
            "    Check the TV screen, tick 'Always allow from this computer' and press OK, then re-run.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if state != "device":
        print(
            f"[!] Could not connect to {client.target} (state={state}).\n"
            "    Make sure ADB debugging (ADB调试) is enabled in TV Settings -> Accounts and Security.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return client


def cmd_scan(args: argparse.Namespace) -> int:
    subnets = [args.subnet] if args.subnet else detect_local_subnets()
    if not subnets:
        print("Could not auto-detect local subnet. Pass --subnet, e.g. --subnet 192.168.0.0/24", file=sys.stderr)
        return 1

    total = 0
    for subnet in subnets:
        print(f"Scanning {subnet} for Xiaomi / Android TVs...")
        tvs = scan_subnet(subnet, timeout=args.timeout)
        for tv in tvs:
            total += 1
            adb_badge = "ADB:OPEN" if tv.adb_open else "ADB:closed"
            print(f"  {tv.ip:15} | {adb_badge:10} | {tv.friendly_name} ({tv.manufacturer} {tv.model})")
            if tv.server_header:
                print(f"                  | {tv.server_header}")
    if total == 0:
        print("No TVs found. Make sure the TV is powered on and on the scanned subnet (try --subnet 192.168.0.0/24).")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    info = adb.get_device_info()
    voice = get_voice_status(adb)
    enabled = adb.list_packages("-e")
    disabled = adb.list_packages("-d")

    bloat_enabled = [p for p in (*LAUNCHER_BLOAT_PACKAGES, *TELEMETRY_BLOAT_PACKAGES) if p in enabled]
    back_home_wl = adb.shell(f"settings get global {DISABLE_BACK_HOME_WHITELIST_KEY}").strip() or "null"
    short_power = adb.shell(f"settings get system {SHORT_POWER_ACTION_KEY}").strip() or "null"
    str_kill_wl = adb.shell(f"settings get system {STR_KILL_WHITELIST_KEY}").strip() or "null"

    print(f"=== Xiaomi TV Audit: {info.target} ===")
    print(f"Model / Device : {info.model} ({info.device})")
    print(f"OS / Build     : Android {info.android_version} | {info.build_id}")
    print(f"CPU ABI        : {info.cpu_abi}")
    print(f"Locale / TZ    : {info.locale or '-'} | {info.timezone or '-'}")
    print(f"HOME Launcher  : {info.home_activity}")
    print(f"HyperOS Sleep  : {DISABLE_BACK_HOME_WHITELIST_KEY}={back_home_wl} | {SHORT_POWER_ACTION_KEY}={short_power}")
    print(f"STR Whitelist  : {str_kill_wl}")
    print(f"Private DNS    : {info.private_dns_mode} ({info.private_dns_specifier})")
    print(f"Animations     : {' / '.join(info.anim_scales)}")
    print(f"RAM / Swap     : {info.ram_used_mb}/{info.ram_total_mb} MB used | Swap {info.swap_used_mb} MB")
    print(
        f"Voice Search   : service={voice['voice_recognition_service'] or 'none'} | "
        f"Katniss={'yes' if voice['katniss_installed'] else 'no'} | "
        f"Mic={'granted' if voice['katniss_mic_granted'] else 'DENIED'}"
    )
    print(f"Bloatware      : {len(bloat_enabled)} active / {len(disabled)} disabled total")
    return 0


def cmd_debloat(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    backup_dir = None if args.no_backup else (_default_work_dir() / "backups")
    res = debloat_device(
        adb,
        include_launcher=not args.telemetry_only,
        include_telemetry=True,
        disable_stock_launcher=args.disable_stock_launcher,
        backup_dir=backup_dir,
    )
    if res.backup_file:
        print(f"Backup saved: {res.backup_file}")
    print(f"Disabled ({len(res.disabled)}): {', '.join(res.disabled) or 'none'}")
    if res.failed:
        print("Failed to disable:")
        for pkg, err in res.failed:
            print(f"  - {pkg}: {err}")
    if res.skipped_safety_guard:
        print("Protected by safety guard (install replacement first):")
        for pkg, reason in res.skipped_safety_guard:
            print(f"  - {pkg}: {reason}")
    return 1 if res.failed else 0


def cmd_restore(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    backup_path = Path(args.from_backup) if args.from_backup else None
    res = restore_device(adb, backup_file=backup_path)
    re_enabled = res["re_enabled"]
    failed = res["failed"]
    print(f"Re-enabled ({len(re_enabled)}): {', '.join(re_enabled) or 'none'}")
    if failed:
        print("Failed to re-enable:")
        for pkg, err in failed:
            print(f"  - {pkg}: {err}")
    print("Launcher accessibility/HOME, HyperOS standby settings, animations, and Private DNS restored.")
    return 1 if failed else 0


def cmd_install(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    cache_dir = _default_work_dir() / "apk_cache"
    results = install_official_apps(adb, app_keys=args.apps, cache_dir=cache_dir)
    rc = 0
    for key, ok, msg in results:
        status = "OK" if ok else "FAIL"
        print(f"  [{status}] {key:12} -> {msg}")
        if not ok:
            rc = 1
    return rc


def cmd_voice(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    res = fix_voice_search(adb)
    print(f"Katniss installed : {res['katniss_present']}")
    print(f"Mic granted       : {', '.join(res['granted_record_audio']) or 'none'}")
    if res["failed"]:
        print("Mic grant failed  :")
        for pkg, err in res["failed"]:
            print(f"  - {pkg}: {err}")
    if res["not_installed"]:
        print(f"Not installed     : {', '.join(res['not_installed'])}")
    return 0


def cmd_torrserve(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    ok, msg = optimize_torrserve(adb)
    print(f"[{'OK' if ok else 'WARN'}] {msg}")
    return 0 if ok else 1


def cmd_standby_fix(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    backup_dir = None if args.no_backup else (_default_work_dir() / "backups")
    res = fix_hyperos_standby(adb, set_screen_off=not args.keep_power_action, backup_dir=backup_dir)
    if res["backup_file"]:
        print(f"Backup saved          : {res['backup_file']}")
    print(f"Back-home sleep guard : {res['disable_back_home_whitelist']}")
    print(f"Short power action    : {res['short_power_action']}")
    print(f"STR kill whitelist    : {', '.join(res['str_kill_whitelist']) or 'failed'}")
    print(f"Doze whitelisted      : {', '.join(res['whitelisted']) or 'none'}")
    if res["str_kill_whitelist"] and not adb.dry_run:
        print("Note: Reboot the TV once so HyperOS loads str_killbackgroud_pkg_white_list for full Power Off (STR).")
    if res["failed"]:
        print("Failed items:")
        for item, err in res["failed"]:
            print(f"  - {item}: {err}")
        return 1
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    adb = _connect_or_exit(args)
    work = _default_work_dir()

    if args.apps:
        print("1) Installing official open-source apps...")
        for key, ok, msg in install_official_apps(adb, app_keys=args.apps, cache_dir=work / "apk_cache"):
            print(f"  [{'OK' if ok else 'WARN'}] {key:12} -> {msg}")

    print("2) Disabling Chinese bloatware & telemetry (with safety guards)...")
    deb = debloat_device(adb, include_launcher=True, include_telemetry=True, backup_dir=work / "backups")
    print(f"  Disabled {len(deb.disabled)} packages; safety-skipped {len(deb.skipped_safety_guard)}")
    for pkg, reason in deb.skipped_safety_guard:
        print(f"  [GUARD] {pkg}: {reason}")

    print("3) Pinning Projectivy Launcher as HOME...")
    pin = pin_projectivy_home(adb, enable_accessibility=True)
    print(f"  {pin}")

    if not args.skip_standby_fix:
        print("4) Applying HyperOS 3 standby/sleep launcher fix...")
        sb = fix_hyperos_standby(adb, set_screen_off=True)
        print(
            f"  disable_back_home_whitelist={sb['disable_back_home_whitelist']} | "
            f"short_power_action={sb['short_power_action']} | "
            f"str_whitelist={len(sb['str_kill_whitelist'])} | "
            f"doze_whitelisted={len(sb['whitelisted'])}"
        )
        for item, err in sb["failed"]:
            print(f"  [WARN] {item}: {err}")

    print("5) Tuning animations, timezone, and Private DNS...")
    opt = optimize_system(adb, anim_scale=args.anim, timezone_name=args.tz, dns_preset=args.dns)
    for k, v in opt.items():
        print(f"  {k:12}: {v}")

    print("6) Fixing microphone permissions for voice search...")
    v_res = fix_voice_search(adb)
    print(f"  RECORD_AUDIO granted to {len(v_res['granted_record_audio'])} apps")

    if not args.skip_torrserve:
        print("7) Tuning TorrServe for 4K streaming...")
        ok, msg = optimize_torrserve(adb)
        print(f"  [{'OK' if ok else 'SKIP'}] {msg}")

    return 0


def cmd_install_adb(args: argparse.Namespace) -> int:
    if args.dry_run:
        print("[dry-run] Would download official Google Android Platform Tools into ~/.xiaomi-tv-toolkit/platform-tools")
        return 0
    path = download_platform_tools()
    print(f"Installed official Android Platform Tools: {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xiaomi-tv-toolkit",
        description="Safe, reversible ADB toolkit for Xiaomi TVs running HyperOS / Android 14.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--adb", help="Explicit path to adb executable")
    parser.add_argument("--dry-run", action="store_true", help="Print planned changes without modifying the TV")

    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Discover Xiaomi / Android TVs on a LAN subnet")
    p_scan.add_argument("--subnet", help="IPv4 CIDR subnet to scan (e.g. 192.168.0.0/24). Auto-detected if omitted.")
    p_scan.add_argument("--timeout", type=float, default=0.25, help="Per-host TCP probe timeout in seconds")
    p_scan.set_defaults(func=cmd_scan)

    p_audit = sub.add_parser("audit", help="Read-only diagnostics of a TV (model, ABI, DNS, RAM, voice, bloat)")
    p_audit.add_argument("host", help="TV IP address (e.g. 192.168.0.5)")
    p_audit.set_defaults(func=cmd_audit)

    p_deb = sub.add_parser("debloat", help="Safely disable Chinese bloatware and telemetry (reversible)")
    p_deb.add_argument("host", help="TV IP address")
    p_deb.add_argument("--telemetry-only", action="store_true", help="Disable background telemetry only")
    p_deb.add_argument(
        "--disable-stock-launcher",
        action="store_true",
        help="Also disable com.mitv.tvhome (NOT recommended on HyperOS 3 OS3.0.101.0+; may boot to FallbackHome)",
    )
    p_deb.add_argument("--no-backup", action="store_true", help="Skip JSON state backup before changes")
    p_deb.set_defaults(func=cmd_debloat)

    p_rest = sub.add_parser("restore", help="Re-enable disabled packages, unpin Projectivy, reset DNS/animations")
    p_rest.add_argument("host", help="TV IP address")
    p_rest.add_argument("--from-backup", help="Optional JSON backup file created by debloat/setup")
    p_rest.set_defaults(func=cmd_restore)

    p_inst = sub.add_parser("install", help="Install/update official open-source GitHub releases matching TV ABI")
    p_inst.add_argument("host", help="TV IP address")
    p_inst.add_argument("apps", nargs="+", choices=sorted(OFFICIAL_GITHUB_APPS.keys()), help="App keys to install")
    p_inst.set_defaults(func=cmd_install)

    p_voice = sub.add_parser("voice", help="Grant RECORD_AUDIO and configure voice recognition service")
    p_voice.add_argument("host", help="TV IP address")
    p_voice.set_defaults(func=cmd_voice)

    p_ts = sub.add_parser("torrserve", help="Tune local TorrServe cache/preload for 4K on 4 GB RAM TVs")
    p_ts.add_argument("host", help="TV IP address")
    p_ts.set_defaults(func=cmd_torrserve)

    p_sb = sub.add_parser(
        "standby-fix",
        help="Prevent HyperOS 3 from resetting custom launchers & killing background apps on sleep",
    )
    p_sb.add_argument("host", help="TV IP address")
    p_sb.add_argument(
        "--keep-power-action",
        action="store_true",
        help="Do not change mitv.short.power.action (only set disable_back_home_whitelist + Doze whitelist)",
    )
    p_sb.add_argument("--no-backup", action="store_true", help="Skip JSON state backup before changes")
    p_sb.set_defaults(func=cmd_standby_fix)

    p_setup = sub.add_parser("setup", help="All-in-one safe setup: install apps, debloat, pin launcher, tune DNS/voice")
    p_setup.add_argument("host", help="TV IP address")
    p_setup.add_argument(
        "--apps",
        nargs="*",
        default=["projectivy", "smarttube", "lampa", "torrserve", "leankey"],
        choices=sorted(OFFICIAL_GITHUB_APPS.keys()),
        help="Official GitHub apps to install before debloat",
    )
    p_setup.add_argument("--tz", default="Europe/Moscow", help="IANA timezone (e.g. Europe/Moscow)")
    p_setup.add_argument(
        "--dns",
        default="yandex",
        help=f"Private DNS preset ({', '.join(DNS_PRESETS.keys())}) or custom DoT hostname",
    )
    p_setup.add_argument("--anim", type=float, default=0.5, help="Animation scale (default 0.5)")
    p_setup.add_argument("--skip-standby-fix", action="store_true", help="Skip HyperOS 3 standby/sleep launcher fix")
    p_setup.add_argument("--skip-torrserve", action="store_true", help="Skip TorrServe 4K cache tuning")
    p_setup.set_defaults(func=cmd_setup)

    p_adb = sub.add_parser("install-adb", help="Download official Google Android Platform Tools")
    p_adb.set_defaults(func=cmd_install_adb)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ADBError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
