# Changelog

## 0.1.0 - unreleased

- `nestgate` CLI: `init`, `up`, `down`, `restart`, `status`, `doctor`, `logs`, `model`, `admin`, `url`, `share`, `autostart`, `uninstall`
- Modes: `local`, `tunnel` (Open WebUI login), `worker` (Cloudflare Worker with password + TOTP, behind a shared-secret gate)
- Open WebUI pinned to 0.13.5, started offline, with LM Studio embeddings and a first-boot admin
- RAM-based model recommendations (Qwen3.5 MLX 4-bit, 2B to 122B-A10B), resumable downloads straight from Hugging Face
- Gate security tests and a stubbed end-to-end CLI test, run in CI on macOS and Linux
