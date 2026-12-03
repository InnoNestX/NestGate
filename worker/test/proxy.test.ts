// Chat host in Open WebUI mode: what the Worker sends to the gate (OWU_ORIGIN) and what it returns.
import { afterEach, beforeEach, describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  ADMIN,
  ALICE,
  API,
  Browser,
  CHAT,
  NAV,
  OWU_ORIGIN,
  T0,
  UPSTREAM_SECRET,
  clock,
  makeEnv,
  mockUpstream,
  readJson,
  type TestEnv,
  type Upstream,
  type UpstreamCall,
} from "./helpers.ts";

let t: TestEnv;
let up: Upstream;
let alice: Browser;

beforeEach(async () => {
  clock.set(T0);
  t = await makeEnv();
  up = mockUpstream();
  alice = new Browser(t.env);
  await alice.signIn(ALICE);
});
afterEach(() => {
  clock.restore();
  up.restore();
});

function lastCall(): UpstreamCall {
  const c = up.calls.at(-1);
  assert.ok(c, "no upstream request was made");
  return c;
}

// Identity and forwarding headers a client might send to impersonate someone or spoof its origin.
const SPOOFED: Record<string, string> = {
  "x-auth-email": "admin@nestgate.local",
  "X-Auth-Name": "admin",
  "x-auth-role": "admin",
  "x-auth-groups": "admins",
  "x-gateway-secret": "guessed-secret",
  "x-gateway-user": "admin",
  "x-forwarded-for": "10.0.0.1",
  "x-forwarded-host": "evil.test",
  "x-forwarded-proto": "http",
  "x-forwarded-user": "admin",
  "x-remote-user": "admin",
  "x-user-email": "admin@nestgate.local",
  "remote-user": "admin",
  "cf-access-authenticated-user-email": "admin@nestgate.local",
  "cf-ipcountry": "XX",
  forwarded: "for=10.0.0.1;host=evil.test",
  "x-real-ip": "10.0.0.1",
  "true-client-ip": "10.0.0.1",
  "cdn-loop": "cloudflare",
  host: "gate-test.example.com",
};

describe("Open WebUI proxy: request to the gate", () => {
  it("strips client identity headers and sets the signed-in user's identity", async () => {
    const r = await alice.fetch(`${CHAT}/api/v1/chats?page=2`, { headers: { ...API, ...SPOOFED, "x-custom": "kept", authorization: "Bearer owu-token" } });
    assert.equal(r.status, 200);
    const c = lastCall();
    assert.equal(c.url, `${OWU_ORIGIN}/api/v1/chats?page=2`);
    assert.equal(c.redirect, "manual");
    const h = c.headers;
    assert.equal(h.get("x-auth-email"), "alice@nestgate.local");
    assert.equal(h.get("x-auth-name"), "alice");
    assert.equal(h.get("x-auth-role"), "user");
    assert.equal(h.get("x-forwarded-proto"), "https");
    assert.equal(h.get("x-forwarded-host"), "chat.example.com");
    assert.equal(h.get("accept-encoding"), "identity");
    // everything else from SPOOFED is gone
    const allowed = new Set(["x-auth-email", "x-auth-name", "x-auth-role", "x-gateway-secret", "x-forwarded-proto", "x-forwarded-host"]);
    for (const name of Object.keys(SPOOFED).map((k) => k.toLowerCase())) {
      if (!allowed.has(name)) assert.equal(h.get(name), null, `${name} must not reach the gate`);
    }
    for (const [name] of h) assert.doesNotMatch(name, /^cf-/, `${name} must not reach the gate`);
    // ordinary headers pass
    assert.equal(h.get("x-custom"), "kept");
    assert.equal(h.get("authorization"), "Bearer owu-token");
    assert.equal(h.get("accept"), "application/json");
  });

  it("gives users listed in OWU_ADMINS the admin role", async () => {
    const admin = new Browser(t.env, "203.0.113.50");
    clock.advance(30);
    await admin.signIn(ADMIN);
    await admin.get(`${CHAT}/api/models`, API);
    const h = lastCall().headers;
    assert.equal(h.get("x-auth-email"), "admin@nestgate.local");
    assert.equal(h.get("x-auth-name"), "admin");
    assert.equal(h.get("x-auth-role"), "admin");
  });

  it("adds X-Gateway-Secret to every request, replacing any client value", async () => {
    await alice.get(`${CHAT}/`, NAV);
    await alice.fetch(`${CHAT}/api/chat/completions`, {
      method: "POST",
      headers: { ...API, origin: CHAT, "content-type": "application/json", "X-Gateway-Secret": "guessed-secret" },
      body: JSON.stringify({ model: "m", messages: [] }),
    });
    assert.equal(up.calls.length, 2);
    for (const c of up.calls) assert.equal(c.headers.get("x-gateway-secret"), UPSTREAM_SECRET);
    const post = lastCall();
    assert.equal(post.method, "POST");
    assert.equal(await new Response(post.body).text(), JSON.stringify({ model: "m", messages: [] }));
  });

  it("removes the gateway's own cookies and keeps Open WebUI's", async () => {
    await alice.fetch(`${CHAT}/api/models`, { headers: { ...API, cookie: `${alice.cookieHeader()}; lm_pending=x; token=owu-jwt; theme=dark` } });
    assert.equal(lastCall().headers.get("cookie"), "token=owu-jwt; theme=dark");
    await alice.get(`${CHAT}/api/models`, API);
    assert.equal(lastCall().headers.get("cookie"), null);
  });

  it("does not contact the gate at all when UPSTREAM_SECRET is not configured", async () => {
    delete t.env.UPSTREAM_SECRET;
    const r = await alice.get(`${CHAT}/api/models`, API);
    assert.equal(r.status, 502);
    assert.equal(up.calls.length, 0);
  });
});

describe("Open WebUI proxy: response from the gate", () => {
  it("maps a gate rejection (403 + x-gate: deny) to 502", async () => {
    up.handler = () => new Response("forbidden", { status: 403, headers: { "x-gate": "deny", "content-type": "text/plain" } });
    const api = await alice.get(`${CHAT}/api/models`, API);
    assert.equal(api.status, 502);
    assert.equal(api.headers.get("x-gate"), null);
    assert.deepEqual(await readJson(api), { error: { message: "服务暂时不可用（源站可能已离线），请稍后再试。" } });

    const page = await alice.get(`${CHAT}/`, NAV);
    assert.equal(page.status, 502);
    assert.match(page.headers.get("content-type") ?? "", /^text\/html/);
    assert.match(await page.text(), /服务暂时不可用/);
    assert.equal(page.headers.get("strict-transport-security"), "max-age=31536000");
  });

  it("passes an ordinary 403 from Open WebUI through", async () => {
    up.handler = () => new Response('{"detail":"forbidden"}', { status: 403, headers: { "content-type": "application/json" } });
    const r = await alice.get(`${CHAT}/api/v1/users`, API);
    assert.equal(r.status, 403);
    assert.equal(await r.text(), '{"detail":"forbidden"}');
  });

  it("maps an unreachable origin and tunnel errors to 502", async () => {
    up.handler = () => {
      throw new TypeError("fetch failed");
    };
    assert.equal((await alice.get(`${CHAT}/api/models`, API)).status, 502);
    for (const status of [502, 504, 520, 530]) {
      up.handler = () => new Response("bad gateway", { status });
      assert.equal((await alice.get(`${CHAT}/api/models`, API)).status, 502, String(status));
    }
  });

  it("adds security headers and drops x-gate", async () => {
    up.handler = () => new Response("<html>", { headers: { "content-type": "text/html", "x-gate": "ok", "x-frame-options": "DENY" } });
    const r = await alice.get(`${CHAT}/`, NAV);
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("x-gate"), null);
    assert.equal(r.headers.get("strict-transport-security"), "max-age=31536000");
    assert.equal(r.headers.get("x-content-type-options"), "nosniff");
    assert.equal(r.headers.get("referrer-policy"), "strict-origin-when-cross-origin");
    assert.equal(r.headers.get("x-frame-options"), "DENY");
    assert.equal(r.headers.get("x-robots-tag"), "noindex, nofollow");
  });

  it("keeps event streams unbuffered", async () => {
    up.handler = () => new Response("data: {}\n\n", { headers: { "content-type": "text/event-stream", "content-length": "10" } });
    const r = await alice.fetch(`${CHAT}/api/chat/completions`, { method: "POST", headers: { ...API, origin: CHAT }, body: "{}" });
    assert.equal(r.headers.get("cache-control"), "no-cache, no-transform");
    assert.equal(r.headers.get("x-accel-buffering"), "no");
    assert.equal(r.headers.get("content-length"), null);
    assert.equal(await r.text(), "data: {}\n\n");
  });
});

describe("Open WebUI proxy: request checks before forwarding", () => {
  it("refuses cross-site writes and WebSocket upgrades", async () => {
    const post = await alice.fetch(`${CHAT}/api/v1/chats/new`, { method: "POST", headers: { ...API, origin: "https://evil.test" }, body: "{}" });
    assert.equal(post.status, 403);
    const ws = await alice.fetch(`${CHAT}/ws/socket.io/?EIO=4&transport=websocket`, { headers: { origin: "https://evil.test", upgrade: "websocket" } });
    assert.equal(ws.status, 403);
    assert.equal(up.calls.length, 0);
    // a cross-site GET is a plain read and is forwarded
    assert.equal((await alice.fetch(`${CHAT}/api/models`, { headers: { ...API, origin: "https://evil.test" } })).status, 200);
  });

  it("re-enters when the browser state belongs to another account", async () => {
    alice.jar.set("gw_u", "admin.admin");
    const nav = await alice.get(`${CHAT}/`, NAV);
    assert.equal(nav.status, 302);
    assert.equal(nav.headers.get("location"), `${CHAT}/__gw/enter`);
    const api = await alice.get(`${CHAT}/api/models`, API);
    assert.equal(api.status, 401);
    assert.equal(up.calls.length, 0);
    const enter = await alice.get(`${CHAT}/__gw/enter`, NAV);
    assert.equal(enter.status, 200);
    assert.equal(alice.jar.get("gw_u"), "alice.user");
    assert.equal((await alice.get(`${CHAT}/api/models`, API)).status, 200);
  });

  it("refuses uploads over 100 MB before forwarding", async () => {
    const r = await alice.fetch(`${CHAT}/api/v1/files/`, { method: "POST", headers: { ...API, origin: CHAT, "content-length": String(100 * 1024 * 1024 + 1) }, body: "x" });
    assert.equal(r.status, 413);
    assert.equal(up.calls.length, 0);
  });
});
