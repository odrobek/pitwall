"""Small dependency-free HTTP ingestion service and browser dashboard."""

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlsplit

from .storage import DashboardStore

MAX_BODY = 1024 * 1024
STATIC = Path(__file__).with_name("static")


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def validate(event):
    if not isinstance(event, dict):
        raise ValueError("Event must be an object")
    for key in ("id", "collector_id", "session_uid"):
        if not isinstance(event.get(key), str) or not 1 <= len(event[key]) <= 100:
            raise ValueError(f"Invalid {key}")
    if not integer(event.get("car_index"), 0, 23):
        raise ValueError("Invalid car index")
    if event.get("kind") == "rewind":
        if not integer(event.get("from_lap"), 1, 100):
            raise ValueError("Invalid rewind lap")
        return
    if event.get("kind") != "lap" or not isinstance(event.get("lap"), dict):
        raise ValueError("Expected a lap or rewind event")
    lap = event["lap"]
    if not integer(lap.get("lap_number"), 1, 100) or not integer(lap.get("lap_time_ms"), 1, 86400000):
        raise ValueError("Invalid lap number or lap time")
    sectors = lap.get("sectors_ms")
    if not isinstance(sectors, list) or len(sectors) != 3 or not all(integer(s, 0, 86400000) for s in sectors):
        raise ValueError("Expected three sector times")
    if type(lap.get("valid")) is not bool or not isinstance(lap.get("driver"), str) or len(lap["driver"]) > 100:
        raise ValueError("Invalid validity flag or driver")
    if not integer(lap.get("sample_count"), 0, 10000000):
        raise ValueError("Invalid sample count")
    if lap.get("top_speed_kph") is not None and not integer(lap["top_speed_kph"], 0, 65535):
        raise ValueError("Invalid top speed")
    for key, low, high in (("track_id", -1, 127), ("session_type", 0, 255), ("track_length_m", 0, 65535)):
        if key in lap and not integer(lap[key], low, high):
            raise ValueError(f"Invalid {key}")
    trace = lap.get("trace")
    if not isinstance(trace, list) or len(trace) > 600:
        raise ValueError("Trace must contain at most 600 samples")
    for sample in trace:
        if not isinstance(sample, dict):
            raise ValueError("Trace sample must be an object")
        for key in ("distance_m", "speed_kph", "throttle", "brake", "steer", "lap_time_ms"):
            value = sample.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e9:
                raise ValueError(f"Invalid trace field {key}")


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, store, token, admin_token, **kwargs):
        self.store, self.token, self.admin_token = store, token, admin_token
        super().__init__(*args, **kwargs)

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        logging.getLogger("pitwall.http").info(format, *args)

    def reply(self, status, value, content_type="application/json"):
        body = json.dumps(value, allow_nan=False).encode() if content_type == "application/json" else value
        known = {"/", "/app.js", "/style.css", "/health", "/api/laps", "/api/trace", "/api/events", "/api/admin/stats"}
        path = urlsplit(self.path).path
        self.store.count_request(self.command, path if path in known else "other", status)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self, admin=False):
        expected = "Bearer " + (self.admin_token if admin else self.token)
        if not secrets.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
            self.reply(401, {"error": "Invalid access token"})
            return False
        return True

    def can_read_laps(self):
        port = getattr(self.server, "server_port", None)
        host = self.headers.get("Host", "").lower()
        if (getattr(self.server, "local_dashboard", False) and self.client_address[0] == "127.0.0.1"
                and host in (f"localhost:{port}", f"127.0.0.1:{port}")):
            return True
        return self.authorized()

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        if path in assets:
            filename, content_type = assets[path]
            self.reply(200, (STATIC / filename).read_bytes(), content_type)
        elif path == "/health":
            self.reply(200, {"status": "ok"})
        elif path == "/api/laps":
            if self.can_read_laps():
                self.reply(200, {"laps": self.store.laps()})
        elif path == "/api/trace":
            if self.can_read_laps():
                try:
                    query = parse_qs(urlsplit(self.path).query)
                    collector, session = query["collector"][0], query["session"][0]
                    car, lap = int(query["car"][0]), int(query["lap"][0])
                    if not integer(car, 0, 23) or not integer(lap, 1, 100):
                        raise ValueError("Invalid car or lap")
                except (KeyError, ValueError):
                    self.reply(400, {"error": "Expected collector, session, car and lap query parameters"})
                    return
                trace = self.store.trace(collector, session, car, lap)
                self.reply(200, {"trace": trace}) if trace is not None else self.reply(404, {"error": "Lap not found"})
        elif path == "/api/admin/stats":
            if self.authorized(admin=True):
                self.reply(200, {"requests": self.store.stats()})
        else:
            self.reply(404, {"error": "Not found"})

    def do_POST(self):
        if urlsplit(self.path).path != "/api/events":
            self.reply(404, {"error": "Not found"})
            return
        if not self.authorized():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.reply(400, {"error": "Invalid Content-Length"})
            return
        if not 0 < length <= MAX_BODY:
            self.reply(413, {"error": "Event size must be between 1 byte and 1 MiB"})
            return
        if self.headers.get_content_type() != "application/json":
            self.reply(415, {"error": "Expected application/json"})
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete body")
            event = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Non-finite number")))
            validate(event)
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            self.reply(400, {"error": str(error)})
            return
        applied = self.store.ingest(event)
        self.reply(200, {"id": event["id"], "applied": applied})


def create_server(host, port, store, token, admin_token):
    return ThreadingHTTPServer((host, port), partial(Handler, store=store, token=token, admin_token=admin_token))


def main():
    parser = argparse.ArgumentParser(description="Run Pitwall's dashboard and completed-lap API")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=Path("data/server"))
    args = parser.parse_args()
    token = os.environ.get("PITWALL_TOKEN", "")
    admin = os.environ.get("PITWALL_ADMIN_TOKEN", "")
    if not token or not admin or token == admin:
        parser.error("Set distinct PITWALL_TOKEN and PITWALL_ADMIN_TOKEN environment variables")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = DashboardStore(args.data_dir / "dashboard.sqlite3")
    server = create_server(args.host, args.port, store, token, admin)
    server.local_dashboard = True
    logging.info("Dashboard http://localhost:%s; listening on %s; Ctrl+C to stop", server.server_port, args.host)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()


if __name__ == "__main__":
    main()
