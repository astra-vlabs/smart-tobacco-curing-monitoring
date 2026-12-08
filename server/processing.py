"""Edge pipeline on the host (blueprint §6.2): validate, calibrate, smooth and flag each value.

Every value gets a quality flag: valid, suspect (kept, shown, but treated with care)
or rejected (never drives alerts or charts).
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass, field

from .calc import TankConfig, dew_point, tank_reading, wet_bulb

VALID, SUSPECT, REJECTED = "valid", "suspect", "rejected"

DHT11_TEMP = (0.0, 50.0)     # manufacturer measuring range, °C
DHT11_HUM = (20.0, 90.0)     # manufacturer measuring range, %RH
MAX_TEMP_STEP = 5.0          # °C between consecutive samples before a value is suspect


@dataclass
class Calibration:
    temperature_offset: float = 0.0
    humidity_offset: float = 0.0


@dataclass
class Sample:
    at: float                       # host clock, unix seconds (the Uno has no RTC)
    seq: int | None
    uptime_ms: int | None
    legacy: bool
    temp: float | None
    hum: float | None
    gas: int | None
    gas_digital: int | None
    water_raw: int | None
    alarm: bool
    buzzer: bool
    mute_s: int
    warm: bool
    threshold: int
    dht_failures: int
    alert_level: int = 0            # beeping the PC asked for (firmware ALERT): 0, 1 medium, 2 high
    quality: dict = field(default_factory=dict)
    notes: dict = field(default_factory=dict)
    wet_bulb: float | None = None
    dew_point: float | None = None
    depression: float | None = None
    water: dict | None = None

    def usable(self, key: str) -> bool:
        return getattr(self, key) is not None and self.quality.get(key) != REJECTED

    def to_json(self) -> dict:
        d = asdict(self)
        d["at"] = int(self.at * 1000)
        return d


def _median3(buf: deque) -> float:
    a = sorted(buf)
    return a[len(a) // 2]


class Processor:
    def __init__(self, calibration: Calibration | None = None, tank: TankConfig | None = None) -> None:
        self.cal = calibration or Calibration()
        self.tank = tank or TankConfig()
        self._temps: deque = deque(maxlen=3)
        self._hums: deque = deque(maxlen=3)
        self._last_temp: float | None = None

    def process(self, msg: dict, at: float | None = None, default_threshold: int = 400) -> Sample:
        at = time.time() if at is None else at
        quality: dict = {}
        notes: dict = {}
        dht_state = msg.get("dht", 1)

        temp = self._temperature(msg.get("t"), dht_state, quality, notes)
        hum = self._humidity(msg.get("h"), dht_state, quality, notes)
        gas = self._gas(msg.get("gas"), bool(msg.get("warm")), quality, notes)

        threshold = int(msg.get("thr") or default_threshold)
        alarm = bool(msg["alarm"]) if "alarm" in msg else (gas is not None and gas >= threshold)

        s = Sample(
            at=at, seq=msg.get("seq"), uptime_ms=msg.get("up"), legacy=bool(msg.get("legacy")),
            temp=temp, hum=hum, gas=gas,
            gas_digital=msg.get("gd") if msg.get("gd") in (0, 1) else None,
            water_raw=msg.get("w") if isinstance(msg.get("w"), int) else None,
            alarm=alarm, buzzer=bool(msg.get("buz")), mute_s=int(msg.get("mute") or 0),
            warm=bool(msg.get("warm")), threshold=threshold,
            dht_failures=int(msg.get("dhtf") or (0 if dht_state else 1)),
            alert_level=int(msg.get("hal") or 0),
            quality=quality, notes=notes,
        )

        if s.usable("temp") and s.usable("hum"):
            s.wet_bulb = round(wet_bulb(s.temp, s.hum), 1)
            s.dew_point = round(dew_point(s.temp, s.hum), 1)
            s.depression = round(s.temp - s.wet_bulb, 1)

        if self.tank.enabled:
            s.water = tank_reading(s.water_raw, self.tank)
            quality["water"] = s.water["quality"]
            if s.water["note"]:
                notes["water"] = s.water["note"]
        return s

    def _temperature(self, raw, dht_state, quality, notes):
        if raw is None or dht_state == 0:
            quality["temp"], notes["temp"] = REJECTED, "DHT11 did not respond"
            return None
        if dht_state == 2 or not -40 <= raw <= 80:
            quality["temp"], notes["temp"] = REJECTED, f"Impossible temperature {raw}"
            return None
        value = float(raw) + self.cal.temperature_offset
        quality["temp"] = VALID
        if not DHT11_TEMP[0] <= value <= DHT11_TEMP[1]:
            quality["temp"], notes["temp"] = SUSPECT, "Outside the DHT11 range of 0-50 °C"
        elif self._last_temp is not None and abs(value - self._last_temp) > MAX_TEMP_STEP:
            quality["temp"], notes["temp"] = SUSPECT, f"Jumped {abs(value - self._last_temp):.1f} °C in one sample"
        self._last_temp = value
        self._temps.append(value)
        return round(_median3(self._temps), 1)

    def _humidity(self, raw, dht_state, quality, notes):
        if raw is None or dht_state == 0:
            quality["hum"], notes["hum"] = REJECTED, "DHT11 did not respond"
            return None
        if dht_state == 2 or not 0 <= raw <= 100:
            quality["hum"], notes["hum"] = REJECTED, f"Impossible humidity {raw}"
            return None
        value = min(100.0, max(0.0, float(raw) + self.cal.humidity_offset))
        quality["hum"] = VALID
        if not DHT11_HUM[0] <= value <= DHT11_HUM[1]:
            quality["hum"], notes["hum"] = SUSPECT, "Outside the DHT11 range of 20-90 %"
        self._hums.append(value)
        return round(_median3(self._hums), 1)

    @staticmethod
    def _gas(raw, warm, quality, notes):
        if not isinstance(raw, int) or not 0 <= raw <= 1023:
            quality["gas"], notes["gas"] = REJECTED, "No valid MQ-2 reading"
            return None
        quality["gas"] = VALID
        if raw in (0, 1023):
            quality["gas"], notes["gas"] = SUSPECT, "MQ-2 at the end of its range: check the wiring on A1"
        elif warm:
            quality["gas"], notes["gas"] = SUSPECT, "MQ-2 still warming up"
        return raw
