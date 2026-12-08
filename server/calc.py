"""Derived quantities: psychrometrics from the DHT11 and water-tank level/volume."""

from __future__ import annotations

import math
from dataclasses import dataclass

DEFAULT_PRESSURE_HPA = 870.0   # Zimbabwean highveld, same as web/assets/js/domain/psychro.js


def saturation(t: float) -> float:
    """Saturation vapour pressure in hPa (Magnus)."""
    return 6.112 * math.exp((17.62 * t) / (243.12 + t))


def relative_humidity(db: float, wb: float, pressure: float = DEFAULT_PRESSURE_HPA) -> float:
    """RH (%) from dry and wet bulb (psychrometric equation)."""
    e = saturation(wb) - 0.00066 * (1 + 0.00115 * wb) * pressure * (db - wb)
    return max(0.0, min(100.0, 100.0 * e / saturation(db)))


def wet_bulb(db: float, rh: float, pressure: float = DEFAULT_PRESSURE_HPA) -> float:
    """Wet bulb (°C) from dry bulb and RH: inverts relative_humidity() by bisection,
    so the dashboard's DB/WB bands use the same physics in both directions."""
    if rh >= 100:
        return db
    lo, hi = db - 60.0, db
    for _ in range(60):
        mid = (lo + hi) / 2
        if relative_humidity(db, mid, pressure) < rh:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def dew_point(t: float, rh: float) -> float:
    rh = max(rh, 0.1)
    g = math.log(rh / 100.0) + (17.62 * t) / (243.12 + t)
    return 243.12 * g / (17.62 - g)


# ---------- water tank ----------

@dataclass
class TankConfig:
    enabled: bool = False
    raw_empty: int = 0            # ADC reading with the sensor dry (water at its bottom edge)
    raw_full: int = 520           # ADC reading with the sensor immersed to its top mark
    sensor_bottom_cm: float = 0.0 # height of the sensor's bottom edge above the tank floor
    sensor_length_cm: float = 4.0 # wetted span of the sensor strip
    shape: str = "cylinder"       # cylinder | box
    diameter_cm: float = 30.0
    length_cm: float = 30.0
    width_cm: float = 30.0
    height_cm: float = 40.0
    low_pct: float = 20.0         # alert below this fill level

    def area_cm2(self) -> float:
        if self.shape == "box":
            return self.length_cm * self.width_cm
        return math.pi * (self.diameter_cm / 2) ** 2

    def capacity_l(self) -> float:
        return self.area_cm2() * self.height_cm / 1000.0

    def validate(self) -> None:
        if self.raw_full <= self.raw_empty:
            raise ValueError("water_tank: raw_full must be greater than raw_empty")
        if self.shape not in ("cylinder", "box"):
            raise ValueError("water_tank: shape must be cylinder or box")
        for name in ("sensor_length_cm", "height_cm", "diameter_cm", "length_cm", "width_cm"):
            if getattr(self, name) <= 0:
                raise ValueError(f"water_tank: {name} must be positive")
        if self.sensor_bottom_cm < 0 or self.sensor_bottom_cm >= self.height_cm:
            raise ValueError("water_tank: sensor_bottom_cm must be inside the tank height")


def tank_reading(raw: int | None, cfg: TankConfig) -> dict:
    """Level and volume from the analog water-level sensor (linear between the two
    calibration points). Below the sensor's bottom edge the true level is unknown,
    so the result is clamped there and flagged."""
    out = {"raw": raw, "level_cm": None, "level_pct": None, "volume_l": None,
           "capacity_l": round(cfg.capacity_l(), 2), "below_sensor": False, "above_sensor": False,
           "quality": "rejected", "note": None}
    if raw is None or not 0 <= raw <= 1023:
        out["note"] = "No water-level reading"
        return out
    frac = (raw - cfg.raw_empty) / (cfg.raw_full - cfg.raw_empty)
    out["quality"] = "valid"
    if frac < -0.15 or frac > 1.15:
        out["quality"] = "suspect"
        out["note"] = "Reading is outside the calibration range; recalibrate raw_empty/raw_full"
    out["below_sensor"] = frac <= 0
    out["above_sensor"] = frac >= 1
    level = min(cfg.height_cm, cfg.sensor_bottom_cm + max(0.0, min(1.0, frac)) * cfg.sensor_length_cm)
    out["level_cm"] = round(level, 2)
    out["level_pct"] = round(100.0 * level / cfg.height_cm, 1)
    out["volume_l"] = round(cfg.area_cm2() * level / 1000.0, 2)
    return out
