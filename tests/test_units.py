"""Unit tests: protocol, validation, calculations, alert rules and the database.
Run all tests with:  python -m unittest discover -s tests -v
"""

import math
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import calc, config as config_mod, profile            # noqa: E402
from server.alerts import AlertEngine                              # noqa: E402
from server.calc import TankConfig, tank_reading                   # noqa: E402
from server.db import Database                                     # noqa: E402
from server.processing import Calibration, Processor               # noqa: E402
from server.protocol import (LineDecoder, ProtocolError, checksum, frame,  # noqa: E402
                             parse_framed)


def reading(**kw):
    msg = {"type": "reading", "seq": 1, "up": 1000, "t": 30.7, "h": 31.0, "dht": 1, "dhtf": 0,
           "gas": 281, "gd": 0, "alarm": 0, "buz": 0, "mute": 0, "warm": 0, "thr": 400}
    msg.update(kw)
    return msg


class ProtocolTests(unittest.TestCase):
    def test_round_trip(self):
        msg = reading(gas=646, alarm=1, buz=1)
        self.assertEqual(parse_framed(frame(msg)), msg)

    def test_checksum_is_crc8_smbus(self):
        self.assertEqual(checksum("123456789"), 0xF4)        # standard CRC-8/SMBUS check value
        payload = '{"type":"ack","cmd":"PING","ok":1}'
        self.assertTrue(frame({"type": "ack", "cmd": "PING", "ok": 1}).endswith(f"*{checksum(payload):02X}"))

    def test_corrupted_lines_are_rejected(self):
        good = frame(reading())
        with self.assertRaises(ProtocolError):
            parse_framed(good[:-2] + "00" if not good.endswith("00") else good[:-2] + "01")
        with self.assertRaises(ProtocolError):
            parse_framed(good.replace("30.7", "37.0"))          # swapped digits (XOR would miss this)
        with self.assertRaises(ProtocolError):
            parse_framed(good.replace('"gas":281', '"gas":28'))  # dropped character
        with self.assertRaises(ProtocolError):
            parse_framed(good.split("*")[0])                    # checksum missing
        with self.assertRaises(ProtocolError):
            parse_framed('{"t":1*' + format(checksum('{"t":1'), "02X"))  # bad JSON

    def test_verified_logs_parse_exactly(self):
        """firmware/logs.txt is the output captured from the real hardware."""
        decoder = LineDecoder()
        msgs = [m for line in (ROOT / "firmware" / "logs.txt").read_text().splitlines()
                if (m := decoder.decode(line))]
        self.assertEqual(msgs[0]["type"], "hello")
        readings = [m for m in msgs if m["type"] == "reading"]
        self.assertEqual([(r["t"], r["h"], r["gas"], r["gd"], r["buz"]) for r in readings],
                         [(30.7, 31.0, 646, 0, 1), (30.7, 31.0, 437, 0, 1), (30.7, 31.0, 281, 0, 0)])

    def test_legacy_dht_failure(self):
        decoder = LineDecoder()
        lines = ["------------------------", "DHT11 reading failed!", "MQ-2 Analog: 300",
                 "MQ-2 Digital: 1", "Gas threshold not exceeded.", "BUZZER: OFF"]
        out = [m for line in lines if (m := decoder.decode(line))]
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0]["t"])
        self.assertEqual(out[0]["dht"], 0)


class ProcessingTests(unittest.TestCase):
    def test_baseline_alarm_rule(self):
        """Verified behaviour: alarm/buzzer at MQ-2 analog >= 400."""
        p = Processor()
        for gas, alarm in ((646, True), (437, True), (400, True), (399, False), (281, False)):
            s = p.process({k: v for k, v in reading(gas=gas).items() if k != "alarm"})
            self.assertEqual(s.alarm, alarm, gas)

    def test_dht_failure_is_rejected_not_zero(self):
        s = Processor().process(reading(t=None, h=None, dht=0, dhtf=4))
        self.assertIsNone(s.temp)
        self.assertEqual(s.quality["temp"], "rejected")
        self.assertEqual(s.quality["hum"], "rejected")
        self.assertIsNone(s.wet_bulb)
        self.assertEqual(s.dht_failures, 4)

    def test_out_of_range_values(self):
        p = Processor()
        self.assertEqual(p.process(reading(t=55.0)).quality["temp"], "suspect")     # beyond DHT11
        self.assertEqual(p.process(reading(t=120.0, dht=2)).quality["temp"], "rejected")
        self.assertEqual(p.process(reading(h=10.0)).quality["hum"], "suspect")
        self.assertEqual(p.process(reading(h=140.0)).quality["hum"], "rejected")
        self.assertEqual(p.process(reading(gas=1023)).quality["gas"], "suspect")
        self.assertEqual(p.process(reading(gas=2000)).quality["gas"], "rejected")
        self.assertEqual(p.process(reading(gas=300, warm=1)).quality["gas"], "suspect")

    def test_step_check_and_median(self):
        p = Processor()
        p.process(reading(t=30.0))
        p.process(reading(t=30.2))
        spike = p.process(reading(t=41.0))
        self.assertEqual(spike.quality["temp"], "suspect")
        self.assertEqual(spike.temp, 30.2)       # the median of 30.0, 30.2, 41.0 hides the spike

    def test_calibration_offsets(self):
        p = Processor(Calibration(temperature_offset=-0.5, humidity_offset=2.0))
        s = p.process(reading(t=30.7, h=31.0))
        self.assertEqual((s.temp, s.hum), (30.2, 33.0))

    def test_derived_wet_bulb(self):
        s = Processor().process(reading(t=30.7, h=31.0))
        self.assertTrue(15 < s.wet_bulb < 20, s.wet_bulb)
        self.assertAlmostEqual(s.depression, round(30.7 - s.wet_bulb, 1))


class CalcTests(unittest.TestCase):
    def test_wet_bulb_inverts_relative_humidity(self):
        for db, wb in ((36.5, 35.0), (41.2, 37.9), (65.0, 42.0), (25.0, 18.0)):
            rh = calc.relative_humidity(db, wb)
            self.assertAlmostEqual(calc.wet_bulb(db, rh), wb, places=2)

    def test_saturated_air(self):
        self.assertEqual(calc.wet_bulb(30.0, 100.0), 30.0)
        self.assertAlmostEqual(calc.dew_point(30.0, 100.0), 30.0, places=1)

    def test_tank_volume_cylinder(self):
        cfg = TankConfig(enabled=True, raw_empty=0, raw_full=500, sensor_bottom_cm=10, sensor_length_cm=20,
                         shape="cylinder", diameter_cm=20, height_cm=40)
        r = tank_reading(250, cfg)                       # half way up the sensor -> 10 + 10 cm
        self.assertEqual(r["level_cm"], 20.0)
        self.assertEqual(r["level_pct"], 50.0)
        area = math.pi * 10 ** 2
        self.assertAlmostEqual(r["volume_l"], round(area * 20 / 1000, 2))
        self.assertAlmostEqual(r["capacity_l"], round(area * 40 / 1000, 2))
        self.assertEqual(r["quality"], "valid")

    def test_tank_edges(self):
        cfg = TankConfig(enabled=True, raw_empty=100, raw_full=500, shape="box", length_cm=50, width_cm=20,
                         height_cm=30, sensor_bottom_cm=0, sensor_length_cm=30)
        self.assertTrue(tank_reading(100, cfg)["below_sensor"])
        self.assertEqual(tank_reading(900, cfg)["quality"], "suspect")       # beyond calibration
        self.assertEqual(tank_reading(900, cfg)["level_cm"], 30.0)           # clamped to the tank
        self.assertEqual(tank_reading(None, cfg)["quality"], "rejected")
        self.assertEqual(tank_reading(500, cfg)["volume_l"], 30.0)           # 50 x 20 x 30 cm

    def test_tank_config_validation(self):
        with self.assertRaises(ValueError):
            TankConfig(raw_empty=500, raw_full=100).validate()


class ConfigTests(unittest.TestCase):
    def test_camera_url_forms(self):
        f = config_mod.camera_stream_url
        self.assertEqual(f("192.168.137.201"), "http://192.168.137.201:81/stream")
        self.assertEqual(f("192.168.137.201:81"), "http://192.168.137.201:81/stream")
        self.assertEqual(f("http://10.0.0.5:81/stream"), "http://10.0.0.5:81/stream")
        self.assertEqual(f("http://10.0.0.5:8080/mjpeg"), "http://10.0.0.5:8080/mjpeg")
        self.assertIsNone(f(""))
        self.assertIsNone(f("off"))
        with self.assertRaises(config_mod.ConfigError):
            f("ftp://camera")
        self.assertEqual(config_mod.camera_control_url("http://192.168.137.201:81/stream"),
                         "http://192.168.137.201")

    def test_upgrade_keeps_existing_settings(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "smartcure.ini"
            path.write_text("; my note\n[dashboard]\nport = 6000\n", encoding="utf-8")
            added = config_mod.ensure_file(path)
            self.assertIn("device", added)
            text = path.read_text(encoding="utf-8")
            self.assertIn("; my note", text)
            cfg = config_mod.load(path, {"camera_url": "192.168.137.50"})
            self.assertEqual(cfg.port, 6000)
            self.assertEqual(cfg.serial_port, "COM10")
            self.assertEqual(cfg.camera_url, "http://192.168.137.50:81/stream")

    def test_invalid_values_are_explained(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "smartcure.ini"
            path.write_text("[device]\nbaud = fast\n", encoding="utf-8")
            with self.assertRaisesRegex(config_mod.ConfigError, "baud"):
                config_mod.load(path)


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.device = self.db.device("test")
        self.changes = []
        self.engine = AlertEngine(self.db, device_id_fn=lambda: self.device, persist_minutes=10,
                                  offline_seconds=30, gas_clear_seconds=30, on_change=self.changes.append)
        self.p = Processor()
        self.t0 = 1_000_000.0

    def feed(self, at, stage=None, **kw):
        s = self.p.process(reading(**kw), at=self.t0 + at)
        self.engine.evaluate(s, profile.stage(stage) if isinstance(stage, str) else stage)
        return s

    def open_types(self):
        return sorted(a["type"] for a in self.db.alerts(open_only=True))

    def test_gas_alarm_is_immediate_deduplicated_and_held(self):
        self.feed(0, gas=646, alarm=1)
        self.feed(2, gas=437, alarm=1)
        open_ = self.db.alerts(open_only=True)
        self.assertEqual(len(open_), 1)
        self.assertEqual(open_[0]["type"], "gas_high")
        self.assertEqual(open_[0]["severity"], "high")
        self.assertEqual(open_[0]["peak"], 646)
        self.feed(4, gas=281, alarm=0)                   # below, but not for 30 s yet
        self.assertEqual(len(self.db.alerts(open_only=True)), 1)
        self.feed(40, gas=270, alarm=0)
        self.assertEqual(len(self.db.alerts(open_only=True)), 0)
        self.assertEqual(len(self.db.alerts()), 1)        # one alert, not one per reading

    def test_stage_deviation_needs_persistence(self):
        self.feed(0, stage="yellowing", t=30.7)          # below 35 °C
        self.feed(300, stage="yellowing", t=30.7)
        self.assertFalse([a for a in self.db.alerts() if a["type"] == "db_low"])
        self.feed(601, stage="yellowing", t=30.7)
        lows = [a for a in self.db.alerts(open_only=True) if a["type"] == "db_low"]
        self.assertEqual(len(lows), 1)
        self.assertEqual(lows[0]["limit_value"], 35.0)

    def test_extreme_heat_is_immediate(self):
        self.feed(0, stage="yellowing", t=42.0)          # > 38 + 3
        self.assertIn("db_extreme", [a["type"] for a in self.db.alerts(open_only=True)])

    def test_demo_limits_trip_quickly_both_ways(self):
        demo = {"name": "Demo", "db": (30.5, 33.5), "wb": None, "extreme": 35.5, "persist_s": 10, "gas_clear_s": 10}
        for at in (0, 2, 4):
            self.feed(at, demo, t=32.0, h=30.0)
        self.assertEqual(self.open_types(), [])
        for at in (6, 8, 10, 12):                        # warmed by breath: hot and humid
            self.feed(at, demo, t=34.0, h=88.0)
        self.assertEqual(self.open_types(), [])           # not yet 10 s out of range
        self.feed(19, demo, t=34.0, h=88.0)               # the 3-sample median left the range at 8 s
        self.assertEqual(self.open_types(), ["db_high"])  # no wet-bulb alerts in Demo
        for at in (20, 21):
            self.feed(at, demo, t=37.0, h=90.0)
        self.assertEqual(self.open_types(), ["db_extreme", "db_high"])   # overheating is immediate
        for at in (30, 32, 34):
            self.feed(at, demo, t=32.0, h=40.0)
        self.assertEqual(self.open_types(), [])           # back in range: both resolve
        for at in (40, 42, 44, 56):                       # cooled with an ice pack
            self.feed(at, demo, t=29.0, h=50.0)
        lows = [a for a in self.db.alerts(open_only=True) if a["type"] == "db_low"]
        self.assertEqual((len(lows), lows[0]["limit_value"]), (1, 30.5))

    def test_demo_gas_alert_clears_sooner(self):
        demo = {"name": "Demo", "db": (30.5, 33.5), "wb": None, "gas_clear_s": 10}
        self.feed(0, demo, gas=420, alarm=1, thr=200)
        self.feed(2, demo, gas=90, alarm=0, thr=200)
        self.assertEqual(self.open_types(), ["gas_high"])
        self.feed(13, demo, gas=90, alarm=0, thr=200)
        self.assertEqual(self.open_types(), [])

    def test_dht_fault_after_three_failures(self):
        for i in range(2):
            self.feed(i * 2, t=None, h=None, dht=0)
        self.assertFalse(self.db.alerts(open_only=True))
        self.feed(6, t=None, h=None, dht=0)
        self.assertEqual(self.db.alerts(open_only=True)[0]["type"], "dht_fault")
        self.feed(8)
        self.assertFalse(self.db.alerts(open_only=True))

    def test_offline_and_recovery(self):
        self.feed(0)
        self.engine.check_offline(self.t0 + 31, self.t0, stage_active=True)
        a = self.db.alerts(open_only=True)[0]
        self.assertEqual((a["type"], a["severity"]), ("controller_offline", "high"))
        self.feed(40)
        self.assertFalse(self.db.alerts(open_only=True))

    def test_acknowledge_and_reload(self):
        self.feed(0, gas=700, alarm=1)
        alert_id = self.db.alerts(open_only=True)[0]["id"]
        self.engine.acknowledge(alert_id, "Tendai", now=self.t0 + 5)
        again = AlertEngine(self.db, device_id_fn=lambda: self.device)      # e.g. after a restart
        self.assertEqual(again.open["gas_high"]["ack_by"], "Tendai")

    def test_water_low(self):
        tank = TankConfig(enabled=True, raw_empty=0, raw_full=500, sensor_length_cm=40, height_cm=40)
        p = Processor(tank=tank)
        for at in (0, 30, 61):
            self.engine.evaluate(p.process(reading(w=50), at=self.t0 + at), None)   # 10 %
        self.assertEqual(self.db.alerts(open_only=True)[0]["type"], "water_low")


class StageTests(unittest.TestCase):
    """Gateway side of the stages: each stage's own limits and gas alarm level, presets,
    the Demo stage around the room, and the controller's own gas level put back after."""

    def setUp(self):
        import tempfile
        from server.config import Config
        from server.gateway import Gateway
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.gw = Gateway(Config(database=Path(tmp.name) / "t.db"), start_link=False)
        self.addCleanup(self.gw.stop)
        self.online, self.sent = True, []
        self.gw.online = lambda: self.online

        def command(name, value=None, source="dashboard"):
            self.sent.append((name, value))
            if self.online and name == "threshold":
                self.gw.device_info["threshold"] = value         # as the firmware's ack does
            return {"ok": self.online, "error": None if self.online else "Controller is not connected"}
        self.gw.command = command
        self.t = 1_000_000.0
        self.gw.on_message({"type": "hello", "fw": "1.0.0", "threshold": 400}, at=self.t)
        self.feed(10, t=32.0, gas=80)

    def feed(self, n, **kw):
        for i in range(n):
            self.t += 2
            self.gw.on_message(reading(seq=i, **kw), at=self.t)

    def wait_for(self, predicate):
        end = time.time() + 5
        while not predicate() and time.time() < end:
            time.sleep(0.05)
        return predicate()

    # ---------- curing stages ----------

    def test_demo_limits_by_default_and_each_stage_has_its_own(self):
        status = self.gw.status()
        self.assertEqual(status["profile"]["preset"], "demo")
        stages = {s["id"]: s for s in status["stages"]}
        self.assertEqual([stages[k]["db"] for k in ("yellowing", "colour", "leaf", "stem")],
                         [[28, 32], [32, 35], [35, 38], [38, 42]])
        self.assertTrue(all(stages[k]["extreme"] <= 50 for k in profile.NAMES))   # within the DHT11

        res = self.gw.set_stage("leaf")                         # the 32 C room is too cold for leaf drying
        self.assertEqual(res["stage"]["db"], (35.0, 38.0))
        self.assertEqual(self.sent, [("threshold", 300)])
        self.assertIn("Gas alarm at 300", res["note"])
        self.feed(7, t=32.0, thr=300)                           # 14 s: past the 10 s delay
        self.assertIn("db_low", self.gw.alerts.open)
        self.gw.set_stage("yellowing")                          # the same room is fine for yellowing
        self.feed(7, t=32.0, thr=250)
        self.assertNotIn("db_low", self.gw.alerts.open)
        self.assertEqual(self.sent[-1], ("threshold", 250))
        self.feed(3, t=35.0, h=85.0, thr=250)                   # breath: above 34 C overheats at once
        self.assertIn("db_extreme", self.gw.alerts.open)

    def test_editing_a_stage_makes_a_new_version_and_applies_its_gas_level(self):
        self.gw.set_stage("colour")
        v = self.gw.status()["profile"]["version"]
        res = self.gw.set_stage_params("colour", {"db_lo": 30, "db_hi": 33.5, "extreme": 36, "wb_lo": "",
                                                  "wb_hi": "", "gas": 180, "delay_s": 5}, by="Tendai")
        self.assertEqual(res["params"], {"db": [30.0, 33.5], "extreme": 36.0, "wb": None, "gas": 180, "delay_s": 5})
        self.assertEqual(self.sent[-1], ("threshold", 180))
        prof = self.gw.status()["profile"]
        self.assertEqual((prof["version"], prof["preset"], prof["updated_by"]), (v + 1, "custom", "Tendai"))
        self.assertEqual(self.gw.stage()["persist_s"], 5)
        self.gw.set_stage_params("stem", {"db_lo": 38, "db_hi": 42, "extreme": 44, "gas": 320})
        self.assertEqual(self.sent[-1], ("threshold", 180))     # not the active stage: nothing sent

    def test_bad_limits_are_explained(self):
        from server.gateway import CommandError
        for params, words in (({"db_lo": 33, "db_hi": 30, "extreme": 40}, "below too hot"),
                              ({"db_lo": 28, "db_hi": 32, "extreme": 31}, "above too hot"),
                              ({"db_lo": 28, "db_hi": 32, "extreme": 34, "wb_lo": 20}, "both wet-bulb"),
                              ({"db_lo": 28, "db_hi": 32, "extreme": 34, "wb_lo": 20, "wb_hi": 33}, "cannot be above"),
                              ({"db_lo": 28, "db_hi": 32, "extreme": 34, "gas": 20}, "between 50 and 1023"),
                              ({"db_lo": "warm", "db_hi": 32, "extreme": 34}, "must be a number")):
            with self.assertRaisesRegex(CommandError, words):
                self.gw.set_stage_params("yellowing", params)

    def test_barn_preset_and_back(self):
        self.gw.set_stage("yellowing")
        res = self.gw.use_preset("barn")
        self.assertEqual(self.gw.stage()["db"], (35.0, 38.0))
        self.assertEqual(self.gw.stage()["wb"], (33.0, 36.0))
        self.assertNotIn("persist_s", self.gw.stage())          # barn: [alerts] persist_minutes
        self.assertEqual(self.sent[-1], ("threshold", 400))
        self.assertIn("400", res["note"])
        self.gw.use_preset("demo")
        self.assertEqual(self.gw.stage()["db"], (28.0, 32.0))
        self.assertEqual(self.gw.status()["profile"]["preset"], "demo")

    def test_limits_survive_a_restart(self):
        from server.gateway import Gateway
        self.gw.set_stage_params("leaf", {"db_lo": 34, "db_hi": 37, "extreme": 39})
        again = Gateway(self.gw.cfg, start_link=False)
        self.addCleanup(again.stop)
        self.assertEqual(again.profiles["stages"]["leaf"]["db"], [34.0, 37.0])

    def test_not_curing_puts_back_the_controllers_own_level(self):
        self.gw.set_stage("yellowing")
        self.gw.set_stage("stem")
        res = self.gw.set_stage(None)
        self.assertEqual([v for _, v in self.sent], [250, 300, 400])
        self.assertIn("back to 400", res["note"])
        self.assertIsNone(self.gw.gas_base)

    # ---------- the Demo stage ----------

    def test_demo_follows_the_room_and_lowers_the_gas_level(self):
        res = self.gw.set_stage("demo")
        st = res["stage"]
        self.assertEqual((st["db"], st["extreme"], st["wb"]), ((30.5, 33.5), 35.5, None))
        self.assertEqual(self.sent, [("threshold", 200)])                 # rests at 80, + 120
        self.assertIn("200", res["note"])
        self.assertEqual(self.gw.status()["gas_base"], 400)
        self.feed(8, t=35.0, h=85.0, thr=200)                              # warmed for 16 s
        self.assertIn("db_high", self.gw.alerts.open)

    def test_recentre_keeps_the_controllers_own_level(self):
        self.gw.set_stage("demo")
        self.feed(15, t=27.0, gas=100, thr=200)                           # cooler room, later
        st = self.gw.set_stage("demo")["stage"]
        self.assertEqual(st["db"], (25.5, 28.5))
        self.assertEqual(self.sent[-1], ("threshold", 220))
        self.assertEqual(self.gw.gas_base, 400)                           # not the lowered 200

    def test_level_is_put_back_after_an_outage(self):
        self.gw.set_stage("demo")
        self.online = False
        res = self.gw.set_stage(None)
        self.assertIn("once the controller is online", res["note"])
        self.assertEqual(self.gw.gas_base, 400)
        self.online = True
        self.gw.on_message({"type": "hello", "fw": "1.0.0", "threshold": 200})
        self.assertTrue(self.wait_for(lambda: self.gw.gas_base is None))
        self.assertEqual(self.sent[-1], ("threshold", 400))

    def test_alerts_set_the_beeping(self):
        raw = []
        self.gw.link.request = lambda line, timeout=3.0: (raw.append(line), {"ok": True})[1]
        self.gw.device_info["alert"] = 1
        self.gw.sync_beeping()
        self.assertEqual(self.sent, [])                            # nothing open: nothing to say
        self.gw.set_stage("leaf")                                  # 32 C room: too cold for leaf drying
        self.feed(7, t=32.0, thr=300)
        self.gw.sync_beeping()
        self.assertEqual(self.sent[-1], ("alert", 1))              # medium: slow beeping
        self.feed(3, t=41.0, h=40.0, thr=300)                      # above 40 C: overheating, high
        self.gw.sync_beeping()
        self.assertEqual(self.sent[-1], ("alert", 2))
        self.gw.sync_beeping()
        self.assertEqual(raw, [])                                  # no change, no refresh due yet
        self.gw._beep_sent -= 11
        self.gw.sync_beeping()
        self.assertEqual(raw, ["ALERT 2"])                         # refreshed so it keeps going
        for a in list(self.gw.alerts.open.values()):
            self.gw.acknowledge(a["id"], "Tendai")
        self.gw.sync_beeping()
        self.assertEqual(self.sent[-1], ("alert", 0))              # all acknowledged: quiet

    def test_gas_and_offline_alerts_are_left_to_the_uno(self):
        self.gw.device_info["alert"] = 1
        self.feed(1, gas=700, alarm=1)
        self.assertIn("gas_high", self.gw.alerts.open)
        self.assertEqual(self.gw.beeping_wanted(), (0, []))        # the Uno sounds gas itself

    def test_a_low_alert_beeps_once(self):
        raw = []
        self.gw.link.request = lambda line, timeout=3.0: (raw.append(line), {"ok": True})[1]
        self.gw.device_info["alert"] = 1
        for _ in range(3):
            self.t += 2
            self.gw.on_message(reading(t=None, h=None, dht=0), at=self.t)
        self.assertIn("dht_fault", self.gw.alerts.open)
        self.gw.sync_beeping()
        self.gw.sync_beeping()
        self.assertEqual(raw, ["BEEP"])

    def test_old_firmware_is_not_asked_to_beep(self):
        self.gw.set_stage("leaf")
        self.feed(7, t=32.0, thr=300)
        sent = len(self.sent)
        self.gw.sync_beeping()                                     # its hello had no "alert"
        self.assertEqual(len(self.sent), sent)

    def test_demo_needs_a_live_reading(self):
        from server.gateway import CommandError
        self.online = False
        with self.assertRaises(CommandError):
            self.gw.set_stage("demo")
        self.assertIsNone(self.gw.stage_id)


class AlarmHysteresisTests(unittest.TestCase):
    """Firmware alarm state machine (mirrored by the emulator). Found on the real board:
    a gas level hovering at the threshold made the buzzer chatter and cancelled silencing."""

    def run_levels(self, levels, threshold=400, mute_after=None):
        from server import emulator
        dev = emulator.Device(2000, faults=False, water=False)
        dev.threshold = threshold
        dev.seq = len(emulator.VERIFIED)          # skip the scripted opening readings
        it = iter(levels)
        dev.values = lambda: (30.0, 30.0, next(it), 0)
        out = []
        for i in range(len(levels)):
            if i == mute_after:
                self.assertEqual(dev.command("MUTE 300")["ok"], 1)
            out.append(dev.reading())
        return out

    def test_verified_sequence_unchanged(self):
        out = self.run_levels([646, 437, 281])
        self.assertEqual([(r["alarm"], r["buz"]) for r in out], [(1, 1), (1, 1), (0, 0)])

    def test_hovering_level_neither_chatters_nor_cancels_silence(self):
        # The exact pattern recorded on COM10 with the threshold at 50.
        out = self.run_levels([61, 44, 57, 36, 61, 39, 64, 32], threshold=50, mute_after=1)
        self.assertTrue(all(r["alarm"] for r in out))
        self.assertEqual([r["buz"] for r in out], [1] + [0] * 7)
        self.assertTrue(all(r["mute"] > 0 for r in out[1:]))

    def test_alert_beeping_is_held_then_stops_by_itself(self):
        from server import emulator
        dev = emulator.Device(2000, faults=False, water=False)
        self.assertEqual(dev.hello()["alert"], 1)
        self.assertEqual(dev.command("ALERT 2 1")["ok"], 1)        # high, held for 1 s
        dev.seq = len(emulator.VERIFIED)
        dev.values = lambda: (30.0, 30.0, 80, 1)
        r = dev.reading()
        self.assertEqual((r["hal"], r["buz"], r["alarm"]), (2, 1, 0))
        dev.alert_until = 0                                        # the PC stopped refreshing
        self.assertEqual(dev.reading()["hal"], 0)
        for bad in ("ALERT 3", "ALERT", "ALERT 1 0", "ALERT 1 999"):
            self.assertEqual(dev.command(bad)["ok"], 0, bad)

    def test_a_more_serious_alert_cancels_a_silence(self):
        from server import emulator
        dev = emulator.Device(2000, faults=False, water=False)
        dev.command("ALERT 1")
        dev.command("MUTE 300")
        dev.command("ALERT 1")                                     # a refresh keeps the silence
        self.assertGreater(dev.muted_s(), 0)
        dev.command("ALERT 2")                                     # worse: it must be heard
        self.assertEqual(dev.muted_s(), 0)

    def test_alarm_clears_below_release_margin_and_resets_silence(self):
        out = self.run_levels([450, 380, 374, 410], mute_after=1)
        self.assertEqual([r["alarm"] for r in out], [1, 1, 0, 1])
        self.assertEqual(out[3]["buz"], 1)        # a fresh alarm sounds again


class DatabaseTests(unittest.TestCase):
    def test_history_buckets_and_export(self):
        db = Database(":memory:")
        dev = db.device("test", firmware="1.0.0")
        p = Processor()
        t0 = time.time() - 600
        for i in range(60):
            gas = 650 if i == 10 else 250
            db.insert_sample(dev, p.process(reading(seq=i, gas=gas, alarm=int(gas >= 400), t=30 + i * 0.01),
                                            at=t0 + i * 10))
        db.insert_sample(dev, p.process(reading(t=None, h=None, dht=0), at=t0 + 900))
        pts = db.history(dev, t0 - 1, t0 + 1000, bucket_s=60)
        self.assertGreaterEqual(len(pts), 11)
        self.assertEqual(max(pt["gas_max"] for pt in pts), 650)
        self.assertEqual(sum(pt.get("alarm", 0) for pt in pts), 1)
        self.assertNotIn("temp", pts[-1])                 # the rejected reading is excluded
        rows = db.export_rows(dev, t0 - 1)
        self.assertEqual(len(rows), 61)
        self.assertEqual(rows[-1]["temp_q"], "rejected")
        stats = db.stats(dev, t0 - 1)
        self.assertEqual(stats["samples"], 61)

    def test_reading_requires_sample_and_sensor(self):
        import sqlite3
        db = Database(":memory:")
        with self.assertRaises(sqlite3.IntegrityError):
            db.conn.execute("INSERT INTO reading (sample_id, sensor_id, value, quality) VALUES (999, 999, 1, 'valid')")

    def test_retention(self):
        db = Database(":memory:")
        dev = db.device("test")
        p = Processor()
        now = time.time()
        db.insert_sample(dev, p.process(reading(), at=now - 100 * 86400))
        db.insert_sample(dev, p.process(reading(), at=now))
        self.assertEqual(db.prune(90, now=now), 1)
        self.assertEqual(len(db.export_rows(dev, 0)), 1)


if __name__ == "__main__":
    unittest.main()
