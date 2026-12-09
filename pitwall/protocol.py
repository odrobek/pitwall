"""Packed, little-endian F1 25 (formats 2025/2026, version 1) packet reader.

Offsets and sizes follow EA's F1 25 v3 and 2026 Season Pack specifications.
Only the player's data is decoded. All datagrams can still be recorded raw.
"""

from dataclasses import dataclass
import math
import struct

HEADER = struct.Struct("<HBBBBBQfIIBB")
SIZES = {
    2025: {1: 753, 2: 1285, 3: 45, 6: 1352, 11: 1460},
    2026: {1: 926, 2: 1399, 3: 45, 6: 1448, 11: 1460},
}
HISTORY = struct.Struct("<IHBHBHBB")


class PacketError(ValueError):
    pass


@dataclass(frozen=True)
class Header:
    session: str
    time: float
    frame: int
    overall_frame: int
    player: int
    packet_id: int


def parse(data: bytes):
    if len(data) < HEADER.size:
        raise PacketError("Truncated header")
    fmt, year, major, minor, version, kind, uid, time, frame, overall, player, secondary = HEADER.unpack_from(data)
    # The 2026 Season Pack still runs in F1 25 and reports game year 25.
    allowed_years = {2025: (25,), 2026: (25, 26)}
    if fmt not in SIZES or year not in allowed_years[fmt]:
        raise PacketError(f"Unsupported UDP format {fmt}/game {year}; select format 2025 or 2026")
    if version != 1 or not 0 <= kind <= (16 if fmt == 2026 else 15):
        raise PacketError(f"Unsupported packet type/version {kind}/{version}")
    cars = 24 if fmt == 2026 else 22
    sizes = SIZES[fmt]
    if not math.isfinite(time) or time < 0 or player >= cars:
        raise PacketError("Invalid session time or player index")
    h = Header(str(uid), time, frame, overall, player, kind)
    if kind not in sizes:
        return h, None
    if len(data) != sizes[kind]:
        raise PacketError(f"Packet {kind}: expected {sizes[kind]} bytes, received {len(data)}")
    if kind == 1:
        weather, track_temp, air_temp, total, length, session_type, track = struct.unpack_from("<BbbBHBb", data, 29)
        return h, {"track_id": track, "session_type": session_type, "track_length_m": length}
    if kind == 2:
        o = 29 + player * 57
        last, current = struct.unpack_from("<II", data, o)
        distance = struct.unpack_from("<f", data, o + 20)[0]
        return h, {"lap_number": data[o + 33], "lap_time_ms": current,
                   "distance_m": distance, "invalid": bool(data[o + 37]),
                   "pit_status": data[o + 34], "driver_status": data[o + 44]}
    if kind == 3:
        code = data[29:33].decode("ascii", errors="replace")
        return h, {"event": code, "rewind_time": struct.unpack_from("<f", data, 37)[0] if code == "FLBK" else None}
    if kind == 6:
        speed, throttle, steer, brake, clutch, gear, rpm, drs = struct.unpack_from("<HfffBbHB", data, 29 + player * (59 if fmt == 2026 else 60))
        if not all(math.isfinite(x) for x in (throttle, steer, brake)):
            raise PacketError("Non-finite car telemetry")
        return h, {"speed_kph": speed, "throttle": throttle, "brake": brake,
                   "steer": steer, "gear": gear, "rpm": rpm, "drs": bool(drs)}
    car, count, stints = struct.unpack_from("<BBB", data, 29)
    if car >= cars or count > 100 or stints > 8:
        raise PacketError("Invalid session history counts")
    laps = []
    for i in range(count):
        ms, s1, m1, s2, m2, s3, m3, flags = HISTORY.unpack_from(data, 36 + i * 14)
        # The current partial lap is included in count but has a zero lap time.
        if ms:
            laps.append({"lap_number": i + 1, "lap_time_ms": ms,
                         "sectors_ms": [m1 * 60000 + s1, m2 * 60000 + s2, m3 * 60000 + s3],
                         "valid": bool(flags & 1)})
    return h, {"car": car, "laps": laps}
