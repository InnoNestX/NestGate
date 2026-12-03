// Open WebUI mode: after the gateway session (password + TOTP + single-session sid) is verified,
// every request on the chat host (HTTP, SSE streams, uploads, WebSocket upgrades) is forwarded to
// Open WebUI through the tunnel hostname in OWU_ORIGIN.
//  - identity: client-supplied trusted-identity headers are always dropped, then X-Auth-Email /
//    X-Auth-Name / X-Auth-Role are set from the signed-in gateway user.
//  - upstream lock: X-Gateway-Secret (Worker secret UPSTREAM_SECRET) is added; the small gate in
//    front of Open WebUI on the LM machine rejects anything without it, so the tunnel hostname
//    cannot be used to bypass sign-in.

import type { Env } from "./env.ts";

export interface OwuIdentity {
  email: string;
  name: string;
  role: "admin" | "user";
}

// error: the origin is unreachable or rejected the Worker (the caller shows the "offline" page)
export type OwuProxyResult = { error: 502 | 503; resp?: undefined } | { error?: undefined; resp: Response };

const DROP_PREFIXES = ["x-auth-", "x-gateway-", "x-forwarded-", "x-remote-", "x-user-", "remote-", "cf-"];
const DROP_EXACT = new Set(["forwarded", "x-real-ip", "host", "cdn-loop", "true-client-ip"]);
export const OWU_USER_COOKIE = "gw_u"; // which gateway user the Open WebUI browser state belongs to

export function securityHeaders(h: Headers): Headers {
  h.set("strict-transport-security", "max-age=31536000");
  h.set("x-content-type-options", "nosniff");
  h.set("referrer-policy", "strict-origin-when-cross-origin");
  if (!h.has("x-frame-options")) h.set("x-frame-options", "SAMEORIGIN");
  h.set("x-robots-tag", "noindex, nofollow");
  return h;
}

export function readCookie(request: Request, name: string): string | null {
  const h = request.headers.get("cookie") || "";
  for (const part of h.split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) return part.slice(i + 1).trim();
  }
  return null;
}

function stripCookies(cookieHeader: string | null, names: string[]): string {
  return (cookieHeader || "")
    .split(";")
    .map((p) => p.trim())
    .filter((p) => p && !names.includes(p.split("=")[0].trim()))
    .join("; ");
}

export function owuIdentity(env: Env, user: string): OwuIdentity {
  const domain = env.OWU_EMAIL_DOMAIN || "nestgate.local";
  const admins = String(env.OWU_ADMINS || "").split(",").map((s) => s.trim()).filter(Boolean);
  return { email: `${user}@${domain}`, name: user, role: admins.includes(user) || admins.includes("*") ? "admin" : "user" };
}

export function isNavigation(request: Request): boolean {
  if (request.method !== "GET") return false;
  if ((request.headers.get("upgrade") || "").toLowerCase() === "websocket") return false;
  const mode = request.headers.get("sec-fetch-mode");
  if (mode) return mode === "navigate";
  return (request.headers.get("accept") || "").includes("text/html");
}

export async function owuProxy(request: Request, env: Env, url: URL, user: string, privateCookies: string[]): Promise<OwuProxyResult> {
  if (!env.OWU_ORIGIN || !env.UPSTREAM_SECRET) return { error: 503 };
  const up = new URL(env.OWU_ORIGIN);
  const target = up.origin + url.pathname + url.search;
  const h = new Headers();
  for (const [k, v] of request.headers) {
    const lk = k.toLowerCase();
    if (DROP_EXACT.has(lk) || DROP_PREFIXES.some((p) => lk.startsWith(p))) continue;
    if (lk === "cookie") {
      const c = stripCookies(v, privateCookies);
      if (c) h.set("cookie", c);
      continue;
    }
    h.set(k, v);
  }
  const id = owuIdentity(env, user);
  h.set("x-auth-email", id.email);
  h.set("x-auth-name", id.name);
  h.set("x-auth-role", id.role);
  h.set("x-gateway-secret", env.UPSTREAM_SECRET);
  h.set("x-forwarded-proto", "https");
  h.set("x-forwarded-host", url.host);
  const isWs = (request.headers.get("upgrade") || "").toLowerCase() === "websocket";
  if (!isWs) h.set("accept-encoding", "identity"); // keep SSE chunks unbuffered between the Worker and the origin
  const init: RequestInit = { method: request.method, headers: h, redirect: "manual" };
  if (!["GET", "HEAD"].includes(request.method)) init.body = request.body;
  let resp: Response;
  try {
    resp = await fetch(target, init);
  } catch {
    return { error: 502 };
  }
  if (resp.webSocket || resp.status === 101) return { resp };
  if ((resp.status >= 520 && resp.status <= 530) || resp.status === 502 || resp.status === 504) return { error: 502 };
  if (resp.status === 403 && resp.headers.get("x-gate") === "deny") return { error: 502 }; // secret mismatch at the gate
  const rh = new Headers(resp.headers);
  rh.delete("x-gate");
  // Redirects to the gate's own origin are moved onto the chat host. Compare parsed origins, not a
  // string prefix: "https://gate.example.com.evil.test" and "https://gate.example.com@evil.test"
  // also start with the gate origin. Relative Locations do not parse and stay as they are.
  const loc = rh.get("location");
  if (loc) {
    let abs: URL | null = null;
    try { abs = new URL(loc); } catch { /* relative */ }
    if (abs && abs.origin === up.origin) rh.set("location", url.origin + abs.pathname + abs.search + abs.hash);
  }
  const ct = (rh.get("content-type") || "").toLowerCase();
  if (ct.includes("text/event-stream") || ct.includes("application/x-ndjson")) {
    rh.set("cache-control", "no-cache, no-transform");
    rh.set("x-accel-buffering", "no");
    rh.delete("content-length");
  }
  securityHeaders(rh);
  return { resp: new Response(resp.body, { status: resp.status, statusText: resp.statusText, headers: rh }) };
}
