"""Leaf colour from the barn camera: green, yellow or dried leaf (blueprint §23, roadmap item 3).

Teach it from the camera itself. On the Live page, hold a leaf of one colour in view and
press Capture: a burst of frames is saved under data/leaf/samples/<label>/. Train fits a
random forest on the colour of the leaf pixels in those frames and tests it on whole
captures it has not seen. Frames of one capture are near-identical, so they must never be
split between training and testing (the blueprint's "split by session, never by row").
Once trained, the watcher labels a camera frame every few seconds.

Needs numpy, Pillow and scikit-learn. Without them the rest of SmartCure runs normally and
the Live page says how to add them.

    python -m server.leaf train              train from data/leaf/samples and print the test
    python -m server.leaf predict photo.jpg  label one image with the current model
"""

from __future__ import annotations

import io
import json
import logging
import re
import shutil
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

log = logging.getLogger("smartcure.leaf")

LABELS = {"green": "Green", "yellow": "Yellow", "dried": "Dried", "none": "No leaf"}
# What each label means for the cure (blueprint §8), in barn language.
ADVICE = {
    "green": "Leaf is still green. Keep yellowing: dry bulb 35-38 °C with the wet bulb close behind.",
    "yellow": "Leaf is yellow. Once the whole leaf is yellow, start colour fixing: raise the heat "
              "about 1 °C an hour and open the vents gradually.",
    "dried": "Leaf is dry. Keep drying until the leaf is crisp, then move to stem drying.",
    "none": "No leaf in view. Point the camera at the hanging leaves.",
}
BURST_FRAMES = 12           # frames per capture ...
BURST_GAP_S = 0.5           # ... this far apart: move the leaf a little while it runs
MIN_IMAGES = 8              # per label, to be part of a model
INTERVAL_S = 2.0            # live labelling
STORE_EVERY_S = 60.0        # one stored prediction a minute
SMOOTH = 3                  # live labels average this many frames
UNSURE_BELOW = 0.55
FEATURE_VERSION = 1
SIZE = (160, 120)           # frames are shrunk to this before measuring colour

# Leaf pixels are coloured: grey, white and black background is left out.
MIN_SATURATION, MIN_VALUE = 0.22, 0.16
# Hue groups (degrees) for the colour mix shown beside the model's answer.
GROUPS = {"green": (70, 170), "yellow": (40, 70), "brown": (-30, 40)}

_BURST = re.compile(r"^(\d{8}-\d{6})")


class Unavailable(RuntimeError):
    """The vision packages are missing."""


def _libs():
    try:
        import numpy as np
        from PIL import Image
    except ImportError as e:
        raise Unavailable(f"Leaf colour needs numpy and Pillow ({e.name} is missing). "
                          "Run start.bat --setup to install them.") from None
    return np, Image


def available() -> str | None:
    """None if leaf colour can run, otherwise why not."""
    try:
        _libs()
        import sklearn  # noqa: F401
        import joblib  # noqa: F401
    except Unavailable as e:
        return str(e)
    except ImportError as e:
        return f"Leaf colour needs scikit-learn ({e.name} is missing). Run start.bat --setup to install it."
    return None


# ---------- colour features ----------

def measure(jpeg: bytes):
    """Colour features of one frame, plus a readable summary of its leaf colour.

    Features: share of leaf pixels; 24-bin hue histogram of the leaf pixels; mean and
    spread of their saturation and brightness; their mean chromaticity; the green /
    yellow / brown mix; and the whole frame's mean colour (it tells "no leaf" apart).
    """
    np, Image = _libs()
    img = Image.open(io.BytesIO(jpeg))
    img.draft("RGB", (SIZE[0] * 2, SIZE[1] * 2))     # JPEG decodes at reduced size: fast
    img = img.convert("RGB").resize(SIZE)
    rgb = np.asarray(img, dtype=np.float32) / 255.0
    hsv = np.asarray(img.convert("HSV"), dtype=np.float32) / 255.0
    hue, sat, val = hsv[..., 0] * 360.0, hsv[..., 1], hsv[..., 2]
    leaf = (sat > MIN_SATURATION) & (val > MIN_VALUE)
    n = int(leaf.sum())
    share = n / leaf.size

    hist = np.histogram(hue[leaf], bins=24, range=(0, 360))[0] / max(n, 1)
    signed = np.where(hue >= 330, hue - 360, hue)           # reds join the browns
    mix, colours = {}, {}
    for name, (lo, hi) in GROUPS.items():
        g = leaf & (signed >= lo) & (signed < hi)
        mix[name] = float(g.sum()) / max(n, 1)
        colours[name] = _hex(rgb[g].mean(axis=0)) if g.any() else None
    if n:
        lp = rgb[leaf]
        chroma = (lp / np.maximum(lp.sum(axis=1, keepdims=True), 1e-6)).mean(axis=0)
        stats = [sat[leaf].mean(), sat[leaf].std(), val[leaf].mean(), val[leaf].std()]
        mean_leaf = _hex(lp.mean(axis=0))
    else:
        chroma, stats, mean_leaf = np.zeros(3), [0.0] * 4, None
    whole = [hsv[..., 0].mean(), sat.mean(), val.mean()]
    vec = np.concatenate([[share], hist, stats, chroma, [mix["green"], mix["yellow"], mix["brown"]], whole])
    summary = {"leaf_share": round(share, 3), "mix": {k: round(v, 3) for k, v in mix.items()},
               "colours": colours, "colour": mean_leaf}
    return vec.astype(np.float32), summary


def _hex(c) -> str:
    r, g, b = (int(max(0, min(1, x)) * 255 + 0.5) for x in c)
    return f"#{r:02x}{g:02x}{b:02x}"


# ---------- photos on disk ----------

class Samples:
    """Labelled frames: data/leaf/samples/<label>/<capture>-<n>.jpg. Photos taken any other
    way can be dropped into a label's folder too; each such file counts as its own capture."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.Lock()
        self._features: dict[tuple, tuple] = {}

    def _dir(self, label: str) -> Path:
        if label not in LABELS:
            raise ValueError(f"Unknown leaf label '{label}'.")
        return self.root / label

    def files(self, label: str) -> list[Path]:
        d = self._dir(label)
        return sorted(p for p in d.glob("*.jp*g")) if d.is_dir() else []

    @staticmethod
    def capture_of(path: Path) -> str:
        m = _BURST.match(path.name)
        return m.group(1) if m else path.stem

    def save(self, label: str, frames: list[bytes]) -> str:
        burst = datetime.now().strftime("%Y%m%d-%H%M%S")
        d = self._dir(label)
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            while any(d.glob(f"{burst}-*")):           # two captures in one second
                time.sleep(1)
                burst = datetime.now().strftime("%Y%m%d-%H%M%S")
            for i, frame in enumerate(frames):
                (d / f"{burst}-{i:02d}.jpg").write_bytes(frame)
        return burst

    def undo(self) -> tuple[str, int] | None:
        """Delete the most recent capture of any label."""
        with self.lock:
            latest = None
            for label in LABELS:
                for p in self.files(label):
                    key = (self.capture_of(p), label)
                    latest = max(latest, key) if latest else key
            if not latest:
                return None
            burst, label = latest
            gone = [p for p in self.files(label) if self.capture_of(p) == burst]
            for p in gone:
                p.unlink(missing_ok=True)
            return label, len(gone)

    def clear(self) -> None:
        with self.lock:
            for label in LABELS:
                shutil.rmtree(self.root / label, ignore_errors=True)
            self._features.clear()

    def summary(self) -> dict:
        out = {}
        for label in LABELS:
            files = self.files(label)
            out[label] = {"name": LABELS[label], "images": len(files),
                          "captures": len({self.capture_of(p) for p in files}),
                          "latest": files[-1].name if files else None}
        return out

    def dataset(self):
        """X, y and capture groups for every readable photo (features cached by file)."""
        np, _ = _libs()
        X, y, groups, bad = [], [], [], 0
        for label in LABELS:
            for p in self.files(label):
                st = p.stat()
                key = (str(p), st.st_mtime_ns, st.st_size, FEATURE_VERSION)
                if key not in self._features:
                    try:
                        self._features[key] = measure(p.read_bytes())[0]
                    except Exception:
                        bad += 1
                        continue
                X.append(self._features[key])
                y.append(label)
                groups.append(f"{label}/{self.capture_of(p)}")
        return (np.array(X) if X else np.zeros((0, 1))), np.array(y), np.array(groups), bad


# ---------- the model ----------

def train(samples: Samples, models_dir: Path) -> dict:
    """Test on unseen captures, then fit on everything and save the next model version."""
    np, _ = _libs()
    from joblib import dump
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import StratifiedGroupKFold

    X, y, groups, bad = samples.dataset()
    counts = {label: int((y == label).sum()) for label in LABELS}
    used = [label for label in LABELS if counts[label] >= MIN_IMAGES]
    if len(used) < 2:
        raise ValueError(f"Capture at least two colours first ({MIN_IMAGES}+ photos each; "
                         "one press of Capture takes " + str(BURST_FRAMES) + ").")
    keep = np.isin(y, used)
    X, y, groups = X[keep], y[keep], groups[keep]

    def forest():
        return RandomForestClassifier(n_estimators=150, min_samples_leaf=2, class_weight="balanced",
                                      random_state=0, n_jobs=1)

    # Whole captures are held out in turn. A label with one capture cannot be held out
    # (nothing like it would be left to learn from), so it stays in training, untested.
    captures = {label: len(set(groups[y == label])) for label in used}
    testable = [label for label in used if captures[label] >= 2]
    test = None
    if len(testable) >= 2:
        idx = np.flatnonzero(np.isin(y, testable))
        folds = min(5, min(captures[label] for label in testable))
        guess = y.copy()
        cv = StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=0)
        for _, held in cv.split(X[idx], y[idx], groups[idx]):
            held = idx[held]
            train_rows = np.ones(len(y), dtype=bool)
            train_rows[held] = False
            guess[held] = forest().fit(X[train_rows], y[train_rows]).predict(X[held])
        yt, gt = y[idx], guess[idx]
        test = {
            "accuracy": round(float((gt == yt).mean()), 3),
            "captures": int(sum(captures[label] for label in testable)),
            "images": int(len(idx)),
            "folds": folds,
            "recall": {label: round(float((gt[yt == label] == label).mean()), 3) for label in testable},
            "confusion": {label: {g: int(((yt == label) & (gt == g)).sum()) for g in used} for label in testable},
            "untested": [label for label in used if label not in testable],
        }
    model = forest().fit(X, y)

    models_dir.mkdir(parents=True, exist_ok=True)
    version = max((m["version"] for m in model_list(models_dir)), default=0) + 1
    meta = {"version": version, "trained_at": int(time.time() * 1000), "labels": list(model.classes_),
            "counts": {label: counts[label] for label in used}, "captures": captures, "test": test,
            "skipped": [label for label in LABELS if 0 < counts[label] < MIN_IMAGES], "unreadable": bad,
            "feature_version": FEATURE_VERSION, "algorithm": "Random forest, 150 trees, colour features"}
    dump({"model": model, "meta": meta}, models_dir / f"leaf-v{version}.joblib")
    (models_dir / f"leaf-v{version}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    log.info("Leaf colour model v%d trained on %d photos; test %s", version, len(y),
             f"{test['accuracy']:.0%}" if test else "not run")
    return meta


def model_list(models_dir: Path) -> list[dict]:
    out = []
    for p in models_dir.glob("leaf-v*.json"):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda m: m["version"])


def load_latest(models_dir: Path):
    """(model, meta) of the newest version, or (None, None)."""
    from joblib import load
    for meta in reversed(model_list(models_dir)):
        path = models_dir / f"leaf-v{meta['version']}.joblib"
        if meta.get("feature_version") != FEATURE_VERSION or not path.exists():
            continue
        try:
            bundle = load(path)
            return bundle["model"], bundle["meta"]
        except Exception as e:
            log.warning("Leaf colour model v%s could not be loaded: %s", meta["version"], e)
    return None, None


def classify(model, vec) -> dict:
    probs = model.predict_proba(vec.reshape(1, -1))[0]
    return {label: float(p) for label, p in zip(model.classes_, probs)}


# ---------- live ----------

class LeafColour:
    """Captures, training and the live watcher, for the gateway."""

    def __init__(self, root: Path, camera, *, db=None, publish=None) -> None:
        self.root = root
        self.camera = camera
        self.db = db
        self.publish = publish or (lambda event, data: None)
        self.samples = Samples(root / "samples")
        self.models_dir = root / "models"
        self.reason = available()
        self.model, self.meta = (None, None)
        if not self.reason:
            self.model, self.meta = load_latest(self.models_dir)
        self.latest: dict | None = None
        self.busy: str | None = None
        self._busy_lock = threading.Lock()
        self._recent: deque = deque(maxlen=SMOOTH)
        self._stored_at = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="leaf-colour", daemon=True)

    def start(self) -> None:
        if not self.reason:
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.camera.hold(False)

    # ---------- status ----------

    def status(self) -> dict:
        if self.reason:
            return {"available": False, "reason": self.reason}
        return {"available": True, "camera": bool(self.camera.url), "busy": self.busy,
                "labels": LABELS, "samples": self.samples.summary(), "model": self.meta,
                "latest": self.latest, "burst": {"frames": BURST_FRAMES, "seconds": BURST_FRAMES * BURST_GAP_S},
                "min_images": MIN_IMAGES}

    def _changed(self) -> None:
        self.publish("leafstatus", self.status())

    def _claim(self, what: str) -> None:
        with self._busy_lock:
            if self.busy:
                raise ValueError(f"Busy {self.busy}. Try again in a moment.")
            self.busy = what
        self._changed()

    def _release(self) -> None:
        self.busy = None
        self._changed()

    def _check(self) -> None:
        if self.reason:
            raise ValueError(self.reason)

    # ---------- actions ----------

    def capture(self, label: str) -> dict:
        """Save a burst of camera frames under `label`."""
        self._check()
        if label not in LABELS:
            raise ValueError(f"Unknown leaf label '{label}'.")
        if not self.camera.url:
            raise ValueError("No camera is set up. Set CAMERA in start.bat.")
        self._claim(f"capturing {LABELS[label].lower()}")
        try:
            frames, seen = [], 0
            with self.camera.viewer():                     # keeps the stream open while capturing
                deadline = time.time() + BURST_FRAMES * BURST_GAP_S + 10
                while len(frames) < BURST_FRAMES and time.time() < deadline:
                    frame, no = self.camera.latest(max_age=2.0)
                    if frame and no != seen:
                        frames.append(frame)
                        seen = no
                        self._stop.wait(BURST_GAP_S)
                    else:
                        self._stop.wait(0.1)
            if len(frames) < BURST_FRAMES // 2:
                raise ValueError(self.camera.error or "The camera sent no pictures. Check it is on and streaming.")
            burst = self.samples.save(label, frames)
            log.info("Leaf colour: saved %d %s frames (capture %s)", len(frames), label, burst)
            return {"label": label, "images": len(frames), "capture": burst}
        finally:
            self._release()

    def train(self) -> dict:
        self._check()
        self._claim("training")
        try:
            meta = train(self.samples, self.models_dir)
            self.model, self.meta = load_latest(self.models_dir)
            self._recent.clear()
            return meta
        finally:
            self._release()

    def undo(self) -> dict:
        self._check()
        gone = self.samples.undo()
        self._changed()
        if not gone:
            raise ValueError("There are no photos to delete.")
        return {"label": gone[0], "images": gone[1]}

    def clear(self) -> None:
        self._check()
        self.samples.clear()
        self._changed()

    def latest_photo(self, label: str) -> bytes | None:
        files = self.samples.files(label) if label in LABELS else []
        return files[-1].read_bytes() if files else None

    # ---------- watcher ----------

    def _watch(self) -> None:
        last_no = -1
        while not self._stop.wait(INTERVAL_S):
            try:
                # With a model, keep the stream open so leaf colour is followed all the time;
                # without one, only measure frames while someone is watching anyway.
                self.camera.hold(self.model is not None)
                frame, no = self.camera.latest(max_age=3.0)
                if not frame or no == last_no:
                    continue
                last_no = no
                self._label(frame)
            except Exception:
                log.exception("Leaf colour watcher tick failed")

    def _label(self, frame: bytes) -> None:
        try:
            vec, summary = measure(frame)
        except Exception:
            return                                         # a torn or non-JPEG frame
        now = time.time()
        out = {"at": int(now * 1000), **summary, "label": None, "name": None, "confidence": None,
               "probs": None, "model_version": None, "advice": None}
        model, meta = self.model, self.meta
        if model is not None:
            self._recent.append(classify(model, vec))
            probs = {k: sum(p.get(k, 0.0) for p in self._recent) / len(self._recent) for k in model.classes_}
            label = max(probs, key=probs.get)
            out.update(label=label, name=LABELS[label], confidence=round(probs[label], 3),
                       probs={k: round(v, 3) for k, v in probs.items()}, model_version=meta["version"],
                       unsure=probs[label] < UNSURE_BELOW, advice=ADVICE[label])
            if self.db is not None and now - self._stored_at >= STORE_EVERY_S:
                self._stored_at = now
                self.db.save_leaf_prediction(now, meta["version"], label, probs[label], probs, summary["mix"])
        self.latest = out
        self.publish("leaf", out)


# ---------- command line ----------

def main() -> None:
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="Leaf colour model.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("train", help="train from data/leaf/samples and print the test")
    p = sub.add_parser("predict", help="label one image with the current model")
    p.add_argument("image", type=Path)
    args = ap.parse_args()
    root = Path(__file__).resolve().parent.parent / "data" / "leaf"
    if (why := available()):
        sys.exit(why)
    if args.cmd == "train":
        meta = train(Samples(root / "samples"), root / "models")
        print(json.dumps(meta, indent=2))
    else:
        model, meta = load_latest(root / "models")
        if model is None:
            sys.exit("No model yet: capture photos on the Live page and train first.")
        vec, summary = measure(args.image.read_bytes())
        probs = classify(model, vec)
        best = max(probs, key=probs.get)
        print(f"{LABELS[best]} ({probs[best]:.0%}) with model v{meta['version']}")
        print(json.dumps({"probs": probs, **summary}, indent=2))


if __name__ == "__main__":
    main()
