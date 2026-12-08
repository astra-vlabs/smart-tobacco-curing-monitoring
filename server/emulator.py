"""Barn controller emulator: speaks the firmware's serial protocol over TCP so the
gateway, database and dashboard can be tested without the Uno.

    python -m server.emulator                 # firmware protocol on 127.0.0.1:7010
    python -m server.emulator --legacy        # the original test sketch's text output
    python -m server.emulator --faults --water --interval 500

Point the gateway at it with serial_port = socket://127.0.0.1:7010 (or start.bat --emulator).
It opens with the gas readings verified on the real hardware (646, 437, 281).
"""

from __future__ import annotations

import argparse
import math
import random
import socket
import socketserver
import time

from .protocol import frame

VERIFIED = [(30.7, 31.0, 646, 0), (30.7, 31.0, 437, 0), (30.7, 31.0, 281, 0)]
ALARM_RELEASE_MARGIN = 25   # same as the firmware
ALERT_HOLD_S = 30           # ALERT beeping stops this long after the last ALERT
FW_VERSION = "1.1.0"


class Device:
    """Mirrors the state machine in firmware/smartcure-uno/smartcure-uno.ino."""

    def __init__(self, interval_ms: int, faults: bool, water: bool, seed: int = 3) -> None:
        self.rng = random.Random(seed)
        self.interval = interval_ms
        self.threshold = 400
        self.faults = faults
        self.water = water
        self.start = time.monotonic()
        self.seq = 0
        self.mute_until = 0.0
        self.alarm = False
        self.alert_level = 0        # beeping asked for by the PC (ALERT)
        self.alert_until = 0.0
        self.dht_failures = 0
        self.gas = 80.0             # the real MQ-2 rests at 40-80 in clean air
        self.spike = 0
        self.level = 480.0

    def uptime_ms(self) -> int:
        return int((time.monotonic() - self.start) * 1000)

    def muted_s(self) -> int:
        left = self.mute_until - time.monotonic()
        return math.ceil(left) if left > 0 else 0

    def current_alert(self) -> int:
        if self.alert_level and time.monotonic() >= self.alert_until:
            self.alert_level = 0
        return self.alert_level

    def hello(self) -> dict:
        return {"type": "hello", "fw": f"{FW_VERSION}-emulator", "board": "uno", "proto": 1, "interval": self.interval,
                "threshold": self.threshold, "release": ALARM_RELEASE_MARGIN, "warmup": 60, "water": int(self.water),
                "alert": 1}

    def ack(self, cmd: str, ok: bool, err: str | None = None) -> dict:
        a = {"type": "ack", "cmd": cmd, "ok": int(ok)}
        if err:
            a["err"] = err
        a.update(threshold=self.threshold, interval=self.interval, mute=self.muted_s())
        return a

    def command(self, line: str) -> dict:
        parts = line.strip().upper().split()
        if not parts:
            return self.ack("UNKNOWN", False, "unknown command")
        cmd, arg = parts[0], (parts[1] if len(parts) > 1 else None)
        num = int(arg) if arg and arg.lstrip("-").isdigit() else None
        arg2 = parts[2] if len(parts) > 2 else None
        if cmd == "PING":
            return self.ack("PING", True)
        if cmd in ("STATUS", "HELLO"):
            return self.hello()
        if cmd == "MUTE":
            s = 300 if arg is None else num
            if s is None or not 1 <= s <= 1800:
                return self.ack("MUTE", False, "seconds must be 1-1800")
            self.mute_until = time.monotonic() + s
            return self.ack("MUTE", True)
        if cmd == "UNMUTE":
            self.mute_until = 0
            return self.ack("UNMUTE", True)
        if cmd == "BEEP":
            return self.ack("BEEP", True)
        if cmd == "ALERT":
            hold = ALERT_HOLD_S if arg2 is None else (int(arg2) if arg2.isdigit() else -1)
            if num is None or not 0 <= num <= 2:
                return self.ack("ALERT", False, "level must be 0-2")
            if not 1 <= hold <= 300:
                return self.ack("ALERT", False, "seconds must be 1-300")
            if num > self.current_alert():
                self.mute_until = 0                 # a more serious alert must be heard
            self.alert_level, self.alert_until = num, time.monotonic() + hold
            return self.ack("ALERT", True)
        if cmd == "THRESHOLD":
            if num is None or not 50 <= num <= 1023:
                return self.ack("THRESHOLD", False, "value must be 50-1023")
            self.threshold = num
            return self.ack("THRESHOLD", True)
        if cmd == "INTERVAL":
            if num is None or not 1000 <= num <= 60000:
                return self.ack("INTERVAL", False, "value must be 1000-60000")
            self.interval = num
            return self.ack("INTERVAL", True)
        if cmd == "DEFAULTS":
            self.threshold, self.interval = 400, 2000
            return self.ack("DEFAULTS", True)
        return self.ack("UNKNOWN", False, "unknown command")

    def values(self) -> tuple:
        if self.seq < len(VERIFIED):
            return VERIFIED[self.seq]
        r = self.rng
        t = 30.7 + 0.6 * math.sin(self.seq / 40) + r.gauss(0, 0.08)
        h = 31.0 + 2.0 * math.sin(self.seq / 55) + r.gauss(0, 0.3)
        if self.spike:
            self.spike -= 1
            self.gas += (560 - self.gas) * 0.5
        else:
            self.gas += (80 - self.gas) * 0.25 + r.gauss(0, 12)
            if r.random() < 0.02:
                self.spike = r.randint(4, 10)
        return round(t, 1), round(h, 1), int(max(0, min(1023, self.gas))), 0 if self.gas > 300 else 1

    def reading(self) -> dict:
        t, h, gas, gd = self.values()
        dht = 1
        if self.faults and self.seq > 5 and self.rng.random() < 0.03:
            t = h = None
            dht = 0
        self.dht_failures = self.dht_failures + 1 if dht == 0 else 0
        was = self.alarm
        if gas >= self.threshold:
            self.alarm = True
        elif gas < self.threshold - ALARM_RELEASE_MARGIN:
            self.alarm = False
        if was and not self.alarm:
            self.mute_until = 0
        self.seq += 1
        msg = {"type": "reading", "seq": self.seq, "up": self.uptime_ms(), "t": t, "h": h, "dht": dht,
               "dhtf": self.dht_failures, "gas": gas, "gd": gd, "alarm": int(self.alarm),
               "buz": int((self.alarm or self.current_alert() > 0) and not self.muted_s()), "mute": self.muted_s(),
               "warm": int(self.uptime_ms() < 60000), "thr": self.threshold, "hal": self.current_alert()}
        if self.water:
            self.level = max(40.0, self.level - self.rng.uniform(0, 1.5))
            msg["w"] = int(self.level)
        return msg

    def legacy_block(self) -> str:
        t, h, gas, gd = self.values()
        self.seq += 1
        over = gas >= 400
        lines = ["------------------------", f"Temperature: {t:.2f} C", f"Humidity: {h:.2f} %",
                 f"MQ-2 Analog: {gas}", f"MQ-2 Digital: {gd}"]
        lines += ["WARNING: GAS SENSOR THRESHOLD EXCEEDED!", "BUZZER: ON"] if over else \
                 ["Gas threshold not exceeded.", "BUZZER: OFF"]
        return "\r\n".join(lines) + "\r\n"


def serve(port: int, *, interval: int, legacy: bool, faults: bool, water: bool, quiet: bool = False):
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            dev = Device(interval, faults, water)
            sock: socket.socket = self.request
            sock.settimeout(0.05)
            send = lambda text: sock.sendall(text.encode("ascii"))
            if not quiet:
                print(f"[emulator] client connected from {self.client_address[0]}")
            try:
                time.sleep(0.4)       # the real firmware waits 2 s after boot before its first line
                send("DHT11 + MQ-2 + Buzzer\r\n" if legacy else frame(dev.hello()) + "\n")
                next_at = time.monotonic()
                inbox = b""
                while True:
                    if time.monotonic() >= next_at:
                        next_at += dev.interval / 1000
                        if legacy:
                            send(dev.legacy_block())
                        else:
                            line = frame(dev.reading())
                            if faults and dev.seq > 5 and dev.rng.random() < 0.02:
                                line = line[:-2] + "00"          # corrupted checksum
                            send(line + "\n")
                    try:
                        data = sock.recv(256)
                        if not data:
                            return
                        inbox += data
                    except socket.timeout:
                        continue
                    while b"\n" in inbox:
                        raw, inbox = inbox.split(b"\n", 1)
                        cmd = raw.decode("ascii", "replace").strip()
                        if cmd and not legacy:
                            reply = dev.command(cmd)
                            if not quiet:
                                print(f"[emulator] {cmd} -> {reply}")
                            send(frame(reply) + "\n")
            except (ConnectionError, OSError):
                pass
            finally:
                if not quiet:
                    print("[emulator] client disconnected")

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server(("127.0.0.1", port), Handler)


def main() -> None:
    ap = argparse.ArgumentParser(description="Emulate the SmartCure barn controller over TCP.")
    ap.add_argument("--port", type=int, default=7010)
    ap.add_argument("--interval", type=int, default=2000, help="milliseconds between readings")
    ap.add_argument("--legacy", action="store_true", help="emit the original test sketch's text format")
    ap.add_argument("--faults", action="store_true", help="inject failed DHT reads and corrupted lines")
    ap.add_argument("--water", action="store_true", help="include a water-level reading")
    args = ap.parse_args()
    srv = serve(args.port, interval=args.interval, legacy=args.legacy, faults=args.faults, water=args.water)
    print(f"[emulator] listening on socket://127.0.0.1:{args.port} "
          f"({'legacy text' if args.legacy else 'firmware protocol'}). Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
