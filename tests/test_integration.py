"""End-to-end: emulated controller -> serial link -> gateway -> SQLite -> HTTP API/SSE,
plus the camera relay against a fake MJPEG camera."""

import http.server
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import emulator                             # noqa: E402
from server.api import make_server                      # noqa: E402
from server.config import Config                        # noqa: E402
from server.gateway import Gateway                      # noqa: E402

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"frame" * 40 + b"\xff\xd9"


class FakeCamera(http.server.ThreadingHTTPServer):
    """Imitates CameraWebServer: one MJPEG client at a time on /stream, /capture."""
    daemon_threads = True

    def __init__(self):
        self.busy = threading.Lock()
        self.connections = 0
        super().__init__(("127.0.0.1", 0), self._handler())

    def _handler(server):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/capture":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.end_headers()
                    self.wfile.write(FAKE_JPEG)
                    return
                if not server.busy.acquire(blocking=False):
                    self.send_error(503)               # the real sketch only serves one viewer
                    return
                server.connections += 1
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=123456789000000000000987654321")
                    self.end_headers()
                    for i in range(400):
                        part = (b"\r\n--123456789000000000000987654321\r\nContent-Type: image/jpeg\r\n"
                                b"Content-Length: " + str(len(FAKE_JPEG)).encode() + b"\r\n\r\n" + FAKE_JPEG)
                        self.wfile.write(part)
                        self.wfile.flush()
                        time.sleep(0.03)
                except OSError:
                    pass
                finally:
                    server.busy.release()
        return H


def serve_in_thread(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Stack:
    def __init__(self, legacy=False, faults=False):
        self.tmp = tempfile.TemporaryDirectory()
        self.emu = serve_in_thread(emulator.serve(0, interval=150, legacy=legacy, faults=faults, water=False, quiet=True))
        self.cam = serve_in_thread(FakeCamera())
        emu_port = self.emu.server_address[1]
        cam_port = self.cam.server_address[1]
        cfg = Config(serial_port=f"socket://127.0.0.1:{emu_port}", auto_detect=False,
                     camera_url=f"http://127.0.0.1:{cam_port}/stream", persist_minutes=0, offline_seconds=5,
                     gas_clear_seconds=0.5, database=Path(self.tmp.name) / "t.db")
        self.gw = Gateway(cfg)
        # The fake camera's /capture lives on the same port as its stream.
        self.http = serve_in_thread(make_server(self.gw, ROOT / "web", "127.0.0.1", 0))
        self.base = f"http://127.0.0.1:{self.http.server_address[1]}"
        self.gw.start()

    def get(self, path, raw=False):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            body = r.read()
            return (r, body) if raw else json.loads(body)

    def post(self, path, data):
        req = urllib.request.Request(self.base + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, predicate, timeout=10, what="condition"):
        end = time.time() + timeout
        while time.time() < end:
            v = predicate()
            if v:
                return v
            time.sleep(0.1)
        raise AssertionError(f"Timed out waiting for {what}")

    def close(self):
        self.gw.stop()
        for s in (self.http, self.emu, self.cam):
            s.shutdown()
            s.server_close()
        self.tmp.cleanup()


class FirmwareProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Stack()
        cls.s.wait(lambda: len(cls.s.gw.db.export_rows(cls.s.gw.device_id, 0)) >= 5, what="readings")

    @classmethod
    def tearDownClass(cls):
        cls.s.close()

    def test_hello_and_live_status(self):
        live = self.s.wait(lambda: (l := self.s.get("/api/live"))["status"]["device"]["firmware"] and l, what="hello")
        dev = live["status"]["device"]
        self.assertTrue(dev["online"])
        self.assertEqual(dev["firmware"], "1.1.0-emulator")
        self.assertTrue(dev["alert_beeps"])
        self.assertEqual(dev["threshold"], 400)
        self.assertIsNotNone(live["reading"]["temp"])

    def test_verified_sequence_persisted(self):
        rows = self.s.gw.db.export_rows(self.s.gw.device_id, 0)
        self.assertEqual([(r["gas"], r["alarm"]) for r in rows[:3]], [(646, 1), (437, 1), (281, 0)])
        self.assertEqual(rows[0]["temp"], 30.7)

    def test_gas_alert_raised_once(self):
        gas = [a for a in self.s.get("/api/alerts")["alerts"] if a["type"] == "gas_high"]
        self.assertGreaterEqual(len(gas), 1)
        self.assertEqual(gas[-1]["peak"], 646)
        self.assertEqual(gas[-1]["severity"], "high")

    def test_history_endpoint(self):
        data = self.s.get("/api/readings?minutes=5&points=50")
        self.assertTrue(data["points"])
        self.assertIn("temp", data["points"][-1])

    def test_commands_round_trip_to_device(self):
        status, res = self.s.post("/api/device/command", {"command": "mute", "value": 120})
        self.assertEqual(status, 200, res)
        self.assertTrue(res["ok"])
        self.assertEqual(res["ack"]["mute"], 120)
        status, res = self.s.post("/api/device/command", {"command": "mute", "value": 5000})
        self.assertEqual(status, 400)
        self.assertIn("between", res["error"])
        status, res = self.s.post("/api/device/command", {"command": "selfdestruct"})
        self.assertEqual(status, 400)
        status, res = self.s.post("/api/device/command", {"command": "unmute"})
        self.assertTrue(res["ok"])
        logged = self.s.get("/api/commands")["commands"]
        self.assertTrue(any(c["command"] == "MUTE 120" and c["ok"] == 1 for c in logged))

    def test_events_stream(self):
        with urllib.request.urlopen(self.s.base + "/api/events", timeout=10) as r:
            self.assertEqual(r.headers["Content-Type"], "text/event-stream")
            seen = set()
            end = time.time() + 5
            while time.time() < end and "reading" not in seen:
                line = r.readline().decode()
                if line.startswith("event:"):
                    seen.add(line.split(":", 1)[1].strip())
        self.assertIn("status", seen)
        self.assertIn("reading", seen)

    def test_stage_alerts(self):
        # Each stage has its own limits; stem drying (demo preset 38-42 °C) is too hot for the
        # emulator's 30-31 °C room. No delay, so the alert opens on the next reading.
        status, res = self.s.post("/api/stage/params", {"stage": "stem", "params": {
            "db_lo": 38, "db_hi": 42, "extreme": 44, "gas": 400, "delay_s": 0}})
        self.assertEqual(status, 200, res)
        self.assertEqual(res["status"]["profile"]["preset"], "custom")
        status, res = self.s.post("/api/stage/params", {"stage": "stem", "params": {"db_lo": 45, "db_hi": 40}})
        self.assertEqual(status, 400)
        self.assertIn("below too hot", res["error"])
        status, res = self.s.post("/api/stage", {"stage": "stem"})
        self.assertEqual(status, 200)
        self.assertEqual(res["status"]["stage"]["name"], "Stem drying")
        self.s.wait(lambda: any(a["type"] == "db_low" and not a["resolved_at"] and a["limit_value"] == 38
                                for a in self.s.get("/api/alerts")["alerts"]), what="db_low alert")
        status, _ = self.s.post("/api/stage", {"stage": "nonsense"})
        self.assertEqual(status, 400)
        self.s.post("/api/stage", {"stage": None})
        self.assertFalse(any(a["type"] == "db_low" for a in self.s.get("/api/alerts?state=open")["alerts"]))
        status, res = self.s.post("/api/stage/preset", {"preset": "demo"})
        self.assertEqual((status, res["status"]["profile"]["preset"]), (200, "demo"))

    def test_demo_stage_lowers_and_restores_the_gas_level(self):
        status, res = self.s.post("/api/stage", {"stage": "demo"})
        self.assertEqual(status, 200, res)
        st = res["stage"]
        self.assertEqual(st["name"], "Demo")
        self.assertTrue(29 < st["demo"]["room"] < 32, st)                # the emulator's room
        self.assertEqual(st["db"], [round(st["demo"]["room"] - 1.5, 1), round(st["demo"]["room"] + 1.5, 1)])
        level = st["demo"]["gas_threshold"]
        self.assertLess(level, 400)
        self.s.wait(lambda: self.s.get("/api/live")["reading"]["threshold"] == level, what="the lowered level")
        status, res = self.s.post("/api/stage", {"stage": None})
        self.assertEqual(status, 200, res)
        self.assertIn("back to 400", res["note"])
        self.s.wait(lambda: self.s.get("/api/status")["device"]["threshold"] == 400, what="the level put back")

    def test_alerts_make_the_uno_beep_until_acknowledged(self):
        self.s.post("/api/stage/params", {"stage": "stem", "params": {
            "db_lo": 38, "db_hi": 42, "extreme": 44, "gas": 400, "delay_s": 0}})
        self.s.post("/api/stage", {"stage": "stem"})                 # the 30-31 C room is too cold
        alert = self.s.wait(lambda: next((a for a in self.s.get("/api/alerts?state=open")["alerts"]
                                          if a["type"] == "db_low"), None), what="db_low alert")
        self.s.wait(lambda: self.s.get("/api/live")["reading"]["alert_level"] == 1, what="slow beeping")
        status, _ = self.s.post(f"/api/alerts/{alert['id']}/ack", {"by": "Tester"})
        self.assertEqual(status, 200)
        self.s.wait(lambda: self.s.get("/api/live")["reading"]["alert_level"] == 0, what="beeping stopped")
        logged = [c["command"] for c in self.s.get("/api/commands")["commands"]]
        self.assertIn("ALERT 1", logged)
        self.assertIn("ALERT 0", logged)
        self.s.post("/api/stage", {"stage": None})

    def test_acknowledge(self):
        alert = self.s.get("/api/alerts")["alerts"][-1]
        status, res = self.s.post(f"/api/alerts/{alert['id']}/ack", {"by": "Tester"})
        self.assertEqual(status, 200)
        self.assertEqual(res["alert"]["ack_by"], "Tester")
        status, _ = self.s.post("/api/alerts/99999/ack", {})
        self.assertEqual(status, 400)

    def test_csv_export(self):
        r, body = self.s.get("/api/export.csv?hours=1", raw=True)
        text = body.decode("utf-8-sig").splitlines()
        self.assertTrue(text[0].startswith("recorded_at,seq,temperature_c"))
        self.assertIn(",646,", text[1])

    def test_static_files_and_mime(self):
        r, _ = self.s.get("/assets/js/app.js", raw=True)
        self.assertIn("javascript", r.headers["Content-Type"])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.s.get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_camera_relay_serves_two_viewers(self):
        def first_frame(out):
            with urllib.request.urlopen(self.s.base + "/api/camera/stream", timeout=10) as r:
                data = b""
                while b"\xff\xd9" not in data:
                    data += r.read(64)
                out.append(data)

        results = []
        threads = [threading.Thread(target=first_frame, args=(results,)) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(results), 2)
        for data in results:
            self.assertIn(FAKE_JPEG, data)
        self.assertEqual(self.s.cam.connections, 1)           # one upstream connection for both viewers
        r, body = self.s.get("/api/camera/snapshot", raw=True)
        self.assertEqual(r.headers["Content-Type"], "image/jpeg")
        self.assertTrue(body.startswith(b"\xff\xd8"))


class LegacyAndFaultTests(unittest.TestCase):
    def test_unflashed_board_text_is_ingested(self):
        s = Stack(legacy=True)
        try:
            s.wait(lambda: len(s.gw.db.export_rows(s.gw.device_id, 0)) >= 3, what="legacy readings")
            rows = s.gw.db.export_rows(s.gw.device_id, 0)
            self.assertEqual([r["gas"] for r in rows[:3]], [646, 437, 281])
            self.assertEqual(s.get("/api/status")["device"]["firmware"], "uno-sensors-test")
            status, res = s.post("/api/device/command", {"command": "ping"})
            self.assertEqual(status, 502)                      # the old sketch cannot take commands
        finally:
            s.close()

    def test_faults_and_offline(self):
        s = Stack(faults=True)
        try:
            s.wait(lambda: s.gw.link.lines_bad >= 1 or len(s.gw.db.export_rows(s.gw.device_id, 0)) > 120,
                   timeout=25, what="a corrupted line")
            rows = s.gw.db.export_rows(s.gw.device_id, 0)
            self.assertTrue(all(r["temp_q"] in ("valid", "suspect", "rejected") for r in rows))
            # Pull the plug: the emulator disappears, the offline alert must follow.
            s.emu.shutdown()
            s.emu.server_close()
            s.gw.link.stop()
            s.wait(lambda: any(a["type"] == "controller_offline" for a in s.get("/api/alerts?state=open")["alerts"]),
                   timeout=15, what="offline alert")
            self.assertFalse(s.get("/api/status")["device"]["online"])
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
