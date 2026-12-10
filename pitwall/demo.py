"""Send synthetic F1 25 datagrams, or replay a Pitwall .pwr capture."""

import argparse
import math
from pathlib import Path
import socket
import struct
import time


def packet(kind, frame, game_time=0, *, player=0, session=123456789, udp_format=2025):
    sizes = {1: 753, 2: 1285, 3: 45, 6: 1352, 7: 1239, 10: 1041, 11: 1460}
    if udp_format == 2026:
        sizes = {1: 926, 2: 1399, 3: 45, 6: 1448, 7: 1445, 10: 1133, 11: 1460}
    data = bytearray(sizes[kind])
    struct.pack_into("<HBBBBBQfIIBB", data, 0, udp_format, udp_format % 100, 1, 0, 1, kind,
                     session, game_time, frame, frame, player, 255)
    return data


def synthetic(laps=3, points=180, session=None, udp_format=2025, player=0):
    """Yield (delay in seconds, datagram). Fixed wire offsets are deliberate."""
    uid = session if session is not None else time.time_ns() & ((1 << 64) - 1)
    lap_offset = 29 + player * 57
    telemetry_offset = 29 + player * (59 if udp_format == 2026 else 60)
    frame, elapsed = 1, 0.0
    session_packet = packet(1, frame, session=uid, udp_format=udp_format, player=player)
    struct.pack_into("<BbbBHBb", session_packet, 29, 0, 33, 23, laps, 5891, 1, 7)
    yield 0, session_packet
    history = []
    for lap in range(1, laps + 1):
        duration = 91000 - lap * 680
        for i in range(points):
            frame += 1
            progress = i / (points - 1)
            game_time = elapsed + duration / 1000 * progress
            lap_data = packet(2, frame, game_time, session=uid, udp_format=udp_format, player=player)
            struct.pack_into("<II", lap_data, lap_offset, history[-1][0] if history else 0, int(duration * progress))
            struct.pack_into("<fff", lap_data, lap_offset + 20, progress * 5891, (lap - 1 + progress) * 5891, 0)
            lap_data[lap_offset + 33] = lap
            lap_data[lap_offset + 36] = min(2, int(progress * 3))
            lap_data[lap_offset + 37] = int(lap == 2)
            lap_data[lap_offset + 44] = 1
            lap_data[lap_offset + 45] = 2
            telemetry = packet(6, frame, game_time, session=uid, udp_format=udp_format, player=player)
            speed = int(110 + 210 * abs(math.sin(progress * math.pi * 5 + 0.3)))
            throttle = max(0, min(1, (speed - 110) / 160))
            brake = 0.8 if throttle < 0.2 else 0
            struct.pack_into("<HfffBbHB", telemetry, telemetry_offset, speed, throttle, math.sin(progress * 25) * 0.3,
                             brake, 0, max(2, min(8, speed // 40)), 11000, int(speed > 280))
            # Exercise both possible packet arrival orders.
            pair = (lap_data, telemetry) if i % 2 else (telemetry, lap_data)
            yield 1 / points, pair[0]
            yield 0, pair[1]
        history.append((duration, lap != 2))
        elapsed += duration / 1000
        frame += 1
        status = packet(7, frame, elapsed, session=uid, udp_format=udp_format, player=player)
        struct.pack_into("<f", status, 34 + player * (59 if udp_format == 2026 else 55),
                         max(0, 105 - lap * 2.3))
        yield 0, status
        damage = packet(10, frame, elapsed, session=uid, udp_format=udp_format, player=player)
        struct.pack_into("<4f", damage, 29 + player * 46,
                         *(min(100, lap * wear) for wear in (1.9, 1.7, 2.3, 2.1)))
        yield 0, damage
        h = packet(11, frame, elapsed, session=uid, udp_format=udp_format, player=player)
        h[29] = player
        h[30] = min(100, len(history) + (lap < laps))
        for index, (duration_ms, valid) in enumerate(history):
            sector = duration_ms // 3
            struct.pack_into("<IHBHBHBB", h, 36 + index * 14, duration_ms,
                             sector, 0, sector, 0, duration_ms - sector * 2, 0, 15 if valid else 14)
        yield 0, h


def recorded(path):
    with Path(path).open("rb") as stream:
        if stream.read(4) != b"PWR1":
            raise ValueError("Expected a Pitwall PWR1 recording")
        previous = None
        while header := stream.read(12):
            if len(header) != 12:
                raise ValueError("Recording ends in a partial record header")
            timestamp, size = struct.unpack("<dI", header)
            if not math.isfinite(timestamp) or not 0 < size <= 65535:
                raise ValueError("Invalid recording timestamp or datagram size")
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("Recording ends in a partial datagram")
            yield max(0, timestamp - previous) if previous is not None else 0, data
            previous = timestamp


def main():
    parser = argparse.ArgumentParser(description="Send demo UDP packets or replay a local .pwr recording")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=20778)
    parser.add_argument("--udp-format", type=int, choices=(2025, 2026), default=2026)
    parser.add_argument("--laps", type=int, default=3)
    parser.add_argument("--lap-seconds", type=float, default=2, help="Real time for each synthetic lap")
    parser.add_argument("--recording", type=Path)
    parser.add_argument("--speed", type=float, default=1, help="Recording playback multiplier")
    args = parser.parse_args()
    if not 1 <= args.laps <= 100 or args.speed <= 0 or args.lap_seconds < 0:
        parser.error("Use 1–100 laps, positive speed, and non-negative lap-seconds")
    stream = recorded(args.recording) if args.recording else synthetic(args.laps, udp_format=args.udp_format)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for delay, data in stream:
            time.sleep(delay / args.speed if args.recording else delay * args.lap_seconds)
            sock.sendto(data, (args.host, args.port))
    print("UDP stream sent. Check the collector log and dashboard.")


if __name__ == "__main__":
    main()
