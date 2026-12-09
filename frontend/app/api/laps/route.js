import { endpoint } from "../../../lib/api";

export const dynamic = "force-dynamic";
export const GET = endpoint("/api/laps", (_request, store) =>
  Response.json({ laps: store.laps() }));
