from http.client import HTTPResponse
import io
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pitwall.collector import Processor, deliver_one
from pitwall.demo import packet, recorded, synthetic
from pitwall.protocol import PacketError, parse
from pitwall.server import Handler, create_server, validate
from pitwall.storage import CaptureStore, DashboardStore


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.capture = CaptureStore(self.path / "capture.sqlite3")
        self.processor = Processor(self.capture, "Alex")

    def tearDown(self):
        self.capture.close()
        self.tmp.cleanup()

    def feed(self, laps=3, points=6, session=100):
        for _, data in synthetic(laps=laps, points=points, session=session):
            self.processor.process(data)

    def pending(self):
        return [json.loads(r[0]) for r in self.capture.db.execute("SELECT value FROM outbox ORDER BY sequence")]

    def test_wire_offsets_player_index_and_minute_parts(self):
        data = packet(6, 1, player=21, session=(1 << 64) - 1)
        struct.pack_into("<HfffBbHB", data, 29 + 21 * 60, 312, 0.75, -0.5, 0.25, 1, -1, 12001, 1)
        h, value = parse(data)
        self.assertEqual(h.session, "18446744073709551615")
        self.assertEqual((value["speed_kph"], value["gear"], value["rpm"]), (312, -1, 12001))
        self.assertEqual(value["steer"], -0.5)
        history = packet(11, 2)
        history[30] = 2
        struct.pack_into("<IHBHBHBB", history, 36, 210123, 10000, 1, 11000, 1, 9123, 1, 14)
        _, value = parse(history)
        self.assertEqual(value["laps"][0]["sectors_ms"], [70000, 71000, 69123])
        self.assertFalse(value["laps"][0]["valid"])
        self.assertEqual(len(value["laps"]), 1)  # Partial second lap is excluded.

    def test_wrong_format_version_index_size_and_nan(self):
        cases = [b"short", packet(6, 1)[:-1]]
        for offset, fmt, value in ((0, "<H", 2027), (5, "<B", 2), (27, "<B", 255), (15, "<f", float("nan"))):
            data = packet(6, 1)
            struct.pack_into(fmt, data, offset, value)
            cases.append(data)
        for data in cases:
            with self.subTest(data_length=len(data)), self.assertRaises(PacketError):
                parse(data)

    def test_2026_layout_player_23_and_completed_lap(self):
        # Literal sizes and strides from EA, independent of the demo generator.
        for kind, size in ((1, 926), (2, 1399), (3, 45), (6, 1448), (11, 1460)):
            data = bytearray(size)
            struct.pack_into("<HBBBBBQfIIBB", data, 0, 2026, 26, 1, 0, 1, kind,
                             900, 1.0, 1, 1, 23, 255)
            if kind == 6:
                struct.pack_into("<HfffBbHB", data, 29 + 23 * 59,
                                 310, 0.75, -0.5, 0.25, 0, 8, 12000, 0)
            if kind == 11:
                data[29] = 23
            header, value = parse(data)
            self.assertEqual(header.player, 23)
            if kind == 6:
                self.assertEqual(value["speed_kph"], 310)
                self.assertEqual(value["gear"], 8)
            with self.assertRaises(PacketError):
                parse(data[:-1])
        for _, data in synthetic(laps=3, points=6, session=900, udp_format=2026, player=23):
            self.processor.process(data)
        events = self.pending()
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        for event in events:
            self.assertEqual(event["car_index"], 23)
            self.assertEqual(event["lap"]["sample_count"], 6)
            validate(event)

    def test_2026_season_pack_reports_game_year_25(self):
        for _, data in synthetic(laps=3, points=6, session=901, udp_format=2026, player=23):
            data[2] = 25  # Observed on the Windows F1 25: 2026 Season Pack capture.
            self.processor.process(data)
        events = self.pending()
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        for event in events:
            self.assertEqual(event["lap"]["sample_count"], 6)
            validate(event)

    def test_exit_history_uid_zero_is_ignored_and_repair_is_scoped(self):
        self.feed(laps=1)
        history = list(synthetic(laps=1, points=6, session=0))[-1][1]
        self.processor.process(history)
        self.assertEqual(len(self.pending()), 1)
        # Simulate a summary saved by the old collector.
        header, value = parse(history)
        self.capture.complete(header, value["laps"][0], {}, "Alex")
        self.assertEqual(self.capture.remove_zero_session(), 1)
        self.assertEqual(self.capture.remove_zero_session(), 0)
        self.assertEqual(self.pending()[-1]["session_uid"], "0")
        self.assertEqual(self.pending()[-1]["kind"], "rewind")
        sessions = self.capture.db.execute("SELECT DISTINCT session FROM snapshots").fetchall()
        self.assertEqual(sessions, [("100",)])

    def test_format_specific_bounds_and_raw_only_2026_packet(self):
        for udp_format, bad_player in ((2025, 22), (2026, 24)):
            with self.assertRaises(PacketError):
                parse(packet(6, 1, player=bad_player, udp_format=udp_format))
        data = bytearray(269)
        struct.pack_into("<HBBBBBQfIIBB", data, 0, 2026, 26, 1, 0, 1, 16,
                         900, 1.0, 1, 1, 23, 255)
        self.assertIsNone(parse(data)[1])
        data[2] = 24
        with self.assertRaises(PacketError):
            parse(data)

    def test_history_captures_final_invalid_and_partial_laps(self):
        self.feed()
        events = self.pending()
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["lap_number"] for e in events], [1, 2, 3])
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        self.assertTrue(all(e["lap"]["sample_count"] == 6 for e in events))
        self.assertTrue(all(e["lap"]["track_id"] == 7 for e in events))
        for event in events:
            validate(event)

    def test_duplicate_out_of_order_and_other_car_history(self):
        stream = list(synthetic(laps=1, points=4, session=100))
        for _, data in stream:
            if data[6] == 11:
                other = bytearray(data)
                other[29] = 1
                self.processor.process(other)  # Same frame as player's history.
            self.processor.process(data)
            self.processor.process(data)
        for _, data in reversed(stream):
            self.processor.process(data)
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(self.pending()[0]["lap"]["sample_count"], 4)

    def test_exact_frame_join_does_not_reuse_stale_telemetry(self):
        lap = packet(2, 1, 1)
        lap[62] = 1
        telemetry = packet(6, 2, 2)
        self.processor.process(lap)
        self.processor.process(telemetry)
        self.assertEqual(self.capture.db.execute("SELECT count(*) FROM samples").fetchone()[0], 0)

    def test_restart_retains_identity_samples_and_queue(self):
        self.feed(laps=1)
        identity = self.capture.collector_id
        original = self.capture.pending()
        self.capture.close()
        self.capture = CaptureStore(self.path / "capture.sqlite3")
        self.processor = Processor(self.capture, "Alex")
        self.feed(laps=1)
        self.assertEqual(identity, self.capture.collector_id)
        self.assertEqual(original, self.capture.pending())
        self.assertEqual(self.capture.pending_count(), 1)

    def test_flashback_deletes_future_and_rejects_old_history(self):
        self.feed()
        flashback = packet(3, 1000, 270, session=100)
        flashback[29:33] = b"FLBK"
        struct.pack_into("<If", flashback, 33, 2, 30)
        self.processor.process(flashback)
        self.processor.process(flashback)
        self.assertEqual(self.pending()[-1]["kind"], "rewind")
        self.assertEqual(self.pending()[-1]["from_lap"], 1)
        self.assertEqual(self.capture.db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 0)
        old_history = list(synthetic(laps=1, points=6, session=100))[-1][1]
        struct.pack_into("<I", old_history, 23, 500)
        self.processor.process(old_history)
        self.assertEqual(self.capture.pending_count(), 4)
        self.assertEqual(self.capture.db.execute("SELECT max(game_time) FROM samples").fetchone()[0] <= 30, True)

    def test_missing_flashback_event_detected_by_lap_clock(self):
        self.feed(laps=1)
        data = packet(2, 1000, 1, session=100)
        data[62] = 1
        self.processor.process(data)
        self.assertEqual(self.pending()[-1]["kind"], "rewind")

    def test_trace_is_bounded_and_preserves_endpoints(self):
        self.feed(laps=1, points=650)
        lap = self.pending()[0]["lap"]
        self.assertEqual(lap["sample_count"], 650)
        self.assertLessEqual(len(lap["trace"]), 600)
        self.assertAlmostEqual(lap["trace"][0]["distance_m"], 0)
        self.assertAlmostEqual(lap["trace"][-1]["distance_m"], 5891)

    def test_recording_replay_rejects_truncation(self):
        path = self.path / "sample.pwr"
        data = packet(6, 1)
        path.write_bytes(b"PWR1" + struct.pack("<dI", 123.0, len(data)) + data)
        self.assertEqual(list(recorded(path)), [(0, data)])
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            list(recorded(path))


class HTTPTests(unittest.TestCase):
    feed = PipelineTests.feed
    pending = PipelineTests.pending

    def setUp(self):
        PipelineTests.setUp(self)
        self.addCleanup(PipelineTests.tearDown, self)
        self.dashboard = DashboardStore(self.path / "dashboard.sqlite3")
        self.addCleanup(self.dashboard.close)
        try:
            self.server = create_server("127.0.0.1", 0, self.dashboard, "test-key", "admin-key")
        except PermissionError:
            self.skipTest("Host blocks loopback socket binding; run live integration tests outside this sandbox")
        self.addCleanup(self.server.server_close)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def get(self, path, token="test-key"):
        with urlopen(Request(self.url + path, headers={"Authorization": "Bearer " + token}), timeout=3) as response:
            return json.load(response)

    def test_delivery_is_idempotent_and_persists_after_restart(self):
        self.feed(laps=1)
        sequence, value = self.capture.pending()
        self.assertTrue(deliver_one(self.capture, self.url, "test-key"))
        with self.capture.db:
            self.capture.db.execute("INSERT INTO outbox(value) VALUES (?)", (value,))  # Lost HTTP ack.
        self.assertTrue(deliver_one(self.capture, self.url, "test-key"))
        self.assertEqual(len(self.get("/api/laps")["laps"]), 1)
        self.assertEqual(self.capture.pending_count(), 0)
        other = DashboardStore(self.path / "dashboard.sqlite3")
        try:
            self.assertEqual(len(other.laps()), 1)
        finally:
            other.close()

    def test_offline_and_bad_token_preserve_queue(self):
        self.feed(laps=1)
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            port = unavailable.getsockname()[1]
            with self.assertRaises(URLError):
                deliver_one(self.capture, f"http://127.0.0.1:{port}", "test-key")
        with self.assertRaises(HTTPError):
            deliver_one(self.capture, self.url, "wrong-key")
        self.assertEqual(self.capture.pending_count(), 1)
        deliver_one(self.capture, self.url, "test-key")
        self.assertEqual(len(self.get("/api/laps")["laps"]), 1)

    def test_auth_roles_stats_assets_and_health(self):
        self.assertEqual(self.get("/health", "")["status"], "ok")
        for path, token in (("/api/laps", ""), ("/api/admin/stats", "test-key")):
            with self.assertRaises(HTTPError) as caught:
                self.get(path, token)
            self.assertEqual(caught.exception.code, 401)
        stats = self.get("/api/admin/stats", "admin-key")["requests"]
        self.assertIn({"method": "GET", "route": "/api/laps", "status": 401, "count": 1}, stats)
        for path in ("/", "/app.js", "/style.css"):
            with urlopen(self.url + path) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())

    def test_selected_trace_is_separate_from_summary(self):
        self.feed(laps=1)
        deliver_one(self.capture, self.url, "test-key")
        e = self.get("/api/laps")["laps"][0]
        self.assertNotIn("trace", e["lap"])
        trace = self.get(f"/api/trace?collector={e['collector_id']}&session=100&car=0&lap=1")["trace"]
        self.assertEqual(len(trace), 6)

    def test_api_rejects_invalid_payload_and_oversized_body(self):
        self.feed(laps=1)
        event = self.pending()[0]
        event["lap"]["valid"] = "true"
        for body, code in ((json.dumps(event).encode(), 400), (b"[]", 400), (b"{broken", 400), (b"x", 413)):
            headers = {"Authorization": "Bearer test-key", "Content-Type": "application/json"}
            if code == 413:
                headers["Content-Length"] = str(1024 * 1024 + 1)
            request = Request(self.url + "/api/events", data=body,
                              headers=headers)
            with self.assertRaises(HTTPError) as caught:
                urlopen(request, timeout=3)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.dashboard.laps(), [])

    def test_flashback_correction_reaches_dashboard_in_order(self):
        self.feed(laps=3)
        while deliver_one(self.capture, self.url, "test-key"):
            pass
        self.assertEqual(len(self.dashboard.laps()), 3)
        flashback = packet(3, 1000, 270, session=100)
        flashback[29:33] = b"FLBK"
        struct.pack_into("<If", flashback, 33, 2, 100)
        self.processor.process(flashback)
        deliver_one(self.capture, self.url, "test-key")
        self.assertEqual([e["lap"]["lap_number"] for e in self.dashboard.laps()], [1])


class MemorySocket:
    """Exercise BaseHTTPRequestHandler's real HTTP parser without binding ports."""
    def __init__(self, incoming):
        self.incoming = incoming
        self.outgoing = bytearray()

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self.incoming)

    def sendall(self, data):
        self.outgoing.extend(data)

    def settimeout(self, timeout):
        pass


class HandlerTests(unittest.TestCase):
    feed = PipelineTests.feed
    pending = PipelineTests.pending

    def setUp(self):
        PipelineTests.setUp(self)
        self.addCleanup(PipelineTests.tearDown, self)
        self.dashboard = DashboardStore(self.path / "dashboard.sqlite3")
        self.addCleanup(self.dashboard.close)

    def request(self, path, method="GET", body=b"", token="test-key", extra_headers=""):
        wire = (f"{method} {path} HTTP/1.0\r\nHost: localhost\r\nAuthorization: Bearer {token}\r\n"
                f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n{extra_headers}\r\n").encode() + body
        connection = MemorySocket(wire)
        Handler(connection, ("127.0.0.1", 1), SimpleNamespace(), store=self.dashboard, token="test-key", admin_token="admin-key")
        response = HTTPResponse(MemorySocket(bytes(connection.outgoing)))
        response.begin()
        return response

    def transport(self, request, timeout=5):
        from urllib.parse import urlsplit
        response = self.request(urlsplit(request.full_url).path, request.get_method(), request.data or b"",
                                request.get_header("Authorization").removeprefix("Bearer "))
        if response.status != 200:
            raise HTTPError(request.full_url, response.status, response.reason, response.headers, response)
        return response

    def drain(self):
        with patch("pitwall.collector.urlopen", self.transport):
            while deliver_one(self.capture, "http://test", "test-key"):
                pass

    def test_full_pipeline_delivery_summary_and_trace(self):
        self.feed()
        self.drain()
        response = self.request("/api/laps")
        self.assertEqual(response.status, 200)
        laps = json.load(response)["laps"]
        self.assertEqual(len(laps), 3)
        self.assertNotIn("trace", laps[0]["lap"])
        self.assertEqual([e["lap"]["valid"] for e in reversed(laps)], [True, False, True])
        trace = json.load(self.request(f"/api/trace?collector={self.capture.collector_id}&session=100&car=0&lap=1"))["trace"]
        self.assertEqual(len(trace), 6)
        self.assertEqual(self.capture.pending_count(), 0)

    def test_lost_response_retry_and_restart(self):
        self.feed(laps=1)
        def lost_response(request, timeout):
            self.transport(request, timeout)
            raise URLError("Response lost after server commit")
        with patch("pitwall.collector.urlopen", lost_response), self.assertRaises(URLError):
            deliver_one(self.capture, "http://test", "test-key")
        self.assertEqual(self.capture.pending_count(), 1)
        self.assertEqual(len(self.dashboard.laps()), 1)
        self.drain()
        self.assertEqual(len(self.dashboard.laps()), 1)
        reopened = DashboardStore(self.path / "dashboard.sqlite3")
        try:
            self.assertEqual(len(reopened.laps()), 1)
        finally:
            reopened.close()

    def test_auth_stats_assets_trace_validation_and_json_validation(self):
        self.assertEqual(self.request("/health", token="").status, 200)
        self.assertEqual(self.request("/api/laps", token="").status, 401)
        self.assertEqual(self.request("/api/admin/stats").status, 401)
        self.assertEqual(self.request("/api/trace").status, 400)
        self.assertEqual(self.request("/api/trace?collector=x&session=x&car=0&lap=1").status, 404)
        self.assertEqual(self.request("/api/events", "POST", b"[]").status, 400)
        self.assertEqual(self.request("/api/events", "POST", b"{broken").status, 400)
        self.assertEqual(self.request("/api/events", "POST", b'{"x":NaN}').status, 400)
        for path in ("/", "/app.js", "/style.css"):
            response = self.request(path)
            self.assertEqual(response.status, 200)
            self.assertTrue(response.read())
        stats = json.load(self.request("/api/admin/stats", token="admin-key"))["requests"]
        self.assertIn({"method": "GET", "route": "/api/laps", "status": 401, "count": 1}, stats)

    def test_offline_bad_credentials_and_flashback_order(self):
        self.feed()
        with patch("pitwall.collector.urlopen", side_effect=URLError("Offline")), self.assertRaises(URLError):
            deliver_one(self.capture, "http://test", "test-key")
        with patch("pitwall.collector.urlopen", self.transport), self.assertRaises(HTTPError):
            deliver_one(self.capture, "http://test", "wrong")
        self.assertEqual(self.capture.pending_count(), 3)
        self.drain()
        flashback = packet(3, 1000, 270, session=100)
        flashback[29:33] = b"FLBK"
        struct.pack_into("<If", flashback, 33, 2, 100)
        self.processor.process(flashback)
        self.drain()
        self.assertEqual([e["lap"]["lap_number"] for e in self.dashboard.laps()], [1])

    def test_invalid_event_never_changes_database(self):
        self.feed(laps=1)
        event = self.pending()[0]
        for field, value in (("valid", "true"), ("lap_number", True), ("trace", [{}]), ("driver", 42)):
            changed = json.loads(json.dumps(event))
            changed["lap"][field] = value
            self.assertEqual(self.request("/api/events", "POST", json.dumps(changed).encode()).status, 400)
        self.assertEqual(self.dashboard.laps(), [])

    def test_wrong_ack_retains_event_and_duplicate_correction_does_not_delete_replacement(self):
        self.feed(laps=1)
        with patch("pitwall.collector.urlopen", return_value=io.BytesIO(b'{"id":"wrong"}')) as fake:
            fake.return_value.status = 200
            with self.assertRaises(OSError):
                deliver_one(self.capture, "http://test", "test-key")
        self.assertEqual(self.capture.pending_count(), 1)
        self.drain()
        correction = {"id": "correction", "kind": "rewind", "collector_id": self.capture.collector_id,
                      "session_uid": "100", "car_index": 0, "from_lap": 1}
        self.assertTrue(self.dashboard.ingest(correction))
        history = list(synthetic(laps=1, points=6, session=100))[-1][1]
        struct.pack_into("<I", history, 23, 1000)
        struct.pack_into("<I", history, 36, 90000)
        self.processor.process(history)
        self.drain()
        self.assertFalse(self.dashboard.ingest(correction))
        self.assertEqual(self.dashboard.laps()[0]["lap"]["lap_time_ms"], 90000)


if __name__ == "__main__":
    unittest.main()
