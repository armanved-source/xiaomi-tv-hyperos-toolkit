"""Thin, safe ADB wrapper with strict error checks, Zip-Slip protection, and dry-run support."""

from __future__ import annotations

import os
import platform
import re
import shutil
import stat
import subprocess
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DeviceInfo:
    target: str
    model: str
    device: str
    android_version: str
    build_id: str
    cpu_abi: str
    locale: str
    timezone: str
    home_activity: str
    private_dns_mode: str
    private_dns_specifier: str
    anim_scales: tuple[str, str, str]
    ram_total_mb: int
    ram_used_mb: int
    swap_used_mb: int


class ADBError(RuntimeError):
    """Raised when an ADB transport or device command fails."""


def find_adb(explicit_path: str | None = None) -> str | None:
    """Locate adb binary in explicit path, PATH, or common SDK locations."""
    if explicit_path:
        p = Path(explicit_path)
        return str(p) if p.is_file() else None

    from_path = shutil.which("adb")
    if from_path:
        return from_path

    candidates: list[Path] = [
        Path.home() / ".xiaomi-tv-toolkit" / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"),
    ]
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
        candidates.extend([Path("C:/platform-tools/adb.exe"), Path("C:/adb/adb.exe")])
    else:
        candidates.extend(
            [
                Path.home() / "Library" / "Android" / "sdk" / "platform-tools" / "adb",
                Path.home() / "Android" / "Sdk" / "platform-tools" / "adb",
            ]
        )

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    """Extract ZIP entries safely (prevents Zip Slip path traversal and symlinks)."""
    base_resolved = dest_dir.resolve()
    for info in zf.infolist():
        # Reject symlinks (POSIX mode 0120000 in external_attr)
        unix_mode = info.external_attr >> 16
        if stat.S_ISLNK(unix_mode):
            raise ADBError(f"Refusing to extract symlink from archive: {info.filename}")

        target = (dest_dir / info.filename).resolve()
        if not target.is_relative_to(base_resolved):
            raise ADBError(f"Refusing unsafe archive path outside destination: {info.filename}")

        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info, "r") as src, target.open("wb") as dst:
            shutil.copyfileobj(src, dst)

        if os.name != "nt" and unix_mode:
            target.chmod(unix_mode & 0o755)


def download_platform_tools(dest_dir: Path | None = None) -> Path:
    """Download official Google Android platform-tools into ~/.xiaomi-tv-toolkit/platform-tools."""
    sys_name = platform.system().lower()
    if sys_name == "windows":
        url = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
        exe_name = "adb.exe"
    elif sys_name == "darwin":
        url = "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip"
        exe_name = "adb"
    else:
        url = "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"
        exe_name = "adb"

    base = dest_dir or (Path.home() / ".xiaomi-tv-toolkit")
    base.mkdir(parents=True, exist_ok=True)
    zip_path = base / "platform-tools.zip"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "xiaomi-tv-toolkit/0.1"})
        with urllib.request.urlopen(req, timeout=90) as resp, zip_path.open("wb") as out:
            shutil.copyfileobj(resp, out)

        with zipfile.ZipFile(zip_path) as zf:
            _safe_extract_zip(zf, base)
    finally:
        zip_path.unlink(missing_ok=True)

    adb_bin = base / "platform-tools" / exe_name
    if os.name != "nt" and adb_bin.exists():
        adb_bin.chmod(0o755)
    return adb_bin


class ADBClient:
    """Executes ADB commands against a single networked Android TV target."""

    def __init__(self, target: str, adb_path: str | None = None, dry_run: bool = False) -> None:
        self.target = target if ":" in target else f"{target}:5555"
        self.adb_path = find_adb(adb_path)
        self.dry_run = dry_run
        if not self.adb_path:
            raise ADBError(
                "adb binary not found. Install Android Platform Tools or run `xiaomi-tv-toolkit install-adb`."
            )

    def _run(self, args: list[str], timeout: int = 30, check: bool = False) -> subprocess.CompletedProcess[str]:
        assert self.adb_path is not None
        proc = subprocess.run(
            [self.adb_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout,
        )
        if check and proc.returncode != 0:
            raise ADBError((proc.stderr or proc.stdout).strip() or f"adb failed with code {proc.returncode}")
        return proc

    def connect(self) -> str:
        """Connect to the TV over TCP/ADB (read-only handshake, even in dry-run) and return state."""
        self._run(["connect", self.target], timeout=15)
        devices = self._run(["devices"], timeout=10).stdout
        for line in devices.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] == self.target:
                return parts[1]
        return "offline"

    def shell_result(self, command: str, timeout: int = 25, mutate: bool = False) -> tuple[int, str, str]:
        """Run a shell command on the TV and return (returncode, stdout, stderr)."""
        if mutate and self.dry_run:
            return 0, f"[dry-run] adb -s {self.target} shell {command}", ""
        proc = self._run(["-s", self.target, "shell", command], timeout=timeout)
        stderr = proc.stderr.strip()
        if proc.returncode != 0 and any(
            err in stderr.lower() for err in ("device offline", "not found", "device unauthorized")
        ):
            raise ADBError(f"ADB transport error for {self.target}: {stderr}")
        return proc.returncode, proc.stdout.strip(), stderr

    def shell(self, command: str, timeout: int = 25, mutate: bool = False, check: bool = False) -> str:
        """Run a shell command and return stdout (raises ADBError on transport error or when check=True)."""
        rc, stdout, stderr = self.shell_result(command, timeout=timeout, mutate=mutate)
        if check and rc != 0:
            raise ADBError(stderr or stdout or f"shell command exited with {rc}: {command}")
        return stdout

    def install_apk(self, apk_path: Path, replace: bool = True, timeout: int = 120) -> tuple[bool, str]:
        """Install an APK via `adb install [-r]`. Never uninstalls existing data on signature mismatch."""
        if self.dry_run:
            return True, f"[dry-run] adb -s {self.target} install -r {apk_path}"
        args = ["-s", self.target, "install"]
        if replace:
            args.append("-r")
        args.append(str(apk_path))
        proc = self._run(args, timeout=timeout)
        output = (proc.stdout + " " + proc.stderr).strip().replace("\n", " | ")
        return proc.returncode == 0, output

    def forward(self, local_port: int, remote_port: int) -> None:
        if self.dry_run:
            return
        self._run(["-s", self.target, "forward", f"tcp:{local_port}", f"tcp:{remote_port}"], check=True)

    def remove_forward(self, local_port: int) -> None:
        if self.dry_run:
            return
        self._run(["-s", self.target, "forward", "--remove", f"tcp:{local_port}"], check=False)

    def list_packages(self, flag: str = "") -> set[str]:
        """Return package names for `pm list packages [flag]` (e.g. '-e', '-d', '-3')."""
        cmd = f"pm list packages {flag}".strip()
        out = self.shell(cmd, check=True)
        return {
            line.replace("package:", "").strip()
            for line in out.splitlines()
            if line.startswith("package:")
        }

    def get_device_info(self) -> DeviceInfo:
        props = {
            "model": self.shell("getprop ro.product.model"),
            "device": self.shell("getprop ro.product.device"),
            "android": self.shell("getprop ro.build.version.release"),
            "build": self.shell("getprop ro.build.display.id"),
            "abi": self.shell("getprop ro.product.cpu.abi"),
            "locale": self.shell("getprop persist.sys.locale"),
            "tz": self.shell("getprop persist.sys.timezone"),
        }
        home_raw = self.shell(
            "cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME"
        )
        home_lines = [line.strip() for line in home_raw.splitlines() if line.strip()]
        home_activity = home_lines[-1] if home_lines else "unknown"

        dns_mode = self.shell("settings get global private_dns_mode")
        dns_spec = self.shell("settings get global private_dns_specifier")
        anims = (
            self.shell("settings get global window_animation_scale"),
            self.shell("settings get global transition_animation_scale"),
            self.shell("settings get global animator_duration_scale"),
        )

        mem_raw = self.shell("free -m")
        ram_total, ram_used, swap_used = 0, 0, 0
        m_mem = re.search(r"Mem:\s+(\d+)\s+(\d+)", mem_raw)
        if m_mem:
            ram_total, ram_used = int(m_mem.group(1)), int(m_mem.group(2))
        m_swap = re.search(r"Swap:\s+\d+\s+(\d+)", mem_raw)
        if m_swap:
            swap_used = int(m_swap.group(1))

        return DeviceInfo(
            target=self.target,
            model=props["model"],
            device=props["device"],
            android_version=props["android"],
            build_id=props["build"],
            cpu_abi=props["abi"],
            locale=props["locale"],
            timezone=props["tz"],
            home_activity=home_activity,
            private_dns_mode=dns_mode,
            private_dns_specifier=dns_spec,
            anim_scales=anims,
            ram_total_mb=ram_total,
            ram_used_mb=ram_used,
            swap_used_mb=swap_used,
        )
