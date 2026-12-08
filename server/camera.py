"""ESP32-CAM relay.

The stock CameraWebServer sketch serves its MJPEG stream (:81/stream) to one client at
a time, so a second dashboard tab would freeze. The relay holds a single upstream
connection while anyone is watching and fans frames out to every viewer, then lets
go after a short idle period so the camera is free for direct use again. A trained
leaf-colour model holds the stream open too (hold()), so the leaf is followed all the time.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.request
from contextlib import contextmanager

from .config import camera_control_url

log = logging.getLogger("smartcure.camera")

IDLE_SECONDS = 15
MAX_BUFFER = 4 * 1024 * 1024
_LENGTH = re.compile(rb"Content-Length:\s*(\d+)", re.I)


def iter_jpegs(read):
    """Yield JPEG frames from an MJPEG byte stream. Uses each part's Content-Length
    when present, otherwise the JPEG start/end markers."""
    buf = b""
    while True:
        chunk = read()
        if not chunk:
            raise EOFError("Camera closed the stream")
        buf += chunk
        if len(buf) > MAX_BUFFER:
            buf = buf[-65536:]
        while True:
            soi = buf.find(b"\xff\xd8")
            if soi < 0:
                buf = buf[-1:]
                break
            m = _LENGTH.search(buf, 0, soi)
            if m:
                n = int(m.group(1))
                if len(buf) - soi < n:
                    break
                frame, buf = buf[soi:soi + n], buf[soi + n:]
            else:
                eoi = buf.find(b"\xff\xd9", soi + 2)
                if eoi < 0:
                    break
                frame, buf = buf[soi:eoi + 2], buf[eoi + 2:]
            yield frame


class CameraRelay:
    def __init__(self, stream_url: str | None, on_change=None) -> None:
        self.url = stream_url
        self.on_change = on_change or (lambda: None)
        self.cond = threading.Condition()
        self.frame: bytes | None = None
        self.frame_at = 0.0
        self.frame_no = 0
        self.viewers = 0
        self.held = False
        self.last_viewer_at = 0.0
        self.connected = False
        self.error: str | None = None
        self.fps = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def status(self) -> dict:
        return {"configured": bool(self.url), "url": self.url, "connected": self.connected,
                "viewers": self.viewers, "held": self.held, "fps": round(self.fps, 1), "error": self.error,
                "last_frame_at": int(self.frame_at * 1000) if self.frame_at else None}

    def stop(self) -> None:
        self._stop.set()
        with self.cond:
            self.cond.notify_all()

    # ---------- viewers ----------

    @contextmanager
    def viewer(self):
        with self.cond:
            self.viewers += 1
            self.last_viewer_at = time.time()
            self._ensure_thread()
        try:
            yield self._frames()
        finally:
            with self.cond:
                self.viewers -= 1
                self.last_viewer_at = time.time()

    def _frames(self):
        seen = -1
        while not self._stop.is_set():
            with self.cond:
                if self.frame is None or self.frame_no == seen:
                    self.cond.wait(timeout=5)
                if self.frame is None:
                    continue
                # On a timeout the last frame is re-sent, which also detects closed viewers.
                seen, frame = self.frame_no, self.frame
            yield frame

    def hold(self, on: bool) -> None:
        """Keep the upstream stream open without a viewer (or stop doing so)."""
        with self.cond:
            self.held = on
            if on:
                self._ensure_thread()

    def latest(self, max_age: float = 3.0) -> tuple[bytes | None, int | None]:
        """The newest frame and its number, if it is fresh."""
        with self.cond:
            if self.frame and time.time() - self.frame_at <= max_age:
                return self.frame, self.frame_no
        return None, None

    def snapshot(self, timeout: float = 5.0) -> bytes | None:
        if self.frame and time.time() - self.frame_at < 3:
            return self.frame
        if not self.url:
            return None
        try:
            with urllib.request.urlopen(camera_control_url(self.url) + "/capture", timeout=timeout) as r:
                data = r.read()
            return data if data.startswith(b"\xff\xd8") else None
        except Exception as e:
            log.info("Snapshot failed: %s", e)
            return self.frame

    # ---------- upstream ----------

    def _ensure_thread(self) -> None:
        if self.url and not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, name="camera-relay", daemon=True)
            self._thread.start()

    def _wanted(self) -> bool:
        return self.held or self.viewers > 0 or time.time() - self.last_viewer_at < IDLE_SECONDS

    def _run(self) -> None:
        while self._wanted() and not self._stop.is_set():
            try:
                with urllib.request.urlopen(self.url, timeout=8) as resp:
                    self.connected, self.error = True, None
                    log.info("Camera stream connected: %s", self.url)
                    self.on_change()
                    window_start, window_frames = time.time(), 0
                    for frame in iter_jpegs(lambda: resp.read1(65536)):
                        now = time.time()
                        with self.cond:
                            self.frame, self.frame_at = frame, now
                            self.frame_no += 1
                            self.cond.notify_all()
                        window_frames += 1
                        if now - window_start >= 2:
                            self.fps = window_frames / (now - window_start)
                            window_start, window_frames = now, 0
                        if not self._wanted() or self._stop.is_set():
                            break
            except Exception as e:
                error = _describe(e)
                if error != self.error:              # a camera that stays off is reported once
                    log.warning("Camera stream error: %s", error)
                self.error = error
                self.connected = False
                self.on_change()
                self._stop.wait(3)
            finally:
                self.connected = False
                self.fps = 0.0
        log.info("Camera relay idle; upstream closed")
        self.on_change()


def _describe(e: Exception) -> str:
    text = str(getattr(e, "reason", e))
    if "timed out" in text.lower():
        return "Camera did not answer (check it is powered and on the same Wi-Fi)"
    if "refused" in text.lower():
        return "Camera refused the connection (another viewer may be using the stream)"
    return f"Camera unavailable: {text}"
