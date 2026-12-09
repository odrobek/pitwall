import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { tracks, sessionTypes } from "./tracks";
import "./style.css";

const dashboardName = import.meta.env.VITE_DASHBOARD_NAME || "Pitwall";
document.title = dashboardName;

const sessionKey = e => `${e.collector_id}/${e.session_uid}/${e.car_index}`;
const time = ms => ms ? `${Math.floor(ms / 60000)}:${((ms % 60000) / 1000).toFixed(3).padStart(6, "0")}` : "—";
const trackName = lap => tracks[lap.track_id] ?? "Unknown track";
const delta = ms => ms == null ? "—" : `${ms < 0 ? "−" : "+"}${(Math.abs(ms) / 1000).toFixed(3)} s`;

async function get(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(response.status === 401 ? "Open Pitwall on localhost" : "API unavailable");
  return response.json();
}

function Metric({ label, children }) {
  return <div className="metric"><span>{label}</span><strong>{children}</strong></div>;
}

function SpeedTrace({ lapId, samples = [], length, loading, error }) {
  const [cursor, setCursor] = useState(null);
  const distance = cursor?.lapId === lapId ? cursor.distance : null;
  const points = samples.filter(p => p.distance_m >= 0).sort((a, b) => a.distance_m - b.distance_m);
  const hasTrace = points.length >= 2;
  const maxDistance = Math.max(length ?? 0, points.at(-1)?.distance_m ?? 0, 1);
  const maxSpeed = Math.ceil(Math.max(hasTrace ? 100 : 300, ...points.map(p => p.speed_kph)) / 100) * 100;
  const x = meters => 54 + meters / maxDistance * 822;
  const y = speed => 300 - speed / maxSpeed * 277;
  const point = !hasTrace || distance == null ? null : points.reduce((a, b) =>
    Math.abs(a.distance_m - distance) <= Math.abs(b.distance_m - distance) ? a : b);
  const line = points.map(p => `${x(p.distance_m)},${y(p.speed_kph)}`).join(" ");
  return <div aria-busy={loading}>
    <div className="chart-stage">
    <svg className="chart" viewBox="0 0 900 335" aria-label="Speed by lap progress"
      onPointerMove={event => {
        const cursor = new DOMPoint(event.clientX, event.clientY);
        const position = cursor.matrixTransform(event.currentTarget.getScreenCTM().inverse());
        if (hasTrace) setCursor({ lapId, distance: (position.x - 54) / 822 * maxDistance });
      }} onPointerLeave={() => setCursor(null)}>
      {Array.from({ length: 5 }, (_, i) => {
        const value = maxSpeed * i / 4;
        return <g key={i}><line x1="54" x2="876" y1={y(value)} y2={y(value)} />
          <text x="45" y={y(value) + 4} textAnchor="end">{loading ? "" : value}</text></g>;
      })}
      {Array.from({ length: 5 }, (_, i) => {
        const value = maxDistance * i / 4;
        return <g key={i}><line x1={x(value)} x2={x(value)} y1="23" y2="300" />
          <text x={x(value)} y="321" textAnchor="middle">{loading ? "" : `${i * 25}%`}</text></g>;
      })}
      {hasTrace && <><polygon className="trace-fill" points={`${x(points[0].distance_m)},300 ${line} ${x(points.at(-1).distance_m)},300`} />
      <polyline className="trace" points={line} /></>}
      {point && <g className="cursor"><line x1={x(point.distance_m)} x2={x(point.distance_m)} y1="23" y2="300" />
        <circle cx={x(point.distance_m)} cy={y(point.speed_kph)} r="4" /></g>}
    </svg>
    {loading && <div className="chart-skeleton" aria-hidden="true" />}
    {!loading && !hasTrace && <p className="chart-message">{error ? "Trace unavailable" : "No speed data"}</p>}
    </div>
    <div className="readout">
      <Metric label="Distance">{point ? `${Math.round(point.distance_m)} m` : loading ? <span className="skeleton" /> : "—"}</Metric>
      <Metric label="Speed">{point ? `${point.speed_kph} km/h` : loading ? <span className="skeleton" /> : "—"}</Metric>
      <Metric label="Throttle">{point ? `${Math.round(point.throttle * 100)}%` : loading ? <span className="skeleton" /> : "—"}</Metric>
      <Metric label="Brake">{point ? `${Math.round(point.brake * 100)}%` : loading ? <span className="skeleton" /> : "—"}</Metric>
      <Metric label="Gear">{point?.gear ?? (loading ? <span className="skeleton" /> : "—")}</Metric>
    </div>
  </div>;
}

const setupUnits = {
  on_throttle: "%", off_throttle: "%", brake_bias: "%", brake_pressure: "%",
  fuel_load: " kg", front_camber: "°", rear_camber: "°", front_toe: "°", rear_toe: "°",
};

function CarData({ lap }) {
  if (!lap.setup && !lap.tyre_wear_pct) return null;
  const corners = ["Rear left", "Rear right", "Front left", "Front right"];
  return <section className="panel car-data">
    {lap.tyre_wear_pct && <>
      <h2>Tyre wear</h2>
      <div className="tyres">{lap.tyre_wear_pct.map((wear, i) =>
        <Metric key={corners[i]} label={corners[i]}>{wear.toFixed(1)}%</Metric>)}</div>
    </>}
    {lap.setup && <details><summary>Car setup</summary><dl>
      {Object.entries(lap.setup).map(([key, value]) => <div key={key}>
        <dt>{key.replace(/_psi$/, "").replaceAll("_", " ")}</dt>
        <dd>{Number(value.toFixed(2))}{key.endsWith("_psi") ? " psi" : setupUnits[key] ?? ""}</dd>
      </div>)}
    </dl></details>}
  </section>;
}

function App() {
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
        if (!controller.signal.aborted) setStatus(error.message);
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
  const best = laps.filter(event => event.lap.valid)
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

  return <>
    <header>
      <h1>{dashboardName}</h1>
      <select aria-label="Session" value={active ?? ""} onChange={event => { setSession(event.target.value); setLapNumber(null); }}>
        {!sessions.size && <option value="">No sessions</option>}
        {[...sessions].map(([key, event]) => <option key={key} value={key}>
          {trackName(event.lap)} · {sessionTypes[event.lap.session_type] ?? "Session"} · {event.lap.driver} · {event.session_uid.slice(-6)}
        </option>)}
      </select>
      <span className={status === "Connected" ? "online" : "offline"} role="status">{status}</span>
    </header>
    <main>
      {!lap ? <p className="empty">No completed laps</p> : <>
        <nav className="lap-picker" aria-label="Laps">
          <span>Laps</span>
          <div>{laps.map(event => {
            const number = event.lap.lap_number;
            return <button key={number} aria-pressed={number === lap.lap_number} title={time(event.lap.lap_time_ms)}
              onClick={() => { setSession(active); setLapNumber(number); }}>{number}</button>;
          })}</div>
        </nav>
        <div className="workspace">
          <section className="panel speed">
            <div className="bar"><h2>Speed trace</h2><span>km/h · Lap %</span></div>
            <SpeedTrace lapId={selectedId} length={lap.track_length_m}
              loading={!trace} error={trace?.error} samples={trace?.samples} />
          </section>
          <aside>
            <section className="panel">
              <div className="bar"><h2>Lap {lap.lap_number}</h2><span className={lap.valid ? "online" : "offline"}>{lap.valid ? "Valid" : "Invalid"}</span></div>
              <div className="lap-time">{time(lap.lap_time_ms)}</div>
              <div className="lap-stats">
                <Metric label="Gap to best">{delta(Number.isFinite(best) ? lap.lap_time_ms - best : null)}</Metric>
                <Metric label="Top speed">{lap.top_speed_kph != null ? `${lap.top_speed_kph} km/h` : "—"}</Metric>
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

createRoot(document.getElementById("root")).render(<App />);
