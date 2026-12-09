import { authorized, endpoint, unauthorized } from "../../../lib/api";
import { integer, validEvent } from "../../../lib/validation";

const maxBody = 1024 * 1024;

export const POST = endpoint("/api/events", async (request, store) => {
  if (!authorized(request)) return unauthorized();
  const tooLarge = () => Response.json({ error: "Event size must be between 1 byte and 1 MiB" }, { status: 413 });
  if (!integer(Number(request.headers.get("content-length")), 1, maxBody)) return tooLarge();
  if (request.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
    return Response.json({ error: "Expected application/json" }, { status: 415 });
  }
  const chunks = [];
  let size = 0;
  let event;
  try {
    for await (const chunk of request.body) {
      size += chunk.length;
      if (size > maxBody) return tooLarge();
      chunks.push(chunk);
    }
    event = JSON.parse(Buffer.concat(chunks));
  } catch {
    return Response.json({ error: "Invalid JSON" }, { status: 400 });
  }
  if (!validEvent(event)) return Response.json({ error: "Invalid event" }, { status: 400 });
  return Response.json({ id: event.id, applied: store.ingest(event) });
});
