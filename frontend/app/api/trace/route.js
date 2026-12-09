import { canReadLaps, endpoint, unauthorized } from "../../../lib/api";
import { integer, text } from "../../../lib/validation";

export const dynamic = "force-dynamic";
export const GET = endpoint("/api/trace", (request, store) => {
  if (!canReadLaps(request)) return unauthorized();
  const query = new URL(request.url).searchParams;
  const [collector, session, car, lap] = ["collector", "session", "car", "lap"].map(key => query.get(key));
  if (!text(collector) || !text(session) || !/^\d+$/.test(car ?? "") || !/^\d+$/.test(lap ?? "")
      || !integer(Number(car), 0, 23) || !integer(Number(lap), 1, 100)) {
    return Response.json({ error: "Expected collector, session, car and lap" }, { status: 400 });
  }
  const trace = store.trace(collector, session, Number(car), Number(lap));
  return trace ? Response.json({ trace }) : Response.json({ error: "Lap not found" }, { status: 404 });
});
