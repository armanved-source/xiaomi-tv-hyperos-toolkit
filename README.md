# Xiaomi TV HyperOS Toolkit

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen.svg)](pyproject.toml)

[Русская версия (README.ru.md)](README.ru.md)

Safe, reversible, zero-dependency Python CLI toolkit to discover, audit, debloat, tune, and maintain **Xiaomi TVs running HyperOS / Android 14** over LAN via ADB.

Built and field-tested on real 2025–2026 Chinese-market Xiaomi Mini LED TVs:
- **Xiaomi TV S Pro 98" Mini LED 2026** (`MiTV-MFFU0`, `finch`, Android 14, `arm64-v8a`)
- **Xiaomi TV S Pro 75" Mini LED** (`MiTV-MFTR0`, `freeguy`, Android 14, `armeabi-v7a`)

---

## Why This Exists

Chinese-market Xiaomi TVs ship with great hardware, but out of the box (and after HyperOS OTA updates) they suffer from the same recurring annoyances:
1. Stock Chinese launcher (`com.mitv.tvhome`) and OTA updates (`com.xiaomi.mitv.upgrade`) keep overriding custom launchers — and on newer HyperOS 3 builds (`OS3.0.101.0+`), `MitvPowerManagerService.gotoSleepStayAliveProcess` forces `com.mitv.tvhome` back and kills third-party launchers/services every time you press Power to sleep.
2. Background telemetry, push, and ad packages (`tvpush`, `misightservice`, `webcontent`, etc.) eat hundreds of MB of RAM on 4 GB models.
3. Hardcoded Chinese fallback DNS (`180.76.76.76`) slows down DNS resolution outside China.
4. Voice search inside apps fails silently because `RECORD_AUDIO` is denied for the recognition service (`com.google.android.katniss`).
5. Different diagonals on the same model line use different userspace ABIs (`arm64-v8a` on 98" vs `armeabi-v7a` on 75"), breaking mismatched APKs.
6. Stock TorrServe cache settings cause slow 4K HDR startup or OOM kills on 4 GB RAM TVs.

This toolkit automates all of the above cleanly over LAN — with **safety guards**, **automatic JSON backups**, **`--dry-run`**, and **one-command rollback (`restore`)**.

---

## Features

- **Zero runtime dependencies** — pure Python 3.10+ standard library.
- **LAN TV Discovery (`scan`)** — finds Xiaomi TVs via HyperDLNA UPnP (`49152`) and ADB (`5555`), showing model, friendly name, Android build, and ADB status.
- **Read-only Audit (`audit`)** — inspects model, HyperOS build, CPU ABI (`arm64-v8a` / `armeabi-v7a`), HOME launcher, timezone, Private DNS, RAM/Swap, active bloatware, and voice mic grants.
- **Safe Reversible Debloat (`debloat` / `restore`)** — uses `pm disable-user --user 0` (never deletes system partitions):
  - **HyperOS 3 black-screen protection**: keeps `com.mitv.tvhome` enabled by default (disabling it on newer HyperOS 3 builds like `OS3.0.101.0` can boot into a black `FallbackHome` screen after reboot). Instead, Projectivy intercepts `HOME` cleanly via `ProjectivyAccessibilityService` + *Override current launcher*.
  - **Safety guard**: refuses to disable `com.mitv.tvhome` (when `--disable-stock-launcher` is explicitly passed) or stock IME unless a replacement launcher/keyboard is already installed.
  - **Protected list**: never touches voice remote (`com.xiaomi.voicecontrol`), AirPlay/DLNA (`mi_connect_service`, `smartshare`), or system settings.
  - Saves a JSON state snapshot before making changes.
- **HyperOS 3 Standby & Power-Off Fix (`standby-fix`)** — stops HyperOS 3 (`OS3.0.101.0+`) from resetting Projectivy back to the Chinese launcher and killing background apps on sleep, full **Power Off (STR)**, and reboot, without root or disabling `com.mitv.tvhome`:
  - Sets Xiaomi's built-in `settings put global disable_back_home_whitelist disable` (disables `gotoSleepStayAliveProcess` -> `gotoHomeLauncher` / `killAllThirdApp`).
  - Sets `settings put system mitv.short.power.action 0` (`SHORT_POWER_ACTION_SCREEN_OFF`) so short-press Power uses instant screen-off sleep instead of deep STR shutdown (`1`/`2`).
  - Populates Xiaomi's boot-loaded STR whitelist `settings put system str_killbackgroud_pkg_white_list` (note Xiaomi's exact spelling `backgroud` in `MitvActivityManagerService.systemReady()`) with installed open-source packages (`Projectivy`, `TorrServe`, `LeanKey`) + `com.xiaomi.mitv.light` so apps survive full **Power Off (STR)** after one reboot.
  - Whitelists installed open-source launcher/server apps (`Projectivy`, `TorrServe`) in Doze (`deviceidle`) and `appops` (`RUN_IN_BACKGROUND`, `RUN_ANY_IN_BACKGROUND`, plus `SYSTEM_ALERT_WINDOW` for Projectivy).
  - *Note*: Reboot the TV once after applying so HyperOS loads `str_killbackgroud_pkg_white_list` into memory; on `OS3.0.101.0+`, a full cold reboot normally turns ADB off for security (`adb_enabled=0`), while custom launcher survival remains active.
- **ABI-Aware Official App Installer (`install`)** — fetches latest official open-source APKs directly from upstream GitHub Releases (`Projectivy Launcher`, `SmartTube`, `Lampa`, `TorrServe`, `LeanKey Keyboard`), automatically matching `arm64-v8a` vs `armeabi-v7a` and verifying ZIP/`AndroidManifest.xml` integrity.
- **Validated Private DNS (`setup`)** — configures DNS-over-TLS (`yandex`, `adguard`, `google`, `cloudflare`, or custom hostname) and **auto-reverts** if Android fails to validate it.
- **Voice Search Microphone Fix (`voice`)** — configures `voice_recognition_service` and grants `RECORD_AUDIO` to the recognition engine and TV apps.
- **4K TorrServe Tuning (`torrserve`)** — connects over ADB port-forwarding to `localhost:8090` and applies a balanced 4 GB RAM preset (96 MB cache, 50% preload, 95% read-ahead, `ResponsiveMode=true`, 35 connections).

---

## Quick Start

### 1. Enable ADB on your Xiaomi TV

On Chinese HyperOS menus, **ADB debugging is hidden** until Developer Mode is unlocked:
1. Open **Settings** (`设置`) → **About** (`关于`).
2. Highlight **Product Model** (`产品型号`) and press **OK 7 times** rapidly until the toast confirms Developer Mode (`您已处于开发者模式`).
3. Go back to **Settings** (`设置`) → **Accounts and Security** (`账号与安全`).
4. Turn ON **Install unknown apps** (`安装未知来源的应用`) and **ADB debugging** (`ADB调试`).

### 2. Install the Toolkit

```bash
git clone https://github.com/armanved-source/xiaomi-tv-hyperos-toolkit.git
cd xiaomi-tv-hyperos-toolkit
pip install .
```

If you don't have `adb` installed yet:

```bash
xiaomi-tv-toolkit install-adb
```

### 3. Discover and Audit Your TV

```bash
# Auto-detect local subnet (or specify --subnet if TV is on an upstream router LAN)
xiaomi-tv-toolkit scan --subnet 192.168.0.0/24

# Read-only health report (accept the "Always allow" prompt on TV screen once)
xiaomi-tv-toolkit audit 192.168.0.5
```

### 4. Preview Changes Safely (`--dry-run`) and Apply

```bash
# Preview everything without modifying the TV
xiaomi-tv-toolkit --dry-run setup 192.168.0.19 --tz Europe/Moscow --dns yandex

# Apply full safe setup
xiaomi-tv-toolkit setup 192.168.0.19 --tz Europe/Moscow --dns yandex
```

### 5. Individual Commands & Rollback

```bash
# Update only selected official open-source GitHub apps (auto-selects arm64 vs armeabi-v7a)
xiaomi-tv-toolkit install 192.168.0.5 smarttube lampa torrserve

# Disable telemetry only (keep stock launcher)
xiaomi-tv-toolkit debloat 192.168.0.5 --telemetry-only

# Fix HyperOS 3 sleep reset (keeps custom launcher & background apps alive on short-press power)
xiaomi-tv-toolkit standby-fix 192.168.0.19

# Fix microphone permissions for voice search inside apps
xiaomi-tv-toolkit voice 192.168.0.5

# Optimize local TorrServe cache for 4K streaming on 4 GB RAM
xiaomi-tv-toolkit torrserve 192.168.0.5

# Roll back all disabled packages, launcher pinning, animations, and Private DNS
xiaomi-tv-toolkit restore 192.168.0.19

# Or restore from a specific JSON backup created before debloat/setup
xiaomi-tv-toolkit restore 192.168.0.19 --from-backup ~/.xiaomi-tv-toolkit/backups/backup_192.168.0.19_5555.json
```

---

## Development & Tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

---

## Disclaimer

This project contains **no third-party APKs or proprietary firmware**. All application installs fetch official open-source releases directly from their upstream GitHub repositories. All system changes are non-destructive (`pm disable-user --user 0`) and reversible via `restore`.

## License

[MIT](LICENSE)
