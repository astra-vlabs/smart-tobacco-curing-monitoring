"""HTTP server: the dashboard's static files plus the REST API, live events (SSE),
the camera relay and CSV export."""

from __future__ import annotations

import csv
import http.server
import io
import json
import logging
import mimetypes
import queue
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .gateway import CommandError, Gateway, alert_json

log = logging.getLogger("smartcure.http")

APP_ID = "smartcure"
MAX_BODY = 16 * 1024

# Windows can map .js to text/plain through the registry, which makes browsers
# refuse ES modules. Pin the types the dashboard relies on.
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
}

QUIET = ("/api/events", "/api/camera/stream", "/api/live", "/api/status")


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def make_handler(gw: Gateway, web_dir: Path):
    class Handler(http.server.SimpleHTTPRequestHandler):
        server_version = "SmartCure"

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(web_dir), **kwargs)

        # ---------- plumbing ----------

        def guess_type(self, path):
            return MIME.get(Path(str(path)).suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def log_message(self, fmt, *args):
            if not self.path.startswith(QUIET):
                log.info("%s %s", self.address_string(), fmt % args)

        def _json(self, data, status: int = 200) -> None:
            body = json.dumps(data, separators=(",", ":"), default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ApiError(413, "Request body too large.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                raise ApiError(400, "Body must be JSON.") from None
            if not isinstance(data, dict):
                raise ApiError(400, "Body must be a JSON object.")
            return data

        def _dispatch(self, routes) -> bool:
            path = urlsplit(self.path).path
            for pattern, fn in routes:
                m = re.fullmatch(pattern, path)
                if m:
                    try:
                        fn(*m.groups())
                    except ApiError as e:
                        self._json({"error": str(e)}, e.status)
                    except CommandError as e:
                        self._json({"error": str(e)}, 400)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    except Exception as e:
                        log.exception("API error on %s", path)
                        try:
                            self._json({"error": f"Server error: {e}"}, 500)
                        except OSError:
                            pass
                    return True
            return False

        def _query(self) -> dict:
            return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

        # ---------- GET ----------

        def do_GET(self):
            routes = [
                (r"/__smartcure/health", lambda: self._json({"app": APP_ID})),
                (r"/api/status", lambda: self._json(gw.status())),
                (r"/api/live", self.get_live),
                (r"/api/readings", self.get_readings),
                (r"/api/alerts", self.get_alerts),
                (r"/api/commands", lambda: self._json({"commands": gw.db.commands()})),
                (r"/api/events", self.get_events),
                (r"/api/camera", lambda: self._json(gw.camera.status())),
                (r"/api/camera/stream", self.get_camera_stream),
                (r"/api/camera/snapshot", self.get_snapshot),
                (r"/api/export\.csv", self.get_export),
                (r"/api/leaf", lambda: self._json(gw.leaf.status())),
                (r"/api/leaf/photo/(\w+)", self.get_leaf_photo),
            ]
            if not self._dispatch(routes):
                if self.path.startswith("/api/"):
                    self._json({"error": "Not found."}, 404)
                else:
                    super().do_GET()

        def get_live(self):
            self._json({
                "status": gw.status(),
                "reading": gw.latest.to_json() if gw.latest else None,
                "alerts": [alert_json(a) for a in gw.db.alerts(limit=30)],
                "leaf": gw.leaf.status(),
            })

        def get_readings(self):
            q = self._query()
            try:
                minutes = max(1.0, min(60 * 24 * 90, float(q.get("minutes", 60))))
                points = max(10, min(2000, int(q.get("points", 360))))
            except ValueError:
                raise ApiError(400, "minutes and points must be numbers.") from None
            now = time.time()
            bucket = max(1.0, minutes * 60 / points)
            series = gw.db.history(gw.device_id, now - minutes * 60, now, bucket)
            stats = gw.db.stats(gw.device_id, now - minutes * 60)
            self._json({"minutes": minutes, "bucket_s": bucket, "points": series, "stats": stats})

        def get_alerts(self):
            q = self._query()
            open_only = q.get("state") == "open"
            limit = max(1, min(500, int(q.get("limit", 100)))) if q.get("limit", "100").isdigit() else 100
            self._json({"alerts": [alert_json(a) for a in gw.db.alerts(open_only=open_only, limit=limit)]})

        def get_events(self):
            q = gw.hub.subscribe()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            def send(event, payload):
                self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode())
                self.wfile.flush()

            try:
                send("status", json.dumps(gw.status(), default=str))
                if gw.latest:
                    send("reading", json.dumps(gw.latest.to_json()))
                while not gw._stop.is_set():
                    try:
                        event, payload = q.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        continue
                    send(event, payload)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                gw.hub.unsubscribe(q)

        def get_camera_stream(self):
            if not gw.camera.url:
                raise ApiError(404, "No camera is configured. Set CAMERA in start.bat.")
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=smartcureframe")
            self.end_headers()
            with gw.camera.viewer() as frames:
                for frame in frames:
                    self.wfile.write(b"--smartcureframe\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(frame)).encode() + b"\r\n\r\n" + frame + b"\r\n")
                    self.wfile.flush()

        def get_snapshot(self):
            frame = gw.camera.snapshot()
            if not frame:
                raise ApiError(503, gw.camera.error or "No camera image available.")
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(frame)))
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self.send_header("Content-Disposition", f'inline; filename="barn-{stamp}.jpg"')
            self.end_headers()
            self.wfile.write(frame)

        def get_leaf_photo(self, label):
            photo = gw.leaf.latest_photo(label)
            if not photo:
                raise ApiError(404, "No photo of that colour yet.")
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(photo)))
            self.end_headers()
            self.wfile.write(photo)

        def get_export(self):
            q = self._query()
            try:
                hours = max(1.0, min(24 * 90, float(q.get("hours", 24))))
            except ValueError:
                raise ApiError(400, "hours must be a number.") from None
            rows = gw.db.export_rows(gw.device_id, time.time() - hours * 3600)
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(["recorded_at", "seq", "temperature_c", "temperature_quality", "humidity_pct",
                        "humidity_quality", "gas_adc", "gas_quality", "water_adc", "alarm", "buzzer"])
            as_int = lambda v: None if v is None else int(v)
            for r in rows:
                w.writerow([datetime.fromtimestamp(r["recorded_at"]).isoformat(timespec="seconds"), r["seq"],
                            r["temp"], r["temp_q"], r["hum"], r["hum_q"], as_int(r["gas"]), r["gas_q"],
                            as_int(r["water"]), r["alarm"], r["buzzer"]])
            body = out.getvalue().encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition",
                             f'attachment; filename="smartcure-{datetime.now():%Y%m%d-%H%M}.csv"')
            self.end_headers()
            self.wfile.write(body)

        # ---------- POST ----------

        def do_POST(self):
            routes = [
                (r"/api/alerts/(\d+)/ack", self.post_ack),
                (r"/api/device/command", self.post_command),
                (r"/api/stage", self.post_stage),
                (r"/api/stage/params", self.post_stage_params),
                (r"/api/stage/preset", self.post_stage_preset),
                (r"/api/leaf/capture", lambda: self.post_leaf(lambda b: gw.leaf.capture(str(b.get("label"))))),
                (r"/api/leaf/train", lambda: self.post_leaf(lambda b: gw.leaf.train())),
                (r"/api/leaf/undo", lambda: self.post_leaf(lambda b: gw.leaf.undo())),
                (r"/api/leaf/clear", lambda: self.post_leaf(lambda b: gw.leaf.clear())),
            ]
            if not self._dispatch(routes):
                self._json({"error": "Not found."}, 404)

        def post_ack(self, alert_id):
            body = self._body()
            by = str(body.get("by") or "dashboard")[:40]
            self._json(gw.acknowledge(int(alert_id), by))

        def post_command(self):
            body = self._body()
            result = gw.command(body.get("command", ""), body.get("value"), source=str(body.get("by") or "dashboard")[:40])
            self._json(result, 200 if result["ok"] else 502)

        def post_leaf(self, action):
            """Leaf-colour actions answer with their result and the new leaf status."""
            body = self._body()
            try:
                result = action(body)
            except ValueError as e:
                raise ApiError(400, str(e)) from None
            gw.db.audit(str(body.get("by") or "dashboard")[:40], f"leaf {urlsplit(self.path).path.rsplit('/', 1)[-1]}",
                        json.dumps(result) if result else None)
            self._json({"result": result, "leaf": gw.leaf.status()})

        def post_stage_params(self):
            body = self._body()
            result = gw.set_stage_params(str(body.get("stage")), body.get("params"),
                                         by=str(body.get("by") or "dashboard")[:40])
            self._json({**result, "status": gw.status()})

        def post_stage_preset(self):
            body = self._body()
            result = gw.use_preset(str(body.get("preset")), by=str(body.get("by") or "dashboard")[:40])
            self._json({**result, "status": gw.status()})

        def post_stage(self):
            body = self._body()
            result = gw.set_stage(body.get("stage"), by=str(body.get("by") or "dashboard")[:40])
            self._json({**result, "status": gw.status()})

    return Handler


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address):
        # Browsers drop connections all the time (closed tabs, reloads); that is not an error.
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        log.exception("Request from %s failed", client_address[0])


def make_server(gw: Gateway, web_dir: Path, host: str, port: int) -> Server:
    return Server((host, port), make_handler(gw, web_dir))
