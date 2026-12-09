# First slice

## Runtime path

F1 25 sends UDP to `127.0.0.1:20778` on Windows. The native collector records the datagram before decoding it, optionally forwards it to another UDP consumer, and joins lap-data and car-telemetry packets by session, player index, and overall frame ID. This prevents an old speed reading from being paired with a newer lap position.

Session-history packets supply completed-lap timing. Each nonzero lap time becomes a summary; zero-time partial laps are excluded. A SQLite transaction stores the current snapshot and appends its HTTP event to the outbox. A separate delivery thread drains the queue in sequence. Recording and parsing continue during network failures. The retry delay grows from one to thirty seconds.

The Mac service receives each event over HTTP. It stores the event receipt and lap change together. Repeated event IDs are acknowledged without applying them twice. The browser polls lightweight summaries and fetches a trace only when a lap is selected. This avoids uploading continuous live telemetry to the Mac and avoids resending every trace on each browser refresh.

## Service boundaries

| Component | Owns | Interface |
| --- | --- | --- |
| Windows collector | Raw files, matched samples, collector identity, delivery outbox | Game UDP input; HTTP event producer |
| Mac lap service | Lap summaries, sampled traces, event receipts, API usage | Authenticated REST endpoints |
| Browser dashboard | Selected session/lap, tab-local access token | Summary polling and selected trace reads |

The two processes use separate databases. Python's standard library supplies UDP, HTTP, SQLite, and the CLI. The package is shared for this slice, but the services deploy and run independently. The collector is not containerized because it runs beside the Windows game and other local telemetry consumers. Docker packages the Mac service.

## Flashbacks

An `FLBK` event gives the target session timestamp. The collector removes samples after that time, finds the target lap from its retained samples, and queues a correction deleting that lap and later laps from the Mac. It rejects packets from before the correction's overall frame ID. New session-history packets repopulate completed laps on the current timeline. A backward lap-packet session clock provides a fallback if the event itself was lost.

Corrections and lap updates use the same ordered outbox. This preserves their order during an outage. A duplicate correction cannot delete newer laps because the server keeps its event receipt. Raw recordings retain both timelines for diagnosis.

## Course requirements

This slice provides two service processes, multiple REST endpoints, a consuming browser client, token-based access, endpoint usage statistics with a separate admin token, persistent storage, and a container definition for the Mac service. Cloud deployment and any remaining final-project requirements must be checked against the assignment before submission. This slice does not claim to complete the whole course project.

## Driving acceptance check

1. Start the Mac service and Windows collector. Confirm `GET /health` from the PC reaches the Mac.
2. Start Swofty and the game. If another tool consumes UDP, set up forwarding and confirm it still receives data.
3. Drive a complete practice lap on format 2026. Compare its time, three sectors, and validity against the game.
4. Confirm the selected trace covers the captured part of the lap and uses the correct units.
5. Make an invalid lap. Confirm it appears and does not become the best valid lap.
6. Disconnect the Mac or stop its service. Complete another lap. Confirm the collector keeps recording and reports queued events.
7. Restore the service. Confirm the queued lap arrives once. Restart both processes and confirm stored laps remain.
8. Use a flashback across a lap boundary. Confirm the abandoned lap disappears and its replacement arrives after completion.
9. Finish a short race. Confirm the final lap appears without requiring another start/finish crossing.

Record an actual UDP capture before extending the parser or adding more services. It will provide real fixtures for later changes.

## UDP layouts

The header selects format 2025 (22 cars) or 2026 (24 cars). For 2026, session packets are 926 bytes, lap packets 1399 bytes, and car telemetry packets 1448 bytes with a 59-byte car stride. Event and session-history layouts are unchanged. Packet 16 (additional 2026 telemetry) is recorded raw; active aero and overtake fields are not decoded in this slice. Source: [EA telemetry structures](https://forums.ea.com/blog/f1-games-game-info-hub-en/ea-sports%E2%84%A2-f1%C2%AE25-2026-season-pack-udp-specification/12187347).
