"""Packed, little-endian F1 25 (formats 2025/2026, version 1) packet reader.

Offsets and sizes follow EA's F1 25 v3 and 2026 Season Pack specifications.
Only the player's data is decoded. All datagrams can still be recorded raw.
"""

from dataclasses import dataclass
import math
import struct

HEADER = struct.Struct("<HBBBBBQfIIBB")
SIZES = {
    2025: {1: 753, 2: 1285, 3: 45, 4: 1284, 5: 1133, 6: 1352, 7: 1239, 10: 1041, 11: 1460},
    2026: {1: 926, 2: 1399, 3: 45, 4: 1470, 5: 1233, 6: 1448, 7: 1445, 10: 1133, 11: 1460},
}
SETUP = struct.Struct("<4B4f9B4fBf")
SETUP_FIELDS = (
    "front_wing", "rear_wing", "on_throttle", "off_throttle",
    "front_camber", "rear_camber", "front_toe", "rear_toe",
    "front_suspension", "rear_suspension", "front_anti_roll_bar", "rear_anti_roll_bar",
    "front_ride_height", "rear_ride_height", "brake_pressure", "brake_bias",
    "engine_braking", "rear_left_psi", "rear_right_psi", "front_left_psi",
    "front_right_psi", "ballast", "fuel_load",
)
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
        last, current, s1_ms, s1_min, s2_ms, s2_min = struct.unpack_from("<IIHBHB", data, o)
        distance = struct.unpack_from("<f", data, o + 20)[0]
        return h, {"lap_number": data[o + 33], "lap_time_ms": current, "last_lap_time_ms": last,
                   "distance_m": distance, "sector": data[o + 36],
                   "sector1_ms": s1_min * 60000 + s1_ms, "sector2_ms": s2_min * 60000 + s2_ms,
                   "invalid": bool(data[o + 37]),
                   "pit_status": data[o + 34], "driver_status": data[o + 44], "result_status": data[o + 45]}
    if kind == 3:
        code = data[29:33].decode("ascii", errors="replace")
        return h, {"event": code, "rewind_time": struct.unpack_from("<f", data, 37)[0] if code == "FLBK" else None}
    if kind == 4:
        stride = 60 if fmt == 2026 else 57
        o = 30 + player * stride + (10 if fmt == 2026 else 7)
        name = data[o : o + 32].split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
        return h, {"driver": name}
    if kind == 5:
        values = SETUP.unpack_from(data, HEADER.size + player * SETUP.size)
        if not all(math.isfinite(value) for value in values):
            raise PacketError("Non-finite car setup")
        return h, dict(zip(SETUP_FIELDS, values))
    if kind == 10:
        wear = struct.unpack_from("<4f", data, HEADER.size + player * 46)
        if not all(0 <= value <= 100 for value in wear):
            raise PacketError("Invalid tyre wear")
        return h, {"tyre_wear_pct": [round(value, 2) for value in wear]}
    if kind == 7:
        stride = (sizes[kind] - HEADER.size) // cars
        fuel, = struct.unpack_from("<f", data, HEADER.size + player * stride + 5)
        if not 0 <= fuel <= 1000:
            raise PacketError("Invalid fuel mass")
        return h, {"fuel_remaining_kg": round(fuel, 3)}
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
