// Test harness for the Worker: in-memory KV, a mocked env, an RFC 6238 TOTP generator, a mocked
// upstream fetch and a tiny cookie-keeping "browser". Everything runs in plain Node (crypto.subtle,
// Request/Response are Node globals), so no Workers runtime is needed.
import assert from "node:assert/strict";
import worker from "../src/index.ts";
import type { Env, UserRecord } from "../src/env.ts";

export const WWW = "https://www.example.com";
export const CHAT = "https://chat.example.com";
export const OWU_ORIGIN = "https://gate-test.example.com";
export const UPSTREAM_SECRET = "upstream-secret-for-tests-0123456789abcdef";
export const COOKIE_SECRET = "cookie-secret-for-tests-0123456789abcdef";

export const GENERIC_ERR = "Invalid credentials or code.";
export const KICKED_MSG = "You have been signed out because your account was signed in on another device.";
export const KICKED_JSON = "你的账号已在另一台设备登录，当前设备已被登出。";
export const SIGNED_OUT_JSON = "尚未登录或登录已过期，请重新登录。";

// A fixed start time in the middle of a 30-second TOTP step, so no test straddles a step boundary.
export const T0 = 1_800_000_015_000;

// ---------- clock (the Worker and MemoryKV both read Date.now) ----------
const realNow = Date.now;
export const clock = {
  set(ms: number): void {
    Date.now = () => ms;
  },
  advance(seconds: number): void {
    const t = Date.now() + seconds * 1000;
    Date.now = () => t;
  },
  restore(): void {
    Date.now = realNow;
  },
};

// ---------- in-memory KV ----------
type Stored = string | ArrayBuffer;
interface Entry {
  value: Stored;
  metadata: unknown;
  expiration?: number; // unix seconds, like Workers KV
}
type GetType = "text" | "json" | "arrayBuffer" | "stream";
interface PutOptions {
  expiration?: number;
  expirationTtl?: number;
  metadata?: unknown;
}
interface ListOptions {
  prefix?: string | null;
  cursor?: string | null;
  limit?: number;
}

function getType(opts?: GetType | { type?: GetType }): GetType {
  if (typeof opts === "string") return opts;
  return opts?.type ?? "text";
}

function decode(value: Stored, type: GetType): unknown {
  const bytes = typeof value === "string" ? new TextEncoder().encode(value) : new Uint8Array(value);
  switch (type) {
    case "text":
      return typeof value === "string" ? value : new TextDecoder().decode(bytes);
    case "json":
      return JSON.parse(typeof value === "string" ? value : new TextDecoder().decode(bytes));
    case "arrayBuffer":
      return bytes.slice().buffer;
    case "stream":
      return new Response(bytes.slice()).body;
  }
}

// Implements the subset of KVNamespace the Worker uses, with Workers KV semantics for expirations
// (expirationTtl is relative and must be at least 60 seconds; expired keys disappear from get/list).
export class MemoryKV {
  readonly data = new Map<string, Entry>();

  private live(key: string): Entry | undefined {
    const e = this.data.get(key);
    if (e && e.expiration !== undefined && e.expiration <= Date.now() / 1000) {
      this.data.delete(key);
      return undefined;
    }
    return e;
  }

  has(key: string): boolean {
    return this.live(key) !== undefined;
  }

  async get(key: string, opts?: GetType | { type?: GetType }): Promise<unknown> {
    const e = this.live(key);
    return e ? decode(e.value, getType(opts)) : null;
  }

  async getWithMetadata(key: string, opts?: GetType | { type?: GetType }): Promise<{ value: unknown; metadata: unknown; cacheStatus: null }> {
    const e = this.live(key);
    if (!e) return { value: null, metadata: null, cacheStatus: null };
    return { value: decode(e.value, getType(opts)), metadata: e.metadata ?? null, cacheStatus: null };
  }

  async put(key: string, value: string | ArrayBuffer | ArrayBufferView | ReadableStream, opts: PutOptions = {}): Promise<void> {
    if (opts.expirationTtl !== undefined && opts.expirationTtl < 60) {
      throw new Error(`KV put failed: expirationTtl ${opts.expirationTtl} is below the 60 second minimum`);
    }
    let stored: Stored;
    if (typeof value === "string") stored = value;
    else if (value instanceof ArrayBuffer) stored = value.slice(0);
    else if (ArrayBuffer.isView(value)) stored = new Uint8Array(value.buffer, value.byteOffset, value.byteLength).slice().buffer;
    else stored = await new Response(value).arrayBuffer();
    const expiration = opts.expirationTtl !== undefined ? Math.floor(Date.now() / 1000) + opts.expirationTtl : opts.expiration;
    this.data.set(key, { value: stored, metadata: opts.metadata ?? null, expiration });
  }

  async delete(key: string): Promise<void> {
    this.data.delete(key);
  }

  async list(opts: ListOptions = {}): Promise<unknown> {
    const prefix = opts.prefix ?? "";
    const limit = opts.limit ?? 1000;
    const names = [...this.data.keys()].filter((k) => k.startsWith(prefix) && this.live(k)).sort();
    const start = opts.cursor ? Number(opts.cursor) : 0;
    const keys = names.slice(start, start + limit).map((name) => {
      const e = this.data.get(name) as Entry;
      return {
        name,
        ...(e.expiration !== undefined ? { expiration: e.expiration } : {}),
        ...(e.metadata != null ? { metadata: e.metadata } : {}),
      };
    });
    if (start + limit >= names.length) return { keys, list_complete: true, cacheStatus: null };
    return { keys, list_complete: false, cursor: String(start + limit), cacheStatus: null };
  }

  binding(): KVNamespace {
    return this as unknown as KVNamespace;
  }
}

// ---------- base32 + RFC 6238 TOTP (independent of the Worker's implementation) ----------
const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

export function base32Encode(bytes: Uint8Array): string {
  let bits = "";
  for (const b of bytes) bits += b.toString(2).padStart(8, "0");
  let out = "";
  for (let i = 0; i < bits.length; i += 5) out += B32[parseInt(bits.slice(i, i + 5).padEnd(5, "0"), 2)];
  return out;
}

export function base32Decode(s: string): Uint8Array<ArrayBuffer> {
  let bits = "";
  for (const ch of s.toUpperCase().replace(/=+$/, "")) {
    const i = B32.indexOf(ch);
    if (i < 0) throw new Error(`invalid base32 character ${ch}`);
    bits += i.toString(2).padStart(5, "0");
  }
  const out = new Uint8Array(Math.floor(bits.length / 8));
  for (let i = 0; i < out.length; i++) out[i] = parseInt(bits.slice(i * 8, i * 8 + 8), 2);
  return out;
}

export function newTotpSecret(): string {
  return base32Encode(crypto.getRandomValues(new Uint8Array(20)));
}

// HOTP (RFC 4226) over the time step (RFC 6238): HMAC-SHA1, dynamic truncation, `digits` digits.
export async function totp(secret: string, timeMs: number = Date.now(), digits = 6, period = 30): Promise<string> {
  const counter = new DataView(new ArrayBuffer(8));
  counter.setBigUint64(0, BigInt(Math.floor(timeMs / 1000 / period)));
  const key = await crypto.subtle.importKey("raw", base32Decode(secret), { name: "HMAC", hash: "SHA-1" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, counter.buffer));
  const offset = (mac[mac.length - 1] as number) & 0x0f;
  const bin = new DataView(mac.buffer).getUint32(offset) & 0x7fffffff;
  return String(bin % 10 ** digits).padStart(digits, "0");
}

// ---------- users and env ----------
export interface TestUser {
  name: string;
  password: string;
  totpSecret: string;
  email?: string;
}

export const ADMIN: TestUser = { name: "admin", password: "correct horse battery staple", totpSecret: newTotpSecret() };
export const ALICE: TestUser = { name: "alice", password: "alice-Pa55word!", totpSecret: newTotpSecret(), email: "Alice@Example.org" };

function b64(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

// Same format as worker/manage_users.py: PBKDF2-SHA256, 100000 iterations, 32 bytes, base64.
const recordCache = new Map<string, UserRecord>();
export async function userRecord(u: TestUser): Promise<UserRecord> {
  const cacheKey = JSON.stringify(u);
  const hit = recordCache.get(cacheKey);
  if (hit) return hit;
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(u.password), "PBKDF2", false, ["deriveBits"]);
  const hash = new Uint8Array(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: 100000 }, key, 256));
  const rec: UserRecord = { pw_hash: b64(hash), pw_salt: b64(salt), totp_secret: u.totpSecret };
  if (u.email) rec.email = u.email;
  recordCache.set(cacheKey, rec);
  return rec;
}

export interface TestEnv {
  env: Env;
  rl: MemoryKV;
  files: MemoryKV;
}

export async function makeEnv(users: TestUser[] = [ADMIN, ALICE], overrides: Partial<Env> = {}): Promise<TestEnv> {
  const records: Record<string, UserRecord> = {};
  for (const u of users) records[u.name] = await userRecord(u);
  const rl = new MemoryKV();
  const files = new MemoryKV();
  const assets = { fetch: async (input: RequestInfo | URL) => new Response(`asset ${String(input instanceof Request ? input.url : input)}`) };
  const env: Env = {
    ROOT_DOMAIN: "example.com",
    BRAND: "NestGate",
    UI_MODE: "openwebui",
    OWU_ORIGIN,
    OWU_ADMINS: "admin",
    OWU_EMAIL_DOMAIN: "nestgate.local",
    USERS_JSON: JSON.stringify(records),
    COOKIE_SECRET,
    UPSTREAM_SECRET,
    RL: rl.binding(),
    FILES: files.binding(),
    ASSETS: assets as unknown as Fetcher,
    ...overrides,
  };
  return { env, rl, files };
}

// ---------- upstream (Open WebUI behind the gate) ----------
export interface UpstreamCall {
  url: string;
  method: string;
  headers: Headers;
  redirect: string | undefined;
  body: BodyInit | null | undefined;
}
export type UpstreamHandler = (call: UpstreamCall) => Response | Promise<Response>;

export interface Upstream {
  calls: UpstreamCall[];
  handler: UpstreamHandler;
  restore(): void;
}

// Replaces global fetch, records every call the Worker makes and answers with `handler`.
export function mockUpstream(handler: UpstreamHandler = () => new Response("upstream ok", { headers: { "content-type": "text/plain" } })): Upstream {
  const original = globalThis.fetch;
  const up: Upstream = {
    calls: [],
    handler,
    restore() {
      globalThis.fetch = original;
    },
  };
  const fake = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const call: UpstreamCall = {
      url: String(input instanceof Request ? input.url : input),
      method: init?.method ?? "GET",
      headers: new Headers(init?.headers),
      redirect: init?.redirect,
      body: init?.body,
    };
    up.calls.push(call);
    return up.handler(call);
  };
  globalThis.fetch = fake as typeof fetch;
  return up;
}

// ---------- requests ----------
export const NAV = { "sec-fetch-mode": "navigate", accept: "text/html" };
export const API = { "sec-fetch-mode": "cors", accept: "application/json" };

export function request(env: Env, url: string, init: RequestInit = {}): Promise<Response> {
  return worker.fetch(new Request(url, init), env);
}

export function setCookies(res: Response): Map<string, string> {
  const out = new Map<string, string>();
  for (const c of res.headers.getSetCookie()) {
    const first = c.split(";")[0] as string;
    const i = first.indexOf("=");
    out.set(first.slice(0, i), c);
  }
  return out;
}

export function cookieValue(setCookie: string | undefined): string | undefined {
  if (setCookie === undefined) return undefined;
  const first = setCookie.split(";")[0] as string;
  return first.slice(first.indexOf("=") + 1);
}

// A client that keeps cookies (ignoring domain/path, which the tests do not depend on) and sends
// the headers a browser would send.
export class Browser {
  readonly jar = new Map<string, string>();
  readonly env: Env;
  readonly ip: string;

  constructor(env: Env, ip = "203.0.113.10") {
    this.env = env;
    this.ip = ip;
  }

  cookieHeader(): string {
    return [...this.jar].map(([k, v]) => `${k}=${v}`).join("; ");
  }

  async fetch(url: string, init: RequestInit = {}): Promise<Response> {
    const h = new Headers(init.headers);
    h.set("cf-connecting-ip", this.ip);
    if (this.jar.size && !h.has("cookie")) h.set("cookie", this.cookieHeader());
    const res = await request(this.env, url, { ...init, headers: h });
    for (const [name, c] of setCookies(res)) {
      if (/;\s*max-age=0(;|$)/i.test(c)) this.jar.delete(name);
      else this.jar.set(name, cookieValue(c) as string);
    }
    return res;
  }

  get(url: string, headers: Record<string, string> = NAV): Promise<Response> {
    return this.fetch(url, { headers });
  }

  // HTML form POST from the sign-in pages on www
  post(url: string, form: Record<string, string>, headers: Record<string, string> = { origin: WWW }): Promise<Response> {
    return this.fetch(url, { method: "POST", headers, body: new URLSearchParams(form) });
  }

  password(user: TestUser, password = user.password): Promise<Response> {
    return this.post(`${WWW}/login`, { identifier: user.name, password });
  }

  code(code: string): Promise<Response> {
    return this.post(`${WWW}/login/verify`, { code });
  }

  // Full sign-in: password, TOTP code, then the chat host's /__gw/enter page.
  async signIn(user: TestUser, code?: string): Promise<void> {
    const r1 = await this.password(user);
    assert.equal(r1.status, 302, "password step");
    assert.equal(r1.headers.get("location"), `${WWW}/login/verify`);
    const r2 = await this.code(code ?? (await totp(user.totpSecret)));
    assert.equal(r2.status, 302, "TOTP step");
    assert.equal(r2.headers.get("location"), `${CHAT}/__gw/enter`);
    const r3 = await this.get(`${CHAT}/__gw/enter`);
    assert.equal(r3.status, 200, "enter page");
  }
}

export async function readJson(res: Response): Promise<{ error?: { message: string; code?: string } }> {
  return res.json();
}
