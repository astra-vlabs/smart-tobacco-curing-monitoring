"""config/smartcure.ini: defaults, validation and in-place upgrades of older files."""

from __future__ import annotations

import configparser
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .calc import TankConfig
from .processing import Calibration

ROOT = Path(__file__).resolve().parent.parent

# Each section is appended verbatim when missing, so user comments survive upgrades.
SECTIONS = {
    "dashboard": """\
[dashboard]
; Address the dashboard is served on. 127.0.0.1 = this computer only;
; 0.0.0.0 = also reachable from phones on the same network. start.bat NETWORK overrides this.
host = 127.0.0.1
port = 5173
; Open the browser automatically on launch.
open_browser = yes
; Simulated time speed for the demo pages: 1 = live, 60 or 600 = accelerated.
speed = 1
""",
    "device": """\
[device]
; Serial port of the Arduino Uno barn controller (start.bat SERIAL_PORT overrides this).
; Use "auto" to search every USB serial port, or socket://127.0.0.1:7010 for the emulator.
serial_port = COM10
baud = 9600
; If the port above is missing, look for the controller on other USB serial ports.
auto_detect = yes
; Name stored with every reading.
name = Barn 03 controller
""",
    "camera": """\
[camera]
; ESP32-CAM: an IP (192.168.137.201), IP:port, or a full stream URL. Blank = no camera.
; A bare IP means http://<ip>:81/stream. start.bat CAMERA overrides this.
url = 192.168.137.201
""",
    "alerts": """\
[alerts]
; A temperature deviation must last this long before it becomes an alert (blueprint: 10),
; unless the stage has its own delay (Live page, stage limits; the demo limits use 10 s).
persist_minutes = 10
; The controller counts as offline after this many seconds without data.
offline_seconds = 30
; Gas alarm stays open until the level has been below the threshold this long.
gas_clear_seconds = 30
; Acknowledging a gas alarm silences the barn buzzer for this long.
mute_seconds = 300
""",
    "calibration": """\
[calibration]
; Added to every reading after comparing against a reference instrument.
temperature_offset = 0.0
humidity_offset = 0.0
""",
    "water_tank": """\
[water_tank]
; Optional analog water-level sensor on A0. Also set WATER_SENSOR_ENABLED 1 in the firmware.
enabled = no
; ADC reading with the sensor dry, and with water at the sensor's top mark.
raw_empty = 0
raw_full = 520
; Sensor bottom edge above the tank floor, and the sensor's wetted length.
sensor_bottom_cm = 0
sensor_length_cm = 4
; cylinder (diameter_cm) or box (length_cm x width_cm).
shape = cylinder
diameter_cm = 30
length_cm = 30
width_cm = 30
height_cm = 40
; Alert when the tank is below this fill level.
low_pct = 20
""",
    "demo": """\
[demo]
; The Demo stage on the Live page sets its limits around what the sensors read when it is
; picked, so warming or cooling the DHT11 and a puff of gas at the MQ-2 set off the alarms
; in an ordinary room. Leaving Demo puts the controller's gas alarm level back.
; Temperature alerts this far either side of the room temperature, in °C.
temp_margin = 1.5
; Barn overheating (high severity, immediate) this far above the upper limit, in °C.
extreme_margin = 2
; Seconds a temperature must stay outside the limits before it alerts (live stages: persist_minutes).
persist_seconds = 10
; Gas alarm level = the MQ-2's resting level + this.
gas_margin = 120
; Seconds the gas alert stays open after the level falls back (live stages: gas_clear_seconds).
gas_clear_seconds = 10
""",
    "storage": """\
[storage]
; SQLite database file, relative to the project folder.
database = data/smartcure.db
; Readings older than this are deleted at start-up. 0 = keep everything.
retention_days = 90
""",
}

DEFAULT_INI = (
    "; SmartCure configuration. Created by the first run of start.bat; safe to edit.\n"
    "; Delete .smartcure\\setup.json (or run start.bat --setup) to redo setup.\n\n"
    + "\n".join(SECTIONS.values())
)


@dataclass
class DemoConfig:
    temp_margin: float = 1.5
    extreme_margin: float = 2.0
    persist_seconds: float = 10.0
    gas_margin: int = 120
    gas_clear_seconds: float = 10.0


class ConfigError(Exception):
    pass


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 5173
    open_browser: bool = True
    speed: float = 1.0
    serial_port: str = "COM10"
    baud: int = 9600
    auto_detect: bool = True
    device_name: str = "Barn 03 controller"
    camera_url: str | None = None
    persist_minutes: float = 10.0
    offline_seconds: float = 30.0
    gas_clear_seconds: float = 30.0
    mute_seconds: int = 300
    calibration: Calibration = field(default_factory=Calibration)
    tank: TankConfig = field(default_factory=TankConfig)
    demo: DemoConfig = field(default_factory=DemoConfig)
    database: Path = ROOT / "data" / "smartcure.db"
    retention_days: int = 90


def camera_stream_url(value: str | None) -> str | None:
    """'192.168.137.201' -> 'http://192.168.137.201:81/stream'; full URLs are kept."""
    v = (value or "").strip()
    if not v or v.lower() in ("off", "none", "no", "-"):
        return None
    if "://" not in v:
        v = "http://" + v
    u = urlsplit(v)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ConfigError(f"Camera address '{value}' is not valid. Use an IP such as 192.168.137.201.")
    try:
        port = u.port or 81
    except ValueError:
        raise ConfigError(f"Camera address '{value}' has an invalid port.") from None
    path = u.path if u.path not in ("", "/") else "/stream"
    return urlunsplit((u.scheme, f"{u.hostname}:{port}", path, u.query, ""))


def camera_control_url(stream_url: str) -> str:
    """The CameraWebServer sketch serves /capture and /status on port 80."""
    u = urlsplit(stream_url)
    return f"{u.scheme}://{u.hostname}"


def ensure_file(path: Path) -> list[str]:
    """Create the file, or append any sections it lacks. Returns the sections added."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(DEFAULT_INI, encoding="utf-8")
        return list(SECTIONS)
    cp = configparser.ConfigParser()
    try:
        cp.read(path, encoding="utf-8")
    except configparser.Error as e:
        raise ConfigError(f"{path.name} cannot be read ({e}). Fix it, or delete it to recreate it.") from None
    missing = [s for s in SECTIONS if not cp.has_section(s)]
    if missing:
        text = path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + "\n".join(SECTIONS[s] for s in missing)
        path.write_text(text, encoding="utf-8")
    return missing


def load(path: Path, overrides: dict | None = None) -> Config:
    cp = configparser.ConfigParser()
    cp.read_dict({s: {} for s in SECTIONS})
    try:
        cp.read(path, encoding="utf-8")
    except configparser.Error as e:
        raise ConfigError(f"{path.name} cannot be read ({e}).") from None

    def get(section, key, fallback, kind=str):
        raw = cp.get(section, key, fallback=None)
        if raw is None or raw.strip() == "":
            return fallback
        try:
            if kind is bool:
                v = raw.strip().lower()
                if v in ("1", "yes", "true", "on"):
                    return True
                if v in ("0", "no", "false", "off"):
                    return False
                raise ValueError(raw)
            return kind(raw.strip())
        except ValueError:
            raise ConfigError(f"{path.name}: [{section}] {key} = {raw!r} is not a valid {kind.__name__}.") from None

    d = Config()
    cfg = Config(
        host=get("dashboard", "host", d.host),
        port=get("dashboard", "port", d.port, int),
        open_browser=get("dashboard", "open_browser", d.open_browser, bool),
        speed=get("dashboard", "speed", d.speed, float),
        serial_port=get("device", "serial_port", d.serial_port),
        baud=get("device", "baud", d.baud, int),
        auto_detect=get("device", "auto_detect", d.auto_detect, bool),
        device_name=get("device", "name", d.device_name),
        camera_url=cp.get("camera", "url", fallback=""),
        persist_minutes=get("alerts", "persist_minutes", d.persist_minutes, float),
        offline_seconds=get("alerts", "offline_seconds", d.offline_seconds, float),
        gas_clear_seconds=get("alerts", "gas_clear_seconds", d.gas_clear_seconds, float),
        mute_seconds=get("alerts", "mute_seconds", d.mute_seconds, int),
        calibration=Calibration(
            temperature_offset=get("calibration", "temperature_offset", 0.0, float),
            humidity_offset=get("calibration", "humidity_offset", 0.0, float),
        ),
        tank=TankConfig(
            enabled=get("water_tank", "enabled", False, bool),
            raw_empty=get("water_tank", "raw_empty", 0, int),
            raw_full=get("water_tank", "raw_full", 520, int),
            sensor_bottom_cm=get("water_tank", "sensor_bottom_cm", 0.0, float),
            sensor_length_cm=get("water_tank", "sensor_length_cm", 4.0, float),
            shape=get("water_tank", "shape", "cylinder").lower(),
            diameter_cm=get("water_tank", "diameter_cm", 30.0, float),
            length_cm=get("water_tank", "length_cm", 30.0, float),
            width_cm=get("water_tank", "width_cm", 30.0, float),
            height_cm=get("water_tank", "height_cm", 40.0, float),
            low_pct=get("water_tank", "low_pct", 20.0, float),
        ),
        database=ROOT / get("storage", "database", "data/smartcure.db"),
        retention_days=get("storage", "retention_days", 90, int),
        demo=DemoConfig(
            temp_margin=get("demo", "temp_margin", 1.5, float),
            extreme_margin=get("demo", "extreme_margin", 2.0, float),
            persist_seconds=get("demo", "persist_seconds", 10.0, float),
            gas_margin=get("demo", "gas_margin", 120, int),
            gas_clear_seconds=get("demo", "gas_clear_seconds", 10.0, float),
        ),
    )

    for key, value in (overrides or {}).items():
        if value not in (None, ""):
            setattr(cfg, key, value)

    cfg.camera_url = camera_stream_url(cfg.camera_url)
    if not 1 <= cfg.port <= 65535:
        raise ConfigError(f"Dashboard port {cfg.port} must be between 1 and 65535.")
    if cfg.baud not in (9600, 19200, 38400, 57600, 115200):
        raise ConfigError(f"Baud rate {cfg.baud} is not supported; the firmware uses 9600.")
    if cfg.mute_seconds < 1 or cfg.mute_seconds > 1800:
        raise ConfigError("[alerts] mute_seconds must be between 1 and 1800.")
    if cfg.persist_minutes < 0 or cfg.offline_seconds < 5 or cfg.gas_clear_seconds < 0:
        raise ConfigError("[alerts] values are out of range (offline_seconds must be at least 5).")
    dm = cfg.demo
    if not (0.5 <= dm.temp_margin <= 10 and 0.5 <= dm.extreme_margin <= 20 and 0 <= dm.persist_seconds <= 600
            and 20 <= dm.gas_margin <= 900 and 0 <= dm.gas_clear_seconds <= 300):
        raise ConfigError("[demo] values are out of range (temp_margin 0.5-10, extreme_margin 0.5-20, "
                          "persist_seconds 0-600, gas_margin 20-900, gas_clear_seconds 0-300).")
    if cfg.tank.enabled:
        try:
            cfg.tank.validate()
        except ValueError as e:
            raise ConfigError(str(e)) from None
    return cfg
