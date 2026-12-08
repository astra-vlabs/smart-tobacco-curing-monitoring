"""Find the barn controller's serial port and ESP32-CAMs on this PC's networks.

Used by the start-up settings menu. Nothing here keeps a port or socket open after it
returns, and serial ports are only listened to (DTR/RTS released, see serial_link).
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from serial.tools import list_ports

from .serial_link import probe

ARDUINO_VIDS = {0x2341, 0x2A03}
CH340_VID = 0x1A86
HOTSPOT_PREFIX = "192.168.137."  # Windows Mobile Hotspot always uses this /24

# Local addresses are reached directly, never through a system proxy.
_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class Port:
    device: str
    description: str
    note: str = ""
    bluetooth: bool = False
    vid: int | None = None


def _com_number(device: str) -> int:
    m = re.search(r"(\d+)$", device)
    return int(m.group(1)) if m else 0


def serial_ports(probe_seconds: float = 3.5) -> list[Port]:
    """Every serial port, wired ones listened to in parallel to see what is talking."""
    ports = []
    for p in list_ports.comports():
        desc = re.sub(r"\s*\(COM\d+\)$", "", p.description or "").strip() or "Serial port"
        ports.append(Port(p.device, desc, bluetooth=(p.hwid or "").upper().startswith("BTHENUM"), vid=p.vid))
    ports.sort(key=lambda p: (p.bluetooth, _com_number(p.device)))

    wired = [p for p in ports if not p.bluetooth]
    with ThreadPoolExecutor(max_workers=max(1, len(wired))) as ex:
        kinds = list(ex.map(lambda p: probe(p.device, 9600, seconds=probe_seconds), wired))
    for p, kind in zip(wired, kinds):
        p.note = _port_note(kind, p.vid)
    for p in ports:
        if p.bluetooth:
            p.note = "Bluetooth link"
    return ports


def _port_note(kind: str | None, vid: int | None) -> str:
    if kind == "smartcure":
        return "SmartCure controller"
    if kind == "legacy":
        return "Uno running the test sketch (start.bat --flash installs the firmware)"
    if kind == "busy":
        return "in use (a running SmartCure or the Arduino serial monitor)"
    if vid in ARDUINO_VIDS:
        return "Arduino, but no controller data yet"
    if vid == CH340_VID:
        return "no controller data (could be the ESP32-CAM's USB adapter)"
    return "no controller data"


# ---------- network ----------

def local_networks() -> list[ipaddress.IPv4Network]:
    """This PC's private IPv4 networks (as /24s), the Windows hotspot first."""
    addrs = set()
    try:
        addrs.update(ai[4][0] for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            addrs.add(s.getsockname()[0])
    except OSError:
        pass
    nets = set()
    for a in addrs:
        ip = ipaddress.IPv4Address(a)
        if ip.is_private and not ip.is_loopback and not ip.is_link_local:
            nets.add(ipaddress.IPv4Network(f"{a}/24", strict=False))
    return sorted(nets, key=lambda n: (not str(n).startswith(HOTSPOT_PREFIX), str(n)))


def own_addresses() -> set[str]:
    try:
        return {ai[4][0] for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return set()


def parse_arp(text: str) -> list[str]:
    """Unicast neighbours from `arp -a` output (any Windows language)."""
    found = []
    for line in text.splitlines():
        m = re.match(r"\s+(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F]{2}(?:-[0-9a-fA-F]{2}){5})\s", line)
        if not m:
            continue
        ip, mac = m.group(1), m.group(2).lower()
        if mac == "ff-ff-ff-ff-ff-ff" or mac.startswith("01-00-5e") or ip.endswith(".255"):
            continue
        found.append(ip)
    return found


def arp_neighbours() -> list[str]:
    try:
        out = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_arp(out)


def camera_at(host: str, timeout: float = 3.0, tries: int = 1) -> bool:
    """True if a CameraWebServer sketch answers /status on port 80 of `host`.

    A streaming ESP32-CAM on a weak signal can take 2-3 s to answer, hence the timeout.
    """
    for _ in range(tries):
        try:
            with _direct.open(f"http://{host}/status", timeout=timeout) as r:
                data = json.loads(r.read(8192))
            return isinstance(data, dict) and "framesize" in data
        except Exception:
            continue
    return False


def _port80_open(ip: str, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, 80), timeout=timeout):
            return True
    except OSError:
        return False


def find_cameras(networks: list[ipaddress.IPv4Network], also: list[str] = (),
                 sweep: bool = False, connect_timeout: float = 1.0) -> list[str]:
    """IPs where an ESP32-CAM answers.

    The hosts in `also` (current setting, ARP neighbours; the Windows hotspot lists all its
    clients there) are asked first, patiently. `networks` are swept only if none of them is
    a camera, or if `sweep` is set: a sweep floods the Wi-Fi radio, which the hotspot shares,
    with ARP requests and slows a camera that is streaming. A sweep takes about 2 s per /24.
    """
    mine = own_addresses()
    known = [h for h in dict.fromkeys(also) if h and h not in mine]
    with ThreadPoolExecutor(max_workers=128) as ex:
        found = [h for h, yes in zip(known, ex.map(lambda h: camera_at(h, tries=2), known)) if yes]
        if found and not sweep:
            return found
        hosts = [str(h) for n in networks for h in n.hosts() if str(h) not in mine and str(h) not in known]
        reachable = ex.map(lambda h: _port80_open(h, connect_timeout), hosts)
        open80 = [h for h, yes in zip(hosts, reachable) if yes]
        return found + [h for h, yes in zip(open80, ex.map(camera_at, open80)) if yes]
