"""Disk-backed capture, delivery queue, and dashboard persistence."""

import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid


class CaptureStore:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")

        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS samples (
                    session TEXT, car INTEGER, lap INTEGER, frame INTEGER,
                    game_time REAL, value TEXT, PRIMARY KEY(session,car,frame));
                CREATE INDEX IF NOT EXISTS samples_lap ON samples(session,car,lap);
                CREATE TABLE IF NOT EXISTS setups (
                    session TEXT, car INTEGER, frame INTEGER, value TEXT,
                    PRIMARY KEY(session,car,frame));
                CREATE TABLE IF NOT EXISTS snapshots (
                    session TEXT, car INTEGER, lap INTEGER, value TEXT,
                    PRIMARY KEY(session,car,lap));
                CREATE TABLE IF NOT EXISTS outbox (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT NOT NULL);
            """)
            self.db.execute("INSERT OR IGNORE INTO settings VALUES ('collector_id',?)", (uuid.uuid4().hex,))
        self.collector_id = self.db.execute("SELECT value FROM settings WHERE key='collector_id'").fetchone()[0]

    def close(self):
        with self.lock:
            self.db.close()

    def sample(self, header, value):
        with self.lock, self.db:
            cursor = self.db.execute("INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?)",
                            (header.session, header.player, value["lap_number"], header.overall_frame,
                             header.time, json.dumps(value, allow_nan=False)))
            return cursor.rowcount > 0

    def _enqueue(self, kind, session, car, **values):
        event = {"id": uuid.uuid4().hex, "kind": kind, "collector_id": self.collector_id,
                 "session_uid": session, "car_index": car, "observed_at": time.time(), **values}
        self.db.execute("INSERT INTO outbox(value) VALUES (?)", (json.dumps(event, allow_nan=False),))

    def save_setup(self, header, setup):
        value = json.dumps(setup, sort_keys=True, allow_nan=False)
        with self.lock, self.db:
            last = self.db.execute(
                "SELECT value FROM setups WHERE session=? AND car=? ORDER BY frame DESC LIMIT 1",
                (header.session, header.player),
            ).fetchone()
            if not last or last[0] != value:
                self.db.execute("INSERT OR IGNORE INTO setups VALUES (?,?,?,?)",
                                (header.session, header.player, header.overall_frame, value))

    def complete(self, header, lap, metadata, driver):
        with self.lock, self.db:
            rows = self.db.execute("SELECT value FROM samples WHERE session=? AND car=? AND lap=? ORDER BY game_time,frame",
                                   (header.session, header.player, lap["lap_number"])).fetchall()
            samples = [json.loads(r[0]) for r in rows]
            # Cap each HTTP event while retaining the beginning and end of the trace.
            stride = max(1, (len(samples) + 598) // 599)
            trace = samples[::stride]
            if samples and trace[-1] != samples[-1]:
                trace.append(samples[-1])
            value = {**lap, **metadata, "driver": driver, "sample_count": len(samples),
                     "top_speed_kph": max((s["speed_kph"] for s in samples), default=None),
                     "trace": trace}
            key = (header.session, header.player, lap["lap_number"])
            old = self.db.execute("SELECT value FROM snapshots WHERE session=? AND car=? AND lap=?", key).fetchone()
            if old:
                previous = json.loads(old[0])
                if lap["lap_time_ms"] == 0 and previous.get("lap_time_ms", 0) > 0:
                    return False
                for field in ("setup", "tyre_wear_pct", "fuel_remaining_kg"):
                    if field in previous:
                        value.setdefault(field, previous[field])
            encoded = json.dumps(value, sort_keys=True, allow_nan=False)
            if old and old[0] == encoded:
                return False
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?)", (*key, encoded))
            self._enqueue("lap", header.session, header.player, lap=value)
            return True

    def rewind(self, header, target_time):
        with self.lock, self.db:
            row = self.db.execute("SELECT lap FROM samples WHERE session=? AND car=? AND game_time<=? ORDER BY game_time DESC,frame DESC LIMIT 1",
                                  (header.session, header.player, target_time)).fetchone()
            # With no earlier sample, remove all summaries for this session rather
            # than retain a lap that may belong to the abandoned timeline.
            lap = row[0] if row else 1
            self.db.execute("DELETE FROM samples WHERE session=? AND car=? AND game_time>?",
                            (header.session, header.player, target_time))
            self.db.execute("DELETE FROM snapshots WHERE session=? AND car=? AND lap>=?", (header.session, header.player, lap))
            self._enqueue("rewind", header.session, header.player, from_lap=lap)

    def pending(self):
        with self.lock:
            return self.db.execute("SELECT sequence,value FROM outbox ORDER BY sequence LIMIT 1").fetchone()

    def acknowledge(self, sequence):
        with self.lock, self.db:
            self.db.execute("DELETE FROM outbox WHERE sequence=?", (sequence,))

    def pending_count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
