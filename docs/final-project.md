# Pitwall final project

## Presentation outline

1. **Problem.** I wanted to review F1 25 lap times, sectors, and driving telemetry on a second screen while the game runs on my Windows PC.
2. **Architecture.** The Python collector receives UDP and writes events to a local SQLite outbox. It sends them over HTTPS to a separate Next.js service. The service owns its SQLite database and exposes lap summaries, traces, and admin statistics. The React dashboard reads the REST API. The Windows PC can keep recording during a service outage.
3. **Demo.** Open the Render dashboard and select a synthetic lap. Show the sector times and speed trace. Use a local gameplay screenshot to show setup and four-corner tire wear if those fields appear in the captured lap. Show a rejected admin request, then a successful request with usage counts. Keep the token out of the recording.
4. **Performance.** Compare the local and deployed benchmarks. On Render, throughput increased with concurrency and p95 rose from 79.9 ms to 555.7 ms.
5. **Postmortem.** A race's final lap could be dropped when a session-history packet was missing. The collector now uses lap-data packets for initial timing and session history when available to reconcile final timing. The outbox retries delivery, and the server stores an event receipt with each update so retried events apply once.

## Report

### Deployment and access controls

The Next.js service runs as a Docker web service on Render. A collector on the Mac received synthetic UDP packets and uploaded lap events to the deployed API. The browser displayed those laps. The actual game and the Windows collector can run on a local network. The collector token protects `POST /api/events`, and a separate admin token protects `GET /api/admin/stats`. The admin endpoint reports counts by method, route, and HTTP status.

Add the deployment URL and screenshots of these results before submission.

- Render deployment marked Live. Include the build or runtime details that show Docker.
- Cloud dashboard showing a selected lap and trace. Caption the screenshot as synthetic demo data.
- Admin statistics showing request counts. Include the unauthenticated status code and redact the token.
- Render's persistent disk mounted at `/data`, plus the same demo lap before and after redeployment.

### Performance under load

ApacheBench tested `GET /api/laps` on the production Next.js build at revision `6db536c`, running on an ARM64 Mac with Node.js 26.9.0. The benchmark and service ran on the same machine over loopback. A separate collector seeded the temporary SQLite database with 30 synthetic laps over UDP. After a 200-request warm-up, each concurrency level sent 2,000 requests with HTTP keep-alive enabled.

| Concurrent requests | Requests per second | p50 (ms) | p95 (ms) | p99 (ms) | Failed requests |
|---:|---:|---:|---:|---:|---:|
| 1 | 3,176 | 0* | 0* | 1 | 0 |
| 10 | 5,249 | 2 | 2 | 3 | 0 |
| 50 | 5,172 | 10 | 11 | 11 | 0 |

*ApacheBench reports whole milliseconds. A displayed zero is a rounded measurement.

Throughput increased by about 65% from concurrency 1 to 10. At concurrency 50, throughput stayed near 5,200 requests per second and p95 rose to 11 ms. This shows how one instance handled concurrent reads of a fixed dataset. Cloud network latency, mixed read and write traffic, and multiple replicas were outside this test.

To reproduce after seeding 30 laps on a local production server:

```bash
ab -q -k -l -n 200 -c 5 http://127.0.0.1:8000/api/laps
for concurrency in 1 10 50; do
  ab -q -k -l -n 2000 -c "$concurrency" http://127.0.0.1:8000/api/laps
done
```

### Deployed API performance

The cloud benchmark sent HTTPS requests to [the Render deployment](https://pitwall-ic08.onrender.com/). Its `GET /api/laps` endpoint returned three laps before the benchmark. The test used curl through the workspace's configured proxy with `--parallel-max` set to 1, 5, and 10. It sent 20 warm-up requests, then 200 measured requests per concurrency level. Latency uses the nearest-rank percentiles of curl's `time_total`. Throughput is the number of HTTP 200 responses divided by the elapsed time for the run.

| Concurrent requests | Requests per second | p50 (ms) | p95 (ms) | p99 (ms) | Non-200 or missing responses |
|---:|---:|---:|---:|---:|---:|
| 1 | 11.89 | 64.7 | 79.9 | 170.0 | 0 |
| 5 | 27.20 | 92.6 | 287.2 | 3,383.6 | 0 |
| 10 | 33.65 | 112.4 | 555.7 | 2,828.1 | 0 |

All 600 measured requests returned HTTP 200. Throughput increased with concurrency, but some requests took several seconds at concurrency 5 and 10. The test measured client-observed latency over the network and proxy. The local test used ApacheBench, loopback, and 30 laps, so the two tests do not isolate the effect of cloud deployment.

### Additional requirements

- **Testing.** All 18 Python tests and the Node.js API integration test passed. They cover packet decoding, final-lap fallback, setup and tire wear, delivery retries, access controls, and flashback corrections.
- **Usefulness.** The dashboard gives the driver a second-screen view of game telemetry. The collector queues laps during a network outage for review after reconnecting.
- **Storage.** Local Docker Compose mounts a named volume for SQLite. The Render deployment now mounts a 1 GB persistent disk at `/data`, where the app container stores `dashboard.sqlite3`. Demo laps remained after a redeploy with the collector stopped.

### Postmortem and assignment feedback

The Windows collector and the lap service could be tested separately because each owns its data. Synthetic UDP provided a repeatable demo, and the live game exposed a missing final-lap case. A future stint-analysis service could consume lap events and track pace and tire wear over time. It would also provide a second consumer for Kafka.

Add one or two sentences of your own feedback about the assignment before submission.
