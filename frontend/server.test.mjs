import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { once } from "node:events";
import { test } from "node:test";
import { createDashboard } from "./server.mjs";

test("collector delivery, lap and trace reads, auth, and rewind", async t => {
  const directory = mkdtempSync(join(tmpdir(), "pitwall-node-"));
  const server = createDashboard({ directory, token: "collector", admin: "admin" });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(async () => {
    await new Promise(resolve => server.close(resolve));
    rmSync(directory, { recursive: true, force: true });
  });
  const url = `http://127.0.0.1:${server.address().port}`;
  const event = {
    id: "event", collector_id: "pc", session_uid: "session", car_index: 0, kind: "lap",
    lap: { lap_number: 1, lap_time_ms: 90000, sectors_ms: [30000, 30000, 30000],
      valid: true, driver: "Olek", sample_count: 0, trace: [], tyre_wear_pct: [1, 2, 3, 4] },
  };
  const post = (value, token = "collector") => fetch(url + "/api/events", {
    method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + token },
    body: JSON.stringify(value),
  });
  assert.equal((await post(event, "bad")).status, 401);
  assert.equal((await post({ ...event, lap: { ...event.lap, tyre_wear_pct: [-1] } })).status, 400);
  assert.deepEqual(await (await post(event)).json(), { id: "event", applied: true });
  assert.deepEqual(await (await post(event)).json(), { id: "event", applied: false });
  const { laps } = await (await fetch(url + "/api/laps")).json();
  assert.deepEqual(laps[0].lap.tyre_wear_pct, [1, 2, 3, 4]);
  assert.equal("trace" in laps[0].lap, false);
  assert.deepEqual(await (await fetch(url + "/api/trace?collector=pc&session=session&car=0&lap=1")).json(), { trace: [] });
  assert.equal((await fetch(url + "/api/admin/stats")).status, 401);
  assert.equal((await fetch(url + "/api/admin/stats", { headers: { Authorization: "Bearer admin" } })).status, 200);
  assert.equal((await post({ ...event, id: "rewind", kind: "rewind", from_lap: 1 })).status, 200);
  assert.deepEqual(await (await fetch(url + "/api/laps")).json(), { laps: [] });
  assert.deepEqual(await (await post({ ...event, id: "replacement" })).json(),
    { id: "replacement", applied: true });
  assert.deepEqual(await (await post({ ...event, id: "rewind", kind: "rewind", from_lap: 1 })).json(),
    { id: "rewind", applied: false });
  assert.equal((await (await fetch(url + "/api/laps")).json()).laps[0].id, "replacement");
  assert.match(await (await fetch(url)).text(), /id="root"/);
  for (const path of ["/app.js", "/style.css"]) {
    assert.equal((await fetch(url + path)).status, 200);
  }
});
