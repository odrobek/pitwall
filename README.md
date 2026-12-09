# Pitwall

F1 25 telemetry capture on your Windows game PC, with completed-lap review on your MacBook. Swofty can remain running. This slice runs as a separate process; it does not install a Swofty addon.

The collector saves raw UDP packets and player telemetry locally. It sends lap time, sectors, validity, driver label, track/session IDs, sample count, top speed, and a sampled speed trace to the Mac. The dashboard updates every two seconds. An offline Mac does not stop recording: events remain in a SQLite outbox and retry in order.

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) on both machines. Python 3.11 or later is supported; no third-party runtime packages are needed. From the repository root, install the project with:

```bash
uv sync --locked
```

Use UDP **format 2026** with the F1 25: 2026 Season Pack. Format 2025 is also supported. The collector selects the layout from each packet header; no collector flag is required. The demo defaults to 2026; use `--udp-format 2025` to test the older format.

## 1. Start the Mac dashboard

Choose two different tokens. Use the same `PITWALL_TOKEN` on both computers; keep the admin token on the Mac.

```bash
export PITWALL_TOKEN='replace-with-a-long-random-token'
export PITWALL_ADMIN_TOKEN='replace-with-a-different-random-token'
uv run pitwall-server
```

Open [http://localhost:8000](http://localhost:8000) and enter `PITWALL_TOKEN`. Find the Mac's Wi-Fi IPv4 address in System Settings → Wi-Fi → Details → TCP/IP. The examples below use `192.168.1.20`; replace it with your Mac's address.

The service listens on all interfaces. Allow incoming Python connections if macOS asks. Both devices must be on the same network with client isolation disabled. This initial service uses HTTP and shared tokens on a trusted home network; do not port-forward it to the internet. The page shell is public; lap and trace requests require the token.

## 2. Start the Windows collector

Clone this repository onto the gaming PC. In PowerShell, from its root:

```powershell
$env:PITWALL_TOKEN = 'replace-with-a-long-random-token'
uv run pitwall-collector --server http://192.168.1.20:8000 --driver "Alex"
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

EA's [F1 25 and 2026 Season Pack UDP specifications](https://forums.ea.com/blog/f1-games-game-info-hub-en/ea-sports%E2%84%A2-f1%C2%AE25-2026-season-pack-udp-specification/12187347) defines the packet layouts and telemetry settings used here.

### Coexistence with Swofty and other telemetry tools

Pitwall does not modify Swofty, its files, or its settings. Whether your Swofty setup consumes UDP must be checked on the gaming PC. If no existing tool uses UDP, use the settings above.

If an existing tool listens on `20777`, keep that tool on its port. Send the game's output to Pitwall on `20778` and forward an unchanged copy to that tool:

```powershell
uv run pitwall-collector --server http://192.168.1.20:8000 --driver "Alex" --forward 127.0.0.1:20777
```

Forwarding preserves the original UDP format. Each receiving tool must support the format selected in the game.

`--forward` can be repeated for more destinations. Do not point it back to Pitwall. Stop the collector only after you no longer need forwarded telemetry; forwarding requires it to be running. Do not start two listeners on the same UDP port.

## Try the complete path without F1 25

Run the dashboard and collector on the Mac in two terminals. Use the same token in both terminals. In the collector terminal:

```bash
export PITWALL_TOKEN='replace-with-a-long-random-token'
uv run pitwall-collector --server http://127.0.0.1:8000 --driver "Demo driver" --data-dir data/demo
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
| `data/collector/*.pwr` | Original datagrams, including packet types not decoded by this slice |
| `data/collector/capture.sqlite3` | Matched telemetry frames, lap snapshots, stable collector ID, delivery queue |
| `data/server/dashboard.sqlite3` | Received laps, traces, event receipts, endpoint usage counts |

Keep the collector database when restarting so undelivered laps can retry. Files grow while you drive; this slice does not delete recordings automatically. Back up SQLite files only after stopping the relevant process, or use SQLite's backup API.

For raw replay into a running collector, use a **different collector data directory** from the original capture so the replay has its own identity:

```bash
uv run pitwall-demo --recording data/collector/RECORDING.pwr --speed 10
```

PWR1 format: four bytes `PWR1`, followed by repeated records consisting of a little-endian float64 receive timestamp (Unix seconds), a uint32 datagram length, and the datagram bytes. Normal shutdown flushes the file. A forced process termination can lose the last buffered second; replay reports a truncated final record instead of silently accepting it. Raw packets remain local; only completed-lap events and traces cross the network.

## API and access

| Method / path | Access | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Service availability |
| `GET /api/laps` | `PITWALL_TOKEN` | Latest 200 lap summaries across sessions |
| `GET /api/trace?collector=…&session=…&car=…&lap=…` | `PITWALL_TOKEN` | Selected lap's sampled trace |
| `POST /api/events` | `PITWALL_TOKEN` | Lap updates and flashback corrections |
| `GET /api/admin/stats` | `PITWALL_ADMIN_TOKEN` | Request counts by method, route, HTTP status |

Pass API credentials as `Authorization: Bearer TOKEN`. Do not put tokens in URLs. The dashboard keeps its token in tab-scoped session storage. The collector reads its token from the environment. All normal clients share read/write access in this first slice.

```bash
curl -H "Authorization: Bearer $PITWALL_ADMIN_TOKEN" http://localhost:8000/api/admin/stats
```

Each queued event has an ID. The server applies an event and stores its receipt in one transaction. If its HTTP response is lost, retrying that ID does not add another lap or repeat a flashback correction. Lap identity is collector + session UID + player car + lap number. Updated timing or validity replaces the existing summary. Flashback corrections remove affected laps before replacement laps arrive.

## Containers and checks

The Mac service can also run in Docker. The Windows UDP collector remains a native process beside the game.

```bash
docker compose up --build
```

Set both token environment variables before running Compose. The `pitwall-data` volume preserves server data between container restarts. Do not use `docker compose down -v` if you want to keep laps.

```bash
uv run python -m unittest discover -s tests -v
node --check pitwall/static/app.js
```

The suite covers wire decoding, player index, minute-based sector timing, invalid and final laps, exact-frame joins, duplicate/out-of-order packets, queue persistence, flashbacks, HTTP validation, access control, request stats, and retry receipts. Live HTTP tests need permission to bind loopback sockets and explicitly skip if the host blocks that operation. Socket-free HTTP handler tests still run. CI runs the Python suite on Windows, macOS, and Linux.

## Current scope

- Player car only; UDP formats 2025 and 2026 / packet version 1. Other formats are recorded raw but are not decoded.
- Lap timing comes from session history, including the final lap. UDP loss can delay an update until the next history packet. If every completed-history update is lost before exiting, that lap cannot be reconstructed by this slice.
- Telemetry is joined by exact overall frame ID. Missing pairs reduce the captured sample count. Uploaded traces retain at most 600 points; full matched samples and all received raw packets remain on the PC.
- Explicit flashbacks and a backward lap-packet session clock trigger corrections. Detection requires the collector to be running. Replay uses a separate data directory.
- `--driver` labels captures; profile management, comparisons, coaching, an in-game addon, Kafka, and cloud deployment are later work.
- The native Windows/game/Swofty setup and two-device Wi-Fi path still need a real driving session. Synthetic tests do not establish compatibility with a particular mod configuration.

See [docs/architecture.md](docs/architecture.md) for service boundaries and the next acceptance check.

## Repair duplicate session-zero laps

F1 25 can repeat its lap history with session UID `0` when leaving a session. The collector now ignores these packets. Older captures can have a duplicate unknown session with zero samples; the real session retains its telemetry.

Stop the Windows collector and back up `data/collector` first. With the updated code, reprocess the original recording against the same collector database:

```powershell
uv run python -m pitwall.repair data/collector/20261209T004537.496066Z.pwr --driver "Olek"
```

Restart the collector with its normal command to deliver the queued correction. The repair keeps the collector identity and removes only its session-zero summaries. It does not delete the raw recording. Do not run the repair while the collector is recording.
