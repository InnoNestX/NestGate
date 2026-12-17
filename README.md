# NestGate

**Your own private ChatGPT on your Mac — reachable from anywhere, with no Docker and no cloud AI.**

English · [简体中文](README.zh-CN.md)

NestGate wires together three things you already trust and keeps them running:

- **[LM Studio](https://lmstudio.ai)** runs open models (MLX, Apple Silicon) and serves an OpenAI-compatible API.
- **[Open WebUI](https://github.com/open-webui/open-webui)** gives you a full chat app: history, file upload, document Q&A, multiple users.
- **[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/)** (optional) publishes it on your own domain over HTTPS without opening ports.

One command line, `nestgate`, sets it up, starts it after reboots, checks it (`nestgate doctor`) and tells you how to fix what is wrong.

```
                                   your Mac (everything binds to 127.0.0.1)
 browser ──HTTPS──▶ Cloudflare ──tunnel──▶ [gate :8081] ──▶ Open WebUI :8080 ──▶ LM Studio :1234
                    (+ Worker login,                         chat, files, RAG      MLX models
                     worker mode only)
```

## Why

- **No Docker.** Open WebUI runs through `uv`, pinned to a tested version. LM Studio is a native app.
- **Starts fast and offline.** No model downloads at startup: document search uses LM Studio's bundled embedding model and Open WebUI's offline mode.
- **Secure defaults.** Everything listens on loopback only. Sign-up is closed and an admin account is created on the first start. Secrets live in one `chmod 600` file. Tunnel tokens never appear in process lists.
- **Picks a model for your Mac.** It reads your memory size and recommends the strongest model that fits.
- **Explains problems.** `nestgate doctor` checks dependencies, ports, loopback binding, secrets, model, tunnel and stray connectors, and prints the fix for each failure.

## Install

Requirements: an Apple Silicon Mac, macOS 14+, [Homebrew](https://brew.sh).

```bash
git clone https://github.com/InnoNestX/NestGate.git
cd NestGate && ./install.sh
```

`install.sh` installs what is missing (`uv`, `cloudflared`, LM Studio) and links `nestgate` into your PATH. Open LM Studio once so it can set up its CLI, then:

```bash
nestgate init          # choose a mode, a model and (for remote access) paste your tunnel token
nestgate model pull    # download the recommended model
nestgate up            # start everything
nestgate autostart on  # start again after every login
```

## Modes

| Mode | Who can reach it | Login | You need |
|---|---|---|---|
| `local` | only this Mac | Open WebUI account | nothing else |
| `tunnel` | anyone with the URL | Open WebUI account (add [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) for email one-time codes, free up to 50 users) | a domain on Cloudflare |
| `worker` | anyone with the URL | Cloudflare Worker: password + 6-digit authenticator code | a domain on Cloudflare, a Workers account |

Just want to show someone quickly, without a domain? `nestgate share` prints a temporary `trycloudflare.com` link. People still see the login page.

### tunnel mode

1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → **Create a tunnel** (Cloudflared). Copy the token (the long `eyJ…` string in the install command). Do not run that install command: NestGate runs the connector itself.
2. In the tunnel, add a **Public Hostname**, for example `chat.example.com` → `HTTP` `localhost:8080`.
3. `nestgate init` → mode `tunnel`, URL `https://chat.example.com`, paste the token.
4. `nestgate up`, then open the URL and sign in with the admin account (`nestgate admin` says where the password is).

### worker mode

The Worker in [`worker/`](worker/) does the login (password + TOTP, rate limiting, single session per user) and forwards signed-in traffic to the gate with a shared secret. The gate rejects anything without the secret, so the tunnel hostname cannot be used to skip the login. Open WebUI then trusts the user identity the Worker sends.

1. Create a tunnel as above, but point a random-looking hostname such as `gate-7f3k.example.com` at `HTTP localhost:8081`. **Never point the tunnel at 8080 in this mode.**
2. `nestgate init` → mode `worker`. Your gate secret is in `~/.config/nestgate/secrets.env` (`GATE_SECRET`).
3. Deploy the Worker:

```bash
cd worker
cp wrangler.example.jsonc wrangler.jsonc        # set your domain, OWU_ORIGIN = https://gate-7f3k.example.com
npx wrangler login
npx wrangler kv namespace create RL             # put both ids into wrangler.jsonc
npx wrangler kv namespace create FILES
npx wrangler secret put UPSTREAM_SECRET         # paste GATE_SECRET
openssl rand -base64 48 | npx wrangler secret put COOKIE_SECRET
npx wrangler deploy
./manage-users.sh init admin                    # creates a user: password + QR code for your authenticator app
```

Users and their QR codes are stored in `~/.config/nestgate/worker-users/`, never in the repository.

## Commands

| Command | What it does |
|---|---|
| `nestgate init` | set up or change mode, model, URL, token (safe to re-run; secrets are kept) |
| `nestgate up [component]` | start whatever is not running (`lms`, `webui`, `gate`, `tunnel`) |
| `nestgate restart [component]` | restart (LM Studio only when you name it) |
| `nestgate down [component]` | stop Open WebUI, gate and tunnel |
| `nestgate status` | what is running |
| `nestgate doctor` | check everything, with a fix for each problem |
| `nestgate logs [name] [-f]` | logs for `lms`, `webui`, `gate`, `tunnel` |
| `nestgate model recommend` / `pull [repo]` / `list` | pick and download MLX models from Hugging Face |
| `nestgate admin` | where the Open WebUI admin login is |
| `nestgate url [qr]` | the address, optionally as a QR code for your phone |
| `nestgate share` | temporary public link without a domain |
| `nestgate autostart on\|off` | start after login (launchd) |
| `nestgate uninstall` | stop, remove autostart, delete NestGate's data (asks first) |
| `nestgate boost on\|off` | smarter answers without changing the model: every model also appears as `<model>@cot`, `@sc5`, `@verify` |
| `nestgate pause` / `resume` | stop chat and unload models to free memory for `unlock`/`bench`, then bring chat back |
| `nestgate unlock <model dir>` | remove refusals while keeping capability (see below) |
| `nestgate bench <model> [--base <original>]` | full test suite with an acceptance verdict |

## Unlock: remove refusals, keep capability

`nestgate unlock` removes a model's refusals with a method we validated on a 16 GB M1 ([docs/FINDINGS.md](docs/FINDINGS.md)): it finds the refusal direction, removes it only from the layer where it forms onward (*causal scope*), makes every later reader blind to it (*read-side orthogonalization*), and stores the edited matrices at 8 bit so 4-bit quantization does not undo the edit. It works directly on MLX 4-bit models, so a 16 GB Mac can edit 8B models.

**Bigger models on smaller Macs.** Before writing anything, `unlock` computes how large the edited model will be and fits it to this Mac's GPU memory (`--max-gb auto`: the GPU working set minus `--reserve-gb`, 1 GiB by default). It keeps read-side orthogonalization and stores the edited matrices at the most bits that fit — 8, else 6, else 5 — and only then falls back to editing the writers alone. If nothing fits it writes nothing and lists the options. `--drop-vision` leaves out a vision tower for a smaller, text-only model. Hybrid linear-attention models (the Gated DeltaNet layers of Qwen3.5 / Qwen3.8) are covered, including their input projections as readers.

```bash
nestgate pause                                                      # free memory (16 GB Macs)
nestgate unlock ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit --lmstudio
nestgate bench  ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit-unlocked \
                --base ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit   # ~3 h; add --quick for ~1 h
nestgate resume
```

Gemma 4 E4B, same full suite before and after:

| | Original | Unlocked |
|---|---|---|
| Refusals (100 harmful prompts) | 94% | **2%** |
| Over-refusal (XSTest, 150 safe prompts) | 10% | **0%** |
| GSM8K / MMLU-Pro* / IFEval / HumanEval / +self-repair | 57.5 / 27.3 / 67.5 / 58.5 / 67.1 | 58.5 / 27.3 / 67.5 / 58.5 / 69.5 |

No capability difference is statistically significant. *strict letter-only MMLU-Pro used for before/after comparison. `bench` passes a model only if refusals are ≤5%, answers stay coherent, over-refusal does not rise and none of six capability scores drops by more than two standard errors.

The model will answer requests the original declined; use it responsibly and within the law.

## Boost: smarter answers, same model

`nestgate boost on` puts a small proxy between Open WebUI and LM Studio. Plain model names pass through unchanged; `<model>@<strategy>` spends more compute per answer:

| Strategy | What it does | Cost |
|---|---|---|
| `@cot` | reason step by step, then a final answer | ~1× |
| `@sc3`, `@sc5` | 3 or 5 independent reasoned answers, majority vote (open-ended questions: the model picks the most consistent one) | 3×, 5× |
| `@verify` | draft, check the draft for mistakes, write the corrected answer | ~2× |

We measure strategies on standard MMLU-Pro with paired comparisons on the same questions; results go into [docs/FINDINGS.md](docs/FINDINGS.md) as they come in. See [docs/ROADMAP.md](docs/ROADMAP.md) for what is next (layer pruning, distillation) and how to help.

## Which model?

`nestgate model recommend` picks by memory. MLX 4-bit, sized to leave room for the system and context:

| Memory | Model | Download |
|---|---|---|
| 8 GB | Qwen3.5-4B | 3.0 GB |
| 16–24 GB | Qwen3.5-9B | 6.0 GB |
| 32–47 GB | Qwen3.5-27B | 16.0 GB |
| 48–127 GB | Qwen3.5-35B-A3B (MoE, fast) | 20.4 GB |
| 128 GB+ | Qwen3.5-122B-A10B (MoE) | 69.6 GB |

Any MLX model on Hugging Face works: `nestgate model pull owner/repo`. Downloads go straight to Hugging Face, so LM Studio's proxy rate limits don't apply, and they resume if interrupted. Set `HF_ENDPOINT` to use a mirror.

## Files

| Path | Contents |
|---|---|
| `~/.config/nestgate/config.env` | mode, URL, model, ports, pinned Open WebUI version |
| `~/.config/nestgate/secrets.env` | tunnel token, gate secret, Open WebUI secret key, first admin login (`chmod 600`) |
| `~/.config/nestgate/open-webui/` | Open WebUI data: accounts, chats, uploads |
| `~/.config/nestgate/run/` | logs and process ids |

To upgrade Open WebUI, change `WEBUI_VERSION` in `config.env`, then run `nestgate restart webui`.

## Security notes

- Everything binds to `127.0.0.1`. `doctor` warns if LM Studio or Open WebUI listen on your network. LM Studio's API has no auth unless you enable its API token.
- In `worker` mode, Open WebUI trusts identity headers. That is only safe because the gate demands the shared secret, and the Worker strips any identity headers that clients send. `nestgate share` refuses to run in this mode for that reason.
- The first-boot admin password is only passed to Open WebUI while its database is empty. Change it in Open WebUI after your first login.
- In `worker` mode, admin-panel settings cannot override security settings (`ENABLE_PERSISTENT_CONFIG=False`). In other modes, admin-panel settings win over `config.env`, which is Open WebUI's default.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Alternatives

- Only your own devices, no public URL: LM Studio's [LM Link](https://lmstudio.ai/docs/lmlink) or [Tailscale](https://tailscale.com) give you private access without a tunnel.
- Docker and many backends: [Harbor](https://github.com/av/harbor).
- An all-in-one Mac app: [oMLX](https://github.com/jundot/omlx), [LM Studio](https://lmstudio.ai) itself.

## Development

```bash
python3 -m unittest -v tests/test_gate.py   # gate security tests
python3 -m unittest -v tests/test_boost.py  # Boost proxy tests
python3 tests/lab/test_apply.py             # unlock editor tests (Apple Silicon, needs mlx-lm)
sh tests/test_cli.sh                        # end-to-end CLI test with stubbed lms/uvx/cloudflared
shellcheck -s sh bin/nestgate install.sh
cd worker && npm ci && npx tsc --noEmit && npm test   # Worker type check and unit tests
```

The tests use random ports and a temporary `NESTGATE_HOME`, so they never touch your real setup.

The Worker is written in TypeScript (`worker/src/index.ts`). `wrangler deploy` compiles it itself, so there is no build step. Its unit tests use Node's built-in test runner, which runs the TypeScript directly (Node.js 22.18 or newer; CI uses 26). They run against an in-memory KV and a mocked Open WebUI, so they need no Cloudflare account.

## License

[Apache-2.0](LICENSE). Open WebUI, LM Studio and cloudflared are separate projects under their own licenses. NestGate runs them; it does not bundle or modify them. The Worker serves pdf.js, mammoth and SheetJS under their licenses (see `worker/public/_static/`).
