import { timingSafeEqual } from "node:crypto";
import { dashboardStore } from "./store";

export function authorized(request, admin = false) {
  const secret = admin ? process.env.PITWALL_ADMIN_TOKEN : process.env.PITWALL_TOKEN;
  return matchesToken(request, secret);
}

function matchesToken(request, secret) {
  const actual = Buffer.from(request.headers.get("authorization") ?? "");
  const expected = Buffer.from("Bearer " + secret);
  return Boolean(secret) && actual.length === expected.length && timingSafeEqual(actual, expected);
}

export function canReadLaps(request) {
  const token = process.env.PITWALL_DASHBOARD_TOKEN;
  const readOnlyToken = token !== process.env.PITWALL_TOKEN && token !== process.env.PITWALL_ADMIN_TOKEN;
  return (readOnlyToken && matchesToken(request, token)) || authorized(request);
}

export function endpoint(route, handler) {
  return async request => {
    const store = dashboardStore();
    let response;
    try {
      response = await handler(request, store);
    } catch (error) {
      console.error(error.message);
      response = Response.json({ error: "Server error" }, { status: 500 });
    }
    store.count(request.method, route, response.status);
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("X-Content-Type-Options", "nosniff");
    return response;
  };
}

export const unauthorized = () => Response.json({ error: "Invalid access token" }, { status: 401 });
