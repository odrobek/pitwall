import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

from pitwall.collector import Processor, deliver_one
from pitwall.demo import packet, recorded, synthetic
from pitwall.protocol import PacketError, parse
from pitwall.storage import CaptureStore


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

    def test_setup_changes_wear_and_fuel_at_lap_end(self):
        def car_packet(kind, size, frame):
            data = bytearray(size)
            struct.pack_into("<HBBBBBQfIIBB", data, 0, 2026, 25, 1, 0, 1, kind,
                             100, float(frame), frame, frame, 23, 255)
            return data

        setup = car_packet(5, 1233, 1)
        setup[29 + 23 * 50] = 24
        self.processor.process(setup)
        struct.pack_into("<I", setup, 23, 2)
        self.processor.process(setup)
        lap = car_packet(2, 1399, 3)
        lap[29 + 23 * 57 + 33] = 1
        self.processor.process(lap)
        wear = car_packet(10, 1133, 4)
        struct.pack_into("<4f", wear, 29 + 23 * 46, 10, 20, 30, 40)
        self.processor.process(wear)
        status = car_packet(7, 1445, 4)
        struct.pack_into("<f", status, 34 + 23 * 59, 12.75)
        self.processor.process(status)
        struct.pack_into("<I", lap, 23, 5)
        lap[29 + 23 * 57 + 33] = 2
        self.processor.process(lap)
        struct.pack_into("<I", status, 23, 6)
        struct.pack_into("<f", status, 34 + 23 * 59, 12.25)
        self.processor.process(status)
        struct.pack_into("<I", setup, 23, 6)
        setup[29 + 23 * 50] = 30
        self.processor.process(setup)
        history = car_packet(11, 1460, 7)
        history[29:31] = bytes((23, 1))
        struct.pack_into("<I", history, 36, 90000)
        self.processor.process(history)

        event, = self.pending()
        self.assertEqual(event["lap"]["setup"]["front_wing"], 24)
        self.assertEqual(event["lap"]["tyre_wear_pct"], [10, 20, 30, 40])
        self.assertEqual(event["lap"]["fuel_remaining_kg"], 12.75)
        count, = self.capture.db.execute("SELECT count(*) FROM setups").fetchone()
        self.assertEqual(count, 2)

    def test_wire_offsets_player_index_and_minute_parts(self):
        data = packet(6, 1, player=21, session=(1 << 64) - 1)
        struct.pack_into("<HfffBbHB", data, 29 + 21 * 60, 312, 0.75, -0.5, 0.25, 1, -1, 12001, 1)
        h, value = parse(data)
        self.assertEqual(h.session, "18446744073709551615")
        self.assertEqual((value["speed_kph"], value["gear"], value["rpm"]), (312, -1, 12001))
        self.assertEqual(value["steer"], -0.5)
        status = packet(7, 1, player=21)
        struct.pack_into("<f", status, 34 + 21 * 55, 20.125)
        self.assertEqual(parse(status)[1]["fuel_remaining_kg"], 20.125)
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
        events = [e for e in self.pending() if e["lap"]["lap_time_ms"] > 0]
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        for event in events:
            self.assertEqual(event["car_index"], 23)
            self.assertEqual(event["lap"]["sample_count"], 6)

    def test_2026_season_pack_reports_game_year_25(self):
        for _, data in synthetic(laps=3, points=6, session=901, udp_format=2026, player=23):
            data[2] = 25  # Observed on the Windows F1 25: 2026 Season Pack capture.
            self.processor.process(data)
        events = [e for e in self.pending() if e["lap"]["lap_time_ms"] > 0]
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        for event in events:
            self.assertEqual(event["lap"]["sample_count"], 6)

    def test_exit_history_uid_zero_is_ignored(self):
        self.feed(laps=1)
        before = len(self.pending())
        history = list(synthetic(laps=1, points=6, session=0))[-1][1]
        self.processor.process(history)
        self.assertEqual(len(self.pending()), before)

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
        events = [e for e in self.pending() if e["lap"]["lap_time_ms"] > 0]
        self.assertEqual(len(events), 3)
        self.assertEqual([e["lap"]["lap_number"] for e in events], [1, 2, 3])
        self.assertEqual([e["lap"]["valid"] for e in events], [True, False, True])
        self.assertTrue(all(e["lap"]["sample_count"] == 6 for e in events))
        self.assertTrue(all(e["lap"]["track_id"] == 7 for e in events))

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
        completed = [e for e in self.pending() if e["lap"]["lap_time_ms"] > 0]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["lap"]["sample_count"], 4)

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
        count = self.capture.pending_count()
        self.capture.close()
        self.capture = CaptureStore(self.path / "capture.sqlite3")
        self.processor = Processor(self.capture, "Alex")
        self.feed(laps=1)
        self.assertEqual(identity, self.capture.collector_id)
        self.assertEqual(original, self.capture.pending())
        self.assertEqual(self.capture.pending_count(), count)

    def test_flashback_deletes_future_and_rejects_old_history(self):
        self.feed()
        before_flashback = self.capture.pending_count()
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
        self.assertEqual(self.capture.pending_count(), before_flashback + 1)
        self.assertEqual(self.capture.db.execute("SELECT max(game_time) FROM samples").fetchone()[0] <= 30, True)

    def test_missing_flashback_event_detected_by_lap_clock(self):
        self.feed(laps=1)
        data = packet(2, 1000, 1, session=100)
        data[62] = 1
        self.processor.process(data)
        self.assertEqual(self.pending()[-1]["kind"], "rewind")

    def test_trace_is_bounded_and_preserves_endpoints(self):
        self.feed(laps=1, points=650)
        lap = self.pending()[-1]["lap"]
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

    def test_delivery_retains_event_until_matching_receipt(self):
        self.feed(laps=1)
        sequence, payload = self.capture.pending()
        event_id = json.loads(payload)["id"]
        with patch("pitwall.collector.urlopen", side_effect=URLError("Offline")):
            with self.assertRaises(URLError):
                deliver_one(self.capture, "http://test", "test-key")
        self.assertEqual(self.capture.pending(), (sequence, payload))

        for receipt_id in ("wrong", event_id):
            response = io.BytesIO(json.dumps({"id": receipt_id}).encode())
            response.status = 200
            with patch("pitwall.collector.urlopen", return_value=response):
                if receipt_id == "wrong":
                    with self.assertRaises(OSError):
                        deliver_one(self.capture, "http://test", "test-key")
                    self.assertEqual(self.capture.pending(), (sequence, payload))
                else:
                    self.assertTrue(deliver_one(self.capture, "http://test", "test-key"))
        self.assertNotEqual(self.capture.pending(), (sequence, payload))

    def test_final_lap_finished_without_packet_11(self):
        def lap_pkt(frame, sector, s1_ms, s2_ms, last_ms, result_status):
            data = packet(2, frame, float(frame), session=200)
            o = 29
            struct.pack_into("<IIHBHB", data, o, last_ms, frame * 1000, s1_ms, 0, s2_ms, 0)
            data[o + 33] = 1
            data[o + 36] = sector
            data[o + 45] = result_status
            return data

        self.processor.process(lap_pkt(1, 0, 0, 0, 0, 2))
        self.processor.process(lap_pkt(2, 1, 28000, 0, 0, 2))
        self.processor.process(lap_pkt(3, 2, 28000, 31000, 0, 2))
        self.processor.process(lap_pkt(4, 2, 28000, 31000, 88000, 3))

        events = self.pending()
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["lap"]["sectors_ms"], [28000, 0, 0])
        self.assertEqual(events[1]["lap"]["sectors_ms"], [28000, 31000, 0])
        self.assertEqual(events[2]["lap"]["lap_time_ms"], 88000)
        self.assertEqual(events[2]["lap"]["sectors_ms"], [28000, 31000, 29000])

    def test_participants_packet_sets_in_game_driver_name(self):
        participants = bytearray(1470)
        struct.pack_into("<HBBBBBQfIIBB", participants, 0, 2026, 25, 1, 0, 1, 4,
                         300, 1.0, 1, 1, 5, 255)
        participants[29] = 24
        o = 30 + 5 * 60 + 10
        participants[o:o + 9] = b"Hamilton\x00"
        self.processor.process(participants)

        history = bytearray(1460)
        struct.pack_into("<HBBBBBQfIIBB", history, 0, 2026, 25, 1, 0, 1, 11,
                         300, 90.0, 2, 2, 5, 255)
        history[29:31] = bytes((5, 1))
        struct.pack_into("<I", history, 36, 89500)
        self.processor.process(history)

        event, = self.pending()
        self.assertEqual(event["lap"]["driver"], "Hamilton")


if __name__ == "__main__":
    unittest.main()
