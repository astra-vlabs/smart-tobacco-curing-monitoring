"""Wires the pieces together: serial link -> processor -> database -> alerts -> live events."""

from __future__ import annotations

import json
import logging
import queue
import statistics
import threading
import time
from collections import deque

from . import __version__, profile
from .alerts import AlertEngine
from .camera import CameraRelay
from .config import Config
from .db import Database
from .leaf import LeafColour
from .processing import Processor, Sample
from .serial_link import SerialLink

log = logging.getLogger("smartcure.gateway")

COMMANDS = {
    # name: (firmware command template, needs value, (min, max))
    "ping": ("PING", False, None),
    "mute": ("MUTE {}", True, (1, 1800)),
    "unmute": ("UNMUTE", False, None),
    "beep": ("BEEP", False, None),
    "threshold": ("THRESHOLD {}", True, (50, 1023)),
    "alert": ("ALERT {}", True, (0, 2)),
    "interval": ("INTERVAL {}", True, (1000, 60000)),
}


# The Uno beeps for open, unacknowledged alerts it cannot see itself: fast for high severity,
# slowly for medium, one beep when a low one opens. It sounds gas on its own, and an offline
# Uno cannot be reached. The beeping is refreshed while it lasts: firmware stops it on its own
# ALERT_HOLD_S (30 s) after the last ALERT, so a stopped PC cannot leave the barn beeping.
BEEP_LEVEL = {"high": 2, "medium": 1}
NOT_BEEPED = {"gas_high", "controller_offline"}
BEEP_REFRESH_S = 10


class EventHub:
    """Fan-out of live events to Server-Sent-Events clients."""

    def __init__(self) -> None:
        self._subs: set[queue.Queue] = set()
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def publish(self, event: str, data) -> None:
        payload = json.dumps(data, separators=(",", ":"), default=str)
        with self._lock:
            for q in list(self._subs):
                try:
                    q.put_nowait((event, payload))
                except queue.Full:           # a stalled client must not block the serial thread
                    self._subs.discard(q)

    @property
    def clients(self) -> int:
        return len(self._subs)


class CommandError(ValueError):
    pass


class Gateway:
    def __init__(self, cfg: Config, *, start_link: bool = True) -> None:
        self.cfg = cfg
        self.started_at = time.time()
        self.db = Database(cfg.database)
        pruned = self.db.prune(cfg.retention_days)
        if pruned:
            log.info("Pruned %d samples older than %d days", pruned, cfg.retention_days)
        self.hub = EventHub()
        self.processor = Processor(cfg.calibration, cfg.tank)
        self.device_id = self.db.device(cfg.device_name)
        self.device_info: dict = {}
        self.latest: Sample | None = None
        self.last_seen: float | None = None
        self.stage_id = self.db.get_setting("stage") or None
        self.profiles = self._load_profiles()       # each stage's limits, farm-editable and versioned
        self.demo: dict = json.loads(self.db.get_setting("demo") or "{}")     # Demo stage limits
        # The controller's own gas alarm level, put back at "Not curing" (stages set their own).
        base = self.db.get_setting("gas_base") or self.demo.pop("gas_before", None)   # or an older version's
        self.gas_base: int | None = int(base) if base else None
        self._recent: deque = deque(maxlen=15)     # (temp, gas) of the last ~30 s, for the Demo limits
        self.alerts = AlertEngine(
            self.db, device_id_fn=lambda: self.device_id, persist_minutes=cfg.persist_minutes,
            offline_seconds=cfg.offline_seconds, gas_clear_seconds=cfg.gas_clear_seconds,
            water_low_pct=cfg.tank.low_pct, on_change=self._alert_changed)
        self.camera = CameraRelay(cfg.camera_url, on_change=lambda: self.hub.publish("status", self.status()))
        # Leaf photos and models sit beside the database (data/leaf).
        self.leaf = LeafColour(cfg.database.parent / "leaf", self.camera, db=self.db, publish=self.hub.publish)
        self.link = SerialLink(cfg.serial_port, cfg.baud, auto_detect=cfg.auto_detect,
                               on_message=self.on_message, on_state=self._link_changed)
        self._stop = threading.Event()
        self._watchdog = threading.Thread(target=self._watch, name="watchdog", daemon=True)
        self._beep_level, self._beep_sent = 0, 0.0      # what the Uno was last asked to do
        self._beeped: set[int] = set()                   # low alerts already given their one beep
        self._beep_wake = threading.Event()
        self._beeper = threading.Thread(target=self._beep_loop, name="beeper", daemon=True)
        self._start_link = start_link

    # ---------- lifecycle ----------

    def start(self) -> None:
        if self._start_link:
            self.link.start()
        self._watchdog.start()
        self._beeper.start()
        self.leaf.start()

    def stop(self) -> None:
        self._stop.set()
        self._beep_wake.set()
        self.link.stop()
        self.leaf.stop()
        self.camera.stop()
        if self._beeper.is_alive():
            self._beeper.join(timeout=5)     # it may be logging a command: finish before closing
        self.db.close()

    # ---------- inbound ----------

    def on_message(self, msg: dict, at: float | None = None) -> None:
        at = at or time.time()
        kind = msg.get("type")
        if kind == "hello":
            self.device_info = msg
            self._beep_level = 0             # a restarted Uno has forgotten any beeping
            self._beep_wake.set()
            self.db.device(self.cfg.device_name, board=msg.get("board"), firmware=msg.get("fw"),
                           port=self.link.port, at=at)
            self.last_seen = at
            log.info("Controller says hello: firmware %s", msg.get("fw"))
            self.hub.publish("status", self.status())
            # A stage changed while the controller was away: give it the gas level it missed.
            # Off this (serial) thread, which must stay free to read the ack.
            threading.Thread(target=self._sync_gas, args=("system",), daemon=True).start()
        elif kind == "reading":
            if not self.device_info and msg.get("legacy"):
                self.device_info = {"fw": "uno-sensors-test", "legacy": True, "threshold": 400, "interval": 1000}
            s = self.processor.process(msg, at=at, default_threshold=self.device_info.get("threshold", 400))
            if msg.get("thr"):
                # Readings, acks and hellos arrive in the order the controller sent them, so the
                # latest of any of them holds its current gas alarm level (see _uno_gas).
                self.device_info["threshold"] = s.threshold
            self.db.insert_sample(self.device_id, s)
            self.latest, self.last_seen = s, at
            self._recent.append((s.temp if s.usable("temp") else None,
                                 s.gas if s.usable("gas") and 0 < s.gas < 1023 else None))
            self.alerts.evaluate(s, self.stage())
            self.hub.publish("reading", s.to_json())
        elif kind == "ack":
            for key in ("threshold", "interval"):
                if key in msg:
                    self.device_info[key] = msg[key]

    def _link_changed(self, state: dict) -> None:
        log.info("Serial link: %s %s", state["state"], state.get("error") or "")
        if state["state"] == "connected":
            # The port is opened without resetting the Uno, so ask for its hello instead.
            threading.Thread(target=self._ask_hello, daemon=True).start()
        self.hub.publish("status", self.status())

    def _ask_hello(self) -> None:
        for _ in range(3):
            if self._stop.wait(1.5) or self.device_info.get("fw"):
                return
            self.link.request("STATUS", timeout=0.1)  # reply is a hello, not an ack

    def _alert_changed(self, alert: dict) -> None:
        self.hub.publish("alert", alert_json(alert))
        self._beep_wake.set()                # the beeper thread talks to the Uno, not this one

    # ---------- beeping for alerts ----------

    def _beep_loop(self) -> None:
        while not self._stop.is_set():
            self._beep_wake.wait(2)
            self._beep_wake.clear()
            if self._stop.is_set():
                return
            try:
                self.sync_beeping()
            except Exception:
                log.exception("Updating the buzzer failed")

    def beeping_wanted(self) -> tuple[int, list[dict]]:
        """The beep level for the open, unacknowledged alerts, and low alerts not yet beeped."""
        sounding = [a for a in list(self.alerts.open.values())
                    if not a.get("ack_at") and a["type"] not in NOT_BEEPED]
        level = max((BEEP_LEVEL.get(a["severity"], 0) for a in sounding), default=0)
        return level, [a for a in sounding if a["severity"] == "low" and a["id"] not in self._beeped]

    def sync_beeping(self) -> None:
        if not self.device_info.get("alert") or not self.online():
            return                           # old firmware cannot beep for alerts; or nobody to tell
        level, new_low = self.beeping_wanted()
        for a in new_low:
            self._beeped.add(a["id"])
            self.link.request("BEEP")
        now = time.time()
        if level != self._beep_level:
            result = self.command("alert", level, source="alerts")       # logged: the buzzer changed
        elif level and now - self._beep_sent >= BEEP_REFRESH_S:
            result = self.link.request(f"ALERT {level}")                 # keep it going, not logged
        else:
            return
        if result["ok"]:
            self._beep_level, self._beep_sent = level, now

    # ---------- watchdog ----------

    def _watch(self) -> None:
        last_status = 0.0
        while not self._stop.wait(2):
            now = time.time()
            try:
                self.alerts.check_offline(now, self.last_seen or self.started_at, bool(self.stage_id))
                if now - last_status >= 5:
                    self.hub.publish("status", self.status())
                    last_status = now
            except Exception:
                log.exception("Watchdog tick failed")

    # ---------- queries ----------

    def online(self) -> bool:
        """Same rule as the controller_offline alert, so the two never disagree."""
        if self.link.state != "connected" or self.last_seen is None:
            return False
        return time.time() - self.last_seen < self.cfg.offline_seconds

    def stage(self) -> dict | None:
        """The limits the alerts check against: a curing stage, or the Demo limits."""
        if self.stage_id == profile.DEMO:
            if not self.demo.get("db"):
                return None
            c = self.cfg.demo
            lo, hi = self.demo["db"]
            st = {"name": "Demo", "db": (lo, hi), "wb": None, "extreme": round(hi + c.extreme_margin, 1),
                  "persist_s": c.persist_seconds, "gas_clear_s": c.gas_clear_seconds, "demo": self.demo}
            if self.demo.get("gas_threshold"):
                st["gas"] = self.demo["gas_threshold"]
            return st
        return profile.stage(self.stage_id, self.profiles["stages"])

    def _load_profiles(self) -> dict:
        try:
            p = json.loads(self.db.get_setting("profiles") or "")
            if set(p["stages"]) == set(profile.NAMES):
                return p
        except (ValueError, KeyError, TypeError):
            pass
        # First run: the demo limits, which the DHT11 can show in a room.
        return {"version": 1, "preset": "demo", "updated_at": None, "updated_by": None,
                "stages": profile.preset("demo")}

    def status(self) -> dict:
        info = self.device_info
        st = self.stage()
        latest = self.latest
        return {
            "server": {"version": __version__, "started_at": int(self.started_at * 1000)},
            "device": {
                "name": self.cfg.device_name, "online": self.online(), "link": self.link.status(),
                "firmware": info.get("fw"), "legacy": bool(info.get("legacy")), "board": info.get("board"),
                "interval_ms": info.get("interval"), "threshold": info.get("threshold"),
                "warmup_s": info.get("warmup"), "water_sensor": bool(info.get("water")),
                "alert_beeps": bool(info.get("alert")),
                "last_seen": int(self.last_seen * 1000) if self.last_seen else None,
                "uptime_ms": latest.uptime_ms if latest else None,
            },
            "camera": self.camera.status(),
            "stage": {"id": self.stage_id, **st} if st else None,
            "stages": [{"id": k, "name": profile.NAMES[k], **v} for k, v in self.profiles["stages"].items()]
            + [{"id": profile.DEMO, "name": "Demo", "db": self.demo.get("db"), "wb": None}],
            "profile": {k: self.profiles[k] for k in ("version", "preset", "updated_at", "updated_by")},
            "gas_base": self.gas_base,
            "tank": {"enabled": self.cfg.tank.enabled, "capacity_l": round(self.cfg.tank.capacity_l(), 2),
                     "low_pct": self.cfg.tank.low_pct, "height_cm": self.cfg.tank.height_cm},
            "rules": {"persist_minutes": self.cfg.persist_minutes, "offline_seconds": self.cfg.offline_seconds,
                      "mute_seconds": self.cfg.mute_seconds},
            "alerts_open": len(self.alerts.open),
            "events_clients": self.hub.clients,
        }

    # ---------- actions ----------

    def command(self, name: str, value=None, source: str = "dashboard") -> dict:
        spec = COMMANDS.get(str(name).lower())
        if not spec:
            raise CommandError(f"Unknown command '{name}'.")
        template, needs_value, bounds = spec
        if needs_value:
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise CommandError(f"'{name}' needs a whole number.") from None
            lo, hi = bounds
            if not lo <= value <= hi:
                raise CommandError(f"'{name}' must be between {lo} and {hi}.")
        line = template.format(value) if needs_value else template
        result = self.link.request(line)
        ack = result.get("ack") or {}
        if "threshold" in ack:
            # The link wakes this caller before the ack reaches on_message: record it now.
            self.device_info["threshold"] = ack["threshold"]
        self.db.log_command(self.device_id, line, source, ok=result["ok"],
                            response=json.dumps(result.get("ack")) if result.get("ack") else result.get("error"))
        self.db.audit(source, f"command {line}", "ok" if result["ok"] else result.get("error"))
        return result

    def acknowledge(self, alert_id: int, by: str = "dashboard") -> dict:
        a = self.alerts.acknowledge(alert_id, by)
        if not a:
            raise CommandError(f"Alert {alert_id} does not exist.")
        self.db.audit(by, f"acknowledge alert {alert_id}", a["type"])
        result = {"alert": alert_json(a), "muted": None}
        if a["type"] == "gas_high" and not a.get("resolved_at") and self.latest and self.latest.buzzer:
            result["muted"] = self.command("mute", self.cfg.mute_seconds, source=by)
        return result

    def set_stage(self, stage_id: str | None, by: str = "dashboard") -> dict:
        """Check against another stage. Its gas alarm level goes to the controller; "Not curing"
        puts back the level the controller had before. Returns the stage and a note for the user."""
        stage_id = stage_id or None
        if stage_id and stage_id != profile.DEMO and stage_id not in self.profiles["stages"]:
            raise CommandError(f"Unknown stage '{stage_id}'.")
        note = self._start_demo() if stage_id == profile.DEMO else None
        if stage_id and self.stage_id is None and self.gas_base is None:
            self._set_gas_base(self._uno_gas())
        self.stage_id = stage_id
        self.db.set_setting("stage", stage_id)
        self.alerts.clear_stage_alerts(time.time())
        self.db.audit(by, "set stage", stage_id or "none")
        st = self.stage()
        if st and not note:
            note = f"Now checking against {st['name'].lower()}: {st['db'][0]:g}-{st['db'][1]:g} °C."
        note = " ".join(filter(None, [note, self._sync_gas(by)]))
        self.hub.publish("status", self.status())
        return {"stage": st, "note": note}

    def set_stage_params(self, stage_id: str, params: dict, by: str = "dashboard") -> dict:
        """Edit one stage's limits (a new profile version). The active stage's gas level applies at once."""
        if stage_id not in self.profiles["stages"]:
            raise CommandError(f"Unknown stage '{stage_id}'.")
        try:
            clean = profile.validate(params or {})
        except ValueError as e:
            raise CommandError(str(e)) from None
        self.profiles["stages"][stage_id] = clean
        self._save_profiles("custom", by)
        self.db.audit(by, f"stage limits {stage_id}", json.dumps(clean))
        note = self._sync_gas(by) if stage_id == self.stage_id else None
        self.hub.publish("status", self.status())
        return {"stage": stage_id, "params": clean, "version": self.profiles["version"], "note": note}

    def use_preset(self, name: str, by: str = "dashboard") -> dict:
        """Replace every stage's limits with the demo or the barn (blueprint) values."""
        if name not in profile.PRESETS:
            raise CommandError(f"Unknown preset '{name}'.")
        self.profiles["stages"] = profile.preset(name)
        self._save_profiles(name, by)
        self.db.audit(by, "stage limits preset", name)
        note = self._sync_gas(by) if self.stage_id in self.profiles["stages"] else None
        self.hub.publish("status", self.status())
        return {"preset": name, "version": self.profiles["version"], "note": note}

    def _save_profiles(self, preset: str, by: str) -> None:
        self.profiles.update(version=self.profiles["version"] + 1, preset=preset,
                             updated_at=int(time.time() * 1000), updated_by=by)
        self.db.set_setting("profiles", json.dumps(self.profiles))

    # ---------- the controller's gas alarm level ----------

    def _uno_gas(self) -> int | None:
        """The level the controller uses now, from its latest hello, reading or ack. Not from the
        latest reading alone: a reading sent just before a THRESHOLD ack still has the old level."""
        return self.device_info.get("threshold")

    def _set_gas_base(self, level: int | None) -> None:
        self.gas_base = int(level) if level else None
        self.db.set_setting("gas_base", str(self.gas_base) if self.gas_base else None)

    def _sync_gas(self, by: str) -> str | None:
        """Give the controller the gas alarm level the stage asks for; at "Not curing", the
        level it had before any stage. If it is away, its next hello calls this again."""
        st = self.stage()
        want = st.get("gas") if st else self.gas_base
        if not want:
            return None
        if self.device_info.get("legacy"):
            return "The test sketch's gas alarm level is fixed at 400; run start.bat --flash to change it."
        if self._uno_gas() != want:
            if not self.online():
                return f"The gas alarm level goes to {want} once the controller is online."
            result = self.command("threshold", want, source=by)
            if not result["ok"]:
                return f"The gas alarm level was not changed: {result.get('error')}."
            log.info("Gas alarm level set to %s for %s", want, st["name"] if st else "not curing")
        if st:
            return f"Gas alarm at {want}."
        self._set_gas_base(None)
        return f"Gas alarm level back to {want}."

    def _start_demo(self) -> str:
        """Set the Demo limits around the room as it is now (picking Demo again re-centres them),
        with a gas alarm level just above the MQ-2's resting level."""
        temps = [t for t, _ in self._recent if t is not None]
        if not self.online() or not temps:
            raise CommandError("Demo needs live temperature readings. Wait until the controller is online.")
        c = self.cfg.demo
        room = round(statistics.median(temps), 1)
        demo = {"room": room, "db": [round(room - c.temp_margin, 1), round(room + c.temp_margin, 1)],
                "at": int(time.time() * 1000)}
        note = f"Demo limits set around the room at {room:g} °C."
        gases = [g for _, g in self._recent if g is not None]
        if gases and not self.device_info.get("legacy"):
            rest = int(statistics.median(gases))
            demo.update(gas_rest=rest, gas_threshold=max(50, min(1023, rest + c.gas_margin)))
            note += f" The MQ-2 rests at {rest}."
        self.demo = demo
        self.db.set_setting("demo", json.dumps(demo))
        log.info("Demo stage: %s", note)
        return note


def alert_json(a: dict) -> dict:
    out = dict(a)
    for key in ("opened_at", "updated_at", "resolved_at", "ack_at"):
        if out.get(key) is not None:
            out[key] = int(out[key] * 1000)
    return out
