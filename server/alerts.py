"""Live alert rules (blueprint §6.3, §6.6, §14) for the real barn controller.

Same semantics as web/assets/js/domain/engine.js: one open alert per type (repeats
update it), deviations must persist before they count, gas and extreme heat fire at
once, and every alert carries a barn-language action.
"""

from __future__ import annotations

import time
from typing import Callable

from . import profile
from .processing import Sample

# type: (severity, title, action)
RULES = {
    "gas_high": ("high", "Smoke or gas detected",
                 "Inspect the furnace and flue pipes for leaks now. Ventilate before going in."),
    "db_extreme": ("high", "Barn overheating",
                   "Cut firing now and open the roof vent. Leaf can scorch."),
    "db_high": ("medium", "Dry bulb above stage limit", "Reduce firing: ease the burner air and let the heat settle."),
    "db_low": ("medium", "Dry bulb below stage limit", "Increase firing gently and keep the vent where it is."),
    "wb_high": ("medium", "Wet bulb above stage limit", "Open the roof vent further to let moisture out."),
    "wb_low": ("medium", "Wet bulb below stage limit", "Close the roof vent a little to hold humidity."),
    "above_sensor_range": ("medium", "Barn hotter than the sensor can read",
                           "The DHT11 stops at 50 °C. Fit the DS18B20 probes before leaf drying."),
    "controller_offline": ("medium", "Barn controller offline",
                           "Check the USB cable and power to the controller. The buzzer still works on its own."),
    "dht_fault": ("low", "Temperature sensor not responding", "Check the DHT11 wiring on pin D2."),
    "gas_sensor_fault": ("low", "Gas sensor reading looks wrong", "Check the MQ-2 wiring on pin A1."),
    "water_low": ("medium", "Water tank running low", "Refill the water tank."),
}

DHT_FAULT_AFTER = 3        # consecutive failed DHT11 reads
GAS_FAULT_AFTER = 5        # consecutive 0/1023 MQ-2 reads
WATER_PERSIST_S = 60


class AlertEngine:
    def __init__(self, db, *, device_id_fn: Callable[[], int | None], persist_minutes: float = 10,
                 offline_seconds: float = 30, gas_clear_seconds: float = 30, water_low_pct: float = 20,
                 on_change: Callable[[dict], None] | None = None) -> None:
        self.db = db
        self.device_id_fn = device_id_fn
        self.persist_s = persist_minutes * 60
        self.offline_s = offline_seconds
        self.gas_clear_s = gas_clear_seconds
        self.water_low_pct = water_low_pct
        self.on_change = on_change or (lambda a: None)
        self.open: dict[str, dict] = {a["type"]: a for a in db.alerts(open_only=True, limit=500)}
        self.since: dict[str, float] = {}
        self.clear_since: dict[str, float] = {}
        self.dht_fails = 0
        self.gas_faults = 0

    # ---------- core state machine ----------

    def _raise(self, kind: str, now: float, data: dict) -> dict:
        a = self.open.get(kind)
        if a:
            value = data.get("value")
            if value is not None:
                a["value"] = value
                peak = a.get("peak")
                a["peak"] = value if peak is None else (min(peak, value) if a.get("dir") == "low" else max(peak, value))
            if data.get("detail"):
                a["detail"] = data["detail"]
            if data.get("severity") and data["severity"] != a["severity"]:
                a["severity"] = data["severity"]
            a["updated_at"] = now
            self.db.save_alert(self.device_id_fn(), a)
            self.on_change(a)
            return a
        severity, title, action = RULES[kind]
        a = {"type": kind, "severity": data.get("severity", severity), "title": title, "action": action,
             "detail": data.get("detail"), "value": data.get("value"), "limit_value": data.get("limit"),
             "peak": data.get("value"), "unit": data.get("unit"), "dir": data.get("dir"),
             "opened_at": now, "updated_at": now, "resolved_at": None, "ack_at": None, "ack_by": None}
        a["id"] = self.db.save_alert(self.device_id_fn(), a)
        self.open[kind] = a
        self.on_change(a)
        return a

    def _resolve(self, kind: str, now: float) -> None:
        a = self.open.pop(kind, None)
        if a:
            a["resolved_at"] = max(now, a["opened_at"])
            a["updated_at"] = now
            self.db.save_alert(self.device_id_fn(), a)
            self.on_change(a)

    def condition(self, kind: str, active: bool, now: float, data: dict | None = None,
                  persist_s: float = 0, clear_s: float = 0) -> None:
        """Open after `active` has held for persist_s; resolve after it has been
        false for clear_s. Repeats update the open alert."""
        if active:
            self.clear_since.pop(kind, None)
            start = self.since.setdefault(kind, now)
            if kind in self.open or now - start >= persist_s:
                self._raise(kind, now, data or {})
        else:
            self.since.pop(kind, None)
            if kind in self.open:
                start = self.clear_since.setdefault(kind, now)
                if now - start >= clear_s:
                    self.clear_since.pop(kind, None)
                    self._resolve(kind, now)

    # ---------- rules ----------

    def evaluate(self, s: Sample, st: dict | None) -> None:
        """`st` is the stage to check against (Gateway.stage()): db/wb limits, plus the optional
        overrides "extreme", "persist_s" and "gas_clear_s" that the Demo stage uses."""
        now = s.at
        self.condition("controller_offline", False, now)

        # Gas: immediate, held open briefly so a level hovering at the threshold does not flap.
        if s.usable("gas"):
            detail = "Sensor is still warming up; the level may settle." if s.warm else None
            self.condition("gas_high", s.alarm, now,
                           {"value": s.gas, "limit": s.threshold, "unit": "", "dir": "high", "detail": detail},
                           clear_s=(st or {}).get("gas_clear_s", self.gas_clear_s))
        self.gas_faults = self.gas_faults + 1 if s.gas in (0, 1023) else 0
        self.condition("gas_sensor_fault", self.gas_faults >= GAS_FAULT_AFTER, now,
                       {"value": s.gas, "detail": "MQ-2 is pinned at the end of its range."})

        self.dht_fails = self.dht_fails + 1 if s.quality.get("temp") == "rejected" else 0
        self.condition("dht_fault", self.dht_fails >= DHT_FAULT_AFTER, now,
                       {"detail": f"{self.dht_fails} failed reads in a row."})

        temp_ok = s.usable("temp")
        if st and temp_ok:
            dlo, dhi = st["db"]
            extreme = st.get("extreme", dhi + profile.EXTREME_HEAT_MARGIN)
            persist = st.get("persist_s", self.persist_s)
            temp = {"unit": "°"}
            self.condition("db_extreme", s.temp > extreme, now,
                           {**temp, "value": s.temp, "limit": extreme, "dir": "high"})
            self.condition("db_high", s.temp > dhi, now, {**temp, "value": s.temp, "limit": dhi, "dir": "high"},
                           persist_s=persist)
            self.condition("db_low", s.temp < dlo, now, {**temp, "value": s.temp, "limit": dlo, "dir": "low"},
                           persist_s=persist)
            self.condition("above_sensor_range", dhi > profile.DHT11_MAX_C, now,
                           {"detail": f"{st['name']} needs up to {dhi:g} °C."})
            if s.wet_bulb is not None and st.get("wb"):
                wlo, whi = st["wb"]
                self.condition("wb_high", s.wet_bulb > whi, now,
                               {**temp, "value": s.wet_bulb, "limit": whi, "dir": "high"}, persist_s=persist)
                self.condition("wb_low", s.wet_bulb < wlo, now,
                               {**temp, "value": s.wet_bulb, "limit": wlo, "dir": "low"}, persist_s=persist)
        elif not st:
            for kind in ("db_extreme", "db_high", "db_low", "wb_high", "wb_low", "above_sensor_range"):
                self.condition(kind, False, now)

        if s.water is not None and s.water["quality"] != "rejected":
            pct = s.water["level_pct"]
            low = pct < self.water_low_pct
            hold_open = "water_low" in self.open and pct < self.water_low_pct + 2   # 2 % hysteresis
            self.condition("water_low", low or hold_open, now,
                           {"value": pct, "limit": self.water_low_pct, "unit": "%", "dir": "low",
                            "detail": f"{s.water['volume_l']:.1f} L of {s.water['capacity_l']:.1f} L left."},
                           persist_s=WATER_PERSIST_S)

    def check_offline(self, now: float, last_seen: float | None, stage_active: bool) -> None:
        if last_seen is None:
            return
        silent = now - last_seen
        severity = "high" if stage_active else "medium"
        self.condition("controller_offline", silent >= self.offline_s, now,
                       {"severity": severity, "detail": f"No data for {int(silent)} s."})

    def clear_stage_alerts(self, now: float) -> None:
        for kind in ("db_extreme", "db_high", "db_low", "wb_high", "wb_low", "above_sensor_range"):
            self.since.pop(kind, None)
            self._resolve(kind, now)

    def acknowledge(self, alert_id: int, by: str, now: float | None = None) -> dict | None:
        now = now or time.time()
        a = next((x for x in self.open.values() if x["id"] == alert_id), None) or self.db.alert(alert_id)
        if not a or a.get("ack_at"):
            return a
        a["ack_at"], a["ack_by"], a["updated_at"] = now, by, now
        self.db.save_alert(self.device_id_fn(), a)
        self.on_change(a)
        return a
