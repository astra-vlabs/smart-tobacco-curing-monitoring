"""Leaf colour: colour features, captures on disk, training split by capture, and the API
end to end with a fake camera. Uses synthetic leaf photos (a leaf-shaped blob of a given
colour on a plain background, with random size, place, lighting and JPEG noise).
Run all tests with:  python -m unittest discover -s tests -v
"""

import colorsys
import http.server
import io
import json
import random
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

from server import leaf                                  # noqa: E402

SKIP = leaf.available()

# Hue (degrees), saturation and brightness ranges of each leaf colour.
COLOURS = {
    "green": ((85, 125), (0.45, 0.75), (0.35, 0.70)),
    "yellow": ((45, 60), (0.55, 0.85), (0.70, 0.95)),
    "dried": ((20, 35), (0.45, 0.75), (0.30, 0.60)),
}


def leaf_photo(label, rng, size=(320, 240)):
    """A JPEG of one leaf of `label` colour (or of the empty background for "none")."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    shade = rng.uniform(0.75, 0.95)
    img = Image.new("RGB", size, tuple(int(shade * 255 * c) for c in (1, 1, rng.uniform(0.94, 1))))
    if label != "none":
        (h0, h1), (s0, s1), (v0, v1) = COLOURS[label]
        rgb = colorsys.hsv_to_rgb(rng.uniform(h0, h1) / 360, rng.uniform(s0, s1), rng.uniform(v0, v1))
        lw, lh = rng.uniform(0.35, 0.7) * w, rng.uniform(0.35, 0.6) * h
        x, y = rng.uniform(0, w - lw), rng.uniform(0, h - lh)
        draw = ImageDraw.Draw(img)
        draw.ellipse([x, y, x + lw, y + lh], fill=tuple(int(c * 255) for c in rgb))
        draw.line([x + lw * 0.1, y + lh / 2, x + lw * 0.9, y + lh / 2], fill=tuple(int(min(1, c * 1.25) * 255) for c in rgb), width=3)
    a = np.asarray(img, dtype=np.float32)
    a *= rng.uniform(0.8, 1.15)                                  # lighting
    a += np.random.default_rng(rng.randrange(1 << 30)).normal(0, 6, a.shape)
    img = Image.fromarray(np.clip(a, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(0.6))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=rng.randint(60, 90))
    return out.getvalue()


def fill(samples, rng, captures_per_label=3, frames=12, labels=("green", "yellow", "dried")):
    for label in labels:
        for c in range(captures_per_label):
            d = samples.root / label
            d.mkdir(parents=True, exist_ok=True)
            burst = f"20261030-1200{c:02d}"
            base = rng.random()
            for i in range(frames):
                # Frames of one capture are alike: the same leaf moved a little.
                (d / f"{burst}-{i:02d}.jpg").write_bytes(leaf_photo(label, random.Random(base * 1000 + i // 4)))


@unittest.skipIf(SKIP, SKIP)
class FeatureTests(unittest.TestCase):
    def test_colour_mix_follows_the_leaf(self):
        rng = random.Random(1)
        for label, group in (("green", "green"), ("yellow", "yellow"), ("dried", "brown")):
            _, summary = leaf.measure(leaf_photo(label, rng))
            self.assertEqual(max(summary["mix"], key=summary["mix"].get), group, (label, summary))
            self.assertGreater(summary["leaf_share"], 0.05)
        _, empty = leaf.measure(leaf_photo("none", rng))
        self.assertLess(empty["leaf_share"], 0.02)                 # the plain background is not leaf

    def test_feature_vector_is_fixed_length(self):
        rng = random.Random(2)
        lengths = {len(leaf.measure(leaf_photo(lbl, rng))[0]) for lbl in ("green", "none")}
        self.assertEqual(len(lengths), 1)


@unittest.skipIf(SKIP, SKIP)
class TrainingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.samples = leaf.Samples(self.root / "samples")

    def test_trains_and_tests_on_unseen_captures(self):
        fill(self.samples, random.Random(3))
        meta = leaf.train(self.samples, self.root / "models")
        self.assertEqual(meta["version"], 1)
        self.assertEqual(sorted(meta["labels"]), ["dried", "green", "yellow"])
        test = meta["test"]
        self.assertEqual((test["captures"], test["images"], test["folds"]), (9, 108, 3))
        self.assertGreaterEqual(test["accuracy"], 0.9, test)
        model, loaded = leaf.load_latest(self.root / "models")
        self.assertEqual(loaded["version"], 1)
        rng = random.Random(99)
        for label in ("green", "yellow", "dried"):                # brand-new photos
            probs = leaf.classify(model, leaf.measure(leaf_photo(label, rng))[0])
            self.assertEqual(max(probs, key=probs.get), label, probs)
        self.assertEqual(leaf.train(self.samples, self.root / "models")["version"], 2)

    def test_a_label_with_one_capture_is_trained_but_not_tested(self):
        fill(self.samples, random.Random(7), captures_per_label=2)
        fill(self.samples, random.Random(8), captures_per_label=1, labels=("none",))
        meta = leaf.train(self.samples, self.root / "models")
        self.assertIn("none", meta["labels"])
        self.assertEqual(meta["test"]["untested"], ["none"])
        self.assertEqual(sorted(meta["test"]["recall"]), ["dried", "green", "yellow"])
        self.assertEqual(meta["test"]["captures"], 6)

    def test_one_capture_per_colour_trains_but_cannot_be_tested(self):
        fill(self.samples, random.Random(4), captures_per_label=1, labels=("green", "yellow"))
        meta = leaf.train(self.samples, self.root / "models")
        self.assertIsNone(meta["test"])

    def test_needs_two_colours(self):
        fill(self.samples, random.Random(5), captures_per_label=1, labels=("green",))
        with self.assertRaisesRegex(ValueError, "two colours"):
            leaf.train(self.samples, self.root / "models")

    def test_undo_removes_the_last_capture_only(self):
        rng = random.Random(6)
        self.samples.save("green", [leaf_photo("green", rng) for _ in range(4)])
        time.sleep(1.1)
        self.samples.save("yellow", [leaf_photo("yellow", rng) for _ in range(5)])
        self.assertEqual(self.samples.undo(), ("yellow", 5))
        s = self.samples.summary()
        self.assertEqual((s["green"]["images"], s["yellow"]["images"]), (4, 0))


class FakeLeafCamera(http.server.ThreadingHTTPServer):
    """MJPEG stream of synthetic leaf photos; `label` says which colour is in view."""
    daemon_threads = True

    def __init__(self):
        self.label = "green"
        self.rng = random.Random(7)
        super().__init__(("127.0.0.1", 0), self._handler())

    def _handler(server):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=frame")
                self.end_headers()
                try:
                    while True:
                        jpg = leaf_photo(server.label, server.rng)
                        self.wfile.write(b"\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpg)).encode() + b"\r\n\r\n" + jpg)
                        self.wfile.flush()
                        time.sleep(0.05)
                except OSError:
                    pass
        return H


@unittest.skipIf(SKIP, SKIP)
class LeafApiTests(unittest.TestCase):
    """Dashboard flow: capture each colour twice, train, then the live label follows the camera."""

    def test_capture_train_and_watch(self):
        from server.api import make_server
        from server.config import Config
        from server.gateway import Gateway
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cam = FakeLeafCamera()
        threading.Thread(target=cam.serve_forever, daemon=True).start()
        self.addCleanup(cam.server_close)
        self.addCleanup(cam.shutdown)
        cfg = Config(camera_url=f"http://127.0.0.1:{cam.server_address[1]}/stream",
                     database=Path(tmp.name) / "t.db")
        gw = Gateway(cfg, start_link=False)
        http_ = make_server(gw, ROOT / "web", "127.0.0.1", 0)
        threading.Thread(target=http_.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{http_.server_address[1]}"
        events = []
        gw.hub.publish = lambda event, data: events.append((event, data))
        gw.leaf.publish = gw.hub.publish
        gw.start()
        self.addCleanup(gw.stop)
        self.addCleanup(http_.server_close)
        self.addCleanup(http_.shutdown)
        old = (leaf.BURST_GAP_S, leaf.INTERVAL_S)
        leaf.BURST_GAP_S = 0.1
        self.addCleanup(lambda: setattr(leaf, "BURST_GAP_S", old[0]))

        def post(path, body=None):
            req = urllib.request.Request(base + path, json.dumps(body or {}).encode(),
                                         {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        status, res = post("/api/leaf/train")
        self.assertEqual(status, 400)
        self.assertIn("two colours", res["error"])
        for label in ("green", "yellow", "dried", "green", "yellow", "dried"):
            cam.label = label
            time.sleep(0.4)                                       # let the new colour reach the relay
            status, res = post("/api/leaf/capture", {"label": label})
            self.assertEqual(status, 200, res)
            self.assertEqual(res["result"]["images"], leaf.BURST_FRAMES)
            time.sleep(1.05)                                      # one capture id per second
        self.assertEqual(res["leaf"]["samples"]["dried"], {"name": "Dried", "images": 24, "captures": 2,
                                                           "latest": res["leaf"]["samples"]["dried"]["latest"]})
        status, res = post("/api/leaf/capture", {"label": "purple"})
        self.assertEqual(status, 400)

        status, res = post("/api/leaf/train")
        self.assertEqual(status, 200, res)
        self.assertEqual(res["result"]["test"]["captures"], 6)
        self.assertEqual(res["leaf"]["model"]["version"], 1)

        with urllib.request.urlopen(base + "/api/leaf/photo/yellow", timeout=10) as r:
            self.assertEqual(r.headers["Content-Type"], "image/jpeg")

        # The watcher labels what the camera sees now.
        leaf.INTERVAL_S = old[1]
        cam.label = "yellow"
        end = time.time() + 20
        while time.time() < end:
            latest = gw.leaf.latest
            if latest and latest["label"] == "yellow" and latest["model_version"] == 1:
                break
            time.sleep(0.2)
        self.assertEqual(gw.leaf.latest["label"], "yellow", gw.leaf.latest)
        self.assertTrue(gw.camera.held)                          # a trained model follows the leaf
        self.assertIn("leaf", [e for e, _ in events])
        self.assertTrue(gw.db.leaf_predictions(0))               # stored with the model version

        status, res = post("/api/leaf/undo")
        self.assertEqual((status, res["result"]["label"]), (200, "dried"))
        status, res = post("/api/leaf/clear")
        self.assertEqual(res["leaf"]["samples"]["green"]["images"], 0)


if __name__ == "__main__":
    unittest.main()
