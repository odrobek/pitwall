import { endpoint, matchesToken, unauthorized } from "../../lib/api";
import { registry } from "../../lib/metrics";

export const dynamic = "force-dynamic";

export const GET = endpoint("/metrics", async request => {
  if (!matchesToken(request, process.env.PITWALL_METRICS_TOKEN)) return unauthorized();
  return new Response(await registry.metrics(), {
    headers: { "Content-Type": registry.contentType },
  });
});
