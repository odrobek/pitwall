"use client";

import React, { useState } from "react";

const channels = {
  speed: { label: "Speed", color: "#ff6255", value: row => row.speed_kph },
  throttle: { label: "Throttle", color: "#53dfa0", value: row => Math.max(0, Math.min(100, row.throttle * 100)) },
  brake: { label: "Brake", color: "#ff6255", value: row => Math.max(0, Math.min(100, row.brake * 100)) },
  fuel: { label: "Fuel remaining", color: "#65c9ff", value: row => row.fuel_remaining_kg },
};

export const tyreCorners = [
  { index: 2, label: "Front left", color: "#65c9ff" },
  { index: 3, label: "Front right", color: "#c899ff" },
  { index: 0, label: "Rear left", color: "#53dfa0" },
  { index: 1, label: "Rear right", color: "#ffb568" },
].map(corner => ({ ...corner, value: row => row.tyre_wear_pct?.[corner.index] }));

export function averageWear(lap) {
  if (lap.tyre_wear_pct) return lap.tyre_wear_pct.reduce((sum, value) => sum + value, 0) / 4;
}

const averageChannel = { label: "Average", color: "#ffb568", value: averageWear };
const views = [
  ["speed", "Speed"], ["inputs", "Pedals"], ["throttle", "Throttle"], ["brake", "Brake"],
  ["tyres", "Tyre wear"], ["fuel", "Fuel"],
];

const left = 58, right = 872, top = 24, bottom = 274;
const range = (min, max, step) => Array.from({ length: Math.floor((max - min) / step) + 1 }, (_, i) => min + i * step);
const percent = value => `${Math.round(value)}%`;

export function Metric({ label, children }) {
  return <div className="metric"><span>{label}</span><strong>{children}</strong></div>;
}

function TelemetryChart({ rows, series, xDomain, xTicks, yTicks, xLabel, xFormat, selected, onSelect, loading, message }) {
  const [cursor, setCursor] = useState(null);
  const [xMin, xMax] = xDomain;
  const yMin = yTicks[0], yMax = yTicks.at(-1);
  const x = position => left + (position - xMin) / (xMax - xMin) * (right - left);
  const y = value => bottom - (value - yMin) / (yMax - yMin) * (bottom - top);
  const available = rows.filter(row => series.some(channel => Number.isFinite(channel.value(row))));
  const point = available.find(row => row.position === (cursor ?? selected));
  const selectionVisible = selected != null && selected >= xMin && selected <= xMax;

  function pointAt(event) {
    if (!available.length) return;
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix) return;
    const position = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    if (position.x < left || position.x > right || position.y < top || position.y > bottom) {
      return;
    }
    return available.reduce((a, b) =>
      Math.abs(x(a.position) - position.x) <= Math.abs(x(b.position) - position.x) ? a : b);
  }

  function onKeyDown(event) {
    if (event.key === "Enter" && point && onSelect) onSelect(point.position);
    if (!["ArrowLeft", "ArrowRight"].includes(event.key) || !available.length) return;
    event.preventDefault();
    const index = available.indexOf(point);
    const next = Math.min(available.length - 1, Math.max(0, index + (event.key === "ArrowLeft" ? -1 : 1)));
    setCursor(available[next].position);
  }

  return <div aria-busy={loading}>
    {series.length > 1 && <div className="chart-legend">
      {series.map(channel => <span key={channel.label}><i style={{ background: channel.color }} />{channel.label}</span>)}
    </div>}
    <div className="chart-stage">
      <svg className="chart" viewBox="0 0 900 314" tabIndex={available.length ? 0 : undefined}
        aria-label={`${series.map(channel => channel.label).join(", ")} by ${xLabel}. Use arrow keys to inspect samples.`}
        onPointerMove={event => setCursor(pointAt(event)?.position ?? null)}
        onPointerLeave={() => setCursor(null)} onKeyDown={onKeyDown}
        onClick={onSelect ? event => {
          const target = pointAt(event);
          if (target) onSelect(target.position);
        } : undefined}>
        <rect className="plot" x={left} y={top} width={right - left} height={bottom - top} rx="3" />
        {yTicks.map(value => <g key={value}>
          <line x1={left} x2={right} y1={y(value)} y2={y(value)} />
          <text x={left - 11} y={y(value) + 5} textAnchor="end">{value}</text>
        </g>)}
        {xTicks.map(value => <g key={value}>
          <line x1={x(value)} x2={x(value)} y1={top} y2={bottom} />
          <text x={x(value)} y={bottom + 24} textAnchor="middle">{xFormat(value)}</text>
        </g>)}
        {selectionVisible && <line className="selected-lap-line" x1={x(selected)} x2={x(selected)} y1={top} y2={bottom} />}
        {series.map(channel => {
          let previous = null;
          const commands = rows.map(row => {
            const value = channel.value(row);
            if (!Number.isFinite(value)) {
              previous = null;
              return "";
            }
            const connected = previous && (!onSelect || row.position === previous.position + 1);
            previous = row;
            return `${connected ? "L" : "M"} ${x(row.position)} ${y(value)}`;
          }).join(" ");
          return <g key={channel.label} style={{ "--channel": channel.color }}>
            <path className="trace" d={commands} />
            {onSelect && rows.filter(row => Number.isFinite(channel.value(row))).map(row =>
              <circle className="trend-point" key={row.position} cx={x(row.position)} cy={y(channel.value(row))} r="3.2" />)}
          </g>;
        })}
        {point && <g className="cursor">
          <line x1={x(point.position)} x2={x(point.position)} y1={top} y2={bottom} />
          {series.filter(channel => Number.isFinite(channel.value(point))).map(channel =>
            <circle key={channel.label} cx={x(point.position)} cy={y(channel.value(point))} r="5" fill={channel.color} />)}
        </g>}
      </svg>
      {!available.length && <p className="chart-message">{loading ? "Loading trace…" : message}</p>}
    </div>
    {onSelect ? <div className="readout">
      <Metric label="Lap">{point?.position ?? "—"}</Metric>
      {series.map(channel => <Metric key={channel.label} label={channel.label}>
        {point && Number.isFinite(channel.value(point))
          ? `${channel.value(point).toFixed(1)}${channel === channels.fuel ? " kg" : "%"}` : "—"}
      </Metric>)}
    </div> : <div className="readout">
      <Metric label="Distance">{point ? `${Math.round(point.position)} m` : "—"}</Metric>
      <Metric label="Speed">{point ? `${point.speed_kph} km/h` : "—"}</Metric>
      <Metric label="Throttle">{point ? percent(channels.throttle.value(point)) : "—"}</Metric>
      <Metric label="Brake">{point ? percent(channels.brake.value(point)) : "—"}</Metric>
      <Metric label="Gear">{point?.gear ?? "—"}</Metric>
    </div>}
  </div>;
}

export default function Telemetry({ lap, laps, trace, onSelect }) {
  const [view, setView] = useState("speed");
  const [tyre, setTyre] = useState("average");
  const history = view === "tyres" || view === "fuel";
  const series = view === "inputs" ? [channels.throttle, channels.brake]
    : view !== "tyres" ? [channels[view]]
    : tyre === "all" ? tyreCorners : [tyre === "average" ? averageChannel : tyreCorners[Number(tyre)]];
  const rows = history
    ? laps.filter(event => event.lap.lap_time_ms > 0).map(({ lap }) => ({ ...lap, position: lap.lap_number }))
    : (trace?.samples ?? []).filter(row => row.distance_m >= 0)
      .map(row => ({ ...row, position: row.distance_m })).sort((a, b) => a.position - b.position);
  const values = rows.flatMap(row => series.map(channel => channel.value(row))).filter(Number.isFinite);
  const maxValue = Math.max(0, ...values);
  const lastLap = Math.max(2, laps.at(-1)?.lap.lap_number ?? 0);
  const firstLap = Math.min(lastLap - 1, laps[0]?.lap.lap_number ?? 1);
  const distance = Math.max(lap.track_length_m || 0, rows.at(-1)?.position ?? 0, 1);
  const fuelLow = Math.max(0, Math.floor(Math.min(maxValue, ...values) / 5) * 5);
  const fuelHigh = Math.max(fuelLow + 5, Math.ceil(maxValue / 5) * 5);
  const fuelStep = 5 * Math.ceil((fuelHigh - fuelLow) / 25);
  const speedStep = Math.max(50, Math.ceil(maxValue / 200) * 50);
  const yTicks = view === "fuel" ? range(fuelLow, fuelLow + Math.ceil((fuelHigh - fuelLow) / fuelStep) * fuelStep, fuelStep)
    : view === "tyres" ? range(0, Math.max(20, Math.ceil(maxValue / 20) * 20), 5 * Math.max(1, Math.ceil(maxValue / 20)))
    : view === "speed" ? range(0, speedStep * 4, speedStep) : range(0, 100, 25);
  const xDomain = history ? [firstLap, lastLap] : [0, distance];
  const xTicks = history ? range(firstLap, lastLap, Math.max(1, Math.ceil((lastLap - firstLap) / 6)))
    : Array.from({ length: 5 }, (_, i) => i * distance / 4);
  const hasTrace = rows.length >= 2;
  const message = history
    ? view === "fuel" ? "Fuel remaining appears after a lap is recorded with the updated collector." : "No lap-end tyre wear recorded in this session."
    : trace?.error ? "Trace unavailable" : "No trace recorded for this lap.";
  const units = view === "speed" ? "km/h" : view === "fuel" ? "kg" : "%";

  return <section className="panel telemetry">
    <div className="panel-heading">
      <div><h2>{view === "inputs" ? "Pedal inputs" : view === "tyres" ? "Tyre wear" : series[0].label}</h2>
        <p>{units} · {history ? "Lap-end history" : "Lap distance"}</p></div>
      {view === "tyres" && <select aria-label="Tyres to show" value={tyre} onChange={event => setTyre(event.target.value)}>
        <option value="average">Four-tyre average</option>
        <option value="all">All four tyres</option>
        {tyreCorners.map((corner, index) => <option key={corner.index} value={index}>{corner.label}</option>)}
      </select>}
    </div>
    <div className="view-picker" role="group" aria-label="Telemetry view">
      {views.map(([key, label]) => <button key={key} aria-pressed={view === key} onClick={() => setView(key)}>{label}</button>)}
    </div>
    <TelemetryChart key={`${view}/${tyre}/${history ? "session" : lap.lap_number}`}
      rows={history || hasTrace ? rows : []} series={series} xDomain={xDomain} xTicks={xTicks} yTicks={yTicks}
      xLabel={history ? "lap number" : "distance"}
      xFormat={value => history ? `L${value}` : `${(value / 1000).toFixed(value ? 1 : 0)} km`}
      selected={history ? lap.lap_number : undefined} onSelect={history ? onSelect : undefined}
      loading={!history && !trace} message={message} />
  </section>;
}
