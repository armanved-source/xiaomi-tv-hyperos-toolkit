"""Declarative package lists, safety guards, and presets tested on Xiaomi TV HyperOS (Android 14)."""

from __future__ import annotations

from dataclasses import dataclass

STOCK_LAUNCHER_PACKAGE = "com.mitv.tvhome"

# Core Chinese OTA updater, storefront, and regional bloat packages.
# Tested on Xiaomi TV S Pro 98 (finch) and Xiaomi TV S Pro 75 (freeguy), HyperOS 3 / Android 14.
# Note: `com.mitv.tvhome` is intentionally NOT disabled by default because HyperOS 3
# (e.g. OS3.0.101.0 on freeguy) can boot into a black FallbackHome screen after reboot if
# `com.mitv.tvhome` is disabled. Use Projectivy Accessibility + "Override current launcher" instead.
LAUNCHER_BLOAT_PACKAGES: tuple[str, ...] = (
    "com.xiaomi.setupwizard",
    "com.duokan.videodaily",
    "com.sohu.inputmethod.sogou.tv",
    "com.xiaomi.mitv.upgrade",
    "com.xiaomi.mitv.appstore",
    "com.android.companiondevicemanager",
    "com.android.dynsystem",
    "com.miui.tv.analytics",
    "com.mitv.cloudcontrol",
    "com.xiaomi.mitv.calendar",
    "com.xiaomi.tweather",
    "com.xiaomi.mitv.shop",
)

# Background telemetry, push, ad, and regional bloatware packages that consume RAM.
TELEMETRY_BLOAT_PACKAGES: tuple[str, ...] = (
    "com.xiaomi.mitv.tvpush.tvpushservice",
    "com.miui.misightservice",
    "com.miui.analytics",
    "com.xm.webcontent",
    "com.xiaomi.mitv.karaoke.service",
    "com.xiaomi.gamecenter.sdk.service.mibox",
    "com.ktcp.video",
    "com.mitv.shoplugin",
)

# Packages that must NEVER be disabled by debloat (voice remote, settings, AirPlay/DLNA, HDMI).
PROTECTED_PACKAGES: frozenset[str] = frozenset(
    {
        "com.xiaomi.voicecontrol",
        "com.xiaomi.mi_connect_service",
        "com.xiaomi.mitv.settings",
        "com.xiaomi.mitv.smartshare",
        "com.xiaomi.mitv.mediaexplorer",
        "com.xiaomi.mitv.tvmanager",
    }
)

# Safety guard dependencies: a package on the left will NOT be disabled unless at least one
# replacement package on the right is currently installed and enabled on the TV.
SAFETY_REPLACEMENTS: dict[str, tuple[str, ...]] = {
    "com.mitv.tvhome": (
        "com.spocky.projengmenu",
        "me.efesser.flauncher",
        "ca.dstudio.atvlauncher.free",
        "ca.dstudio.atvlauncher.pro",
    ),
    "com.sohu.inputmethod.sogou.tv": (
        "org.liskovsoft.leankeykeyboard.pro",
        "com.liskovsoft.leankeyboard",
        "com.google.android.inputmethod.latin",
    ),
}

PROJECTIVY_PACKAGE = "com.spocky.projengmenu"
PROJECTIVY_HOME_ACTIVITY = "com.spocky.projengmenu/.ui.home.MainActivity"
PROJECTIVY_ACCESSIBILITY = "com.spocky.projengmenu/.services.ProjectivyAccessibilityService"

# Built-in HyperOS 3 sleep/standby settings discovered in MitvPowerManagerService / MitvActivityManagerService:
# - `disable_back_home_whitelist = disable` turns off `gotoSleepStayAliveProcess`, preventing
#   HyperOS 3 from forcing `com.mitv.tvhome` to foreground and running `killAllThirdApp` on sleep.
# - `mitv.short.power.action = 0` (`SHORT_POWER_ACTION_SCREEN_OFF`) keeps short-press power in
#   instant screen-off sleep instead of deep STR shutdown (`1` = standby/STR, `2` = shutdown).
# - `str_killbackgroud_pkg_white_list` (Xiaomi's exact spelling without 'n' in MitvActivityManagerService.systemReady)
#   whitelists packages from `killAllThirdAppForStr` during full Power Off / STR (loaded on reboot).
DISABLE_BACK_HOME_WHITELIST_KEY = "disable_back_home_whitelist"
SHORT_POWER_ACTION_KEY = "mitv.short.power.action"
SHORT_POWER_ACTION_SCREEN_OFF = "0"
STR_KILL_WHITELIST_KEY = "str_killbackgroud_pkg_white_list"
STR_KILL_DEFAULT_SYSTEM_APPS: tuple[str, ...] = ("com.xiaomi.mitv.light",)

# Open-source apps whitelisted from Doze/background kills so launcher and local servers survive sleep.
STANDBY_WHITELIST_PACKAGES: tuple[str, ...] = (
    PROJECTIVY_PACKAGE,
    "ru.yourok.torrserve",
)

# Open-source apps added to HyperOS 3 STR whitelist when installed.
STR_KILL_WHITELIST_PACKAGES: tuple[str, ...] = (
    PROJECTIVY_PACKAGE,
    "ru.yourok.torrserve",
    "org.liskovsoft.leankeykeyboard.pro",
)

KATNISS_PACKAGE = "com.google.android.katniss"
KATNISS_RECOGNITION_SERVICE = (
    "com.google.android.katniss/.search.serviceapi.KatnissRecognitionService"
)

# Apps that benefit from explicit RECORD_AUDIO permission for Russian/multilingual voice search.
VOICE_PERMISSION_TARGETS: tuple[str, ...] = (
    KATNISS_PACKAGE,
    "org.smarttube.stable",
    "ru.rutube.app",
    "com.vk.tv",
    "top.rootu.lampa",
    "com.yandex.browser.tv",
)

# Balanced TorrServe preset for 4 GB RAM Xiaomi TVs streaming high-bitrate 4K HDR over Ethernet.
TORRSERVE_4K_PRESET: dict[str, object] = {
    "CacheSize": 100_663_296,  # 96 MB RAM cache
    "PreloadCache": 50,        # ~48 MB preload for fast start
    "ReaderReadAHead": 95,
    "ResponsiveMode": True,
    "ConnectionsLimit": 35,
    "TorrentDisconnectTimeout": 30,
}

# Verified Private DNS presets (validated on-device before committing).
DNS_PRESETS: dict[str, str] = {
    "yandex": "common.dot.dns.yandex.net",
    "adguard": "dns.adguard-dns.com",
    "google": "dns.google",
    "cloudflare": "one.one.one.one",
}


@dataclass(frozen=True)
class OfficialGitHubApp:
    key: str
    display_name: str
    repo: str
    package_id: str
    abi_aware: bool = False


# Only official open-source GitHub releases are downloaded directly from upstream.
OFFICIAL_GITHUB_APPS: dict[str, OfficialGitHubApp] = {
    "projectivy": OfficialGitHubApp(
        key="projectivy",
        display_name="Projectivy Launcher",
        repo="spocky/miproja1",
        package_id=PROJECTIVY_PACKAGE,
        abi_aware=False,
    ),
    "smarttube": OfficialGitHubApp(
        key="smarttube",
        display_name="SmartTube Stable",
        repo="yuliskov/SmartTube",
        package_id="org.smarttube.stable",
        abi_aware=True,
    ),
    "lampa": OfficialGitHubApp(
        key="lampa",
        display_name="Lampa",
        repo="lampa-app/LAMPA",
        package_id="top.rootu.lampa",
        abi_aware=False,
    ),
    "torrserve": OfficialGitHubApp(
        key="torrserve",
        display_name="TorrServe Client",
        repo="YouROK/TorrServe",
        package_id="ru.yourok.torrserve",
        abi_aware=False,
    ),
    "leankey": OfficialGitHubApp(
        key="leankey",
        display_name="LeanKey Keyboard",
        repo="yuliskov/LeanKeyboard",
        package_id="org.liskovsoft.leankeykeyboard.pro",
        abi_aware=False,
    ),
}
