const number = (v, min, max) => typeof v === "number" && v >= min && v <= max;
export const integer = (v, min, max) => Number.isInteger(v) && number(v, min, max);
export const text = v => typeof v === "string" && v.length > 0 && v.length <= 100;
const object = v => v !== null && typeof v === "object" && !Array.isArray(v);

export function validEvent(event) {
  if (!object(event) || ![event.id, event.collector_id, event.session_uid].every(text)
      || !integer(event.car_index, 0, 23)) return false;
  if (event.kind === "rewind") return integer(event.from_lap, 1, 100);
  const lap = event.lap;
  return event.kind === "lap" && object(lap)
    && integer(lap.lap_number, 1, 100) && integer(lap.lap_time_ms, 0, 86400000)
    && Array.isArray(lap.sectors_ms) && lap.sectors_ms.length === 3
    && lap.sectors_ms.every(v => integer(v, 0, 86400000))
    && typeof lap.valid === "boolean" && typeof lap.driver === "string" && lap.driver.length <= 100
    && integer(lap.sample_count, 0, 10000000)
    && (lap.top_speed_kph == null || integer(lap.top_speed_kph, 0, 65535))
    && [["track_id", -1, 127], ["session_type", 0, 255], ["track_length_m", 0, 65535]]
      .every(([key, min, max]) => !(key in lap) || integer(lap[key], min, max))
    && (!("setup" in lap) || (object(lap.setup) && Object.keys(lap.setup).length <= 23
      && Object.values(lap.setup).every(v => number(v, -1e6, 1e6))))
    && (!("tyre_wear_pct" in lap) || (Array.isArray(lap.tyre_wear_pct) && lap.tyre_wear_pct.length === 4
      && lap.tyre_wear_pct.every(v => number(v, 0, 100))))
    && (!("fuel_remaining_kg" in lap) || number(lap.fuel_remaining_kg, 0, 1000))
    && Array.isArray(lap.trace) && lap.trace.length <= 600
    && lap.trace.every(sample => object(sample)
      && ["distance_m", "speed_kph", "throttle", "brake", "steer", "lap_time_ms"]
        .every(key => number(sample[key], -1e9, 1e9)));
}

