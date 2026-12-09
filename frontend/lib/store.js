import { mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";

export function dashboardStore() {
  const key = Symbol.for("pitwall.dashboard.store");
  return globalThis[key] ??= openStore(process.env.PITWALL_DATA_DIR ?? "data/server");
}

function openStore(directory) {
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

  return {
    ingest,
    laps: () => laps.all().map(row => ({ ...JSON.parse(row.value), received_at: row.received })),
    trace: (...key) => {
      const row = trace.get(...key);
      return row ? JSON.parse(row.trace) : null;
    },
    count: (...args) => usage.run(...args),
    stats: () => stats.all(),
  };
}
