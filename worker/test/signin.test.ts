// Two-step sign-in on www: password, then TOTP; replay protection and per-IP rate limiting.
import { afterEach, beforeEach, describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  ADMIN,
  ALICE,
  Browser,
  CHAT,
  GENERIC_ERR,
  NAV,
  T0,
  WWW,
  clock,
  cookieValue,
  makeEnv,
  mockUpstream,
  setCookies,
  totp,
  type TestEnv,
  type Upstream,
} from "./helpers.ts";

let t: TestEnv;
let up: Upstream;

beforeEach(async () => {
  clock.set(T0);
  t = await makeEnv();
  up = mockUpstream(); // nothing in this file may reach Open WebUI
});
afterEach(() => {
  clock.restore();
  up.restore();
  assert.equal(up.calls.length, 0, "unexpected upstream request");
});

function rlState(ip: string): Promise<{ fails: number; first: number; lockedUntil: number } | null> {
  return t.rl.get("rl:" + ip, "json") as Promise<{ fails: number; first: number; lockedUntil: number } | null>;
}

describe("sign-in", () => {
  it("password + TOTP code signs in and binds the session to a sid in KV", async () => {
    const b = new Browser(t.env);
    const r1 = await b.password(ADMIN);
    assert.equal(r1.status, 302);
    assert.equal(r1.headers.get("location"), `${WWW}/login/verify`);
    assert.equal(r1.headers.get("cache-control"), "no-store");
    const pending = setCookies(r1).get("lm_pending");
    assert.match(pending ?? "", /^lm_pending=[\w-]+\.[\w-]+; Path=\/login; Max-Age=300; HttpOnly; SameSite=Lax; Secure$/);

    const verify = await b.get(`${WWW}/login/verify`);
    assert.equal(verify.status, 200);
    assert.match(await verify.text(), /Two-step verification/);

    const r2 = await b.code(await totp(ADMIN.totpSecret));
    assert.equal(r2.status, 302);
    assert.equal(r2.headers.get("location"), `${CHAT}/__gw/enter`);
    const cookies = setCookies(r2);
    assert.match(cookies.get("lm_session") ?? "", /^lm_session=[\w-]+\.[\w-]+; Path=\/; Max-Age=604800; HttpOnly; SameSite=Lax; Secure; Domain=\.example\.com$/);
    assert.equal(cookies.get("lm_pending"), "lm_pending=; Path=/login; Max-Age=0; HttpOnly; SameSite=Lax; Secure");

    const sid = await t.rl.get("sid:admin");
    assert.equal(typeof sid, "string");
    const payload = JSON.parse(atob((cookieValue(cookies.get("lm_session")) as string).split(".")[0]!.replace(/-/g, "+").replace(/_/g, "/")));
    assert.equal(payload.u, "admin");
    assert.equal(payload.sid, sid);
    assert.equal(payload.exp, Math.floor(T0 / 1000) + 7 * 24 * 3600);

    // signed in: the sign-in page forwards to the chat host
    const again = await b.get(`${WWW}/login`);
    assert.equal(again.status, 302);
    assert.equal(again.headers.get("location"), `${CHAT}/`);
  });

  it("accepts the email address as identifier, case-insensitively", async () => {
    const b = new Browser(t.env);
    const r = await b.post(`${WWW}/login`, { identifier: "  alice@EXAMPLE.org ", password: ALICE.password });
    assert.equal(r.status, 302);
    assert.equal(r.headers.get("location"), `${WWW}/login/verify`);
  });

  it("rejects a wrong password with the generic error and no cookie", async () => {
    const b = new Browser(t.env);
    const r = await b.password(ADMIN, "wrong password");
    assert.equal(r.status, 401);
    assert.equal(r.headers.getSetCookie().length, 0);
    assert.ok((await r.text()).includes(GENERIC_ERR));
    assert.equal((await rlState(b.ip))?.fails, 1);
  });

  it("answers an unknown user exactly like a wrong password", async () => {
    const b = new Browser(t.env);
    const unknown = await b.post(`${WWW}/login`, { identifier: "nobody", password: "x" });
    const wrong = await b.password(ALICE, "x");
    assert.equal(unknown.status, 401);
    assert.equal(wrong.status, 401);
    const strip = (s: string) => s.replace(/nonce-[\w-]+/g, "");
    assert.equal(strip(await unknown.text()), strip(await wrong.text()));
    assert.equal((await rlState(b.ip))?.fails, 2);
  });

  it("rejects a wrong TOTP code and creates no session", async () => {
    const b = new Browser(t.env);
    assert.equal((await b.password(ADMIN)).status, 302);
    const good = await totp(ADMIN.totpSecret);
    const bad = String((Number(good) + 1) % 1_000_000).padStart(6, "0");
    const r = await b.code(bad);
    assert.equal(r.status, 401);
    assert.ok((await r.text()).includes(GENERIC_ERR));
    assert.equal(setCookies(r).has("lm_session"), false);
    assert.equal(t.rl.has("sid:admin"), false);
    assert.equal((await rlState(b.ip))?.fails, 1);
  });

  it("rejects another user's valid code and malformed codes", async () => {
    const b = new Browser(t.env);
    await b.password(ADMIN);
    assert.equal((await b.code(await totp(ALICE.totpSecret))).status, 401);
    assert.equal((await b.code("abcdef")).status, 401);
    assert.equal((await b.code("")).status, 401);
    assert.equal(t.rl.has("sid:admin"), false);
  });

  it("accepts codes from the adjacent 30-second steps only", async () => {
    const b = new Browser(t.env);
    await b.password(ADMIN);
    assert.equal((await b.code(await totp(ADMIN.totpSecret, T0 - 60_000))).status, 401, "two steps old");
    assert.equal((await b.code(await totp(ADMIN.totpSecret, T0 + 60_000))).status, 401, "two steps ahead");
    const r = await b.code(await totp(ADMIN.totpSecret, T0 - 30_000));
    assert.equal(r.status, 302, "previous step");
    const b2 = new Browser(t.env, "203.0.113.11");
    await b2.password(ADMIN);
    assert.equal((await b2.code(await totp(ADMIN.totpSecret, T0 + 30_000))).status, 302, "next step");
  });

  it("ignores spaces inside the code", async () => {
    const b = new Browser(t.env);
    await b.password(ADMIN);
    const code = await totp(ADMIN.totpSecret);
    const r = await b.code(`${code.slice(0, 3)} ${code.slice(3)}`);
    assert.equal(r.status, 302);
  });

  it("rejects a replayed TOTP code", async () => {
    const code = await totp(ADMIN.totpSecret);
    const first = new Browser(t.env);
    await first.signIn(ADMIN, code);

    // the same code again, even after a fresh password step and from another IP
    const attacker = new Browser(t.env, "198.51.100.7");
    assert.equal((await attacker.password(ADMIN)).status, 302);
    const r = await attacker.code(code);
    assert.equal(r.status, 401);
    assert.equal(setCookies(r).has("lm_session"), false);

    // a fresh code in the next step works
    clock.advance(30);
    assert.equal((await attacker.code(await totp(ADMIN.totpSecret))).status, 302);
  });

  it("keeps the replay marker for as long as the code is accepted", async () => {
    // a code for the *next* step is accepted now; it stays valid until that step's successor ends
    const code = await totp(ADMIN.totpSecret, T0 + 30_000);
    await new Browser(t.env).signIn(ADMIN, code);
    const stepEnd = (Math.floor(T0 / 30_000) + 3) * 30_000 - 1; // last ms at which the code still matches
    clock.set(stepEnd);
    const b = new Browser(t.env, "198.51.100.8");
    await b.password(ADMIN);
    assert.equal((await b.code(code)).status, 401);
  });

  it("sends the verify step back to /login without a pending cookie", async () => {
    const b = new Browser(t.env);
    for (const r of [await b.get(`${WWW}/login/verify`), await b.code("123456")]) {
      assert.equal(r.status, 302);
      assert.equal(r.headers.get("location"), `${WWW}/login`);
    }
  });

  it("does not accept the pending cookie as a session cookie", async () => {
    const b = new Browser(t.env);
    await b.password(ADMIN);
    const pending = b.jar.get("lm_pending") as string;
    const r = await b.fetch(`${CHAT}/`, { headers: { ...NAV, cookie: `lm_session=${pending}; gw_u=admin.admin` } });
    assert.equal(r.status, 302);
    assert.equal(r.headers.get("location"), `${WWW}/login`);
  });

  it("rejects a tampered session cookie", async () => {
    const b = new Browser(t.env);
    await b.signIn(ADMIN);
    const [payload, sig] = (b.jar.get("lm_session") as string).split(".") as [string, string];
    const forged = btoa(JSON.stringify({ u: "alice", exp: 9_999_999_999, sid: "x" })).replace(/=+$/, "");
    for (const value of [`${forged}.${sig}`, `${payload}.${sig.slice(0, -2)}AA`, payload]) {
      const r = await b.fetch(`${CHAT}/api/models`, { headers: { cookie: `lm_session=${value}; gw_u=admin.admin` } });
      assert.equal(r.status, 401, value);
    }
  });

  it("refuses sign-in posts from another origin", async () => {
    const b = new Browser(t.env);
    const r1 = await b.post(`${WWW}/login`, { identifier: "admin", password: ADMIN.password }, { origin: "https://evil.test" });
    assert.equal(r1.status, 403);
    assert.equal(r1.headers.getSetCookie().length, 0);
    await b.password(ADMIN);
    const r2 = await b.post(`${WWW}/login/verify`, { code: await totp(ADMIN.totpSecret) }, { origin: "https://evil.test" });
    assert.equal(r2.status, 403);
    assert.equal(t.rl.has("sid:admin"), false);
  });
});

describe("rate limiting", () => {
  it("locks an IP after 5 failures, even for the right password", async () => {
    const b = new Browser(t.env);
    for (let i = 1; i <= 5; i++) assert.equal((await b.password(ADMIN, `wrong ${i}`)).status, 401, `attempt ${i}`);
    const r = await b.password(ADMIN);
    assert.equal(r.status, 429);
    assert.equal(r.headers.get("retry-after"), "600");
    assert.equal(r.headers.getSetCookie().length, 0);
    assert.match(await r.text(), /Too many attempts\. Please try again in about 10 minutes\./);
    assert.equal((await rlState(b.ip))?.lockedUntil, Math.floor(T0 / 1000) + 600);
  });

  it("does not lock other IPs", async () => {
    const bad = new Browser(t.env, "198.51.100.1");
    for (let i = 0; i < 5; i++) await bad.password(ADMIN, "wrong");
    assert.equal((await bad.password(ADMIN)).status, 429);
    const good = new Browser(t.env, "198.51.100.2");
    await good.signIn(ADMIN);
  });

  it("counts wrong TOTP codes and locks the verify step too", async () => {
    const b = new Browser(t.env);
    await b.password(ADMIN);
    for (let i = 0; i < 5; i++) assert.equal((await b.code("000000")).status, 401);
    const r = await b.code(await totp(ADMIN.totpSecret));
    assert.equal(r.status, 429);
    assert.match(await r.text(), /Two-step verification/);
    assert.equal(t.rl.has("sid:admin"), false);
    assert.equal((await b.password(ADMIN)).status, 429);
  });

  it("lifts the lock after 10 minutes", async () => {
    const b = new Browser(t.env);
    for (let i = 0; i < 5; i++) await b.password(ADMIN, "wrong");
    clock.advance(599);
    const locked = await b.password(ADMIN);
    assert.equal(locked.status, 429);
    assert.equal(locked.headers.get("retry-after"), "1");
    assert.match(await locked.text(), /about 1 minute\./);
    clock.advance(1);
    await b.signIn(ADMIN);
  });

  it("starts a new count when failures are more than 10 minutes apart", async () => {
    const b = new Browser(t.env);
    for (let i = 0; i < 4; i++) await b.password(ADMIN, "wrong");
    clock.advance(601);
    assert.equal((await b.password(ADMIN, "wrong")).status, 401);
    assert.equal((await rlState(b.ip))?.fails, 1);
    assert.equal((await b.password(ADMIN)).status, 302);
  });

  it("clears the count after a complete sign-in", async () => {
    const b = new Browser(t.env);
    for (let i = 0; i < 4; i++) await b.password(ADMIN, "wrong");
    await b.signIn(ADMIN);
    assert.equal(t.rl.has("rl:" + b.ip), false);
    for (let i = 0; i < 4; i++) assert.equal((await b.password(ADMIN, "wrong")).status, 401);
    assert.equal((await b.password(ADMIN)).status, 302);
  });
});
