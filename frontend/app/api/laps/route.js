import { canReadLaps, endpoint, unauthorized } from "../../../lib/api";

export const dynamic = "force-dynamic";
export const GET = endpoint("/api/laps", (request, store) =>
  canReadLaps(request) ? Response.json({ laps: store.laps() }) : unauthorized());
