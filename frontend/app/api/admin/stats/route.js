import { authorized, endpoint, unauthorized } from "../../../../lib/api";

export const dynamic = "force-dynamic";
export const GET = endpoint("/api/admin/stats", (request, store) =>
  authorized(request, true) ? Response.json({ requests: store.stats() }) : unauthorized());
