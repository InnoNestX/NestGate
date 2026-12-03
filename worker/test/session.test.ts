// One session per user: a newer sign-in replaces the sid in KV and the older device is signed out.
import { afterEach, beforeEach, describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  ADMIN,
  ALICE,
  API,
  Browser,
  CHAT,
  KICKED_JSON,
  KICKED_MSG,
  SIGNED_OUT_JSON,
  T0,
  WWW,
  clock,
  makeEnv,
  mockUpstream,
  readJson,
  setCookies,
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

describe("single session", () => {
  it("a newer sign-in signs out the older session", async () => {
    const laptop = new Browser(t.env, "203.0.113.20");
    await laptop.signIn(ALICE);
    const sidBefore = await t.rl.get("sid:alice");
    assert.equal((await laptop.get(`${CHAT}/api/models`, API)).status, 200);

    clock.advance(30); // next TOTP step, so the phone does not reuse the laptop's code
    const phone = new Browser(t.env, "203.0.113.21");
    await phone.signIn(ALICE);
    assert.notEqual(await t.rl.get("sid:alice"), sidBefore);
    const callsBefore = up.calls.length;

    // laptop, API call: 401 with the "signed in elsewhere" message, cookie kept to explain it later
    const api = await laptop.get(`${CHAT}/api/models`, API);
    assert.equal(api.status, 401);
    assert.deepEqual(await readJson(api), { error: { message: KICKED_JSON, code: "signed_out" } });
    assert.equal(setCookies(api).has("lm_session"), false);

    // laptop, page load: back to sign-in with the reason, all gateway and Open WebUI state dropped
    const nav = await laptop.get(`${CHAT}/c/123`);
    assert.equal(nav.status, 302);
    assert.equal(nav.headers.get("location"), `${WWW}/login?reason=signed_out`);
    assert.equal(nav.headers.get("clear-site-data"), '"storage"');
    const cleared = setCookies(nav);
    assert.equal(cleared.get("lm_session"), "lm_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure; Domain=.example.com");
    assert.equal(cleared.get("token"), "token=; Path=/; Max-Age=0; SameSite=Lax; Secure");
    assert.equal(cleared.get("gw_u"), "gw_u=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure");
    assert.equal(up.calls.length, callsBefore, "the old session never reaches Open WebUI");

    // the phone keeps working
    assert.equal((await phone.get(`${CHAT}/api/models`, API)).status, 200);
    assert.equal(up.calls.length, callsBefore + 1);
  });

  it("the sign-in page tells the old device why it was signed out", async () => {
    const laptop = new Browser(t.env);
    await laptop.signIn(ADMIN);
    const oldCookie = laptop.cookieHeader();
    clock.advance(30);
    await new Browser(t.env, "203.0.113.30").signIn(ADMIN);

    const r = await laptop.fetch(`${WWW}/login`, { headers: { cookie: oldCookie } });
    assert.equal(r.status, 200);
    assert.ok((await r.text()).includes(KICKED_MSG));
    assert.equal(setCookies(r).get("lm_session"), "lm_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax; Secure; Domain=.example.com");
  });

  it("signing out on the old device does not end the newer session", async () => {
    const laptop = new Browser(t.env);
    await laptop.signIn(ALICE);
    clock.advance(30);
    const phone = new Browser(t.env, "203.0.113.40");
    await phone.signIn(ALICE);
    const sid = await t.rl.get("sid:alice");

    const out = await laptop.get(`${CHAT}/logout`);
    assert.equal(out.status, 302);
    assert.equal(await t.rl.get("sid:alice"), sid);
    assert.equal((await phone.get(`${CHAT}/api/models`, API)).status, 200);
  });

  it("signing out removes the session", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    const oldCookie = b.cookieHeader();
    const out = await b.get(`${WWW}/logout`);
    assert.equal(out.status, 302);
    assert.equal(out.headers.get("location"), `${WWW}/`);
    assert.equal(t.rl.has("sid:alice"), false);

    // replaying the old cookie: plain "signed out", not "signed in elsewhere"
    const r = await b.fetch(`${CHAT}/api/models`, { headers: { ...API, cookie: oldCookie } });
    assert.equal(r.status, 401);
    assert.deepEqual(await readJson(r), { error: { message: SIGNED_OUT_JSON, code: "signed_out" } });
  });

  it("a user removed from USERS_JSON loses access at once", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    const users = JSON.parse(t.env.USERS_JSON as string);
    delete users.alice;
    t.env.USERS_JSON = JSON.stringify(users);
    const r = await b.get(`${CHAT}/api/models`, API);
    assert.equal(r.status, 401);
  });

  it("sessions expire after 7 days", async () => {
    const b = new Browser(t.env);
    await b.signIn(ALICE);
    clock.advance(7 * 24 * 3600 - 1);
    assert.equal((await b.get(`${CHAT}/api/models`, API)).status, 200);
    clock.advance(1);
    assert.equal((await b.get(`${CHAT}/api/models`, API)).status, 401);
  });
});
