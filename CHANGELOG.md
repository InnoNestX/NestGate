# Changelog

## 0.3.0 - unreleased

- `nestgate unlock`: refusal removal that keeps capability — causal scope (remove the direction only from the layer where it forms onward), read-side orthogonalization (later readers cannot see it, through their norm scale), sandwich-norm correction, 8-bit storage for edited matrices of MLX 4-bit models. Gemma 4 E4B: refusals 94% → 2%, over-refusal 10% → 0%, no significant change on six capability benchmarks. Method and data: `docs/FINDINGS.md`.
- `nestgate bench`: full suite (refusal, broken answers, over-refusal, GSM8K, MMLU-Pro, IFEval, HumanEval + one self-repair round) with an acceptance verdict against the original model; each model runs in its own process.
- `nestgate boost`: OpenAI-compatible test-time-compute proxy (`@cot`, `@sc<N>` majority vote, `@verify`); Open WebUI is pointed at it when on.
- `nestgate pause` / `resume`: free the GPU for experiments and bring chat back.
- Streaming checkpoint editor: edits safetensors in place by byte range (headers and offsets unchanged), so single-file checkpoints larger than RAM can be edited.
- Architecture checks with tiny random models for Qwen3.5/3.8 (dense, MoE, hybrid attention), Gemma 4 (E-series, dense, MoE), gpt-oss and Mistral Small 3.2.
- `docs/ROADMAP.md`: layer pruning, distillation, self-improvement; how to contribute.

## Unreleased (0.2)

- Worker ported to TypeScript (strict mode, `@cloudflare/workers-types`), type-checked in CI. `wrangler deploy` compiles it, so there is no build step. Behaviour is unchanged. **If you already have a `worker/wrangler.jsonc`, change `"main"` to `"src/index.ts"`** (as in `wrangler.example.jsonc`).
- Worker unit tests (`cd worker && npm test`; Node's built-in test runner, in-memory KV, mocked Open WebUI) for password + TOTP sign-in, TOTP replay, rate limiting and lockout, single session, identity-header stripping, the upstream secret, gate rejections and redirects. They run in CI.
- Fix: the Worker moved upstream redirects onto the chat host by string prefix, so a `Location` on a look-alike host such as `https://gate-x.example.com.evil.test/` became `https://chat.example.com.evil.test/`. Only redirects to the gate origin itself are rewritten now; others pass through unchanged.

## 0.1.0 - unreleased

- `nestgate` CLI: `init`, `up`, `down`, `restart`, `status`, `doctor`, `logs`, `model`, `admin`, `url`, `share`, `autostart`, `uninstall`
- Modes: `local`, `tunnel` (Open WebUI login), `worker` (Cloudflare Worker with password + TOTP, behind a shared-secret gate)
- Open WebUI pinned to 0.13.5, started offline, with LM Studio embeddings and a first-boot admin
- RAM-based model recommendations (Qwen3.5 MLX 4-bit, 2B to 122B-A10B), resumable downloads straight from Hugging Face
- Gate security tests and a stubbed end-to-end CLI test, run in CI on macOS and Linux
