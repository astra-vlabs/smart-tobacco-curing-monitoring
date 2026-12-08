"""Flue-curing stage profiles (blueprint §8): the limits each stage is checked against.

Two presets of the same four stages:
- BARN is the blueprint's default profile (web/assets/js/domain/profile.js mirrors it for
  the simulated pages).
- DEMO_PRESET scales it down to what the DHT11 can show in a room. The sensor reads only
  0-50 °C; a room sits near 30 °C, breath warms it to about 37 °C, an ice pack cools it to
  about 25 °C. So picking a later stage makes the same room "too cold", and warming the
  sensor brings it into range.

The farm edits either on the Live page; the gateway keeps the edited set, versioned, in the
database (setting "profiles"). Missing values fall back: no "extreme" = upper limit + 3 °C,
no "delay_s" = [alerts] persist_minutes, no "gas" = the controller's level is left alone,
no "wb" = wet bulb not checked.
"""

from __future__ import annotations

import copy

NAMES = {"yellowing": "Yellowing", "colour": "Colour fixing", "leaf": "Leaf drying", "stem": "Stem drying"}

EXTREME_HEAT_MARGIN = 3.0   # DB above stage max + this is high severity, immediately (§14)
DHT11_MAX_C = 50.0          # the fitted temperature sensor cannot measure hotter than this

# Live-only stage for demonstrations: its limits are set around the room when it is picked
# (Gateway.set_stage), whatever the room's temperature is.
DEMO = "demo"


def _p(lo, hi, extreme, wb=None, gas=None, delay_s=None) -> dict:
    return {"db": [lo, hi], "extreme": extreme, "wb": wb, "gas": gas, "delay_s": delay_s}


BARN = {
    "yellowing": _p(35.0, 38.0, 41.0, [33.0, 36.0], 400),
    "colour": _p(38.0, 46.0, 49.0, [35.5, 37.5], 400),
    "leaf": _p(46.0, 57.0, 60.0, [37.0, 40.5], 400),
    "stem": _p(57.0, 71.0, 74.0, [40.0, 43.0], 400),
}

DEMO_PRESET = {
    "yellowing": _p(28.0, 32.0, 34.0, gas=250, delay_s=10),
    "colour": _p(32.0, 35.0, 37.0, gas=250, delay_s=10),
    "leaf": _p(35.0, 38.0, 40.0, gas=300, delay_s=10),
    "stem": _p(38.0, 42.0, 44.0, gas=300, delay_s=10),
}

PRESETS = {"demo": DEMO_PRESET, "barn": BARN}
STAGES = BARN               # the blueprint table, for code that only needs names and ranges


def preset(name: str) -> dict:
    return copy.deepcopy(PRESETS[name])


def resolve(stage_id: str, params: dict) -> dict:
    """One stage as the alert engine reads it (see AlertEngine.evaluate)."""
    lo, hi = params["db"]
    st = {"name": NAMES[stage_id], "db": (lo, hi), "wb": tuple(params["wb"]) if params.get("wb") else None,
          "extreme": params["extreme"] if params.get("extreme") is not None else hi + EXTREME_HEAT_MARGIN}
    if params.get("delay_s") is not None:
        st["persist_s"] = params["delay_s"]
    if params.get("gas") is not None:
        st["gas"] = params["gas"]
    return st


def stage(stage_id, stages: dict | None = None):
    """A stage from `stages` (default: the barn preset), resolved; None if there is no such stage."""
    params = (stages or BARN).get(stage_id or "")
    return resolve(stage_id, params) if params else None


def validate(params: dict) -> dict:
    """One stage's limits from the dashboard, cleaned; ValueError says what is wrong."""
    def num(key, lo, hi, *, whole=False, optional=False):
        v = params.get(key)
        if v in (None, ""):
            if optional:
                return None
            raise ValueError(f"{LABELS[key]} is missing.")
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{LABELS[key]} must be a number.") from None
        if whole:
            if v != int(v):
                raise ValueError(f"{LABELS[key]} must be a whole number.")
            v = int(v)
        if not lo <= v <= hi:
            raise ValueError(f"{LABELS[key]} must be between {lo:g} and {hi:g}.")
        return round(v, 1) if not whole else v

    db_lo, db_hi = num("db_lo", -10, 90), num("db_hi", -10, 90)
    if db_lo >= db_hi:
        raise ValueError("Too cold must be below too hot.")
    extreme = num("extreme", -10, 95)
    if extreme <= db_hi:
        raise ValueError("Overheating must be above too hot.")
    wb_lo, wb_hi = num("wb_lo", -10, 90, optional=True), num("wb_hi", -10, 90, optional=True)
    if (wb_lo is None) != (wb_hi is None):
        raise ValueError("Give both wet-bulb limits, or leave both empty to switch the wet bulb off.")
    if wb_lo is not None:
        if wb_lo >= wb_hi:
            raise ValueError("The lower wet-bulb limit must be below the upper one.")
        if wb_hi > db_hi:
            raise ValueError("The wet bulb cannot be above the dry bulb: lower the wet-bulb limits.")
    return {"db": [db_lo, db_hi], "extreme": extreme, "wb": [wb_lo, wb_hi] if wb_lo is not None else None,
            "gas": num("gas", 50, 1023, whole=True, optional=True),
            "delay_s": num("delay_s", 0, 3600, whole=True, optional=True)}


LABELS = {"db_lo": "Too cold below", "db_hi": "Too hot above", "extreme": "Overheating above",
          "wb_lo": "Wet bulb from", "wb_hi": "Wet bulb to", "gas": "Gas alarm level", "delay_s": "Alert after"}
