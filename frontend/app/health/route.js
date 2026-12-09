import { endpoint } from "../../lib/api";

export const dynamic = "force-dynamic";
export const GET = endpoint("/health", () => Response.json({ status: "ok" }));
