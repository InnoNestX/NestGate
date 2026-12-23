# NestGate Go core

A stdlib-only Go port of NestGate's two long-running proxies, plus the
`version` / `status` / `doctor` CLI commands. Zero third-party dependencies;
module `github.com/XuXuClassMate/NestGate/go`, Go 1.23.

## Build

```sh
# Native
go build -o nestgate ./cmd/nestgate

# macOS Apple Silicon (the deployment target)
GOOS=darwin GOARCH=arm64 go build -o nestgate ./cmd/nestgate

# Stamp a version
GOOS=darwin GOARCH=arm64 go build -ldflags "-X main.version=1.0.0" -o nestgate ./cmd/nestgate
```

Test / vet:

```sh
go vet ./...
go test ./...
```

## Run

```sh
# Gate: loopback reverse proxy in front of Open WebUI.
# GATE_SECRET is required and must be at least 32 chars (exit 2 otherwise).
GATE_SECRET=... ./nestgate gate        # 127.0.0.1:GATE_PORT (8081) -> 127.0.0.1:WEBUI_PORT (8080)

# Boost: OpenAI-compatible strategy proxy in front of LM Studio.
./nestgate boost                       # 127.0.0.1:BOOST_PORT (1235) -> LMS_URL (http://127.0.0.1:1234)

./nestgate status                      # probe 1234 / 8080 / 8081 / 1235
./nestgate doctor                      # config dir, secrets.env perms, GATE_SECRET, ports
./nestgate version
```

Environment variables keep the Python names and defaults: `GATE_SECRET`,
`GATE_PORT` (8081), `WEBUI_PORT` (8080), `BOOST_PORT` (1235), `LMS_URL`
(`http://127.0.0.1:1234`), `BOOST_STRATEGIES`
(`auto,math,code,check,cot,sc5,think`), `BOOST_PARALLEL` (4).

## What's ported

| Python | Go | Notes |
| --- | --- | --- |
| `lib/gate.py` | `internal/gate` (`nestgate gate`) | `X-Gateway-Secret` required, constant-time compare, secret ≥ 32 chars or exit 2 (`webui-gate: GATE_SECRET missing or too short`). Deny = 403, body `Forbidden\n`, `X-Gate: deny`; upstream unreachable = 502 in the same shape. Header cap 64KiB → 431. Hop headers stripped (`connection`, `keep-alive`, `proxy-connection`, `te`, `trailer`, `upgrade`, `x-gateway-secret`, plus anything named by `Connection`). WebSocket upgrades piped raw after the secret check. SSE/streaming flushed per chunk, never buffered. |
| `lib/boost.py` | `internal/boost` (`nestgate boost`) | `GET /health`, `GET /v1/models` with virtual `<id>@<strategy>` models (embedding models skipped, `owned_by: nestgate-boost`), raw passthrough for plain model names and other paths, upstream HTTP errors relayed as `{"error":{"message":<body first 500 chars>}}` under the same status, unreachable upstream = 502. Invalid JSON → 400, unknown strategy → 400 `unknown strategy X`. |
| boost strategies `cot`, `verify`, `sc<N>`, `think`, `think-<rest>` | `internal/boost/strategies.go` | Exact Python prompts. `sc<N>` runs N cot samples in parallel (cap `BOOST_PARALLEL`, temperature defaults to 0.7 when null/0), votes on extracted final answers (letter A–J, else number; `<think>` and harmony markup stripped), falls back to a pick completion when nothing extracts. `think` applies the native switch (`<|think|>` system prefix for gemma, ` /think` on the last user message for qwen, cot fallback otherwise); `think-<rest>` switches then runs `rest` with `max_tokens` raised to at least 4096. Strategy replies carry `boost: {strategy, secs}`; streaming replies are SSE `chat.completion.chunk` deltas of 400 chars, a `stop` chunk, then `data: [DONE]`, flushed per chunk. |
| (new) | `nestgate status`, `nestgate doctor`, `nestgate version` | `status` probes the four loopback ports. `doctor` checks `~/.config/nestgate`, `secrets.env` existence + 0600 perms, `GATE_SECRET` presence/length (env or `secrets.env`, value never printed), and listening ports with a loopback-only note; PASS/WARN/FAIL with a fix line each, non-zero exit on any FAIL. |

## What's not ported yet

- **Plugin strategies `auto`, `math`, `code`, `check`** (Python,
  `lib/boost_plugins.py`). The Go core answers
  `501 {"error":{"message":"strategy X is not yet ported to the Go core; use the Python boost for it"}}`
  rather than faking them. They still appear in `/v1/models` virtual listings
  and `/health` when configured, matching the Python defaults.
- **Shell CLI subcommands** `up`, `down`, `init`, `model`, `logs`,
  `autostart`, `share`, `url`, `admin`, `uninstall`, `pause`, `resume`,
  `unlock`, `bench`. They are listed in `nestgate help` as
  "not yet ported (use the shell CLI)" and exit 2 with a clear message if
  invoked.

## Migration path

1. **Side-by-side**: build the Go binary and run `nestgate gate` /
   `nestgate boost` on alternate ports (`GATE_PORT` / `BOOST_PORT`) next to
   the Python processes; point a test client at each and compare
   `/v1/models`, a `cot`/`sc5` completion, an SSE stream, and gate
   deny/allow behaviour.
2. **Swap the daemons**: once behaviour matches, have the existing
   launchd/autostart setup exec the Go binary's `gate` and `boost`
   subcommands instead of `python3 lib/gate.py` / `lib/boost.py`, keeping the
   same environment (`GATE_SECRET` from `secrets.env`, ports unchanged), so
   Open WebUI and clients see no change. Keep the Python boost around only if
   the `auto`/`math`/`code`/`check` plugin strategies are still needed —
   route those model names to it, or port the plugins next.
3. **Port the rest incrementally**: plugin strategies first (they are pure
   prompt/orchestration code over the same completion helper), then the
   lifecycle CLI (`up`/`down`/`init`/`autostart`/…) one subcommand at a
   time, deleting each from the not-ported list as it lands. The shell CLI
   remains the fallback until then.
