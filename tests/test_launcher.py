"""Launcher start-up menu: remembered port/camera choice, the pickers and network parsing.
Run all tests with:  python -m unittest discover -s tests -v
"""

import importlib.util
import ipaddress
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import discover                                        # noqa: E402

spec = importlib.util.spec_from_file_location("launcher", ROOT / "scripts" / "smartcure.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)

CAM = "http://192.168.137.201:81/stream"


def args(**kw):
    a = dict(serial=None, camera=None, emulator=False, settings=False, port=None, local=False)
    a.update(kw)
    return SimpleNamespace(**a)


class Scripted:
    """Stands in for ask(): returns the given answers in order and records the prompts."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0)


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / ".smartcure"
        for name, value in (("STATE_DIR", state), ("CHOICES", state / "choices.json"),
                            ("CONFIG", Path(tmp.name) / "smartcure.ini")):
            p = mock.patch.object(launcher, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"SMARTCURE_SERIAL_PORT": "COM10",
                                           "SMARTCURE_CAMERA": "192.168.137.201"})
        env.start()
        self.addCleanup(env.stop)
        out = mock.patch.object(launcher, "say", lambda *a: None)
        out.start()
        self.addCleanup(out.stop)

    def test_defaults_come_from_start_bat(self):
        defaults, _ = launcher.default_settings()
        self.assertEqual(defaults, {"serial_port": "COM10", "camera_url": CAM})

    def test_choice_is_remembered(self):
        defaults, _ = launcher.default_settings()
        launcher.save_choice({"serial_port": "COM5", "camera_url": CAM}, defaults)
        self.assertEqual(launcher.saved_choice(defaults), {"serial_port": "COM5"})
        launcher.choose_settings(args())   # not at a console: applied without the menu
        self.assertEqual(os.environ["SMARTCURE_SERIAL_PORT"], "COM5")
        self.assertEqual(os.environ["SMARTCURE_CAMERA"], CAM)

    def test_editing_start_bat_beats_an_old_choice(self):
        defaults, _ = launcher.default_settings()
        launcher.save_choice({"serial_port": "COM5", "camera_url": CAM}, defaults)
        os.environ["SMARTCURE_SERIAL_PORT"] = "COM7"
        new_defaults, _ = launcher.default_settings()
        self.assertEqual(launcher.saved_choice(new_defaults), {})
        self.assertFalse(launcher.CHOICES.exists())

    def test_picking_the_defaults_forgets_the_choice(self):
        defaults, _ = launcher.default_settings()
        launcher.save_choice({"serial_port": "COM5", "camera_url": "off"}, defaults)
        self.assertTrue(launcher.CHOICES.exists())
        launcher.save_choice(dict(defaults), defaults)
        self.assertFalse(launcher.CHOICES.exists())

    def test_flags_win_over_the_choice(self):
        defaults, _ = launcher.default_settings()
        launcher.save_choice({"serial_port": "COM5", "camera_url": "off"}, defaults)
        a = args(serial="COM3")
        launcher.choose_settings(a)
        cfg = launcher.load_config(a)
        self.assertEqual(cfg.serial_port, "COM3")
        self.assertIsNone(cfg.camera_url)       # "off" from the remembered choice

    def test_network_setting(self):
        self.assertEqual(launcher.load_config(args()).host, "127.0.0.1")     # config file default
        os.environ["SMARTCURE_NETWORK"] = "on"
        self.assertEqual(launcher.load_config(args()).host, "0.0.0.0")
        self.assertEqual(launcher.load_config(args(local=True)).host, "127.0.0.1")
        os.environ["SMARTCURE_NETWORK"] = "Off"
        self.assertEqual(launcher.load_config(args()).host, "127.0.0.1")
        os.environ["SMARTCURE_NETWORK"] = "yes please"
        with self.assertRaises(launcher.SetupError):
            launcher.load_config(args())

    def test_pick_port(self):
        ports = [discover.Port("COM4", "USB-SERIAL CH340", "no controller data"),
                 discover.Port("COM10", "Arduino Uno", "SmartCure controller"),
                 discover.Port("COM9", "Bluetooth", "Bluetooth link", bluetooth=True)]
        with mock.patch.object(discover, "serial_ports", lambda: ports):
            # options: 1 COM4, 2 COM10, 3 COM7 (current, unplugged), 4 auto
            for answers, expected in ((["2"], "COM10"), (["9", "com6"], "COM6"), ([""], "COM7"),
                                      (["4"], "auto"), (["3"], "COM7")):
                ask = Scripted(*answers)
                with mock.patch.object(launcher, "ask", ask):
                    self.assertEqual(launcher.pick_port("COM7", "COM10"), expected)
                self.assertIn("1-4", ask.prompts[0])

    def test_pick_camera(self):
        hotspot = ipaddress.IPv4Network("192.168.137.0/24")
        sweeps = []

        def find_cameras(nets, also=(), sweep=False):
            sweeps.append(sweep)
            return ["192.168.137.201", "192.168.137.90"] if sweep else ["192.168.137.201"]

        found = mock.patch.multiple(discover, local_networks=lambda: [hotspot],
                                    arp_neighbours=lambda: ["192.168.137.57"], find_cameras=find_cameras,
                                    camera_at=lambda host, timeout=3.0, tries=1: True)
        # options: 1 .201 camera, 2 .57 hotspot device, 3 off
        cases = ((["1"], CAM), (["2"], "http://192.168.137.57:81/stream"), (["3"], "off"),
                 ([""], CAM), (["camera", "192.168.137.88"], "http://192.168.137.88:81/stream"),
                 (["7", "off"], "off"), (["192.168.137.9:8080"], "http://192.168.137.9:8080/stream"),
                 (["S", "2"], "http://192.168.137.90:81/stream"))   # a full search finds a second camera
        with found:
            for answers, expected in cases:
                sweeps.clear()
                with mock.patch.object(launcher, "ask", Scripted(*answers)):
                    self.assertEqual(launcher.pick_camera(CAM, CAM), expected)
                self.assertEqual(sweeps, [False, True] if answers[0] == "S" else [False])


class DiscoveryTests(unittest.TestCase):
    def test_parse_arp(self):
        text = """
Interface: 192.168.137.1 --- 0xc
  Internet Address      Physical Address      Type
  192.168.137.201       5c-01-3b-87-b1-98     static
  192.168.137.255       ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static

Schnittstelle: 192.168.18.92 --- 0x9
  Internetadresse       Physische Adresse     Typ
  192.168.18.1          20-df-73-8c-b9-4c     dynamisch
"""
        self.assertEqual(discover.parse_arp(text), ["192.168.137.201", "192.168.18.1"])

    def test_port_notes(self):
        self.assertEqual(discover._port_note("smartcure", None), "SmartCure controller")
        self.assertIn("ESP32-CAM", discover._port_note(None, discover.CH340_VID))
        self.assertIn("in use", discover._port_note("busy", 0x2341))

    def test_network_addresses(self):
        addrs = {"192.168.137.1", "127.0.0.1", "169.254.3.4", "172.20.0.1", "8.8.8.8", "192.168.18.92"}
        labelled = launcher.label_addresses(addrs, "192.168.18.92")
        self.assertEqual([ip for ip, _ in labelled], ["192.168.18.92", "192.168.137.1", "172.20.0.1"])
        self.assertIn("Wi-Fi", labelled[0][1])
        self.assertIn("hotspot", labelled[1][1])

    def test_camera_label(self):
        self.assertEqual(launcher.camera_label(CAM), "192.168.137.201")
        self.assertEqual(launcher.camera_label("http://10.0.0.5:8080/mjpeg"), "http://10.0.0.5:8080/mjpeg")
        self.assertEqual(launcher.camera_label("off"), "off")


if __name__ == "__main__":
    unittest.main()
