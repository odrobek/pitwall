import { timingSafeEqual } from "node:crypto";
import { mkdirSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { pathToFileURL } from "node:url";

const maxBody = 1024 * 1024;
const assets = new Map([
  ["/", ["index.html", "text/html; charset=utf-8"]],
  ["/app.js", ["app.js", "text/javascript; charset=utf-8"]],
  ["/style.css", ["style.css", "text/css; charset=utf-8"]],
]);
const routes = new Set([...assets.keys(), "/health", "/api/laps", "/api/trace", "/api/events", "/api/admin/stats"]);
const number = (v, min, max) => typeof v === "number" && v >= min && v <= max;
const integer = (v, min, max) => Number.isInteger(v) && number(v, min, max);
const text = v => typeof v === "string" && v.length > 0 && v.length <= 100;
const object = v => v !== null && typeof v === "object" && !Array.isArray(v);

function validEvent(event) {
  if (!object(event) || ![event.id, event.collector_id, event.session_uid].every(text)
      || !integer(event.car_index, 0, 23)) return false;
  if (event.kind === "rewind") return integer(event.from_lap, 1, 100);
  const lap = event.lap;
  return event.kind === "lap" && object(lap)
    && integer(lap.lap_number, 1, 100) && integer(lap.lap_time_ms, 1, 86400000)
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
    && Array.isArray(lap.trace) && lap.trace.length <= 600
    && lap.trace.every(sample => object(sample)
      && ["distance_m", "speed_kph", "throttle", "brake", "steer", "lap_time_ms"]
        .every(key => number(sample[key], -1e9, 1e9)));
}

export function createDashboard({ directory, token, admin }) {
  if (!token || !admin || token === admin) throw new Error("Set distinct PITWALL_TOKEN and PITWALL_ADMIN_TOKEN");
  mkdirSync(directory, { recursive: true });
  const db = new DatabaseSync(resolve(directory, "dashboard.sqlite3"));
  db.exec(`
    PRAGMA journal_mode=WAL;
    PRAGMA busy_timeout=5000;
    CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS laps (
      collector TEXT, session TEXT, car INTEGER, number INTEGER,
      received REAL, value TEXT, trace TEXT, PRIMARY KEY(collector,session,car,number));
    CREATE TABLE IF NOT EXISTS usage (
      method TEXT, route TEXT, status INTEGER, count INTEGER, PRIMARY KEY(method,route,status));
  `);
  const receipt = db.prepare("INSERT OR IGNORE INTO receipts VALUES (?)");
  const save = db.prepare("INSERT OR REPLACE INTO laps VALUES (?,?,?,?,?,?,?)");
  const rewind = db.prepare("DELETE FROM laps WHERE collector=? AND session=? AND car=? AND number>=?");
  const laps = db.prepare("SELECT value,received FROM laps ORDER BY received DESC LIMIT 200");
  const trace = db.prepare("SELECT trace FROM laps WHERE collector=? AND session=? AND car=? AND number=?");
  const usage = db.prepare("INSERT INTO usage VALUES (?,?,?,1) ON CONFLICT(method,route,status) DO UPDATE SET count=count+1");
  const stats = db.prepare("SELECT method,route,status,count FROM usage ORDER BY method,route,status");

  function ingest(event) {
    db.exec("BEGIN IMMEDIATE");
    try {
      const applied = receipt.run(event.id).changes > 0;
      if (applied) {
        const key = [event.collector_id, event.session_uid, event.car_index];
        if (event.kind === "rewind") rewind.run(...key, event.from_lap);
        else {
          const { trace: samples, ...lap } = event.lap;
          save.run(...key, lap.lap_number, Date.now() / 1000, JSON.stringify({ ...event, lap }), JSON.stringify(samples));
        }
      }
      db.exec("COMMIT");
      return applied;
    } catch (error) {
      db.exec("ROLLBACK");
      throw error;
    }
  }

  const server = createServer({ requestTimeout: 15000, headersTimeout: 10000 }, async (req, res) => {
    let path = "other";
    function reply(status, value, type = "application/json") {
      const body = Buffer.isBuffer(value) ? value : Buffer.from(JSON.stringify(value));
      usage.run(req.method, routes.has(path) ? path : "other", status);
      res.writeHead(status, {
        "Content-Type": type, "Content-Length": body.length, "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'",
      });
      res.end(body);
    }
    function authorized(secret) {
      const actual = Buffer.from(req.headers.authorization ?? "");
      const expected = Buffer.from("Bearer " + secret);
      return actual.length === expected.length && timingSafeEqual(actual, expected);
    }
    try {
      const url = new URL(req.url, "http://localhost");
      path = url.pathname;
      if (req.method === "GET" && assets.has(path)) {
        const [file, type] = assets.get(path);
        return reply(200, readFileSync(new URL("./site/" + file, import.meta.url)), type);
      }
      if (req.method === "GET" && path === "/health") return reply(200, { status: "ok" });
      if (req.method === "GET" && path === "/api/admin/stats") {
        return authorized(admin) ? reply(200, { requests: stats.all() }) : reply(401, { error: "Invalid access token" });
      }
      if (req.method === "GET" && (path === "/api/laps" || path === "/api/trace")) {
        const port = server.address().port;
        const loopback = ["127.0.0.1", "::1", "::ffff:127.0.0.1"].includes(req.socket.remoteAddress);
        const localHost = [`localhost:${port}`, `127.0.0.1:${port}`, `[::1]:${port}`].includes(req.headers.host?.toLowerCase());
        if (!(loopback && localHost) && !authorized(token)) return reply(401, { error: "Invalid access token" });
        if (path === "/api/laps") {
          return reply(200, { laps: laps.all().map(row => ({ ...JSON.parse(row.value), received_at: row.received })) });
        }
        const [collector, session, car, lap] = ["collector", "session", "car", "lap"].map(k => url.searchParams.get(k));
        if (!text(collector) || !text(session) || !/^\d+$/.test(car ?? "") || !/^\d+$/.test(lap ?? "")
            || !integer(Number(car), 0, 23) || !integer(Number(lap), 1, 100)) {
          return reply(400, { error: "Expected collector, session, car and lap" });
        }
        const row = trace.get(collector, session, Number(car), Number(lap));
        return row ? reply(200, { trace: JSON.parse(row.trace) }) : reply(404, { error: "Lap not found" });
      }
      if (req.method === "POST" && path === "/api/events") {
        if (!authorized(token)) return reply(401, { error: "Invalid access token" });
        if (!integer(Number(req.headers["content-length"]), 1, maxBody)) return reply(413, { error: "Event size must be between 1 byte and 1 MiB" });
        if (req.headers["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json") {
          return reply(415, { error: "Expected application/json" });
        }
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        let event;
        try { event = JSON.parse(Buffer.concat(chunks)); } catch { return reply(400, { error: "Invalid JSON" }); }
        if (!validEvent(event)) return reply(400, { error: "Invalid event" });
        return reply(200, { id: event.id, applied: ingest(event) });
      }
      return reply(404, { error: "Not found" });
    } catch (error) {
      console.error(error.message);
      if (!res.headersSent && !res.destroyed) {
        res.writeHead(500, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "Server error" }));
      }
    }
  });
  server.on("close", () => db.close());
  return server;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.PITWALL_PORT ?? 8000);
  const server = createDashboard({
    directory: process.env.PITWALL_DATA_DIR ?? "data/server",
    token: process.env.PITWALL_TOKEN, admin: process.env.PITWALL_ADMIN_TOKEN,
  });
  server.listen(port, process.env.PITWALL_HOST ?? "::", () => {
    console.log(`Pitwall · http://localhost:${server.address().port}`);
  });
  for (const signal of ["SIGINT", "SIGTERM"]) process.once(signal, () => server.close());
}
