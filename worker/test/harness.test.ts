// The test harness itself: the TOTP generator must match RFC 6238, and MemoryKV must expire keys
// the way Workers KV does, or the sign-in tests below would prove nothing.
import { afterEach, describe, it } from "node:test";
import assert from "node:assert/strict";
import { MemoryKV, base32Decode, base32Encode, clock, totp } from "./helpers.ts";

describe("harness: RFC 6238 TOTP", () => {
  // RFC 6238 appendix B, SHA-1 key "12345678901234567890", 8 digits
  const secret = base32Encode(new TextEncoder().encode("12345678901234567890"));
  const vectors: [number, string][] = [
    [59, "94287082"],
    [1111111109, "07081804"],
    [1111111111, "14050471"],
    [1234567890, "89005924"],
    [2000000000, "69279037"],
    [20000000000, "65353130"],
  ];

  it("matches the RFC test vectors", async () => {
    for (const [t, want] of vectors) {
      assert.equal(await totp(secret, t * 1000, 8), want, `T=${t}`);
      assert.equal(await totp(secret, t * 1000), want.slice(2), `T=${t}, 6 digits`);
    }
  });

  it("round-trips base32 like manage_users.py secrets (no padding)", () => {
    const bytes = crypto.getRandomValues(new Uint8Array(20));
    const s = base32Encode(bytes);
    assert.match(s, /^[A-Z2-7]{32}$/);
    assert.deepEqual([...base32Decode(s)], [...bytes]);
  });
});

describe("harness: MemoryKV", () => {
  afterEach(() => clock.restore());

  it("expires keys after expirationTtl and rejects TTLs under 60 s", async () => {
    clock.set(1_000_000_000_000);
    const kv = new MemoryKV();
    await kv.put("a", "1", { expirationTtl: 120 });
    assert.equal(await kv.get("a"), "1");
    clock.advance(119);
    assert.equal(await kv.get("a"), "1");
    clock.advance(1);
    assert.equal(await kv.get("a"), null);
    await assert.rejects(kv.put("b", "1", { expirationTtl: 30 }), /60 second minimum/);
  });

  it("lists by prefix with metadata, expiration and cursors", async () => {
    clock.set(1_000_000_000_000);
    const kv = new MemoryKV();
    for (let i = 0; i < 5; i++) await kv.put(`files/u/${i}`, new Uint8Array([i]), { expirationTtl: 60, metadata: { n: `f${i}` } });
    await kv.put("other", "x");
    const first = (await kv.list({ prefix: "files/u/", limit: 3 })) as { keys: { name: string; expiration?: number; metadata?: unknown }[]; list_complete: boolean; cursor?: string };
    assert.deepEqual(first.keys.map((k) => k.name), ["files/u/0", "files/u/1", "files/u/2"]);
    assert.equal(first.list_complete, false);
    assert.deepEqual(first.keys[0]?.metadata, { n: "f0" });
    assert.equal(first.keys[0]?.expiration, 1_000_000_000 + 60);
    const rest = (await kv.list({ prefix: "files/u/", cursor: first.cursor ?? null })) as { keys: { name: string }[]; list_complete: boolean };
    assert.deepEqual(rest.keys.map((k) => k.name), ["files/u/3", "files/u/4"]);
    assert.equal(rest.list_complete, true);
    const { value, metadata } = await kv.getWithMetadata("files/u/4", { type: "arrayBuffer" });
    assert.deepEqual([...new Uint8Array(value as ArrayBuffer)], [4]);
    assert.deepEqual(metadata, { n: "f4" });
    await kv.delete("files/u/4");
    assert.equal(kv.has("files/u/4"), false);
  });
});
