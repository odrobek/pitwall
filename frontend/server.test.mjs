import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

test("collector delivery, lap and trace reads, auth, and rewind", { timeout: 15000 }, async t => {
  const directory = mkdtempSync(join(tmpdir(), "pitwall-node-"));
  const server = spawn(process.execPath, [fileURLToPath(new URL("./node_modules/next/dist/bin/next", import.meta.url)), "start",
    fileURLToPath(new URL(".", import.meta.url)), "--hostname", "127.0.0.1", "--port", "0"], {
    env: { ...process.env, PITWALL_DATA_DIR: directory, PITWALL_TOKEN: "collector",
      PITWALL_ADMIN_TOKEN: "admin", PITWALL_METRICS_TOKEN: "metrics" },
    stdio: ["ignore", "pipe", "inherit"],
  });
  const closed = once(server, "close");
  t.after(async () => {
    server.kill();
    await closed;
    rmSync(directory, { recursive: true, force: true });
  });
  const lines = createInterface({ input: server.stdout });
  let port;
  for await (const line of lines) {
    const match = /http:\/\/(?:localhost|127\.0\.0\.1):(\d+)/.exec(line);
    if (match) { port = match[1]; break; }
  }
  assert.ok(port, "Next.js server started");
  const url = `http://127.0.0.1:${port}`;
  const event = {
    id: "event", collector_id: "pc", session_uid: "session", car_index: 0, kind: "lap",
    lap: { lap_number: 1, lap_time_ms: 90000, sectors_ms: [30000, 30000, 30000],
      valid: true, driver: "Olek", sample_count: 0, trace: [], tyre_wear_pct: [1, 2, 3, 4],
      fuel_remaining_kg: 12.75 },
  };
  const post = (value, token = "collector") => fetch(url + "/api/events", {
    method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
    body: JSON.stringify(value),
  });
  assert.equal((await post(event, "bad")).status, 401);
  assert.equal((await post({ ...event, lap: { ...event.lap, tyre_wear_pct: [-1] } })).status, 400);
  assert.equal((await post({ ...event, lap: { ...event.lap, fuel_remaining_kg: -1 } })).status, 400);
  assert.deepEqual(await (await post(event)).json(), { id: "event", applied: true });
  assert.deepEqual(await (await post(event)).json(), { id: "event", applied: false });
  const read = path => fetch(url + path);
  const { laps } = await (await read("/api/laps")).json();
  assert.deepEqual(laps[0].lap.tyre_wear_pct, [1, 2, 3, 4]);
  assert.equal(laps[0].lap.fuel_remaining_kg, 12.75);
  assert.equal("trace" in laps[0].lap, false);
  assert.deepEqual(await (await read("/api/trace?collector=pc&session=session&car=0&lap=1")).json(), { trace: [] });
  assert.equal((await fetch(url + "/api/admin/stats")).status, 401);
  assert.equal((await fetch(url + "/api/admin/stats", { headers: { Authorization: "Bearer admin" } })).status, 200);
  assert.equal((await post({ ...event, id: "rewind", kind: "rewind", from_lap: 1 })).status, 200);
  assert.deepEqual(await (await read("/api/laps")).json(), { laps: [] });
  assert.deepEqual(await (await post({ ...event, id: "replacement" })).json(),
    { id: "replacement", applied: true });
  assert.deepEqual(await (await post({ ...event, id: "rewind", kind: "rewind", from_lap: 1 })).json(),
    { id: "rewind", applied: false });
  assert.equal((await (await read("/api/laps")).json()).laps[0].id, "replacement");
  assert.equal((await read("/metrics")).status, 401);
  const readMetrics = token => fetch(url + "/metrics", {
    headers: { Authorization: "Bearer " + token },
  });
  assert.equal((await readMetrics("admin")).status, 401);
  const metrics = await readMetrics("metrics");
  assert.equal(metrics.status, 200);
  assert.match(metrics.headers.get("content-type"), /text\/plain|application\/openmetrics-text/);
  const metricsText = await metrics.text();
  assert.match(metricsText, /pitwall_http_request_duration_seconds_count\{method="GET",route="\/api\/laps",status="200"\} 3\b/);
  assert.match(metricsText, /pitwall_http_request_duration_seconds_count\{method="POST",route="\/api\/events",status="401"\} 1\b/);
  const html = await (await fetch(url)).text();
  assert.doesNotMatch(html, /Dashboard token/);
  const script = html.match(/src="(\/_next\/static\/[^"]+\.js)"/)?.[1];
  assert.ok(script);
  assert.equal((await fetch(url + script)).status, 200);
});
