"""LAN discovery for Xiaomi TVs (HyperDLNA UPnP + ADB port 5555)."""

from __future__ import annotations

import concurrent.futures
import ipaddress
import re
import socket
import urllib.request
from dataclasses import dataclass

UPNP_PORT = 49152
ADB_PORT = 5555
MIN_PREFIX_LEN = 20  # Cap at /20 (4094 hosts) to prevent accidental huge scans / OOM


@dataclass(frozen=True)
class DiscoveredTV:
    ip: str
    friendly_name: str
    manufacturer: str
    model: str
    server_header: str
    adb_open: bool
    upnp_open: bool


def detect_local_subnets() -> list[str]:
    """Detect the primary local /24 subnet from the active outbound interface."""
    subnets: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        local_ip = sock.getsockname()[0]
        sock.close()
        net = ipaddress.ip_network(f"{local_ip}/24", strict=False)
        subnets.append(str(net))
    except OSError:
        pass
    return subnets


def _check_tcp(ip: str, port: int, timeout: float = 0.25) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex((ip, port)) == 0
    finally:
        sock.close()


def parse_upnp_description(xml_text: str, server_header: str = "") -> tuple[str, str, str]:
    """Extract (friendly_name, manufacturer, model) from UPnP description.xml."""

    def _tag(name: str) -> str:
        match = re.search(rf"<{name}>([^<]+)</{name}>", xml_text)
        return match.group(1).strip() if match else ""

    friendly = _tag("friendlyName")
    manufacturer = _tag("manufacturer")
    model = _tag("modelName")
    return friendly, manufacturer, model


def fetch_upnp_info(ip: str, timeout: float = 1.5) -> tuple[str, str, str, str]:
    """Query Xiaomi HyperDLNA UPnP XML on port 49152."""
    url = f"http://{ip}:{UPNP_PORT}/description.xml"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "xiaomi-tv-toolkit/0.1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            server_hdr = resp.headers.get("Server", "")
            body = resp.read(8192).decode("utf-8", errors="ignore")
        friendly, manufacturer, model = parse_upnp_description(body, server_hdr)
        return friendly, manufacturer, model, server_hdr
    except Exception:
        return "", "", "", ""


def _probe_host(ip: str, timeout: float) -> DiscoveredTV | None:
    adb_open = _check_tcp(ip, ADB_PORT, timeout=timeout)
    upnp_open = _check_tcp(ip, UPNP_PORT, timeout=timeout)
    if not adb_open and not upnp_open:
        return None

    friendly, manufacturer, model, server_hdr = ("", "", "", "")
    if upnp_open:
        friendly, manufacturer, model, server_hdr = fetch_upnp_info(ip)

    combined = f"{friendly} {manufacturer} {model} {server_hdr}".lower()
    is_tv_like = (
        adb_open
        or "xiaomi" in combined
        or "mitv" in combined
        or "android" in combined
        or "hyperdlna" in combined
        or "tv" in combined
    )
    if not is_tv_like:
        return None

    return DiscoveredTV(
        ip=ip,
        friendly_name=friendly or "Android TV",
        manufacturer=manufacturer or "Unknown",
        model=model or "Unknown",
        server_header=server_hdr,
        adb_open=adb_open,
        upnp_open=upnp_open,
    )


def scan_subnet(subnet: str, timeout: float = 0.25, workers: int = 80) -> list[DiscoveredTV]:
    """Scan an IPv4 CIDR subnet (between /20 and /32) for Xiaomi / Android TVs."""
    net = ipaddress.ip_network(subnet, strict=False)
    if not isinstance(net, ipaddress.IPv4Network):
        raise ValueError(f"Only IPv4 subnets are supported (got {subnet})")
    if net.prefixlen < MIN_PREFIX_LEN:
        raise ValueError(f"Subnet {subnet} is too large; use /{MIN_PREFIX_LEN} or smaller (e.g. /24)")

    hosts = [str(h) for h in net.hosts()] or [str(net.network_address)]
    found: list[DiscoveredTV] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(hosts))) as pool:
        for item in pool.map(lambda ip: _probe_host(ip, timeout), hosts):
            if item is not None:
                found.append(item)
    found.sort(key=lambda tv: tuple(int(x) for x in tv.ip.split(".")))
    return found
