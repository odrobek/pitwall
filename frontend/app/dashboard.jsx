"use client";

import React, { useEffect, useState } from "react";
import { tracks, sessionTypes } from "../tracks";
import Telemetry, { averageWear, Metric, tyreCorners } from "./telemetry";

const sessionKey = e => `${e.collector_id}/${e.session_uid}/${e.car_index}`;
const time = ms => ms ? `${Math.floor(ms / 60000)}:${((ms % 60000) / 1000).toFixed(3).padStart(6, "0")}` : "—";
const trackName = lap => tracks[lap.track_id] ?? "Unknown track";
const delta = ms => ms == null ? "—" : `${ms < 0 ? "−" : "+"}${(Math.abs(ms) / 1000).toFixed(3)} s`;

async function get(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error("API unavailable");
  return response.json();
}

const setupUnits = {
  on_throttle: "%", off_throttle: "%", brake_bias: "%", brake_pressure: "%",
  fuel_load: " kg", front_camber: "°", rear_camber: "°", front_toe: "°", rear_toe: "°",
};

function CarData({ lap }) {
  if (!lap.setup && !lap.tyre_wear_pct && lap.fuel_remaining_kg == null) return null;
  return <section className="panel car-data">
    <div className="panel-heading"><div><h2>Car condition</h2><p>Lap-end readings</p></div></div>
    {lap.tyre_wear_pct && <>
      <div className="tyres">
        {tyreCorners.map(corner => {
          const wear = corner.value(lap);
          return <div className="tyre" key={corner.index} style={{ "--channel": corner.color }}>
            <span>{corner.label}</span>
            <strong>{wear.toFixed(1)}%</strong>
            <div className="wear-track"><i style={{ width: wear + "%" }} /></div>
          </div>;
        })}
      </div>
      <div className="condition-row"><span>Average wear</span><strong>{averageWear(lap).toFixed(1)}%</strong></div>
    </>}
    {lap.fuel_remaining_kg != null &&
      <div className="condition-row"><span>Fuel remaining</span><strong>{lap.fuel_remaining_kg.toFixed(1)} kg</strong></div>}
    {lap.setup && <details><summary>Car setup</summary><dl>
      {Object.entries(lap.setup).map(([key, value]) => <div key={key}>
        <dt>{key === "fuel_load" ? "Setup fuel load" : key.replace(/_psi$/, "").replaceAll("_", " ")}</dt>
        <dd>{Number(value.toFixed(2))}{key.endsWith("_psi") ? " psi" : setupUnits[key] ?? ""}</dd>
      </div>)}
    </dl></details>}
  </section>;
}

export default function Dashboard({ dashboardName }) {
  const [events, setEvents] = useState([]);
  const [status, setStatus] = useState("Connecting");
  const [session, setSession] = useState("");
  const [lapNumber, setLapNumber] = useState(null);
  const [traces, setTraces] = useState(() => new Map());

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function refresh() {
      try {
        const data = await get("/api/laps", AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]));
        if (controller.signal.aborted) return;
        setEvents(data.laps.filter(e => e.session_uid !== "0"));
        setStatus("Connected");
      } catch (error) {
        if (controller.signal.aborted) return;
        setStatus(error.message);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 2000);
      }
    }
    refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);

  const sessions = new Map();
  for (const event of events) {
    if (!sessions.has(sessionKey(event))) sessions.set(sessionKey(event), event);
  }
  const active = sessions.has(session) ? session : sessions.keys().next().value;
  const laps = events.filter(event => sessionKey(event) === active)
    .sort((a, b) => a.lap.lap_number - b.lap.lap_number);
  const selected = laps.find(event => event.lap.lap_number === lapNumber) ?? laps.at(-1);
  const lap = selected?.lap;
  const best = laps.filter(event => event.lap.valid && event.lap.lap_time_ms > 0)
    .reduce((min, event) => Math.min(min, event.lap.lap_time_ms), Infinity);
  const selectedId = selected?.id;
  const traceUrl = selected && "/api/trace?" + new URLSearchParams({
    collector: selected.collector_id, session: selected.session_uid,
    car: selected.car_index, lap: lap.lap_number,
  });

  const trace = traces.get(selectedId);
  const hasCachedTrace = Boolean(trace && !trace.error);

  useEffect(() => {
    if (!traceUrl || hasCachedTrace) return;
    const controller = new AbortController();
    function saveTrace(result) {
      if (controller.signal.aborted) return;
      setTraces(previous => {
        const next = new Map(previous);
        next.delete(selectedId);
        next.set(selectedId, result);
        if (next.size > 24) next.delete(next.keys().next().value);
        return next;
      });
    }
    get(traceUrl, AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]))
      .then(data => saveTrace({ samples: data.trace }))
      .catch(() => saveTrace({ error: true }));
    return () => controller.abort();
  }, [selectedId, traceUrl, hasCachedTrace]);

  function selectLap(number) {
    setSession(active);
    setLapNumber(number);
  }

  const complete = lap?.lap_time_ms > 0;

  return <>
    <header className="app-header">
      <div className="brand">
        <img className="brand-mark" src="/pitwall-engineer.webp" width="39" height="25" alt="" />
        <h1>{dashboardName}</h1>
      </div>
      <select aria-label="Session" value={active ?? ""} onChange={event => { setSession(event.target.value); setLapNumber(null); }}>
        {!sessions.size && <option value="">No sessions</option>}
        {[...sessions].map(([key, event]) => <option key={key} value={key}>
          {trackName(event.lap)} · {sessionTypes[event.lap.session_type] ?? "Session"} · {event.lap.driver} · {event.session_uid.slice(-6)}
        </option>)}
      </select>
      <span className={status === "Connected" ? "online" : "offline"} role="status">{status}</span>
    </header>
    <main>
      {!lap ? <div className="empty"><h2>No laps yet</h2><p>Drive a lap or replay a capture to see telemetry here.</p></div> : <>
        <section className="session-heading" aria-label="Session details">
          <div>
            <h2>{trackName(lap)}</h2>
            <p>{sessionTypes[lap.session_type] ?? "Session"} · {lap.driver}</p>
          </div>
          <div className="session-best"><span>Best valid lap</span><strong>{Number.isFinite(best) ? time(best) : "—"}</strong></div>
        </section>
        <nav className="lap-picker" aria-label="Laps">
          <span>Laps</span>
          <div>{laps.map(event => {
            const candidate = event.lap;
            const number = candidate.lap_number;
            return <button key={number} aria-pressed={number === lap.lap_number}
              className={candidate.lap_time_ms && candidate.valid && candidate.lap_time_ms === best ? "best-lap" : undefined}
              title={candidate.lap_time_ms ? time(candidate.lap_time_ms) : "In progress"}
              onClick={() => selectLap(number)}>{number}</button>;
          })}</div>
        </nav>
        <div className="workspace">
          <Telemetry key={active} lap={lap} laps={laps} trace={trace} onSelect={selectLap} />
          <aside aria-label="Selected lap">
            <section className="panel lap-detail">
              <div className="panel-heading"><h2>Lap {lap.lap_number}</h2>
                <span className={lap.valid ? "online" : "offline"}>{lap.valid ? (complete ? "Valid" : "In progress") : "Invalid"}</span>
              </div>
              <div className="lap-time">{time(lap.lap_time_ms)}</div>
              <div className="lap-stats">
                <Metric label="Gap to best">{delta(complete && Number.isFinite(best) ? lap.lap_time_ms - best : null)}</Metric>
                <Metric label="Top speed">{lap.top_speed_kph != null ? `${lap.top_speed_kph} km/h` : "—"}</Metric>
              </div>
              <div className="sectors">
                {lap.sectors_ms.map((ms, i) => <Metric key={i} label={`Sector ${i + 1}`}>{time(ms)}</Metric>)}
              </div>
            </section>
            <CarData lap={lap} />
          </aside>
        </div>
      </>}
    </main>
  </>;
}
