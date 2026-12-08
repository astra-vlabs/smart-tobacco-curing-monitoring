"""SQLite persistence (blueprint §11, normalised): device -> sensor -> sample -> reading,
plus alerts, control actions and an audit log. One connection guarded by a lock;
WAL mode keeps the dashboard's reads from blocking the serial writer."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE device (
        id          INTEGER PRIMARY KEY,
        name        TEXT NOT NULL UNIQUE,
        board       TEXT,
        firmware    TEXT,
        port        TEXT,
        first_seen  REAL NOT NULL,
        last_seen   REAL NOT NULL
    );
    CREATE TABLE sensor (
        id          INTEGER PRIMARY KEY,
        device_id   INTEGER NOT NULL REFERENCES device(id),
        code        TEXT NOT NULL,
        model       TEXT NOT NULL,
        quantity    TEXT NOT NULL,
        unit        TEXT NOT NULL,
        UNIQUE (device_id, code)
    );
    CREATE TABLE sample (
        id          INTEGER PRIMARY KEY,
        device_id   INTEGER NOT NULL REFERENCES device(id),
        recorded_at REAL NOT NULL,
        seq         INTEGER,
        uptime_ms   INTEGER,
        alarm       INTEGER NOT NULL CHECK (alarm IN (0, 1)),
        buzzer      INTEGER NOT NULL CHECK (buzzer IN (0, 1)),
        muted_s     INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX sample_device_time ON sample (device_id, recorded_at);
    CREATE TABLE reading (
        sample_id   INTEGER NOT NULL REFERENCES sample(id) ON DELETE CASCADE,
        sensor_id   INTEGER NOT NULL REFERENCES sensor(id),
        value       REAL,
        quality     TEXT NOT NULL CHECK (quality IN ('valid', 'suspect', 'rejected')),
        PRIMARY KEY (sample_id, sensor_id)
    ) WITHOUT ROWID;
    CREATE TABLE alert (
        id          INTEGER PRIMARY KEY,
        device_id   INTEGER REFERENCES device(id),
        type        TEXT NOT NULL,
        severity    TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
        title       TEXT NOT NULL,
        action      TEXT NOT NULL,
        detail      TEXT,
        value       REAL,
        limit_value REAL,
        peak        REAL,
        unit        TEXT,
        dir         TEXT,
        opened_at   REAL NOT NULL,
        updated_at  REAL NOT NULL,
        resolved_at REAL,
        ack_at      REAL,
        ack_by      TEXT,
        CHECK (resolved_at IS NULL OR resolved_at >= opened_at)
    );
    CREATE INDEX alert_open ON alert (resolved_at, opened_at);
    CREATE TABLE control_action (
        id           INTEGER PRIMARY KEY,
        device_id    INTEGER REFERENCES device(id),
        command      TEXT NOT NULL,
        source       TEXT NOT NULL,
        requested_at REAL NOT NULL,
        ok           INTEGER,
        response     TEXT
    );
    CREATE TABLE audit_log (
        id      INTEGER PRIMARY KEY,
        at      REAL NOT NULL,
        actor   TEXT NOT NULL,
        action  TEXT NOT NULL,
        detail  TEXT
    );
    CREATE TABLE setting (
        key     TEXT PRIMARY KEY,
        value   TEXT
    );
    """,
    # 2: leaf colour from the camera, one row a minute, with the model version (§12.4).
    """
    CREATE TABLE leaf_prediction (
        id            INTEGER PRIMARY KEY,
        at            REAL NOT NULL,
        model_version INTEGER NOT NULL,
        label         TEXT NOT NULL CHECK (label IN ('green', 'yellow', 'dried', 'none')),
        confidence    REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
        probs         TEXT NOT NULL,
        mix           TEXT
    );
    CREATE INDEX leaf_prediction_at ON leaf_prediction (at);
    """,
]

SENSORS = [
    # code, model, quantity, unit
    ("temp", "DHT11", "Dry-bulb temperature", "°C"),
    ("hum", "DHT11", "Relative humidity", "%"),
    ("gas", "MQ-2", "Gas/smoke level (analog)", "ADC 0-1023"),
    ("gas_digital", "MQ-2", "Gas comparator output", "0/1"),
    ("water", "Water-level sensor", "Water level (analog)", "ADC 0-1023"),
]

ALERT_COLUMNS = ("id", "type", "severity", "title", "action", "detail", "value", "limit_value", "peak",
                 "unit", "dir", "opened_at", "updated_at", "resolved_at", "ack_at", "ack_by")


class Database:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
        self.migrate()
        self._sensor_ids: dict[tuple[int, str], int] = {}

    def migrate(self) -> int:
        with self.lock:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
                self.conn.executescript(f"BEGIN; {script} PRAGMA user_version = {i}; COMMIT;")
            return len(MIGRATIONS)

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # ---------- devices & sensors ----------

    def device(self, name: str, *, board=None, firmware=None, port=None, at=None) -> int:
        at = at or time.time()
        with self.lock:
            row = self.conn.execute("SELECT id FROM device WHERE name = ?", (name,)).fetchone()
            if row:
                self.conn.execute(
                    "UPDATE device SET board = COALESCE(?, board), firmware = COALESCE(?, firmware),"
                    " port = COALESCE(?, port), last_seen = ? WHERE id = ?",
                    (board, firmware, port, at, row["id"]))
                return row["id"]
            cur = self.conn.execute(
                "INSERT INTO device (name, board, firmware, port, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?)",
                (name, board, firmware, port, at, at))
            device_id = cur.lastrowid
            self.conn.executemany(
                "INSERT INTO sensor (device_id, code, model, quantity, unit) VALUES (?, ?, ?, ?, ?)",
                [(device_id, *s) for s in SENSORS])
            return device_id

    def _sensor_id(self, device_id: int, code: str) -> int:
        key = (device_id, code)
        if key not in self._sensor_ids:
            row = self.conn.execute("SELECT id FROM sensor WHERE device_id = ? AND code = ?", key).fetchone()
            self._sensor_ids[key] = row["id"]
        return self._sensor_ids[key]

    def device_info(self, device_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM device WHERE id = ?", (device_id,)).fetchone()
            return dict(row) if row else None

    # ---------- samples ----------

    def insert_sample(self, device_id: int, s) -> int:
        """Store one processed Sample and its per-sensor readings atomically."""
        values = [("temp", s.temp, s.quality.get("temp")), ("hum", s.hum, s.quality.get("hum")),
                  ("gas", s.gas, s.quality.get("gas"))]
        if s.gas_digital is not None:
            values.append(("gas_digital", s.gas_digital, "valid"))
        if s.water_raw is not None:
            values.append(("water", s.water_raw, s.quality.get("water", "valid")))
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                cur = self.conn.execute(
                    "INSERT INTO sample (device_id, recorded_at, seq, uptime_ms, alarm, buzzer, muted_s)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (device_id, s.at, s.seq, s.uptime_ms, int(s.alarm), int(s.buzzer), s.mute_s))
                sample_id = cur.lastrowid
                self.conn.executemany(
                    "INSERT INTO reading (sample_id, sensor_id, value, quality) VALUES (?, ?, ?, ?)",
                    [(sample_id, self._sensor_id(device_id, code), value, quality or "rejected")
                     for code, value, quality in values])
                self.conn.execute("UPDATE device SET last_seen = ? WHERE id = ?", (s.at, device_id))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            return sample_id

    def history(self, device_id: int, since: float, until: float | None = None, bucket_s: float = 60) -> list[dict]:
        """Bucketed series for charts: mean temperature/humidity, mean and peak gas,
        and whether the alarm sounded in each bucket. Rejected values are excluded."""
        until = until or time.time()
        bucket_s = max(1.0, bucket_s)
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT CAST(s.recorded_at / :b AS INTEGER) AS bucket, se.code AS code,
                       AVG(r.value) AS mean, MAX(r.value) AS peak, COUNT(r.value) AS n
                FROM sample s
                JOIN reading r ON r.sample_id = s.id
                JOIN sensor se ON se.id = r.sensor_id
                WHERE s.device_id = :d AND s.recorded_at BETWEEN :since AND :until
                  AND r.quality != 'rejected' AND r.value IS NOT NULL
                  AND se.code IN ('temp', 'hum', 'gas', 'water')
                GROUP BY bucket, se.code
                ORDER BY bucket
                """, {"b": bucket_s, "d": device_id, "since": since, "until": until}).fetchall()
            alarms = dict(self.conn.execute(
                "SELECT CAST(recorded_at / :b AS INTEGER), MAX(alarm) FROM sample"
                " WHERE device_id = :d AND recorded_at BETWEEN :since AND :until GROUP BY 1",
                {"b": bucket_s, "d": device_id, "since": since, "until": until}).fetchall())
        out: dict[int, dict] = {}
        for r in rows:
            p = out.setdefault(r["bucket"], {"t": int(r["bucket"] * bucket_s * 1000)})
            p[r["code"]] = round(r["mean"], 2)
            if r["code"] == "gas":
                p["gas_max"] = r["peak"]
        for bucket, alarm in alarms.items():
            if bucket in out:
                out[bucket]["alarm"] = alarm
        return list(out.values())

    def stats(self, device_id: int, since: float) -> dict:
        with self.lock:
            row = self.conn.execute(
                """
                SELECT COUNT(*) AS samples,
                       SUM(CASE WHEN EXISTS (SELECT 1 FROM reading r WHERE r.sample_id = s.id
                                             AND r.quality != 'valid') THEN 0 ELSE 1 END) AS clean
                FROM sample s WHERE s.device_id = ? AND s.recorded_at >= ?
                """, (device_id, since)).fetchone()
        return {"samples": row["samples"] or 0, "clean": row["clean"] or 0}

    def export_rows(self, device_id: int, since: float):
        """Rows for CSV export, one per sample."""
        with self.lock:
            return self.conn.execute(
                """
                SELECT s.recorded_at, s.seq,
                       MAX(CASE WHEN se.code = 'temp' THEN r.value END) AS temp,
                       MAX(CASE WHEN se.code = 'temp' THEN r.quality END) AS temp_q,
                       MAX(CASE WHEN se.code = 'hum' THEN r.value END) AS hum,
                       MAX(CASE WHEN se.code = 'hum' THEN r.quality END) AS hum_q,
                       MAX(CASE WHEN se.code = 'gas' THEN r.value END) AS gas,
                       MAX(CASE WHEN se.code = 'gas' THEN r.quality END) AS gas_q,
                       MAX(CASE WHEN se.code = 'water' THEN r.value END) AS water,
                       s.alarm, s.buzzer
                FROM sample s
                JOIN reading r ON r.sample_id = s.id
                JOIN sensor se ON se.id = r.sensor_id
                WHERE s.device_id = ? AND s.recorded_at >= ?
                GROUP BY s.id ORDER BY s.recorded_at
                """, (device_id, since)).fetchall()

    def prune(self, retention_days: int, now: float | None = None) -> int:
        if retention_days <= 0:
            return 0
        cutoff = (now or time.time()) - retention_days * 86400
        with self.lock:
            return self.conn.execute("DELETE FROM sample WHERE recorded_at < ?", (cutoff,)).rowcount

    # ---------- alerts ----------

    def save_alert(self, device_id: int | None, a: dict) -> int:
        with self.lock:
            if a.get("id"):
                self.conn.execute(
                    "UPDATE alert SET value = ?, peak = ?, detail = ?, updated_at = ?, resolved_at = ?,"
                    " ack_at = ?, ack_by = ?, severity = ? WHERE id = ?",
                    (a.get("value"), a.get("peak"), a.get("detail"), a["updated_at"], a.get("resolved_at"),
                     a.get("ack_at"), a.get("ack_by"), a["severity"], a["id"]))
                return a["id"]
            cur = self.conn.execute(
                "INSERT INTO alert (device_id, type, severity, title, action, detail, value, limit_value, peak,"
                " unit, dir, opened_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (device_id, a["type"], a["severity"], a["title"], a["action"], a.get("detail"), a.get("value"),
                 a.get("limit_value"), a.get("peak"), a.get("unit"), a.get("dir"), a["opened_at"], a["updated_at"]))
            return cur.lastrowid

    def alerts(self, *, open_only: bool = False, limit: int = 100) -> list[dict]:
        sql = f"SELECT {', '.join(ALERT_COLUMNS)} FROM alert"
        if open_only:
            sql += " WHERE resolved_at IS NULL"
        sql += " ORDER BY opened_at DESC LIMIT ?"
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, (limit,)).fetchall()]

    def alert(self, alert_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute(f"SELECT {', '.join(ALERT_COLUMNS)} FROM alert WHERE id = ?", (alert_id,)).fetchone()
            return dict(row) if row else None

    # ---------- control, audit, settings ----------

    def log_command(self, device_id, command: str, source: str, ok=None, response=None, at=None) -> int:
        with self.lock:
            return self.conn.execute(
                "INSERT INTO control_action (device_id, command, source, requested_at, ok, response)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (device_id, command, source, at or time.time(), None if ok is None else int(ok), response)).lastrowid

    def commands(self, limit: int = 50) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT command, source, requested_at, ok, response FROM control_action"
                " ORDER BY requested_at DESC LIMIT ?", (limit,)).fetchall()]

    def audit(self, actor: str, action: str, detail: str | None = None) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?, ?, ?, ?)",
                              (time.time(), actor, action, detail))

    def save_leaf_prediction(self, at: float, version: int, label: str, confidence: float,
                             probs: dict, mix: dict | None) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO leaf_prediction (at, model_version, label, confidence, probs, mix)"
                              " VALUES (?, ?, ?, ?, ?, ?)",
                              (at, version, label, round(confidence, 4), json.dumps(probs),
                               json.dumps(mix) if mix else None))

    def leaf_predictions(self, since: float) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT at, model_version, label, confidence FROM leaf_prediction"
                                     " WHERE at >= ? ORDER BY at", (since,)).fetchall()
        return [dict(r) for r in rows]

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.lock:
            row = self.conn.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str | None) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO setting (key, value) VALUES (?, ?)"
                              " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
