// Access control on the chat host and redirects: every redirect the Worker issues stays on our hosts.
import { afterEach, beforeEach, describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  ALICE,
  API,
  Browser,
  CHAT,
  NAV,
  OWU_ORIGIN,
  SIGNED_OUT_JSON,
  T0,
  WWW,
  clock,
  makeEnv,
  mockUpstream,
  readJson,
  request,
  totp,
  type TestEnv,
  type Upstream,
} from "./helpers.ts";

let t: TestEnv;
let up: Upstream;

beforeEach(async () => {
  clock.set(T0);
  t = await makeEnv();
  up = mockUpstream();
});
afterEach(() => {
  clock.restore();
  up.restore();
});

const OUR_HOSTS = new Set(["www.example.com", "chat.example.com"]);
function assertOurHost(location: string | null): void {
  assert.ok(location, "missing Location");
  const u = new URL(location);
  assert.equal(u.protocol, "https:", location);
  assert.ok(OUR_HOSTS.has(u.host), `redirect left our hosts: ${location}`);
  assert.equal(u.username + u.password, "", location);
}

describe("signed-out access to the chat host", () => {
  it("redirects page loads to the sign-in page", async () => {
    for (const path of ["/", "/c/123", "/__gw/enter", "/admin/settings"]) {
      const r = await request(t.env, CHAT + path, { headers: NAV });
      assert.equal(r.status, 302, path);
      assert.equal(r.headers.get("location"), `${WWW}/login`);
    }
    // older browsers without Sec-Fetch-Mode: Accept decides
    const legacy = await request(t.env, `${CHAT}/`, { headers: { accept: "text/html,application/xhtml+xml" } });
    assert.equal(legacy.status, 302);
    assert.equal(legacy.headers.get("location"), `${WWW}/login`);
    assert.equal(up.calls.length, 0);
  });

  it("answers API calls, POSTs and WebSocket upgrades with 401 JSON", async () => {
    const calls: [string, RequestInit][] = [
      [`${CHAT}/api/models`, { headers: API }],
      [`${CHAT}/api/chat/completions`, { method: "POST", headers: { ...API, origin: CHAT }, body: "{}" }],
      [`${CHAT}/ws/socket.io/?EIO=4&transport=websocket`, { headers: { upgrade: "websocket" } }],
      [`${CHAT}/`, { headers: { accept: "*/*" } }],
    ];
    for (const [url, init] of calls) {
      const r = await request(t.env, url, init);
      assert.equal(r.status, 401, url);
      assert.match(r.headers.get("content-type") ?? "", /^application\/json/);
      assert.deepEqual(await readJson(r), { error: { message: SIGNED_OUT_JSON, code: "signed_out" } });
    }
    assert.equal(up.calls.length, 0);
  });

  it("does not let identity headers or a gw_u cookie stand in for a session", async () => {
    for (const gw of ["admin.admin", "undefined.user"]) {
      const r = await request(t.env, `${CHAT}/api/models`, {
        headers: { ...API, "x-auth-email": "admin@nestgate.local", "x-gateway-secret": t.env.UPSTREAM_SECRET as string, cookie: `gw_u=${gw}` },
      });
      assert.equal(r.status, 401);
      assert.equal(r.headers.getSetCookie().length, 0);
    }
    assert.equal(up.calls.length, 0);
  });
});

describe("redirects stay on our hosts", () => {
  it("rewrites upstream redirects to the gate origin onto the chat host", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    up.handler = () => new Response(null, { status: 307, headers: { location: `${OWU_ORIGIN}/auth?redirect=%2Fc%2F1` } });
    const r = await b.get(`${CHAT}/`);
    assert.equal(r.status, 307);
    assert.equal(r.headers.get("location"), `${CHAT}/auth?redirect=%2Fc%2F1`);
  });

  it("rewrites only the gate origin itself, not look-alike hosts", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    const redirectTo = async (location: string): Promise<string | null> => {
      up.handler = () => new Response(null, { status: 302, headers: { location } });
      return (await b.get(`${CHAT}/`)).headers.get("location");
    };
    // foreign hosts that merely start with the gate origin are passed through untouched,
    // never turned into chat.example.com.evil.test or chat.example.com@evil.test
    for (const foreign of [`${OWU_ORIGIN}.evil.test/x`, `${OWU_ORIGIN}@evil.test/x`, `${OWU_ORIGIN}:443@evil.test/x`, `${OWU_ORIGIN}-evil.test/x`]) {
      assert.equal(await redirectTo(foreign), foreign);
    }
    // the gate origin in any spelling lands on the chat host
    assert.equal(await redirectTo(`${OWU_ORIGIN}:443/x?y=1#z`), `${CHAT}/x?y=1#z`);
    assert.equal(await redirectTo("HTTPS://GATE-TEST.example.com/x"), `${CHAT}/x`);
    assert.equal(await redirectTo(OWU_ORIGIN), `${CHAT}/`);
  });

  it("leaves relative upstream redirects alone", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    up.handler = () => new Response(null, { status: 302, headers: { location: "/c/123" } });
    const r = await b.get(`${CHAT}/`);
    assert.equal(r.headers.get("location"), "/c/123");
  });

  it("ignores next/redirect parameters during sign-in", async () => {
    const b = new Browser(t.env);
    const evil = encodeURIComponent("https://evil.test/");
    const r1 = await b.post(`${WWW}/login?next=${evil}&redirect=${evil}`, { identifier: ALICE.name, password: ALICE.password, next: "https://evil.test/" });
    assert.equal(r1.headers.get("location"), `${WWW}/login/verify`);
    const r2 = await b.post(`${WWW}/login/verify?next=${evil}`, { code: await totp(ALICE.totpSecret), next: "https://evil.test/" });
    assert.equal(r2.headers.get("location"), `${CHAT}/__gw/enter`);
    const r3 = await b.get(`${WWW}/login?next=${evil}`);
    assert.equal(r3.headers.get("location"), `${CHAT}/`);
  });

  it("only knows fixed sign-out targets", async () => {
    for (const host of [WWW, CHAT]) {
      for (const reason of ["https://evil.test/", "//evil.test", "signed_out/../../x"]) {
        const r = await request(t.env, `${host}/logout?reason=${encodeURIComponent(reason)}&next=https://evil.test/`, { headers: NAV });
        assert.equal(r.status, 302);
        assert.equal(r.headers.get("location"), `${WWW}/`);
      }
    }
    const kicked = await request(t.env, `${CHAT}/logout?reason=signed_out`, { headers: NAV });
    assert.equal(kicked.headers.get("location"), `${WWW}/login?reason=signed_out`);
  });

  it("keeps the host when upgrading to HTTPS and when leaving the apex", async () => {
    const http = await request(t.env, "http://chat.example.com/c/1?x=2");
    assert.equal(http.status, 301);
    assert.equal(http.headers.get("location"), "https://chat.example.com/c/1?x=2");
    for (const path of ["/pricing?a=b", "//evil.test/", "/\\evil.test", "/%2F%2Fevil.test"]) {
      const r = await request(t.env, "https://example.com" + path);
      assert.equal(r.status, 301, path);
      assertOurHost(r.headers.get("location"));
    }
    assert.equal((await request(t.env, "https://example.com/pricing?a=b")).headers.get("location"), "https://www.example.com/pricing?a=b");
  });

  it("every redirect in a full sign-in and sign-out stays on our hosts", async () => {
    const b = new Browser(t.env);
    const seen: (string | null)[] = [];
    const r1 = await b.password(ALICE);
    seen.push(r1.headers.get("location"));
    const r2 = await b.code(await totp(ALICE.totpSecret));
    seen.push(r2.headers.get("location"));
    b.jar.set("gw_u", "stale.user");
    seen.push((await b.get(`${CHAT}/c/1`)).headers.get("location"));
    seen.push((await b.get(`${WWW}/login`)).headers.get("location"));
    seen.push((await b.get(`${CHAT}/logout`)).headers.get("location"));
    seen.push((await b.get(`${CHAT}/`)).headers.get("location"));
    assert.equal(seen.length, 6);
    for (const loc of seen) assertOurHost(loc);
  });

  it("answers unknown hosts with 404", async () => {
    const r = await request(t.env, "https://evil.test/login");
    assert.equal(r.status, 404);
    assert.equal(await r.text(), "Not found");
  });
});
