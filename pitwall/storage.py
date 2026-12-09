"""Disk-backed capture, delivery queue, and dashboard persistence."""

import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid


class Database:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")

    def close(self):
        with self.lock:
            self.db.close()


class CaptureStore(Database):
    def __init__(self, path):
        super().__init__(path)
        with self.db:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS samples (
                    session TEXT, car INTEGER, lap INTEGER, frame INTEGER,
                    game_time REAL, value TEXT, PRIMARY KEY(session,car,frame));
                CREATE INDEX IF NOT EXISTS samples_lap ON samples(session,car,lap);
                CREATE TABLE IF NOT EXISTS snapshots (
                    session TEXT, car INTEGER, lap INTEGER, value TEXT,
                    PRIMARY KEY(session,car,lap));
                CREATE TABLE IF NOT EXISTS outbox (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT NOT NULL);
            """)
            self.db.execute("INSERT OR IGNORE INTO settings VALUES ('collector_id',?)", (uuid.uuid4().hex,))
        self.collector_id = self.db.execute("SELECT value FROM settings WHERE key='collector_id'").fetchone()[0]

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
            encoded = json.dumps(value, sort_keys=True, allow_nan=False)
            key = (header.session, header.player, lap["lap_number"])
            old = self.db.execute("SELECT value FROM snapshots WHERE session=? AND car=? AND lap=?", key).fetchone()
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

    def remove_zero_session(self):
        """Queue a scoped correction for the invalid UID used on session exit."""
        with self.lock, self.db:
            cars = [r[0] for r in self.db.execute(
                "SELECT DISTINCT car FROM snapshots WHERE session='0'")]
            for car in cars:
                self.db.execute("DELETE FROM snapshots WHERE session='0' AND car=?", (car,))
                self.db.execute("DELETE FROM samples WHERE session='0' AND car=?", (car,))
                self._enqueue("rewind", "0", car, from_lap=1)
            return len(cars)

    def pending(self):
        with self.lock:
            return self.db.execute("SELECT sequence,value FROM outbox ORDER BY sequence LIMIT 1").fetchone()

    def acknowledge(self, sequence):
        with self.lock, self.db:
            self.db.execute("DELETE FROM outbox WHERE sequence=?", (sequence,))

    def pending_count(self):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]


class DashboardStore(Database):
    def __init__(self, path):
        super().__init__(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS laps (
                collector TEXT, session TEXT, car INTEGER, number INTEGER,
                received REAL, value TEXT, trace TEXT, PRIMARY KEY(collector,session,car,number));
            CREATE TABLE IF NOT EXISTS usage (
                method TEXT, route TEXT, status INTEGER, count INTEGER,
                PRIMARY KEY(method,route,status));
        """)
        self.db.commit()

    def ingest(self, event):
        with self.lock, self.db:
            if self.db.execute("SELECT 1 FROM receipts WHERE id=?", (event["id"],)).fetchone():
                return False
            key = (event["collector_id"], event["session_uid"], event["car_index"])
            if event["kind"] == "rewind":
                self.db.execute("DELETE FROM laps WHERE collector=? AND session=? AND car=? AND number>=?",
                                (*key, event["from_lap"]))
            else:
                lap = event["lap"]
                summary = {**event, "lap": {k: v for k, v in lap.items() if k != "trace"}}
                self.db.execute("INSERT OR REPLACE INTO laps VALUES (?,?,?,?,?,?,?)",
                                (*key, lap["lap_number"], time.time(), json.dumps(summary, allow_nan=False),
                                 json.dumps(lap["trace"], allow_nan=False)))
            self.db.execute("INSERT INTO receipts VALUES (?)", (event["id"],))
            return True

    def laps(self):
        with self.lock:
            rows = self.db.execute("SELECT value,received FROM laps ORDER BY received DESC LIMIT 200").fetchall()
            return [{**json.loads(value), "received_at": received} for value, received in rows]

    def trace(self, collector, session, car, lap):
        with self.lock:
            row = self.db.execute("SELECT trace FROM laps WHERE collector=? AND session=? AND car=? AND number=?",
                                  (collector, session, car, lap)).fetchone()
            return json.loads(row[0]) if row else None

    def count_request(self, method, route, status):
        with self.lock, self.db:
            self.db.execute("INSERT INTO usage VALUES (?,?,?,1) ON CONFLICT(method,route,status) DO UPDATE SET count=count+1",
                            (method, route, status))

    def stats(self):
        with self.lock:
            return [dict(zip(("method", "route", "status", "count"), row)) for row in
                    self.db.execute("SELECT method,route,status,count FROM usage ORDER BY route,method,status")]
