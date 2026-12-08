"""Decode lines from the barn controller.

Two formats are accepted:
* SmartCure firmware (firmware/smartcure-uno): a JSON object followed by "*HH",
  the CRC-8 (polynomial 0x07, init 0) of every character before the '*' as two hex
  digits. Unlike an XOR checksum it also catches swapped characters.
* The original test sketch (firmware/uno-sensors-test.ino) text blocks, so a board
  that has not been re-flashed still feeds the dashboard.
"""

from __future__ import annotations

import json
import re

LEGACY_FIRMWARE = "uno-sensors-test"
LEGACY_THRESHOLD = 400
LEGACY_INTERVAL_MS = 1000


class ProtocolError(ValueError):
    """A line that looks like a SmartCure message but is corrupted."""


def checksum(payload: str) -> int:
    """CRC-8/SMBUS, the same algorithm as emit() in the firmware."""
    crc = 0
    for ch in payload.encode("ascii", "replace"):
        crc ^= ch
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def frame(message: dict) -> str:
    """Encode a message the way the firmware does (used by the emulator and tests)."""
    payload = json.dumps(message, separators=(",", ":"))
    return f"{payload}*{checksum(payload):02X}"


def parse_framed(line: str) -> dict:
    star = line.rfind("*")
    if star < 0 or len(line) - star != 3:
        raise ProtocolError("missing checksum")
    payload, digits = line[:star], line[star + 1:]
    try:
        expected = int(digits, 16)
    except ValueError:
        raise ProtocolError("bad checksum digits") from None
    if checksum(payload) != expected:
        raise ProtocolError("checksum mismatch")
    try:
        msg = json.loads(payload)
    except json.JSONDecodeError as e:
        raise ProtocolError(f"bad JSON ({e.msg})") from None
    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
        raise ProtocolError("not a SmartCure message")
    return msg


_NUM = r"(-?\d+(?:\.\d+)?)"


class LegacyParser:
    """Rebuilds readings from the test sketch's blocks:

        Temperature: 30.70 C / Humidity: 31.00 % / MQ-2 Analog: 646 / MQ-2 Digital: 0
        WARNING: GAS SENSOR THRESHOLD EXCEEDED! / BUZZER: ON
    """

    PATTERNS = {
        "t": re.compile(r"^Temperature:\s*" + _NUM),
        "h": re.compile(r"^Humidity:\s*" + _NUM),
        "gas": re.compile(r"^MQ-2 Analog:\s*(\d+)"),
        "gd": re.compile(r"^MQ-2 Digital:\s*(\d+)"),
    }

    def __init__(self) -> None:
        self.block: dict = {}

    def feed(self, line: str) -> dict | None:
        if line.startswith("DHT11 + MQ-2"):
            self.block = {}
            return {"type": "hello", "fw": LEGACY_FIRMWARE, "board": "uno", "legacy": True,
                    "threshold": LEGACY_THRESHOLD, "interval": LEGACY_INTERVAL_MS, "water": 0}
        if line.startswith("----"):
            self.block = {}
            return None
        if line.startswith("DHT11 reading failed"):
            self.block.update(t=None, h=None, dht=0)
            return None
        for key, rx in self.PATTERNS.items():
            m = rx.match(line)
            if m:
                self.block[key] = float(m.group(1)) if key in ("t", "h") else int(m.group(1))
                if key in ("t", "h"):
                    self.block.setdefault("dht", 1)
                return None
        if line.startswith("BUZZER:"):
            on = line.split(":", 1)[1].strip().upper() == "ON"
            block, self.block = self.block, {}
            if "gas" not in block:
                return None
            block.setdefault("t", None)
            block.setdefault("h", None)
            block.setdefault("dht", 0 if block["t"] is None else 1)
            # In the test sketch the buzzer is exactly the alarm state.
            return {"type": "reading", "legacy": True, "alarm": int(on), "buz": int(on),
                    "thr": LEGACY_THRESHOLD, **block}
        return None


class LineDecoder:
    """Turns raw serial lines into messages. Unrecognised lines return None."""

    def __init__(self) -> None:
        self.legacy = LegacyParser()

    def decode(self, line: str) -> dict | None:
        line = line.strip()
        if not line:
            return None
        if line.startswith("{"):
            return parse_framed(line)
        return self.legacy.feed(line)
