import { Histogram, Registry } from "@prometheus-io/client";

function createMetrics() {
  const registry = new Registry();
  const requestDuration = new Histogram({
    name: "pitwall_http_request_duration_seconds",
    help: "Time spent processing a Pitwall API request in seconds",
    labelNames: ["method", "route", "status"],
    buckets: [0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 5],
    registers: [registry],
  });
  return { registry, requestDuration };
}

// Next.js can load route handlers through separate bundles in the same process.
const key = Symbol.for("pitwall.prometheus.metrics");
export const { registry, requestDuration } = globalThis[key] ??= createMetrics();
