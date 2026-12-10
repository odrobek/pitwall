"""Run with python -m pitwall.collector on the game PC."""

import argparse
from contextlib import nullcontext
from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import socket
import struct
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .protocol import PacketError, parse
from .storage import CaptureStore

LOG = logging.getLogger("pitwall.collector")


class Processor:
    def __init__(self, store, driver):
        self.store, self.driver = store, driver
        self.metadata = {}
        self.frames = OrderedDict()
        self.latest = {}
        self.lap_clock = {}
        self.floor = {}
        self.revisions = {}
        self.completed = {}
        self.setups = {}
        self.wear = {}
        self.drivers = {}
        self.current_laps = {}
        self.current_sectors = {}
        self.lap_sectors = {}
        self.result_status = {}
        self.lap_conditions = {}

    def rewind(self, header, target):
        self.store.rewind(header, target)
        self.frames.clear()
        self.completed.clear()
        self.floor[(header.session, header.player)] = header.overall_frame
        car = (header.session, header.player)
        self.lap_clock.pop(car, None)
        self.current_laps.pop(car, None)
        self.current_sectors.pop(car, None)
        self.result_status.pop(car, None)
        self.wear.pop(car, None)
        self.setups.pop(car, None)
        for key in [k for k in self.lap_sectors if k[:2] == car]:
            del self.lap_sectors[key]
        for key, (timestamp, _) in list(self.lap_conditions.items()):
            if key[:2] == car and timestamp >= target:
                del self.lap_conditions[key]

    def process(self, data):
        h, value = parse(data)
        # F1 25 emits trailing history/events with UID 0 when leaving a session.
        # They repeat the completed history but have no telemetry identity.
        if h.session == "0":
            return
        if value is None:
            return
        if h.packet_id == 11 and value["car"] != h.player:
            return
        if h.overall_frame < self.floor.get((h.session, h.player), -1):
            return
        key = (h.session, h.player, h.packet_id, value.get("event"))
        if h.overall_frame <= self.latest.get(key, -1):
            return  # duplicate or out-of-order packet within this type
        self.latest[key] = h.overall_frame
        car = (h.session, h.player)
        if h.packet_id == 4:
            if value["driver"]:
                self.drivers[car] = value["driver"]
        elif h.packet_id == 5:
            if self.setups.get(car) != value:
                self.store.save_setup(h, value)
                self.setups[car] = value
        elif h.packet_id == 10:
            current = self.current_laps.get(car)
            if current:
                self.wear[car] = (current, value)
        elif h.packet_id == 1:
            self.metadata[h.session] = value
        elif h.packet_id == 3 and value["event"] == "FLBK":
            target = value["rewind_time"]
            if not math.isfinite(target) or target < 0:
                raise PacketError("Invalid flashback timestamp")
            self.rewind(h, target)
            LOG.info("Flashback to %.2fs: queued dashboard correction", target)
        elif h.packet_id in (2, 6):
            if h.packet_id == 2:
                clock_key = (h.session, h.player)
                previous = self.lap_clock.get(clock_key)
                if previous and h.time < previous:
                    # Recover even when the one-shot FLBK event is lost over UDP.
                    self.rewind(h, h.time)
                self.lap_clock[clock_key] = h.time
                prior = self.current_laps.get(car)
                current = value["lap_number"]
                if prior and current == prior + 1:
                    conditions = {}
                    if car in self.setups:
                        conditions["setup"] = self.setups[car]
                    wear_lap, wear = self.wear.pop(car, (None, {}))
                    if wear_lap == prior:
                        conditions.update(wear)
                    self.lap_conditions[(*car, prior)] = (h.time, conditions)
                self.current_laps[car] = current

                sector = value["sector"]
                prior_sector = self.current_sectors.get(car)
                if current > 0:
                    s1 = value["sector1_ms"]
                    s2 = value["sector2_ms"] if sector == 2 else 0
                    valid = not value["invalid"]
                    self.lap_sectors[(*car, current)] = (s1, s2, valid)
                    if prior == current and prior_sector is not None and sector > prior_sector and sector in (1, 2):
                        conditions = {}
                        if car in self.setups:
                            conditions["setup"] = self.setups[car]
                        metadata = {**self.metadata.get(h.session, {}), **conditions}
                        partial = {"lap_number": current, "lap_time_ms": 0,
                                   "sectors_ms": [s1, s2, 0], "valid": valid}
                        if self.store.complete(h, partial, metadata, self.drivers.get(car) or self.driver):
                            LOG.info("Queued lap %s sector %s", current, sector)
                self.current_sectors[car] = sector

                prior_status = self.result_status.get(car)
                status = value["result_status"]
                if status == 3 and prior_status != 3 and current > 0 and value["last_lap_time_ms"] > 0:
                    lap_key = (*car, current)
                    s1, s2, valid = self.lap_sectors.get(lap_key, (0, 0, not value["invalid"]))
                    lap_ms = value["last_lap_time_ms"]
                    s3 = max(0, lap_ms - s1 - s2) if (s1 and s2) else 0
                    conditions = {}
                    if car in self.setups:
                        conditions["setup"] = self.setups[car]
                    wear_lap, wear = self.wear.get(car, (None, {}))
                    if wear_lap == current:
                        conditions.update(wear)
                    metadata = {**self.metadata.get(h.session, {}), **conditions}
                    finished = {"lap_number": current, "lap_time_ms": lap_ms,
                                "sectors_ms": [s1, s2, s3], "valid": valid}
                    if self.store.complete(h, finished, metadata, self.drivers.get(car) or self.driver):
                        LOG.info("Queued final lap %s: %.3fs (%s)", current, lap_ms / 1000,
                                 "valid" if valid else "invalid")
                self.result_status[car] = status
            frame_key = (h.session, h.player, h.overall_frame)
            pair = self.frames.setdefault(frame_key, {})
            pair[h.packet_id] = (h, value)
            if 2 in pair and 6 in pair:
                lap_header, lap = pair[2]
                sample = {**lap, **pair[6][1], "session_time": lap_header.time}
                if lap["lap_number"] > 0 and math.isfinite(lap["distance_m"]):
                    if self.store.sample(lap_header, sample):
                        lap_key = (h.session, h.player, lap["lap_number"])
                        self.revisions[lap_key] = self.revisions.get(lap_key, 0) + 1
                del self.frames[frame_key]
            while len(self.frames) > 240:
                self.frames.popitem(last=False)
        elif h.packet_id == 11 and value["car"] == h.player:
            for lap in value["laps"]:
                lap_key = (h.session, h.player, lap["lap_number"])
                if lap_key not in self.lap_conditions and self.current_laps.get(car) == lap["lap_number"]:
                    # A final lap can appear in history before the lap counter advances.
                    conditions = {}
                    if car in self.setups:
                        conditions["setup"] = self.setups[car]
                    wear_lap, wear = self.wear.get(car, (None, {}))
                    if wear_lap == lap["lap_number"]:
                        conditions.update(wear)
                    self.lap_conditions[lap_key] = (h.time, conditions)
                _, conditions = self.lap_conditions.get(lap_key, (None, {}))
                metadata = {**self.metadata.get(h.session, {}), **conditions}
                fingerprint = json.dumps([lap, metadata, self.revisions.get(lap_key, 0)], sort_keys=True)
                if self.completed.get(lap_key) == fingerprint:
                    continue
                if self.store.complete(h, lap, metadata, self.drivers.get(car) or self.driver):
                    LOG.info("Queued lap %s: %.3fs (%s)", lap["lap_number"], lap["lap_time_ms"] / 1000,
                             "valid" if lap["valid"] else "invalid")
                self.completed[lap_key] = fingerprint


def deliver_one(store, url, token):
    row = store.pending()
    if row is None:
        return False
    sequence, value = row
    request = Request(url.rstrip("/") + "/api/events", data=value.encode(), method="POST",
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise OSError(f"Unexpected HTTP status {response.status}")
        receipt = json.loads(response.read(4096))
        if receipt.get("id") != json.loads(value)["id"]:
            raise OSError("Dashboard returned an incorrect event receipt")
    store.acknowledge(sequence)
    LOG.info("Delivered event %s (%s pending)", sequence, store.pending_count())
    return True


def sender(store, url, token, stop):
    delay = 1
    while not stop.is_set():
        try:
            if deliver_one(store, url, token):
                delay = 1
                continue
            stop.wait(0.5)
        except (OSError, HTTPError, URLError, ValueError) as error:
            LOG.warning("Delivery failed; retained on disk (%s). Retry in %ss", error, delay)
            stop.wait(delay)
            delay = min(delay * 2, 30)


def forward_address(value):
    host, separator, port = value.rpartition(":")
    if not separator or not host or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise argparse.ArgumentTypeError("Use HOST:PORT, e.g. 127.0.0.1:20777")
    return host, int(port)


def load_dotenv(path=Path(".env")):
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def main():
    load_dotenv()
    env_forward = [forward_address(x.strip()) for x in os.environ.get("PITWALL_FORWARD", "").split(",") if x.strip()]
    parser = argparse.ArgumentParser(description="Record F1 25 UDP and send completed laps to Pitwall")
    parser.add_argument("--bind", default=os.environ.get("PITWALL_BIND", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PITWALL_PORT", "20778")))
    parser.add_argument("--server", default=os.environ.get("PITWALL_SERVER", ""), help="Mac URL, e.g. http://192.168.1.20:8000")
    parser.add_argument("--driver", default=os.environ.get("PITWALL_DRIVER", "Player"))
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("PITWALL_DATA_DIR", "data/collector")))
    parser.add_argument("--forward", type=forward_address, action="append", default=None, help="Optional UDP consumer HOST:PORT")
    parser.add_argument("--record-raw", action="store_true", help="Save incoming UDP packets for replay")
    args = parser.parse_args()
    if args.forward is None:
        args.forward = env_forward
    token = os.environ.get("PITWALL_TOKEN", "")
    if not token or not args.server.startswith(("http://", "https://")):
        parser.error("Set PITWALL_TOKEN and PITWALL_SERVER (or --server) with an http:// or https:// URL")
    if len(args.driver) > 100:
        parser.error("Driver name must be at most 100 characters")
    for host, port in args.forward:
        if port == args.port:
            parser.error("Use a different port for forwarding to prevent a UDP loop")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    store = CaptureStore(args.data_dir / "capture.sqlite3")
    processor = Processor(store, args.driver)
    stop = threading.Event()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
    sock.bind((args.bind, args.port))  # Exclusive bind; never compete for another app's port.
    sock.settimeout(1)
    forward = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    worker = threading.Thread(target=sender, args=(store, args.server, token, stop), daemon=True)
    worker.start()
    name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + ".pwr"
    LOG.info("Listening on %s:%s; pending events: %s", args.bind, args.port, store.pending_count())
    packets = rejected = 0
    last_status = last_flush = time.monotonic()
    try:
        output = (args.data_dir / name).open("xb") if args.record_raw else nullcontext()
        with output as recording:
            if recording is not None:
                recording.write(b"PWR1")
                LOG.info("Recording raw UDP to %s", name)
            while True:
                try:
                    data, address = sock.recvfrom(65535)
                except socket.timeout:
                    data = None
                now = time.monotonic()
                if data is not None:
                    if recording is not None:
                        recording.write(struct.pack("<dI", time.time(), len(data)))
                        recording.write(data)
                    packets += 1
                    for destination in args.forward:
                        try:
                            forward.sendto(data, destination)
                        except OSError as error:
                            if packets % 120 == 1:
                                LOG.warning("UDP forwarding failed: %s", error)
                    try:
                        processor.process(data)
                    except PacketError as error:
                        rejected += 1
                        if rejected <= 3:
                            LOG.warning("Could not decode packet: %s", error)
                if recording is not None and now - last_flush >= 1:
                    recording.flush()
                    last_flush = now
                if now - last_status >= 10:
                    LOG.info("Packets %s; rejected %s; queued events %s%s", packets, rejected, store.pending_count(),
                             "; waiting for game UDP" if not packets else "")
                    last_status = now
    except KeyboardInterrupt:
        LOG.info("Stopping. Undelivered events remain on disk.")
    finally:
        stop.set()
        worker.join(timeout=7)
        sock.close()
        forward.close()
        store.close()


if __name__ == "__main__":
    main()
