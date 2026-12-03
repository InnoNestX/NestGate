// Gateway worker: public site + two-step sign-in (password + TOTP) + workspace UI + API proxy.
// Secrets: USERS_JSON ({username:{pw_hash,pw_salt,totp_secret}}), COOKIE_SECRET, UPSTREAM_SECRET (Open WebUI gate)
// UI_MODE: "openwebui" (default; chat host is a signed-in reverse proxy to Open WebUI) or "builtin" (old workspace page)
// KV (RL): rate limiting, TOTP replay protection, single-session ids
// KV (FILES): per-user file storage (R2 is not enabled on this account), key files/<user>/<id>
// ASSETS: bundled client libraries under /_static/ (served only to signed-in users)

import { homePage, loginPage, otpPage, messagePage } from "./pages.ts";
import { chatPage } from "./chat_page.ts";
import { owuProxy, isNavigation, readCookie, securityHeaders, owuIdentity, OWU_USER_COOKIE } from "./owu.ts";
import type { Env, Users } from "./env.ts";

interface TokenPayload {
  u: string;
  exp: number;
  sid?: string;
}
type Session = { state: "none" } | { state: "kicked" } | { state: "ok"; user: string; sid: string };
interface Sites {
  www: string;
  chat: string;
  apex: string;
}
interface RateState {
  fails: number;
  first: number;
  lockedUntil: number;
}
interface FileMeta {
  n: string; // name
  t: string; // content type
  s: number; // size in bytes
  u: number; // uploaded at (ms)
}
interface FileInfo {
  id: string;
  name: string;
  type: string;
  size: number;
  uploaded: number;
  expires: number | null;
}
type ClearCookie = (path?: string) => string;

const SESSION_COOKIE = "lm_session";
const PENDING_COOKIE = "lm_pending";
const SESSION_SECONDS = 7 * 24 * 3600;
const PENDING_SECONDS = 300;
const PBKDF2_ITER = 100000; // Workers maximum
const MAX_FAILS = 5;
const WINDOW_SEC = 600;
const LOCK_SEC = 600;
const GENERIC_ERR = "Invalid credentials or code.";
const KICKED_MSG = "You have been signed out because your account was signed in on another device."; // shown on the (English) sign-in page
const KICKED_JSON = "你的账号已在另一台设备登录，当前设备已被登出。"; // API message inside the workspace (Chinese)
const SID_TTL = 8 * 24 * 3600; // longer than the 7-day cookie lifetime
const FILE_MAX_BYTES = 20 * 1024 * 1024;   // KV value limit is 25 MiB
const QUOTA_BYTES = 400 * 1024 * 1024;     // per user
const QUOTA_FILES = 200;                   // per user
const FILE_TTL = 30 * 24 * 3600;           // files expire after 30 days
const PROXY_MAX_BYTES = 40 * 1024 * 1024;  // max request body forwarded to /v1/*

const enc = new TextEncoder();

// ---------- helpers ----------
function b64decode(s: string): Uint8Array<ArrayBuffer> {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function b64urlEncode(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function b64urlDecode(s: string): Uint8Array<ArrayBuffer> {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  return b64decode(s);
}
function ctEqual(a: Uint8Array, b: Uint8Array): boolean {
  const len = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < len; i++) diff |= (a[i] || 0) ^ (b[i] || 0);
  return diff === 0;
}
async function hmacBytes(secret: string, data: string): Promise<Uint8Array<ArrayBuffer>> {
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(data)));
}
async function pbkdf2(password: string, salt: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> {
  const key = await crypto.subtle.importKey("raw", enc.encode(password), "PBKDF2", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: PBKDF2_ITER }, key, 256));
}
function nonceValue(): string {
  return b64urlEncode(crypto.getRandomValues(new Uint8Array(16)));
}

// ---------- TOTP (RFC 6238, HMAC-SHA1, 6 digits, 30 s) ----------
function base32Decode(s: string): Uint8Array<ArrayBuffer> {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = 0, val = 0;
  const out: number[] = [];
  for (const ch of s.replace(/=+$/, "").replace(/\s+/g, "").toUpperCase()) {
    const i = A.indexOf(ch);
    if (i < 0) continue;
    val = (val << 5) | i;
    bits += 5;
    if (bits >= 8) {
      out.push((val >>> (bits - 8)) & 255);
      bits -= 8;
      val &= (1 << bits) - 1;
    }
  }
  return new Uint8Array(out);
}
async function totpAt(keyBytes: Uint8Array<ArrayBuffer>, step: number): Promise<string> {
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-1" }, false, ["sign"]);
  const buf = new ArrayBuffer(8);
  const dv = new DataView(buf);
  dv.setUint32(0, Math.floor(step / 4294967296));
  dv.setUint32(4, step >>> 0);
  const h = new Uint8Array(await crypto.subtle.sign("HMAC", key, buf));
  const o = h[19] & 15;
  const code = (((h[o] & 0x7f) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3]) % 1000000;
  return String(code).padStart(6, "0");
}

// ---------- users ----------
function loadUsers(env: Env): Users {
  try {
    const u = JSON.parse(env.USERS_JSON || "{}");
    return u && typeof u === "object" ? u : {};
  } catch {
    return {};
  }
}
function findUser(users: Users, ident: string): string | null {
  const want = enc.encode(String(ident).trim().toLowerCase());
  let found: string | null = null;
  for (const name of Object.keys(users)) {
    const hit = ctEqual(enc.encode(name), want);
    const em = users[name].email ? ctEqual(enc.encode(String(users[name].email).toLowerCase()), want) : false;
    if ((hit || em) && !found) found = name;
  }
  return found;
}

// ---------- cookies ----------
function secureFlag(env: Env): boolean { return (env.SCHEME || "https") === "https"; }
function cookieStr(env: Env, name: string, value: string, maxAge: number, { domain = false, path = "/" }: { domain?: boolean; path?: string } = {}): string {
  let c = `${name}=${value}; Path=${path}; Max-Age=${maxAge}; HttpOnly; SameSite=Lax`;
  if (secureFlag(env)) c += "; Secure";
  if (domain && secureFlag(env)) c += `; Domain=.${env.ROOT_DOMAIN}`;
  return c;
}
async function makeToken(env: Env, kind: string, user: string, ttl: number, sid?: string): Promise<string> {
  const body: TokenPayload = { u: user, exp: Math.floor(Date.now() / 1000) + ttl };
  if (sid) body.sid = sid;
  const payload = b64urlEncode(enc.encode(JSON.stringify(body)));
  const sig = b64urlEncode(await hmacBytes(env.COOKIE_SECRET, kind + "." + payload));
  return `${payload}.${sig}`;
}
async function readToken(env: Env, request: Request, name: string, kind: string): Promise<TokenPayload | null> {
  const h = request.headers.get("cookie") || "";
  let v: string | null = null;
  for (const part of h.split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) { v = part.slice(i + 1).trim(); break; }
  }
  if (!v) return null;
  const [payload, sig] = v.split(".");
  if (!payload || !sig) return null;
  try {
    const expect = await hmacBytes(env.COOKIE_SECRET, kind + "." + payload);
    if (!ctEqual(expect, b64urlDecode(sig))) return null;
    const d: TokenPayload = JSON.parse(new TextDecoder().decode(b64urlDecode(payload)));
    if (!(d.exp > Math.floor(Date.now() / 1000))) return null;
    return d;
  } catch {
    return null;
  }
}
// Single sign-on: the session id (sid) in the cookie must equal the current sid stored in KV.
// Returns {state: "none" | "kicked" | "ok", user}
async function getSession(env: Env, request: Request): Promise<Session> {
  const d = await readToken(env, request, SESSION_COOKIE, "s");
  if (!d || !d.u || !d.sid) return { state: "none" };
  if (!loadUsers(env)[d.u]) return { state: "none" }; // deleted users lose access immediately
  const cur = await env.RL.get("sid:" + d.u);
  if (!cur) return { state: "none" };
  if (!ctEqual(enc.encode(cur), enc.encode(String(d.sid)))) return { state: "kicked" };
  return { state: "ok", user: d.u, sid: d.sid };
}

// ---------- responses ----------
function sites(env: Env): Sites {
  const s = env.SCHEME || "https";
  const p = env.PORT ? ":" + env.PORT : "";
  const r = env.ROOT_DOMAIN;
  return { www: `${s}://www.${r}${p}`, chat: `${s}://chat.${r}${p}`, apex: `${s}://${r}${p}` };
}
function htmlResponse(env: Env, build: (nonce: string) => string, status = 200, extra: Record<string, string> = {}, app = false): Response {
  const nonce = nonceValue();
  const S = sites(env);
  const csp = [
    "default-src 'none'",
    app ? `script-src 'self' 'nonce-${nonce}' 'wasm-unsafe-eval'` : `script-src 'nonce-${nonce}'`,
    "style-src 'unsafe-inline'",
    "connect-src 'self'",
    app ? "img-src 'self' data: blob:" : "img-src data:",
    ...(app ? ["worker-src 'self' blob:"] : []),
    `form-action 'self' ${S.chat}`,
    "base-uri 'none'",
    "frame-ancestors 'none'",
  ].join("; ");
  const h = new Headers({
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "same-origin",
    "x-robots-tag": "noindex, nofollow",
    "content-security-policy": csp,
  });
  for (const [k, v] of Object.entries(extra)) h.set(k, v);
  return new Response(build(nonce), { status, headers: h });
}
function redirect(url: string, status = 302, cookies: string[] = []): Response {
  const h = new Headers({ location: url, "cache-control": "no-store" });
  for (const c of cookies) h.append("set-cookie", c);
  return new Response(null, { status, headers: h });
}
function jsonErr(status: number, message: string, code?: string): Response {
  const error = code ? { message, code } : { message };
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

// ---------- rate limit (KV, per IP) ----------
async function rlGet(env: Env, ip: string): Promise<RateState> {
  const raw = await env.RL.get("rl:" + ip);
  if (!raw) return { fails: 0, first: 0, lockedUntil: 0 };
  try { return JSON.parse(raw); } catch { return { fails: 0, first: 0, lockedUntil: 0 }; }
}
async function rlFail(env: Env, ip: string): Promise<void> {
  const st = await rlGet(env, ip);
  const now = Math.floor(Date.now() / 1000);
  if (!st.first || now - st.first > WINDOW_SEC) { st.fails = 0; st.first = now; }
  st.fails += 1;
  if (st.fails >= MAX_FAILS) { st.lockedUntil = now + LOCK_SEC; st.fails = 0; st.first = 0; }
  await env.RL.put("rl:" + ip, JSON.stringify(st), { expirationTtl: LOCK_SEC + WINDOW_SEC });
}
async function rlLocked(env: Env, ip: string): Promise<number> {
  const st = await rlGet(env, ip);
  const now = Math.floor(Date.now() / 1000);
  return st.lockedUntil && st.lockedUntil > now ? st.lockedUntil - now : 0;
}
async function rlClear(env: Env, ip: string): Promise<void> { await env.RL.delete("rl:" + ip); }

// ---------- sign-in ----------
function lockedResponse(env: Env, secs: number, which: "login" | "otp"): Response {
  const mins = Math.max(1, Math.ceil(secs / 60));
  const msg = `Too many attempts. Please try again in about ${mins} minute${mins === 1 ? "" : "s"}.`;
  const build = (n: string) => (which === "otp" ? otpPage(env.BRAND, n, msg) : loginPage(env.BRAND, n, msg));
  return htmlResponse(env, build, 429, { "retry-after": String(secs) });
}

async function handleLoginStep1(request: Request, env: Env): Promise<Response> {
  const S = sites(env);
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  const lock = await rlLocked(env, ip);
  if (lock) return lockedResponse(env, lock, "login");
  const origin = request.headers.get("origin");
  if (origin && origin !== S.www) return htmlResponse(env, (n) => loginPage(env.BRAND, n, "Request not allowed."), 403);

  let ident = "", password = "";
  try {
    const form = await request.formData();
    ident = String(form.get("identifier") || "").slice(0, 128);
    password = String(form.get("password") || "").slice(0, 256);
  } catch {
    return htmlResponse(env, (n) => loginPage(env.BRAND, n, "Malformed request."), 400);
  }
  const users = loadUsers(env);
  const name = findUser(users, ident);
  const rec = name ? users[name] : null;
  let saltBytes = new Uint8Array(16), expected = new Uint8Array(32);
  try { if (rec) { saltBytes = b64decode(rec.pw_salt); expected = b64decode(rec.pw_hash); } } catch { /* ignore */ }
  const derived = await pbkdf2(password, saltBytes); // always computed to even out timing
  const ok = ctEqual(derived, expected) && !!rec;
  if (!ok) {
    await rlFail(env, ip);
    return htmlResponse(env, (n) => loginPage(env.BRAND, n, GENERIC_ERR), 401);
  }
  const pending = await makeToken(env, "p", name!, PENDING_SECONDS); // ok implies rec, so name is set
  return redirect(S.www + "/login/verify", 302, [cookieStr(env, PENDING_COOKIE, pending, PENDING_SECONDS, { path: "/login" })]);
}

async function handleLoginStep2(request: Request, env: Env): Promise<Response> {
  const S = sites(env);
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  const pd = await readToken(env, request, PENDING_COOKIE, "p");
  const user = pd && pd.u;
  if (!user) return redirect(S.www + "/login");
  const lock = await rlLocked(env, ip);
  if (lock) return lockedResponse(env, lock, "otp");
  const origin = request.headers.get("origin");
  if (origin && origin !== S.www) return htmlResponse(env, (n) => otpPage(env.BRAND, n, "Request not allowed."), 403);

  let code = "";
  try {
    const form = await request.formData();
    code = String(form.get("code") || "").replace(/\s+/g, "").slice(0, 16);
  } catch {
    return htmlResponse(env, (n) => otpPage(env.BRAND, n, "Malformed request."), 400);
  }
  const rec = loadUsers(env)[user];
  if (!rec) return redirect(S.www + "/login", 302, [cookieStr(env, PENDING_COOKIE, "", 0, { path: "/login" })]);

  const nowStep = Math.floor(Date.now() / 1000 / 30);
  const keyBytes = base32Decode(rec.totp_secret || "");
  const given = enc.encode(code);
  let matchedStep: number | null = null;
  for (const st of [nowStep - 1, nowStep, nowStep + 1]) {
    const expect = enc.encode(await totpAt(keyBytes, st));
    const eq = ctEqual(given, expect) && /^\d{6}$/.test(code);
    if (eq && matchedStep === null) matchedStep = st;
  }
  let ok = matchedStep !== null;
  if (ok) {
    const rk = `otp:${user}:${matchedStep}`;
    if (await env.RL.get(rk)) ok = false; // replay
    else await env.RL.put(rk, "1", { expirationTtl: 120 });
  }
  if (!ok) {
    await rlFail(env, ip);
    return htmlResponse(env, (n) => otpPage(env.BRAND, n, GENERIC_ERR), 401);
  }
  await rlClear(env, ip);
  const sid = b64urlEncode(crypto.getRandomValues(new Uint8Array(24)));
  await env.RL.put("sid:" + user, sid, { expirationTtl: SID_TTL }); // overwrites: any other device is signed out
  const session = await makeToken(env, "s", user, SESSION_SECONDS, sid);
  return redirect(S.chat + (uiMode(env) === "openwebui" ? "/__gw/enter" : "/"), 302, [
    cookieStr(env, SESSION_COOKIE, session, SESSION_SECONDS, { domain: true }),
    cookieStr(env, PENDING_COOKIE, "", 0, { path: "/login" }),
  ]);
}

// Sign out the current device only: the KV sid is removed only when it matches this device's sid.
async function endSession(env: Env, request: Request): Promise<void> {
  const sess = await getSession(env, request);
  if (sess.state === "ok") {
    const cur = await env.RL.get("sid:" + sess.user);
    if (cur && ctEqual(enc.encode(cur), enc.encode(sess.sid))) await env.RL.delete("sid:" + sess.user);
  }
}

// ---------- files (per-user, KV-backed) ----------
function json(status: number, obj: unknown): Response {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff" },
  });
}
function newId(): string {
  return b64urlEncode(crypto.getRandomValues(new Uint8Array(18)));
}
function truncUtf8(s: string, maxBytes: number): string {
  s = String(s);
  while (enc.encode(s).length > maxBytes) s = s.slice(0, -1);
  return s;
}
function cleanName(name: string | undefined): string {
  const n = String(name || "file").replace(/[\u0000-\u001f\u007f\/\\]/g, "_").trim() || "file";
  return truncUtf8(n, 300);
}
function cleanType(t: string | undefined): string {
  t = String(t || "").toLowerCase().split(";")[0].trim();
  return /^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(t) && t.length < 100 ? t : "application/octet-stream";
}
const INLINE_TYPES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"]);
const TEXT_EXT = /\.(txt|md|markdown|csv|tsv|json|log|yaml|yml|ini|toml|cfg|conf|env|sql|css|js|mjs|cjs|ts|tsx|jsx|py|rb|go|rs|java|kt|c|h|cc|cpp|hpp|cs|php|sh|bash|zsh|ps1|swift|scala|r|lua|pl|dart|vue|svelte|gradle|properties|tex|bat)$/i;
const DANGEROUS = /(html|svg|xml|xhtml|javascript)/i;
function contentDisposition(kind: "inline" | "attachment", name: string): string {
  const ascii = name.replace(/[^A-Za-z0-9._ ()-]/g, "_").slice(0, 150) || "file";
  const star = encodeURIComponent(name).replace(/['()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase());
  return `${kind}; filename="${ascii}"; filename*=UTF-8''${star}`;
}
async function listUserFiles(env: Env, user: string): Promise<FileInfo[]> {
  const out: FileInfo[] = [];
  let cursor: string | null | undefined;
  do {
    const r = await env.FILES.list<FileMeta>({ prefix: `files/${user}/`, cursor, limit: 1000 });
    for (const k of r.keys) {
      const m: Partial<FileMeta> = k.metadata || {};
      out.push({ id: k.name.split("/").pop()!, name: m.n || "file", type: m.t || "application/octet-stream", size: m.s || 0, uploaded: m.u || 0, expires: k.expiration ? k.expiration * 1000 : null });
    }
    cursor = r.list_complete ? null : r.cursor;
  } while (cursor);
  out.sort((a, b) => b.uploaded - a.uploaded);
  return out;
}
const LIMITS = { maxFileBytes: FILE_MAX_BYTES, quotaBytes: QUOTA_BYTES, quotaFiles: QUOTA_FILES, retentionDays: FILE_TTL / 86400 };

async function filesApi(request: Request, env: Env, url: URL, user: string, S: Sites): Promise<Response> {
  const m = url.pathname.match(/^\/api\/files(?:\/([A-Za-z0-9_-]{16,64}))?\/?$/);
  if (!m) return jsonErr(404, "未找到该接口。");
  const id = m[1];
  const prefix = `files/${user}/`;
  const method = request.method;
  if (method === "POST" || method === "DELETE") {
    const origin = request.headers.get("origin");
    if (origin && origin !== S.chat) return jsonErr(403, "不允许的请求来源。");
  }
  if (!id && method === "GET") {
    const files = await listUserFiles(env, user);
    return json(200, { files, usage: { bytes: files.reduce((a, f) => a + f.size, 0), count: files.length }, limits: LIMITS });
  }
  if (!id && method === "POST") {
    const len = Number(request.headers.get("content-length") || 0);
    if (len > FILE_MAX_BYTES + 64 * 1024) return jsonErr(413, `文件过大，单个文件不能超过 ${FILE_MAX_BYTES / 1048576} MB。`);
    let form: FormData;
    try { form = await request.formData(); } catch { return jsonErr(400, "上传请求格式不正确。"); }
    const f = form.get("file");
    if (!f || typeof f === "string") return jsonErr(400, "没有收到文件。");
    if (f.size === 0) return jsonErr(400, "文件内容为空。");
    if (f.size > FILE_MAX_BYTES) return jsonErr(413, `文件过大，单个文件不能超过 ${FILE_MAX_BYTES / 1048576} MB。`);
    const files = await listUserFiles(env, user);
    const used = files.reduce((a, x) => a + x.size, 0);
    if (files.length >= QUOTA_FILES) return jsonErr(413, `文件数量已达上限（${QUOTA_FILES} 个），请先删除一些文件后再试。`);
    if (used + f.size > QUOTA_BYTES) return jsonErr(413, `存储空间已满（上限 ${QUOTA_BYTES / 1048576} MB），请先删除一些文件后再试。`);
    const fid = newId();
    const meta = { n: cleanName(f.name), t: cleanType(f.type), s: f.size, u: Date.now() };
    await env.FILES.put(prefix + fid, await f.arrayBuffer(), { expirationTtl: FILE_TTL, metadata: meta });
    return json(201, { id: fid, name: meta.n, type: meta.t, size: meta.s, uploaded: meta.u, expires: meta.u + FILE_TTL * 1000 });
  }
  if (id && (method === "GET" || method === "HEAD")) {
    const { value, metadata } = await env.FILES.getWithMetadata<FileMeta>(prefix + id, { type: "stream" });
    if (!value) return jsonErr(404, "文件不存在或已过期。");
    const meta: Partial<FileMeta> = metadata || {};
    const name = meta.n || "file";
    const type = cleanType(meta.t);
    const wantInline = url.searchParams.get("inline") === "1";
    const h = new Headers({
      "cache-control": "private, no-store",
      "x-content-type-options": "nosniff",
      "content-security-policy": "default-src 'none'; sandbox",
      "x-frame-options": "DENY",
      "cross-origin-resource-policy": "same-origin",
    });
    if (meta.s) h.set("content-length", String(meta.s));
    const dangerous = DANGEROUS.test(type) || /\.(html?|svg|xhtml|xml)$/i.test(name);
    if (wantInline && !dangerous && INLINE_TYPES.has(type)) {
      h.set("content-type", type);
      h.set("content-disposition", contentDisposition("inline", name));
    } else if (wantInline && !dangerous && (type.startsWith("text/") || type === "application/json" || TEXT_EXT.test(name))) {
      h.set("content-type", "text/plain; charset=utf-8");
      h.set("content-disposition", contentDisposition("inline", name));
    } else {
      h.set("content-type", "application/octet-stream");
      h.set("content-disposition", contentDisposition("attachment", name));
    }
    return new Response(method === "HEAD" ? null : value, { status: 200, headers: h });
  }
  if (id && method === "DELETE") {
    const exists = await env.FILES.getWithMetadata(prefix + id, { type: "stream" });
    if (!exists.value) return jsonErr(404, "文件不存在或已过期。");
    try { await exists.value.cancel(); } catch { /* ignore */ }
    await env.FILES.delete(prefix + id);
    return new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
  }
  return jsonErr(405, "不支持的请求方法。");
}

// ---------- API proxy ----------
async function proxy(request: Request, env: Env, url: URL): Promise<Response> {
  const h = new Headers();
  h.set("accept-encoding", "identity"); // no compression between the Worker and the engine, so SSE chunks are not buffered
  for (const k of ["content-type", "accept"]) {
    const v = request.headers.get(k);
    if (v) h.set(k, v);
  }
  const len = Number(request.headers.get("content-length") || 0);
  if (len > PROXY_MAX_BYTES) return jsonErr(413, `消息内容过大，无法发送（上限 ${PROXY_MAX_BYTES / 1048576} MB）。请移除部分附件后重试。`);
  if (len) h.set("content-length", String(len));
  const init: RequestInit = { method: request.method, headers: h, redirect: "manual" };
  if (!["GET", "HEAD"].includes(request.method)) init.body = request.body;
  let resp: Response;
  try {
    resp = await fetch(env.ORIGIN + url.pathname + url.search, init);
  } catch {
    return jsonErr(502, "服务暂时不可用（源站可能已离线），请稍后再试。");
  }
  if (resp.status >= 520 && resp.status <= 530 || [502, 503, 504].includes(resp.status)) {
    return jsonErr(502, "服务暂时不可用（源站可能已离线），请稍后再试。");
  }
  const rh = new Headers();
  const ct = resp.headers.get("content-type");
  if (ct) rh.set("content-type", ct);
  rh.set("cache-control", "no-cache, no-transform");
  rh.set("x-accel-buffering", "no");
  // content-length / content-encoding from the engine are intentionally not copied; the body is passed through unbuffered
  return new Response(resp.body, { status: resp.status, headers: rh });
}

function uiMode(env: Env): "builtin" | "openwebui" { return env.UI_MODE === "builtin" ? "builtin" : "openwebui"; }

// ---------- Open WebUI mode (chat host) ----------
const OWU_SIGNED_OUT = "尚未登录或登录已过期，请重新登录。";
function owuJson(status: number, message: string, code?: string, cookies: string[] = []): Response {
  const r = jsonErr(status, message, code);
  const h = securityHeaders(new Headers(r.headers));
  for (const c of cookies) h.append("set-cookie", c);
  return new Response(r.body, { status, headers: h });
}
function owuStateResetCookies(env: Env): [string, string] {
  // Open WebUI keeps its own JWT in the host-only "token" cookie (+ localStorage); drop it so the next
  // page load signs in again through the trusted headers as the current gateway user.
  const sec = secureFlag(env) ? "; Secure" : "";
  return [`token=; Path=/; Max-Age=0; SameSite=Lax${sec}`, `${OWU_USER_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax${sec}`];
}
function owuOffline(env: Env, request: Request): Response {
  if (isNavigation(request)) {
    const r = htmlResponse(env, () => `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>服务暂时不可用</title><style>body{font-family:-apple-system,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;background:#f6f7f9;color:#1f2933;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0}main{background:#fff;padding:32px 36px;border-radius:14px;box-shadow:0 4px 24px rgba(0,0,0,.08);max-width:420px}a{color:#2563eb}</style></head><body><main><h1>服务暂时不可用</h1><p>AI 服务暂时无法连接，可能正在启动或源站已离线，请稍后刷新重试。</p><p><a href="/">刷新</a> · <a href="/logout">退出登录</a></p></main></body></html>`, 502);
    securityHeaders(r.headers);
    return r;
  }
  return owuJson(502, "服务暂时不可用（源站可能已离线），请稍后再试。");
}
async function owuChat(request: Request, env: Env, url: URL, S: Sites, clear: ClearCookie): Promise<Response> {
  const nav = isNavigation(request);
  const resetData = { "clear-site-data": '"storage"' };
  if (url.pathname === "/logout") {
    await endSession(env, request);
    const reason = url.searchParams.get("reason") === "signed_out" ? "/login?reason=signed_out" : "/";
    const r = redirect(S.www + reason, 302, [clear(), ...owuStateResetCookies(env)]);
    r.headers.set("clear-site-data", resetData["clear-site-data"]);
    return r;
  }
  const sess = await getSession(env, request);
  if (sess.state === "kicked") {
    if (nav) {
      const r = redirect(S.www + "/login?reason=signed_out", 302, [clear(), ...owuStateResetCookies(env)]);
      r.headers.set("clear-site-data", resetData["clear-site-data"]);
      return r;
    }
    // keep the (now useless) cookie so the next page load can still tell the user why they were signed out
    return owuJson(401, KICKED_JSON, "signed_out");
  }
  if (sess.state !== "ok") {
    if (nav) return redirect(S.www + "/login");
    return owuJson(401, OWU_SIGNED_OUT, "signed_out");
  }
  const user = sess.user;
  // Cross-site requests and cross-site WebSocket upgrades are refused (CSRF / CSWSH).
  const origin = request.headers.get("origin");
  const isWs = (request.headers.get("upgrade") || "").toLowerCase() === "websocket";
  if (origin && origin !== S.chat && (isWs || !["GET", "HEAD", "OPTIONS"].includes(request.method))) {
    return owuJson(403, "不允许的请求来源。");
  }
  // gw_u binds the browser's Open WebUI state to user + role; a role change in OWU_ADMINS changes the value,
  // so the browser re-enters, drops its old Open WebUI token and signs in again with the new X-Auth-Role.
  const gwTag = `${user}.${owuIdentity(env, user).role}`;
  if (url.pathname === "/__gw/enter") {
    // Fresh sign-in: wipe any Open WebUI state left by a previous account in this browser, then open it.
    const sec = secureFlag(env) ? "; Secure" : "";
    const r = htmlResponse(env, (n) => `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>正在进入…</title></head><body><p>正在进入…</p><script nonce="${n}">try{localStorage.clear();sessionStorage.clear()}catch(e){}location.replace("/")</script></body></html>`, 200);
    r.headers.append("set-cookie", owuStateResetCookies(env)[0]);
    r.headers.append("set-cookie", `${OWU_USER_COOKIE}=${gwTag}; Path=/; Max-Age=${SESSION_SECONDS}; HttpOnly; SameSite=Lax${sec}`);
    r.headers.set("clear-site-data", resetData["clear-site-data"]);
    securityHeaders(r.headers);
    return r;
  }
  if (readCookie(request, OWU_USER_COOKIE) !== gwTag) {
    // Browser state belongs to another (or no recorded) account: re-enter before anything reaches Open WebUI.
    if (nav) return redirect(S.chat + "/__gw/enter");
    return owuJson(401, OWU_SIGNED_OUT, "signed_out", owuStateResetCookies(env));
  }
  const len = Number(request.headers.get("content-length") || 0);
  if (len > 100 * 1024 * 1024) return owuJson(413, "上传内容过大（上限 100 MB）。");
  const out = await owuProxy(request, env, url, user, [SESSION_COOKIE, PENDING_COOKIE, OWU_USER_COOKIE]);
  if (out.error) return owuOffline(env, request);
  return out.resp;
}

// ---------- entry ----------
export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const host = url.hostname.toLowerCase();
    const root = env.ROOT_DOMAIN;
    const S = sites(env);
    const clear: ClearCookie = (path = "/") => cookieStr(env, SESSION_COOKIE, "", 0, { domain: true, path });

    // HTTPS only: any plain-http request is redirected (the edge certificate covers all hostnames).
    if (url.protocol === "http:" && (env.SCHEME || "https") === "https") {
      return redirect("https://" + url.host + url.pathname + url.search, 301);
    }
    if (host === root) return redirect(S.www + url.pathname + url.search, 301);

    if (host === "www." + root) {
      const p = url.pathname;
      if (p === "/logout") {
        await endSession(env, request);
        return redirect(S.www + "/", 302, [clear(), cookieStr(env, PENDING_COOKIE, "", 0, { path: "/login" })]);
      }
      if (p === "/robots.txt") return new Response("User-agent: *\nDisallow: /\n", { headers: { "content-type": "text/plain" } });
      if (p === "/" && request.method === "GET") return htmlResponse(env, (n) => homePage(env.BRAND, n));
      if (p === "/login") {
        if (request.method === "POST") return handleLoginStep1(request, env);
        const sess = await getSession(env, request);
        if (sess.state === "ok") return redirect(S.chat + "/");
        const kicked = sess.state === "kicked" || url.searchParams.get("reason") === "signed_out";
        return htmlResponse(env, (n) => loginPage(env.BRAND, n, kicked ? KICKED_MSG : ""), 200, kicked ? { "set-cookie": clear() } : {});
      }
      if (p === "/login/verify") {
        if (request.method === "POST") return handleLoginStep2(request, env);
        const pend = await readToken(env, request, PENDING_COOKIE, "p");
        if (!pend) return redirect(S.www + "/login");
        return htmlResponse(env, (n) => otpPage(env.BRAND, n));
      }
      return htmlResponse(env, (n) => messagePage(env.BRAND, n, "Page not found", "The page you requested does not exist."), 404);
    }

    if (host === "chat." + root && uiMode(env) === "openwebui") return owuChat(request, env, url, S, clear);

    if (host === "chat." + root) {
      if (url.pathname === "/logout") {
        await endSession(env, request);
        const reason = url.searchParams.get("reason") === "signed_out" ? "/login?reason=signed_out" : "/";
        return redirect(S.www + reason, 302, [clear()]);
      }
      const sess = await getSession(env, request);
      const user = sess.state === "ok" ? sess.user : null;
      const isApi = url.pathname.startsWith("/v1/") || url.pathname.startsWith("/api/") || url.pathname.startsWith("/_static/");
      if (isApi && sess.state === "kicked") {
        const r = jsonErr(401, KICKED_JSON, "signed_out");
        r.headers.append("set-cookie", clear());
        return r;
      }
      if (isApi && !user) return jsonErr(401, "尚未登录或登录已过期，请重新登录。");
      if (url.pathname.startsWith("/api/files")) return filesApi(request, env, url, user!, S); // isApi && !user returned above
      if (url.pathname.startsWith("/_static/")) {
        if (request.method !== "GET") return jsonErr(405, "不支持的请求方法。");
        const a = await env.ASSETS.fetch(new Request(url.toString(), { method: "GET" }));
        const h = new Headers(a.headers);
        h.set("cache-control", "private, max-age=3600");
        h.set("x-content-type-options", "nosniff");
        return new Response(a.body, { status: a.status, headers: h });
      }
      if (url.pathname.startsWith("/v1/")) {
        if (sess.state === "kicked") {
          const r = jsonErr(401, KICKED_JSON, "signed_out");
          r.headers.append("set-cookie", clear());
          return r;
        }
        if (!user) return jsonErr(401, "尚未登录或登录已过期，请重新登录。");
        if (!["GET", "POST", "HEAD"].includes(request.method)) return jsonErr(405, "不支持的请求方法。");
        const origin = request.headers.get("origin");
        if (request.method === "POST" && origin && origin !== S.chat) return jsonErr(403, "不允许的请求来源。");
        return proxy(request, env, url);
      }
      if (sess.state === "kicked") return redirect(S.www + "/login?reason=signed_out", 302, [clear()]);
      if (!user) return redirect(S.www + "/login");
      if (url.pathname === "/") return htmlResponse(env, (n) => chatPage(env.BRAND, user, n), 200, {}, true);
      return redirect(S.chat + "/");
    }

    return new Response("Not found", { status: 404 });
  },
} satisfies ExportedHandler<Env>;
