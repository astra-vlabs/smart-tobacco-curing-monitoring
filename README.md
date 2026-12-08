# SmartCure — Smart Tobacco Curing Monitoring and Prediction System

A low-cost barn monitor for flue-curing tobacco. An Arduino Uno barn controller (DHT11 temperature and humidity, MQ-2 smoke/gas sensor, buzzer) streams readings over USB serial to a Python gateway on a PC. The gateway validates and stores the readings, checks them against the current curing stage, raises alerts, and serves a live web dashboard. An optional ESP32-CAM shows the barn and classifies leaf colour.

The design blueprint is [Smart_Tobacco_Curing_Monitoring_and_Prediction_System.md](Smart_Tobacco_Curing_Monitoring_and_Prediction_System.md). An overview is in [docs/SmartCure_System_Overview.pdf](docs/SmartCure_System_Overview.pdf).

## Features

- **Edge pipeline** (`server/processing.py`): validate, calibrate, smooth and quality-flag every value (valid, suspect or rejected).
- **Derived values** (`server/calc.py`): psychrometrics (wet bulb, dew point) and optional water-tank level and volume.
- **Curing stage profiles** (`server/profile.py`): four flue-curing stages, with a *BARN* preset from the blueprint and a *DEMO* preset scaled to what a DHT11 can show in a room. Both can be edited on the Live page and are versioned in the database.
- **Alerts** (`server/alerts.py`): out-of-range, extreme, gas/smoke and device-offline alerts, with persistence delays, muting and acknowledgement.
- **Storage:** SQLite in WAL mode (`data/smartcure.db`) holding devices, sensors, samples, readings, alerts, control actions and an audit log, with configurable retention.
- **Dashboard** (`web/`, served by `server/api.py`): live values over server-sent events, history, alerts, stage control, device commands and CSV export (`/api/export.csv`).
- **Camera** (`server/camera.py`): relays an ESP32-CAM's MJPEG stream to many viewers, with snapshots.
- **Leaf colour** (`server/leaf.py`): learns green / yellow / dried leaf from the camera. Hold leaves of each colour in view on the Live page, capture, then train. `leaves/` holds sample leaf photos for this.
- **Discovery** (`server/discover.py`): finds the controller's COM port and ESP32-CAMs on the PC's networks.
- **Emulator** (`server/emulator.py`): speaks the controller's serial protocol over TCP, optionally in the legacy test-sketch format or with injected faults, so everything can run without hardware.

## Project layout

```
start.bat                 one-click launcher (settings at the top of the file)
scripts/smartcure.py      launcher logic: setup, checks, flashing, start-up menu
server/                   gateway: serial link, protocol, processing, alerts, DB, API, camera, leaf
web/                      dashboard (HTML, CSS, JavaScript)
config/smartcure.ini      dashboard, device, camera, alerts, calibration, water tank, storage, demo settings
firmware/
  smartcure-uno/          production Uno firmware
  uno-sensors-test.ino    original hardware test sketch; logs.txt is its captured output (used by the tests)
  README.md               wiring, protocol, flashing
leaves/                   sample leaf photos for teaching leaf colour
tests/                    unittest suite
data/, logs/, .smartcure/ runtime database, logs and setup state (gitignored)
```

## Requirements

- Windows with Python 3. The launcher can install Python; the only package needed is `pyserial`, and the rest is the standard library.
- Arduino Uno with DHT11 on D2, MQ-2 (analog A1, digital D3) and a buzzer on D7. See [firmware/README.md](firmware/README.md).
- Optional: an ESP32-CAM running the stock CameraWebServer sketch (stream on `:81/stream`).

## Running

```bat
start.bat                         set up if needed, then launch
start.bat --emulator              run without hardware
start.bat --setup                 redo setup
start.bat --check                 run the setup checks only
start.bat --flash                 compile and upload the Uno firmware
start.bat --settings              pick the serial port and camera now
start.bat --serial COM5 --camera 192.168.137.201 --port 8080 --no-browser
start.bat --local                 serve the dashboard to this PC only
```

On the first run the launcher:

1. finds or installs Python and pyserial;
2. writes the config and creates the database;
3. checks the camera and the Uno. If the board still runs the test sketch, it installs the SmartCure firmware.

At every start it shows the chosen COM port and camera for a few seconds; press **C** to pick others. Port and camera settings are taken in this order: command-line flag, then the remembered start-up choice, then `start.bat` settings, then `config/smartcure.ini`.

The dashboard runs on port 5173 by default (`[dashboard]` in `config/smartcure.ini`). With network access on, phones and other PCs on the same Wi-Fi or hotspot can open it; the addresses are shown at start-up.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite covers the protocol and processing units, the launcher, leaf classification, and an integration test of the gateway against the emulator.
