"""SmartCure launcher: one-time setup, then run the whole system.

Called by start.bat. Standard library only until setup has made sure pyserial exists.

    python scripts/smartcure.py                 setup if needed, then launch
    python scripts/smartcure.py --setup         force setup again, then launch
    python scripts/smartcure.py --check         run setup checks only, do not launch
    python scripts/smartcure.py --flash         compile and upload the Uno firmware, then launch
    python scripts/smartcure.py --emulator      run with the built-in controller emulator (no hardware)
    python scripts/smartcure.py --settings      pick the serial port and camera now, then launch
    python scripts/smartcure.py --serial COM5 --camera 192.168.137.201 --port 8080 --no-browser
    python scripts/smartcure.py --local         serve the dashboard to this computer only

Settings precedence for the port and camera: command-line flag > the start-up menu's
remembered choice > start.bat setting (environment) > config/smartcure.ini. The choice is
dropped as soon as start.bat or the config file changes the default it replaced.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

# Bump when setup gains new steps so existing installs re-run it once.
SETUP_VERSION = 3
APP_ID = "smartcure"
MIN_PYTHON = (3, 8)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WEB = ROOT / "web"
STATE_DIR = ROOT / ".smartcure"
MARKER = STATE_DIR / "setup.json"
CHOICES = STATE_DIR / "choices.json"
CONFIG = ROOT / "config" / "smartcure.ini"
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "smartcure.log"
FIRMWARE_DIR = ROOT / "firmware" / "smartcure-uno"
FQBN = "arduino:avr:uno"
ARDUINO_LIBS = ["DHT sensor library", "Adafruit Unified Sensor"]
EMULATOR_PORT = 7010

REQUIRED_FILES = [
    "web/index.html", "web/assets/js/app.js", "web/assets/js/views/live.js",
    "server/gateway.py", "server/api.py", "server/serial_link.py", "server/db.py",
    "firmware/smartcure-uno/smartcure-uno.ino",
]


class SetupError(Exception):
    """A problem the user must fix; the message says how."""


# ---------- output ----------

def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(n: int, total: int, msg: str) -> None:
    say(f"  [{n}/{total}] {msg}")


def ok(msg: str) -> None:
    say(f"        OK  {msg}")


def warn(msg: str) -> None:
    say(f"      WARN  {msg}")


def info(msg: str) -> None:
    say(f"            {msg}")


# ---------- settings ----------

def env_settings() -> dict:
    return {"serial_port": os.environ.get("SMARTCURE_SERIAL_PORT", "").strip(),
            "camera_url": os.environ.get("SMARTCURE_CAMERA", "").strip()}


def overrides(args) -> dict:
    """start.bat (or the start-up menu) passes settings through the environment; flags win."""
    env = env_settings()
    if args.serial:
        env["serial_port"] = args.serial
    if args.camera is not None:
        env["camera_url"] = args.camera.strip() or "off"   # --camera "" disables the camera
    if args.port:
        env["port"] = args.port
    network = os.environ.get("SMARTCURE_NETWORK", "").strip().lower()
    if network not in ("", "on", "off"):
        raise SetupError(f"NETWORK={network} in start.bat must be on or off.")
    if args.local or network == "off":
        env["host"] = "127.0.0.1"
    elif network == "on":
        env["host"] = "0.0.0.0"
    if args.emulator:
        env["serial_port"] = f"socket://127.0.0.1:{EMULATOR_PORT}"
        # Emulated readings must never mix with the real barn's records.
        env["database"] = ROOT / "data" / "emulator.db"
    return {k: v for k, v in env.items() if v not in (None, "")}


def load_config(args):
    from server import config
    try:
        return config.load(CONFIG, overrides(args))
    except config.ConfigError as e:
        raise SetupError(str(e)) from None


# ---------- start-up menu: serial port and camera ----------

def default_settings():
    """Port and camera from start.bat (or the config file where its lines are empty)."""
    from server import config
    try:
        cfg = config.load(CONFIG, {k: v for k, v in env_settings().items() if v})
    except config.ConfigError as e:
        raise SetupError(str(e)) from None
    return {"serial_port": cfg.serial_port, "camera_url": cfg.camera_url or "off"}, cfg


def saved_choice(defaults: dict) -> dict:
    """The menu's remembered choice, dropped once start.bat or the config file changes a default."""
    try:
        data = json.loads(CHOICES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("defaults") != defaults:
        CHOICES.unlink(missing_ok=True)
        return {}
    return {k: data[k] for k in defaults if data.get(k)}


def save_choice(choice: dict, defaults: dict) -> None:
    changed = {k: v for k, v in choice.items() if v != defaults[k]}
    if not changed:
        CHOICES.unlink(missing_ok=True)   # back on the defaults: nothing to remember
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CHOICES.write_text(json.dumps({**changed, "defaults": defaults,
                                   "saved_at": dt.datetime.now().isoformat(timespec="seconds")}, indent=2),
                       encoding="utf-8")


def camera_label(url: str) -> str:
    """http://192.168.137.201:81/stream -> 192.168.137.201, the form people type."""
    if url == "off":
        return "off"
    u = urlsplit(url)
    return u.hostname if (u.scheme, u.port, u.path, u.query) == ("http", 81, "/stream", "") else url


def menu_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("SMARTCURE_MENU_SECONDS", "5")))
    except ValueError:
        return 5.0


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def tags(value: str, current: str, default: str) -> str:
    t = [name for name, v in (("current", current), ("default", default)) if value.lower() == v.lower()]
    return f"  ({', '.join(t)})" if t else ""


def choose_settings(args) -> None:
    """Apply the remembered port/camera choice and, at a console, offer to change it.

    The result goes into the environment, where overrides() reads it like start.bat's settings.
    """
    defaults, cfg = default_settings()
    choice = {**defaults, **saved_choice(defaults)}
    explicit = args.serial or args.camera is not None or args.emulator
    at_console = sys.stdin.isatty() and sys.stdout.isatty()
    if args.settings and not at_console:
        warn("--settings needs a console window; using the current settings.")
    elif not explicit and at_console and not already_running(args.port or cfg.port):
        if args.settings or countdown(choice, defaults, menu_seconds()):
            choice = change_settings(choice, defaults)
            save_choice(choice, defaults)
            if choice == defaults:
                say(f"  Using the defaults: {choice['serial_port']}, camera {camera_label(choice['camera_url'])}.\n")
            else:
                say(f"  Saved. SmartCure now starts with {choice['serial_port']}, camera "
                    f"{camera_label(choice['camera_url'])}. Press C at start-up to change them again.\n")
    os.environ["SMARTCURE_SERIAL_PORT"] = choice["serial_port"]
    os.environ["SMARTCURE_CAMERA"] = choice["camera_url"]


def show_settings(choice: dict, defaults: dict) -> None:
    from server.discover import camera_at
    from server.serial_link import port_present
    port, cam = choice["serial_port"], choice["camera_url"]
    if "://" in port or port.lower() == "auto":
        port_state = ""
    else:
        port_state = "plugged in" if port_present(port) else "not plugged in"
    cam_state = "" if cam == "off" else "answering" if camera_at(urlsplit(cam).hostname) else "not answering"
    origin = {k: "default" if choice[k] == defaults[k] else "your choice" for k in choice}
    say("  Settings\n  --------")
    say(f"  Controller  {port:<17}{port_state:<16}{origin['serial_port']}")
    say(f"  Camera      {camera_label(cam):<17}{cam_state:<16}{origin['camera_url']}")
    say("")


def countdown(choice: dict, defaults: dict, seconds: float) -> bool:
    """Show the settings for `seconds`; True if the user pressed C to change them."""
    if seconds <= 0:
        return False
    try:
        import msvcrt
    except ImportError:   # not Windows: no timed key press; --settings still works
        return False
    show_settings(choice, defaults)
    end = time.monotonic() + seconds
    shown = None
    try:
        while (left := end - time.monotonic()) > 0:
            if math.ceil(left) != shown:
                shown = math.ceil(left)
                print(f"\r  Press C to change them, or Enter to start now. Starting in {shown} s ",
                      end="", flush=True)
            while msvcrt.kbhit():
                key = msvcrt.getwch()
                if key in ("\x00", "\xe0"):   # arrow and function keys arrive as two characters
                    msvcrt.getwch()
                elif key.lower() == "c":
                    return True
                elif key in ("\r", "\n", " "):
                    return False
            time.sleep(0.05)
        return False
    finally:
        print("\r" + " " * 76 + "\r", end="", flush=True)


def change_settings(choice: dict, defaults: dict) -> dict:
    say("  Change settings (Enter keeps the current one)\n  ---------------------------------------------")
    return {"serial_port": pick_port(choice["serial_port"], defaults["serial_port"]),
            "camera_url": pick_camera(choice["camera_url"], defaults["camera_url"])}


def pick_port(current: str, default: str) -> str:
    from server.discover import serial_ports
    say("\n  Controller port: listening on the serial ports (about 4 s)...")
    ports = serial_ports()
    options = [(p.device, p.description, p.note) for p in ports if not p.bluetooth]
    listed = {p.device.upper() for p in ports}
    for extra in dict.fromkeys((current, default)):
        if extra.upper() not in listed and "://" not in extra and extra.lower() != "auto":
            options.append((extra, "", "not plugged in"))
            listed.add(extra.upper())
    options.append(("auto", "", "search the USB ports for the controller each start"))
    for i, (dev, desc, note) in enumerate(options, 1):
        say(f"    {i}  {dev:<7}{desc[:20]:<21}{note}{tags(dev, current, default)}")
    bluetooth = [p.device for p in ports if p.bluetooth]
    if bluetooth:
        say(f"       Bluetooth links ({', '.join(bluetooth)}) are not listed.")
    while True:
        ans = ask(f"  Pick 1-{len(options)}, or type a port such as COM5 (Enter keeps {current}): ")
        if not ans:
            return current
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return options[int(ans) - 1][0]
        if re.fullmatch(r"(?i)com\d+", ans):
            return ans.upper()
        if ans.lower() == "auto":
            return "auto"
        say(f"    '{ans}' is not one of the choices.")


def pick_camera(current: str, default: str) -> str:
    """List the cameras on this PC's networks; returns a stream URL or 'off'."""
    from server import config
    from server.discover import HOTSPOT_PREFIX, arp_neighbours, camera_at, find_cameras, local_networks
    nets = local_networks()
    where = ", ".join(str(n.network_address).rsplit(".", 1)[0] + ".x" for n in nets) or "this PC's networks"
    known = [u for u in dict.fromkeys((current, default)) if u != "off"]
    sweep = False
    while True:
        say(f"\n  Camera: looking for ESP32-CAMs on {where} (a few seconds)...")
        neighbours = [ip for ip in arp_neighbours() if any(ipaddress.ip_address(ip) in n for n in nets)]
        cameras = find_cameras(nets, also=[urlsplit(u).hostname for u in known] + neighbours, sweep=sweep)
        options = [(config.camera_stream_url(ip), "camera answering") for ip in cameras]
        for url in known:
            if url not in (o[0] for o in options):
                options.append((url, "not answering now"))
        for ip in neighbours:
            url = config.camera_stream_url(ip)
            if ip.startswith(HOTSPOT_PREFIX) and url not in (o[0] for o in options):
                options.append((url, "on the hotspot, not answering as a camera"))
        options.append(("off", "run without a camera"))
        for i, (url, note) in enumerate(options, 1):
            say(f"    {i}  {camera_label(url):<17}{note}{tags(url, current, default)}")
        if not cameras:
            say("       No camera answered. Check it is powered and joined to the hotspot or Wi-Fi.")
        if (choice := read_camera(options, current)) != "search":
            return choice
        sweep = True


def read_camera(options: list, current: str) -> str:
    from server import config
    from server.discover import camera_at
    while True:
        ans = ask(f"  Pick 1-{len(options)}, type the camera's IP address, or S to search the whole "
                  f"network (Enter keeps {camera_label(current)}): ")
        if not ans:
            return current
        if ans.lower() == "s":
            return "search"
        if ans.isdigit():
            if 1 <= int(ans) <= len(options):
                return options[int(ans) - 1][0]
            say(f"    '{ans}' is not one of the choices.")
            continue
        if ans.lower() in ("off", "none", "no"):
            return "off"
        host = ans.split("://")[-1].split("/")[0].split(":")[0]
        try:
            ipaddress.IPv4Address(host)
            url = config.camera_stream_url(ans)
        except (ValueError, config.ConfigError):
            say(f"    '{ans}' is not an IP address. Type it like 192.168.137.201.")
            continue
        if not camera_at(host, tries=2):
            say(f"    Nothing answers at {host} right now; SmartCure will keep trying it.")
        return url


# ---------- setup ----------

def setup_needed(force: bool) -> bool:
    if force:
        return True
    try:
        data = json.loads(MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return data.get("setup_version") != SETUP_VERSION


def pip_install(*packages: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *packages]
    if sys.prefix == sys.base_prefix:
        cmd.insert(4, "--user")
    result = subprocess.run(cmd, capture_output=True, text=True)
    import importlib
    import site
    importlib.invalidate_caches()
    if site.ENABLE_USER_SITE and site.getusersitepackages() not in sys.path:
        sys.path.append(site.getusersitepackages())
    return result


def ensure_pyserial() -> str:
    try:
        import serial  # noqa: F401
        return serial.__version__
    except ImportError:
        pass
    info("Installing pyserial (one time)...")
    result = pip_install("pyserial>=3.5")
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-3:]
        raise SetupError("Could not install pyserial, which talks to the Uno over USB.\n"
                         + "".join(f"          {line}\n" for line in tail)
                         + "        Connect to the internet once and run start.bat again,\n"
                         f"        or run: \"{sys.executable}\" -m pip install pyserial")
    import serial  # noqa: F401
    return serial.__version__


# Leaf colour from the camera (server/leaf.py). Optional: SmartCure runs without them.
VISION_PACKAGES = {"numpy": "numpy", "PIL": "pillow", "sklearn": "scikit-learn", "joblib": "joblib"}


def ensure_vision() -> None:
    import importlib.util
    missing = [pkg for mod, pkg in VISION_PACKAGES.items() if importlib.util.find_spec(mod) is None]
    if missing:
        info(f"Installing {', '.join(missing)} for leaf colour (one time; this can take a few minutes)...")
        result = pip_install(*missing)
        if result.returncode != 0:
            tail = (result.stderr or result.stdout).strip().splitlines()[-1:]
            warn(f"Could not install {', '.join(missing)}: {' '.join(tail)}")
    from server.leaf import available
    why = available()
    if why:
        warn(f"Leaf colour is off. {why}")
    else:
        import numpy
        import sklearn
        ok(f"numpy {numpy.__version__}, scikit-learn {sklearn.__version__} (leaf colour from the camera)")


def run_setup(args) -> None:
    say("\n  First-time setup\n  ----------------")
    total = 7

    step(1, total, "Checking Python")
    if sys.version_info < MIN_PYTHON:
        raise SetupError(f"Python {'.'.join(map(str, MIN_PYTHON))}+ is required; found {sys.version.split()[0]}.")
    ok(f"Python {sys.version.split()[0]}")

    step(2, total, "Checking project files")
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    if missing:
        raise SetupError("These project files are missing:\n" + "\n".join(f"          - {m}" for m in missing)
                         + "\n        Re-copy the project folder and try again.")
    ok(f"{len(REQUIRED_FILES)} core files present")

    step(3, total, "Checking Python packages")
    ok(f"pyserial {ensure_pyserial()}")
    ensure_vision()

    step(4, total, "Creating folders and configuration")
    from server import config
    for d in (STATE_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        added = config.ensure_file(CONFIG)
    except config.ConfigError as e:
        raise SetupError(str(e)) from None
    rel = CONFIG.relative_to(ROOT)
    if added and len(added) == len(config.SECTIONS):
        ok(f"Wrote {rel}")
    elif added:
        ok(f"Added {', '.join(added)} settings to {rel} (your other settings are kept)")
    else:
        ok(f"Kept existing {rel}")
    cfg = load_config(args)

    step(5, total, "Preparing the database")
    from server.db import Database
    try:
        db = Database(cfg.database)
        version = db.migrate()
        db.close()
    except Exception as e:
        raise SetupError(f"Could not create the database at {cfg.database} ({e}).") from None
    ok(f"{cfg.database.relative_to(ROOT)} (schema v{version})")

    step(6, total, "Checking the camera")
    check_camera(cfg)

    step(7, total, "Checking the barn controller")
    check_controller(cfg, allow_flash=True)

    MARKER.write_text(json.dumps({
        "setup_version": SETUP_VERSION,
        "completed_at": dt.datetime.now().isoformat(timespec="seconds"),
        "python": sys.executable,
    }, indent=2), encoding="utf-8")
    say("\n  Setup complete.\n")


def check_camera(cfg) -> None:
    from server.config import camera_control_url
    if not cfg.camera_url:
        warn("No camera set. Press C when start.bat starts to pick one, or set CAMERA in start.bat.")
        return
    try:
        with urllib.request.urlopen(camera_control_url(cfg.camera_url) + "/status", timeout=4) as r:
            r.read(64)
        ok(f"ESP32-CAM answering at {camera_control_url(cfg.camera_url)}")
    except Exception:
        warn(f"Camera at {cfg.camera_url} is not answering yet; the dashboard keeps retrying.")
        info("Check it is powered and on the same Wi-Fi/hotspot as this computer.")


def check_controller(cfg, allow_flash: bool) -> None:
    from server.serial_link import port_present, probe
    port = cfg.serial_port
    if "://" in port:
        ok(f"Using {port}")
        return
    if port.lower() != "auto" and not port_present(port):
        warn(f"{port} is not connected right now. The dashboard connects as soon as it is plugged in.")
        if cfg.auto_detect:
            info("Other USB serial ports are searched automatically.")
        return
    if port.lower() == "auto":
        ok("Port set to auto: the controller is found at launch")
        return
    kind = probe(port, cfg.baud, seconds=6)
    if kind == "smartcure":
        ok(f"SmartCure firmware running on {port}")
    elif kind == "busy":
        warn(f"{port} is in use by another program. Close the Arduino serial monitor or other SmartCure windows.")
    elif kind == "legacy":
        warn(f"{port} is running the original test sketch (readings work, remote control does not).")
        if allow_flash and find_arduino_cli():
            info("Installing the SmartCure firmware on it now...")
            flash(port)
        else:
            info("Run start.bat --flash to install the SmartCure firmware.")
    else:
        warn(f"Nothing recognisable is coming from {port}.")
        info("If this is the Uno, run start.bat --flash. If not, run start.bat --settings and pick its port.")


# ---------- firmware ----------

def find_arduino_cli() -> str | None:
    candidates = [shutil.which("arduino-cli")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA") and
                 os.path.join(os.environ["LOCALAPPDATA"], "Programs")):
        if base:
            candidates.append(os.path.join(base, "Arduino IDE", "resources", "app", "lib", "backend",
                                           "resources", "arduino-cli.exe"))
            candidates.append(os.path.join(base, "Arduino CLI", "arduino-cli.exe"))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def firmware_version() -> str:
    m = re.search(r'#define\s+FW_VERSION\s+"([^"]+)"', (FIRMWARE_DIR / "smartcure-uno.ino").read_text(encoding="utf-8"))
    return m.group(1) if m else "?"


def run_cli(cli: str, *args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout)


def flash(port: str) -> None:
    """Compile and upload firmware/smartcure-uno to the Uno, then confirm it talks."""
    from server.serial_link import port_present, probe
    cli = find_arduino_cli()
    if not cli:
        raise SetupError("arduino-cli was not found. Install the Arduino IDE 2 (it includes arduino-cli),\n"
                         "        or upload firmware/smartcure-uno/smartcure-uno.ino from the IDE yourself.")
    if "://" in port or port.lower() == "auto" or not port_present(port):
        raise SetupError(f"Cannot flash: {port} is not a connected serial port. Plug in the Uno, or pick its port with start.bat --settings.")

    info(f"arduino-cli: {cli}")
    cores = run_cli(cli, "core", "list").stdout
    if "arduino:avr" not in cores:
        info("Installing the Arduino AVR core (one time, needs internet)...")
        r = run_cli(cli, "core", "install", "arduino:avr")
        if r.returncode:
            raise SetupError(f"Could not install the Arduino AVR core:\n        {r.stderr.strip()[-300:]}")
    libs = run_cli(cli, "lib", "list").stdout
    for lib in ARDUINO_LIBS:
        if lib.lower() not in libs.lower():
            info(f"Installing the {lib} library (one time, needs internet)...")
            r = run_cli(cli, "lib", "install", lib)
            if r.returncode:
                raise SetupError(f"Could not install the Arduino library '{lib}':\n        {r.stderr.strip()[-300:]}")

    info(f"Compiling firmware {firmware_version()}...")
    build = STATE_DIR / "build"
    r = run_cli(cli, "compile", "--fqbn", FQBN, "--build-path", str(build), str(FIRMWARE_DIR))
    if r.returncode:
        raise SetupError("The firmware did not compile:\n" + "\n".join(
            f"          {line}" for line in (r.stderr or r.stdout).strip().splitlines()[-8:]))
    info(f"Uploading to {port} (the Uno resets; this takes about 10 seconds)...")
    r = run_cli(cli, "upload", "-p", port, "--fqbn", FQBN, "--input-dir", str(build), str(FIRMWARE_DIR), timeout=180)
    if r.returncode:
        detail = (r.stderr or r.stdout).strip().splitlines()[-4:]
        hint = ("Close the Arduino serial monitor and any running SmartCure window, then try again."
                if any("denied" in line.lower() or "busy" in line.lower() for line in detail)
                else "Check this port really is the Uno (not the ESP32-CAM) and that the cable carries data.")
        raise SetupError("Upload failed:\n" + "\n".join(f"          {line}" for line in detail) + f"\n        {hint}")
    kind = probe(port, 9600, seconds=8)
    if kind != "smartcure":
        raise SetupError(f"The upload finished, but no SmartCure data is coming from {port}. "
                         "Unplug the Uno, plug it back in and run start.bat again.")
    ok(f"SmartCure firmware {firmware_version()} installed and talking on {port}")


# ---------- launch ----------

def already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/__smartcure/health", timeout=1.5) as r:
            return json.load(r).get("app") == APP_ID
    except Exception:
        return False


def free_port(host: str, start: int) -> int:
    """First port from `start` that can be bound (checked before the gateway starts)."""
    import errno
    import socket
    for candidate in range(start, start + 20):
        s = socket.socket()
        try:
            s.bind((host, candidate))
            return candidate
        except OSError as e:
            if getattr(e, "winerror", None) in (10048, 10013) or e.errno in (errno.EADDRINUSE, errno.EACCES):
                continue
            raise SetupError(f"Could not start the web server on {host}:{candidate} ({e}).") from None
        finally:
            s.close()
    raise SetupError(f"Ports {start}-{start + 19} are all in use. Set another port in config/smartcure.ini.")


def lan_address() -> str | None:
    """The address of the adapter with the default route (the Wi-Fi or LAN one)."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def network_addresses() -> list[tuple[str, str]]:
    """This PC's private IPv4 addresses and who can open the dashboard on each."""
    from server.discover import own_addresses
    primary = lan_address()
    return label_addresses(own_addresses() | ({primary} if primary else set()), primary)


def label_addresses(addrs, primary: str | None) -> list[tuple[str, str]]:
    from server.discover import HOTSPOT_PREFIX
    found = []
    for a in addrs:
        ip = ipaddress.IPv4Address(a)
        if not ip.is_private or ip.is_loopback or ip.is_link_local:
            continue
        if a.startswith(HOTSPOT_PREFIX):
            found.append((1, a, "devices on this PC's hotspot"))
        elif a == primary:
            found.append((0, a, "phones and PCs on the same Wi-Fi"))
        else:
            found.append((2, a, "another network adapter"))
    return [(a, who) for _, a, who in sorted(found)]


def show_addresses(host: str, port: int, query: str) -> None:
    local = f"http://127.0.0.1:{port}/{query}"
    if host in ("127.0.0.1", "localhost"):
        say(f"  Dashboard   {local}")
        say("  Network     off, this computer only (NETWORK=on in start.bat opens it to phones)")
        return
    urls = [(local, "this computer")]
    if host == "0.0.0.0":
        urls += [(f"http://{ip}:{port}/{query}", who) for ip, who in network_addresses()]
    else:
        urls.append((f"http://{host}:{port}/{query}", "other devices"))
    width = max(len(u) for u, _ in urls) + 3
    for i, (u, who) in enumerate(urls):
        say(f"  {'Dashboard' if i == 0 else '':<12}{u:<{width}}{who}")
    if len(urls) == 1:
        say("              Not on a network yet: join Wi-Fi or turn on the hotspot, then use this PC's IP.")
    else:
        say("              Other devices: open one of these links. If one cannot connect, allow")
        say("              Python through Windows Firewall (Windows asks the first time).")


def configure_logging() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    from logging.handlers import RotatingFileHandler
    fh = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    # The console shows what an operator cares about: link, camera and alert changes.
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(logging.Formatter("  %(asctime)s  %(message)s", "%H:%M:%S"))
    ch.setLevel(logging.INFO)
    ch.addFilter(lambda r: r.name in ("smartcure.serial", "smartcure.gateway", "smartcure.camera")
                 or r.levelno >= logging.WARNING)
    root.addHandler(ch)


def start_emulator() -> None:
    from server import emulator
    srv = emulator.serve(EMULATOR_PORT, interval=2000, legacy=False, faults=False, water=False, quiet=True)
    threading.Thread(target=srv.serve_forever, name="emulator", daemon=True).start()
    say(f"  Emulator    socket://127.0.0.1:{EMULATOR_PORT} (simulated Uno, no hardware needed)")


def launch(cfg, open_browser: bool, emulate: bool) -> None:
    from server.api import make_server
    from server.gateway import Gateway

    query = f"?speed={cfg.speed:g}" if cfg.speed != 1 else ""
    if already_running(cfg.port):
        url = f"http://127.0.0.1:{cfg.port}/{query}"
        say(f"  SmartCure is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return

    configure_logging()
    port = free_port(cfg.host, cfg.port)
    if port != cfg.port:
        warn(f"Port {cfg.port} is busy; using {port} instead")

    if emulate:
        start_emulator()
    gw = Gateway(cfg)
    try:
        server = make_server(gw, WEB, cfg.host, port)
    except OSError as e:
        gw.stop()
        raise SetupError(f"Could not start the web server on {cfg.host}:{port} ({e}).") from None
    gw.start()

    url = f"http://127.0.0.1:{port}/{query}"
    say("  SmartCure is running\n  --------------------")
    show_addresses(cfg.host, port, query)
    say(f"  Controller  {cfg.serial_port} at {cfg.baud} baud")
    say(f"  Camera      {cfg.camera_url or 'off'}")
    say(f"  Database    {cfg.database.relative_to(ROOT)}")
    say(f"  Log         {LOG_FILE.relative_to(ROOT)}")
    say("\n  Keep this window open. Press Ctrl+C or close it to stop.\n")
    logging.getLogger("smartcure").info("Serving %s on %s:%s", WEB, cfg.host, port)

    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("\n  Stopping SmartCure...")
    finally:
        server.server_close()
        gw.stop()


def main() -> int:
    ap = argparse.ArgumentParser(description="Set up and launch SmartCure.")
    ap.add_argument("--setup", action="store_true", help="run setup again even if already done")
    ap.add_argument("--check", action="store_true", help="run setup checks only, then exit")
    ap.add_argument("--flash", action="store_true", help="compile and upload the Uno firmware, then launch")
    ap.add_argument("--settings", action="store_true", help="pick the serial port and camera, then launch")
    ap.add_argument("--emulator", action="store_true", help="use the built-in controller emulator instead of the Uno")
    ap.add_argument("--serial", help="serial port of the Uno, e.g. COM10 (or 'auto')")
    ap.add_argument("--camera", help="ESP32-CAM IP or stream URL; empty string to disable")
    ap.add_argument("--port", type=int, help="dashboard port")
    ap.add_argument("--local", action="store_true", help="serve the dashboard to this computer only")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = ap.parse_args()

    try:
        ensure_pyserial()             # the start-up menu lists serial ports
        choose_settings(args)
        if args.check or setup_needed(args.setup):
            run_setup(args)
        else:
            say("  Setup already complete. Launching...\n")
        cfg = load_config(args)
        if args.flash:
            say(f"  Flashing the SmartCure firmware to {cfg.serial_port}\n  ------------------------------------")
            flash(cfg.serial_port)
            say("")
        if args.check:
            return 0
        launch(cfg, cfg.open_browser and not args.no_browser, args.emulator)
        return 0
    except SetupError as e:
        say(f"\n  ERROR  {e}\n")
        return 1
    except KeyboardInterrupt:
        return 0
    except Exception as e:  # unexpected: show it plainly rather than a bare traceback
        logging.getLogger("smartcure").exception("Launcher crashed")
        say(f"\n  ERROR  Unexpected problem: {type(e).__name__}: {e}")
        say(f"         Details may be in {LOG_FILE.relative_to(ROOT)}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
