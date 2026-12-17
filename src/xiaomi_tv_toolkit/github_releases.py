"""Fetch and verify official open-source APKs directly from GitHub Releases (no API rate limit)."""

from __future__ import annotations

import re
import shutil
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .profiles import OfficialGitHubApp

_ABI_TOKENS = ("arm64-v8a", "arm64", "armeabi-v7a", "armv7", "x86_64", "x86", "universal")


@dataclass(frozen=True)
class ReleaseAsset:
    tag: str
    filename: str
    url: str


def _has_abi_marker(url: str) -> bool:
    name = url.rsplit("/", 1)[-1].lower()
    return any(tok in name for tok in _ABI_TOKENS)


def select_apk_for_abi(apk_urls: list[str], cpu_abi: str, abi_aware: bool = True) -> str | None:
    """Pick the best compatible release APK URL for the TV CPU ABI (never picks arm64/x86 on 32-bit ARM)."""
    if not apk_urls:
        return None

    # Always filter out debug builds unless nothing else exists
    release_urls = [u for u in apk_urls if "debug" not in u.rsplit("/", 1)[-1].lower()]
    candidates = release_urls or apk_urls

    # If any asset has an ABI marker, ALWAYS perform ABI-safe selection regardless of abi_aware
    any_abi_marked = any(_has_abi_marker(u) for u in candidates)
    if not any_abi_marked:
        return candidates[0]

    abi = cpu_abi.lower().strip()
    if "arm64" in abi:
        preferences = ["arm64-v8a", "arm64", "universal", "armeabi-v7a", "armv7"]
        forbidden: tuple[str, ...] = ("x86_64", "x86")
    elif "armeabi" in abi or "armv7" in abi:
        preferences = ["armeabi-v7a", "armv7", "universal"]
        forbidden = ("arm64-v8a", "arm64", "x86_64", "x86")
    else:
        preferences = ["universal", "arm64-v8a", "armeabi-v7a"]
        forbidden = ()

    for token in preferences:
        for url in candidates:
            name = url.rsplit("/", 1)[-1].lower()
            if token in name:
                return url

    # Fall back only to unmarked (universal) APKs; never return an incompatible ABI
    for url in candidates:
        name = url.rsplit("/", 1)[-1].lower()
        if not any(bad in name for bad in forbidden):
            return url
    return None


def resolve_latest_github_apk(app: OfficialGitHubApp, cpu_abi: str, timeout: int = 15) -> ReleaseAsset | None:
    """Resolve the latest release APK URL via GitHub web endpoints (avoids 60/hr unauthenticated API limit)."""
    headers = {"User-Agent": "xiaomi-tv-toolkit/0.1"}
    latest_req = urllib.request.Request(f"https://github.com/{app.repo}/releases/latest", headers=headers)
    with urllib.request.urlopen(latest_req, timeout=timeout) as resp:
        final_url = resp.geturl()

    # Must resolve to an actual /releases/tag/<tag> page (handles renamed repos transparently)
    m_repo = re.match(r"https?://github\.com/([^/]+/[^/]+)/releases/tag/([^/?#]+)", final_url)
    if not m_repo:
        return None
    canonical_repo, tag = m_repo.group(1), m_repo.group(2)

    assets_url = f"https://github.com/{canonical_repo}/releases/expanded_assets/{tag}"
    assets_req = urllib.request.Request(assets_url, headers=headers)
    with urllib.request.urlopen(assets_req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    pattern = rf'href="(/{re.escape(canonical_repo)}/releases/download/[^"]+\.apk)"'
    matches = re.findall(pattern, html, re.IGNORECASE)
    urls = list(dict.fromkeys(f"https://github.com{m}" for m in matches))
    chosen = select_apk_for_abi(urls, cpu_abi=cpu_abi, abi_aware=app.abi_aware)
    if not chosen:
        return None
    return ReleaseAsset(tag=tag, filename=chosen.rsplit("/", 1)[-1], url=chosen)


def is_valid_apk(path: Path) -> bool:
    """Verify the downloaded file is a complete ZIP/APK archive containing AndroidManifest.xml."""
    if not path.is_file() or path.stat().st_size < 50_000:
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return "AndroidManifest.xml" in zf.namelist()
    except zipfile.BadZipFile:
        return False


def _safe_filename(tag: str, filename: str) -> str:
    raw = f"{tag}_{filename}"
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", raw).lstrip(".")
    if not cleaned.lower().endswith(".apk"):
        cleaned += ".apk"
    return cleaned


def download_apk(asset: ReleaseAsset, cache_dir: Path, timeout: int = 90) -> Path:
    """Download an APK asset into cache_dir safely and validate archive integrity."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_filename(asset.tag, asset.filename)
    target = (cache_dir / safe_name).resolve()
    if not target.is_relative_to(cache_dir.resolve()):
        raise ValueError(f"Unsafe target path for APK: {safe_name}")

    if is_valid_apk(target):
        return target

    tmp = target.with_suffix(".apk.part")
    try:
        req = urllib.request.Request(asset.url, headers={"User-Agent": "xiaomi-tv-toolkit/0.1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out)

        if not is_valid_apk(tmp):
            raise ValueError(f"Downloaded file failed APK integrity check: {asset.url}")

        tmp.replace(target)
        return target
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
