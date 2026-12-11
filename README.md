# Pitwall

Pitwall records F1 25 telemetry on a Windows game PC and displays lap data in a browser. A Python collector sends lap events to a Next.js API. Each process owns a SQLite database. The API and dashboard run locally or in a Docker container on Render.

The dashboard shows lap and sector times, speed, throttle, brake, fuel remaining, and tyre wear. The collector stores events during a network outage and retries delivery.

- [Architecture](docs/architecture.md)

The collector saves player telemetry locally. Add `--record-raw` to save all incoming UDP packets for debugging. It sends lap time, sectors, validity, driver label, track/session IDs, sample count, top speed, and a sampled speed trace to the API. The dashboard updates every two seconds. An unavailable API does not stop recording: events remain in a SQLite outbox and retry in order.

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) for the Windows collector. It requires Python 3.11 or later. From the repository root on Windows, run:

```bash
uv sync --locked
```

Use UDP **format 2026** with the F1 25: 2026 Season Pack. Format 2025 is also supported. The collector selects the layout from each packet header; no collector flag is required. The demo defaults to 2026; use `--udp-format 2025` to test the older format.

## 1. Start the Mac dashboard

Install Node.js 24 or later. The Mac app uses Next.js.

Copy `.env.example` to `.env` on the Mac and set the collector and admin tokens. On Windows, create a `.env` containing the same `PITWALL_TOKEN`.

```bash
npm --prefix frontend ci
npm run build
npm run start
```

Open [http://localhost:8000](http://localhost:8000). Find the Mac's Wi-Fi IPv4 address in System Settings → Wi-Fi → Details → TCP/IP. The examples below use `192.168.1.20`. Replace it with the API host address.

## 2. Start the Windows collector

Clone this repository onto the gaming PC. In PowerShell, from its root:

```powershell
uv run --env-file .env pitwall-collector --server http://192.168.1.20:8000 --driver "Driver"
```

The default UDP listener is `127.0.0.1:20778`. Keep this terminal open alongside Swofty and F1 25. Use Ctrl+C to stop. Start it from the same directory each time so it reuses `data/collector` and its persistent collector identity.

## 3. Configure F1 25

In Settings → UDP Telemetry Settings:

| Setting | Value |
| --- | --- |
| UDP telemetry | On |
| UDP broadcast mode | Off |
| UDP IP address | `127.0.0.1` |
| UDP port | `20778` |
| UDP send rate | `20 Hz` initially; `60 Hz` also supported |
| UDP format | `2026` (2026 Season Pack), or `2025` |

Complete a practice lap. The collector should log `Queued lap` and then `Delivered event`. The dashboard should show its time and sectors. A lap captured after recording started partway through it has a partial trace. Earlier laps recovered from session history can have no telemetry samples.

EA's [F1 25 and 2026 Season Pack UDP specifications](https://forums.ea.com/blog/f1-games-game-info-hub-en/ea-sports%E2%84%A2-f1%C2%AE25-2026-season-pack-udp-specification/12187347) define the packet layouts and telemetry settings used here.

### Coexistence with Swofty and other telemetry tools

Pitwall does not modify Swofty, its files, or its settings. Check whether the installed Swofty configuration consumes UDP. If no existing tool uses UDP, use the settings above.

If an existing tool listens on `20777`, keep that tool on its port. Send the game's output to Pitwall on `20778` and forward an unchanged copy to that tool:

```powershell
uv run --env-file .env pitwall-collector --server http://192.168.1.20:8000 --driver "Driver" --forward 127.0.0.1:20777
```

Forwarding preserves the original UDP format. Each receiving tool must support the format selected in the game.

`--forward` can be repeated for more destinations. Do not point it back to Pitwall. Stop the collector after forwarded telemetry is no longer needed; forwarding requires it to be running. Do not start two listeners on the same UDP port.

## Try the complete path without F1 25

For the demo, start the dashboard and run the Python collector in a separate terminal. Install uv on the demo machine. The collector reads its upload token from the root `.env`.

```bash
uv run --env-file .env pitwall-collector --server http://127.0.0.1:8000 --driver "Demo driver" --data-dir data/demo
```

In a third terminal:

```bash
uv run pitwall-demo
```

This sends actual UDP datagrams for three synthetic Silverstone practice laps. Lap 2 is invalid. Each simulated lap takes about two seconds. Select a lap in the browser to inspect its speed trace. The demo uses a new session UID on each run.

To check recovery: stop the dashboard, run the demo again, confirm queued events in the collector log, then restart the dashboard. Queued laps should arrive once, and both earlier and new sessions should remain available.

## Local files and replay

| Location | Contents |
| --- | --- |
| `data/collector/*.pwr` | Optional raw recordings (`--record-raw`), including packet types not decoded by the collector |
| `data/collector/capture.sqlite3` | Matched telemetry frames, lap snapshots, stable collector ID, delivery queue |
| `data/server/dashboard.sqlite3` | Received laps, traces, event receipts, endpoint usage counts |

Keep the collector database when restarting so undelivered laps can retry. Files grow while you drive; recordings are not deleted automatically. Back up SQLite files only after stopping the relevant process, or use SQLite's backup API.

For raw replay into a running collector, use a **different collector data directory** from the original capture so the replay has its own identity:

```bash
uv run pitwall-demo --recording data/collector/RECORDING.pwr --speed 10
```

PWR1 format: four bytes `PWR1`, followed by repeated records consisting of a little-endian float64 receive timestamp (Unix seconds), a uint32 datagram length, and the datagram bytes. Normal shutdown flushes the file. A forced process termination can lose the last buffered second; replay reports a truncated final record instead of silently accepting it. Raw packets remain local; only completed-lap events and traces cross the network.

## API and access

The dashboard can plot speed, throttle, brake, or both pedals by distance. Tyre wear (each corner, all four, or their average) and fuel remaining are shown across completed laps. Fuel remaining requires a new capture with the updated collector and comes from the latest car-status sample for each lap. The setup's fuel load is shown separately.

| Method / path | Access | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Service availability |
| `GET /api/laps` | Public | Latest 200 lap summaries across sessions |
| `GET /api/trace?collector=…&session=…&car=…&lap=…` | Public | Selected lap's sampled trace |
| `POST /api/events` | `PITWALL_TOKEN` | Lap updates and flashback corrections |
| `GET /api/admin/stats` | `PITWALL_ADMIN_TOKEN` | Request counts by method, route, HTTP status |
| `GET /metrics` | `PITWALL_METRICS_TOKEN` | Prometheus request counts and duration histogram |

Pass API credentials as `Authorization: Bearer TOKEN`. Do not put tokens in URLs. Lap summaries and traces are available to anyone who can reach the server. The services read their tokens from the environment.

```bash
curl -H "Authorization: Bearer $PITWALL_ADMIN_TOKEN" http://localhost:8000/api/admin/stats
```

Each queued event has an ID. The server applies an event and stores its receipt in one transaction. If its HTTP response is lost, retrying that ID does not add another lap or repeat a flashback correction. Lap identity is collector + session UID + player car + lap number. Updated timing or validity replaces the existing summary. Flashback corrections remove affected laps before replacement laps arrive.

## Containers and checks

The Mac service can also run in Docker. The Windows UDP collector remains a native process beside the game.

```bash
docker compose up --build
```

Compose reads the collector and admin tokens from the root `.env` file. The `pitwall-data` volume preserves server data between container restarts. Do not use `docker compose down -v` when stored laps must be retained.

```bash
uv run python -m unittest discover -s tests -v
npm test
```

Python tests cover packet decoding, lap processing, replay, and the collector's delivery queue. Node tests cover the dashboard API, including authentication, duplicate delivery, rewind corrections, and static files.

## Monitor the Render deployment

Set `PITWALL_METRICS_TOKEN` to a dedicated random token in the Render service's environment and deploy the version with `/metrics`. The Prometheus config targets the Pitwall class deployment. For another deployment, change the hostname in `monitoring/prometheus.yml`.

From the repo root on a Mac with Docker running, enter the same token to start the scraper:

```zsh
read -rs 'PITWALL_METRICS_TOKEN?Render metrics token: '
echo
PITWALL_METRICS_TOKEN="$PITWALL_METRICS_TOKEN" docker compose -f compose.monitoring.yaml up -d
unset PITWALL_METRICS_TOKEN
```

Open [Prometheus targets](http://localhost:9090/targets) and confirm the `pitwall` target is **UP**. After generating traffic, open [the Prometheus query page](http://localhost:9090/query) to graph requests per second and estimated server-side p95 in milliseconds:

```promql
sum by (route, status) (rate(pitwall_http_request_duration_seconds_count{route!="/metrics"}[1m]))
```

```promql
1000 * histogram_quantile(0.95, sum by (le) (rate(pitwall_http_request_duration_seconds_bucket{route="/api/laps",status="200"}[1m])))
```

Allow at least two scrapes before querying a rate. Server-side duration covers the API handler and its usage write. The cloud load test measures the request from the client, including network time.

## Current scope

- Player car only; UDP formats 2025 and 2026 / packet version 1. Other formats can be captured with `--record-raw`.
- Session history supplies completed-lap timing. A finished-status lap packet provides a final-lap fallback when history is missing. Later history can update the result. UDP packet loss can still leave incomplete data.
- Telemetry is joined by exact overall frame ID. Missing pairs reduce the captured sample count. Uploaded traces retain at most 600 points; full matched samples remain on the PC.
- Explicit flashbacks and a backward lap-packet session clock trigger corrections. Detection requires the collector to be running. Replay uses a separate data directory.
- `--driver` labels captures; profile management, comparisons, coaching, an in-game addon, and Kafka are not implemented.
- A five-lap Imola race was captured from the Windows game and reviewed through the Mac API. Automated tests use synthetic packets; compatibility with other mod configurations requires a separate check.

See [docs/architecture.md](docs/architecture.md) for service boundaries and the driving acceptance procedure.

## Dashboard development

The Next.js pages and API routes are in `frontend/app/`. Start the Mac app with live editing:

```bash
npm --prefix frontend ci
npm run dev
```

Open [http://localhost:8000](http://localhost:8000). The dashboard and API share port 8000 in development and production. For production, run `npm run build` before `npm run start`. Run `npm test` after building to test the production app.

To customize the browser title, copy `frontend/.env.example` to `frontend/.env.local` and set `NEXT_PUBLIC_DASHBOARD_NAME`. Restart development or rebuild production after changing it. Both API tokens belong in the root `.env`. Values with the `NEXT_PUBLIC_` prefix are public.

## API examples

Read captured laps:

```bash
curl http://localhost:8000/api/laps
```

Use the returned `collector_id`, `session_uid`, `car_index`, and lap number to request a trace:

```bash
curl 'http://localhost:8000/api/trace?collector=COLLECTOR_ID&session=SESSION_UID&car=0&lap=1'
```

A read returns HTTP 200. Invalid trace parameters return 400; an absent lap returns 404. Protected endpoints return 401 for a missing or incorrect token. `pitwall-demo` and the collector provide a complete write example: the demo emits UDP, and the collector posts lap events to `/api/events`. An accepted write returns the event ID and an `applied` flag; retrying the same event returns `applied: false`.
