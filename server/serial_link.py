"""Serial connection to the barn controller with reconnect and safe auto-detection.

Ports are opened with DTR and RTS released. That avoids resetting the Uno on every
reconnect, and, more importantly, it never holds an ESP32-CAM (also a CH340 USB
adapter, commonly on a neighbouring COM port) in reset while probing for the Uno.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import serial
from serial.tools import list_ports

from .protocol import LineDecoder, ProtocolError

log = logging.getLogger("smartcure.serial")

PROBE_SECONDS = 4.0
RETRY_MIN, RETRY_MAX = 2.0, 10.0


def open_port(url: str, baud: int, timeout: float = 1.0) -> serial.SerialBase:
    s = serial.serial_for_url(url, do_not_open=True, baudrate=baud, timeout=timeout, write_timeout=2)
    s.dtr = False
    s.rts = False
    s.open()
    return s


def usb_ports() -> list[str]:
    """Wired serial ports, skipping Bluetooth links (opening those can hang)."""
    return [p.device for p in list_ports.comports() if not (p.hwid or "").upper().startswith("BTHENUM")]


def port_present(name: str) -> bool:
    return any(p.device.upper() == name.upper() for p in list_ports.comports())


def probe(port: str, baud: int, seconds: float = PROBE_SECONDS) -> str | None:
    """Listen passively; return 'smartcure', 'legacy', 'busy' (held by another program) or None."""
    decoder = LineDecoder()
    try:
        s = open_port(port, baud, timeout=0.3)
    except (serial.SerialException, OSError) as e:
        return "busy" if "denied" in str(e).lower() or "busy" in str(e).lower() else None
    try:
        end = time.time() + seconds
        buf = b""
        while time.time() < end:
            buf += s.read(256)
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                line = raw.decode("ascii", "replace").strip()
                try:
                    msg = decoder.decode(line)
                except ProtocolError:
                    continue
                if msg:
                    return "legacy" if msg.get("legacy") else "smartcure"
                if line.startswith(("Temperature:", "MQ-2 Analog:")):
                    return "legacy"
        return None
    finally:
        s.close()


class SerialLink(threading.Thread):
    """Reads messages forever, reconnecting as needed. Callbacks run on this thread."""

    def __init__(self, port: str, baud: int, *, auto_detect: bool,
                 on_message: Callable[[dict], None], on_state: Callable[[dict], None]) -> None:
        super().__init__(name="serial-link", daemon=True)
        self.configured = port
        self.baud = baud
        self.auto_detect = auto_detect
        self.on_message = on_message
        self.on_state = on_state
        self.port: str | None = None
        self.state = "starting"
        self.error: str | None = None
        self.lines_ok = 0
        self.lines_bad = 0
        self._serial: serial.SerialBase | None = None
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._acks: dict[str, tuple[threading.Event, list]] = {}
        self._not_ours: dict[str, float] = {}

    # ---------- public ----------

    def stop(self) -> None:
        self._stop.set()
        self._set_state("stopped")
        s = self._serial
        if s:
            try:
                s.close()
            except Exception:
                pass

    def status(self) -> dict:
        return {"state": self.state, "port": self.port, "configured_port": self.configured,
                "error": self.error, "lines_ok": self.lines_ok, "lines_bad": self.lines_bad}

    def request(self, command: str, timeout: float = 3.0) -> dict:
        """Send a command line and wait for the firmware's ack."""
        name = command.split()[0].upper()
        s = self._serial
        if not s or self.state != "connected":
            return {"ok": False, "error": "Controller is not connected"}
        event, box = threading.Event(), []
        self._acks[name] = (event, box)
        try:
            with self._write_lock:
                s.write((command.strip() + "\n").encode("ascii"))
                s.flush()
        except (serial.SerialException, OSError) as e:
            self._acks.pop(name, None)
            return {"ok": False, "error": f"Write failed: {e}"}
        if not event.wait(timeout):
            self._acks.pop(name, None)
            return {"ok": False, "error": "No reply from the controller (old firmware cannot take commands)"}
        ack = box[0]
        return {"ok": bool(ack.get("ok")), "error": ack.get("err"), "ack": ack}

    # ---------- thread ----------

    def _set_state(self, state: str, error: str | None = None) -> None:
        if state != self.state or error != self.error:
            self.state, self.error = state, error
            self.on_state(self.status())

    def _choose_port(self) -> str | None:
        cfg = self.configured
        auto = cfg.lower() == "auto"
        if "://" in cfg:                       # emulator or network serial URL
            return cfg
        if not auto and port_present(cfg):
            return cfg
        missing = "The controller" if auto else cfg
        if not auto and not self.auto_detect:
            self._set_state("waiting", f"{missing} is not connected")
            return None
        now = time.time()
        for port in usb_ports():
            if self._not_ours.get(port, 0) > now:
                continue
            self._set_state("searching", f"{missing} is not connected; checking {port}")
            kind = probe(port, self.baud)
            if kind in ("smartcure", "legacy"):
                log.info("Found barn controller (%s firmware) on %s", kind, port)
                return port
            self._not_ours[port] = now + 60    # don't re-probe someone else's device every few seconds
        self._set_state("waiting", f"{missing} is not connected")
        return None

    def run(self) -> None:
        delay = RETRY_MIN
        while not self._stop.is_set():
            port = self._choose_port()
            if port is None:
                self._stop.wait(delay)
                delay = min(RETRY_MAX, delay * 1.5)
                continue
            try:
                self._serial = open_port(port, self.baud)
            except (serial.SerialException, OSError) as e:
                msg = str(e)
                if "PermissionError" in msg or "Access is denied" in msg:
                    msg = f"{port} is in use by another program (close the Arduino serial monitor)"
                self._set_state("error", msg)
                self._stop.wait(delay)
                delay = min(RETRY_MAX, delay * 1.5)
                continue
            self.port = port
            delay = RETRY_MIN
            self._set_state("connected")
            log.info("Connected to %s", port)
            try:
                self._read_loop(self._serial)
            except Exception as e:   # unplugged cable, driver error, or closed during stop()
                if not self._stop.is_set():
                    log.warning("Serial link lost: %s: %s", type(e).__name__, e)
                    self._set_state("disconnected", f"Lost connection to {port}")
            finally:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None
            if self._stop.is_set():
                break
            if self.state == "connected":
                self._set_state("disconnected", f"Lost connection to {port}")
            self._stop.wait(RETRY_MIN)

    def _read_loop(self, s: serial.SerialBase) -> None:
        decoder = LineDecoder()
        buf = b""
        while not self._stop.is_set():
            chunk = s.read(256)
            if not chunk:
                if not s.is_open:
                    return
                continue
            buf += chunk
            if len(buf) > 4096:          # garbage without newlines: drop it
                buf = buf[-512:]
                self.lines_bad += 1
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                line = raw.decode("ascii", "replace").strip()
                if not line:
                    continue
                try:
                    msg = decoder.decode(line)
                except ProtocolError as e:
                    self.lines_bad += 1
                    log.warning("Discarded corrupted line (%s): %.80s", e, line)
                    continue
                if msg is None:
                    continue
                self.lines_ok += 1
                if msg["type"] == "ack":
                    waiter = self._acks.pop(str(msg.get("cmd", "")).upper(), None)
                    if waiter:
                        waiter[1].append(msg)
                        waiter[0].set()
                try:
                    self.on_message(msg)
                except Exception:
                    log.exception("Handler failed for %s", msg.get("type"))
