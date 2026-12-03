# Changelog

## Unreleased

- Worker ported to TypeScript (strict mode, `@cloudflare/workers-types`), type-checked in CI. `wrangler deploy` compiles it, so there is no build step. Behaviour is unchanged. **If you already have a `worker/wrangler.jsonc`, change `"main"` to `"src/index.ts"`** (as in `wrangler.example.jsonc`).
- Worker unit tests (`cd worker && npm test`; Node's built-in test runner, in-memory KV, mocked Open WebUI) for password + TOTP sign-in, TOTP replay, rate limiting and lockout, single session, identity-header stripping, the upstream secret, gate rejections and redirects. They run in CI.
- Fix: the Worker moved upstream redirects onto the chat host by string prefix, so a `Location` on a look-alike host such as `https://gate-x.example.com.evil.test/` became `https://chat.example.com.evil.test/`. Only redirects to the gate origin itself are rewritten now; others pass through unchanged.

## 0.1.0 - unreleased

- `nestgate` CLI: `init`, `up`, `down`, `restart`, `status`, `doctor`, `logs`, `model`, `admin`, `url`, `share`, `autostart`, `uninstall`
- Modes: `local`, `tunnel` (Open WebUI login), `worker` (Cloudflare Worker with password + TOTP, behind a shared-secret gate)
- Open WebUI pinned to 0.13.5, started offline, with LM Studio embeddings and a first-boot admin
- RAM-based model recommendations (Qwen3.5 MLX 4-bit, 2B to 122B-A10B), resumable downloads straight from Hugging Face
- Gate security tests and a stubbed end-to-end CLI test, run in CI on macOS and Linux
