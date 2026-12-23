# Refactor: a Go core for the CLI, gate, and Boost · 重构：CLI、gate 与 Boost 的 Go 核心

Status: **in progress**. Phase 1 (core proxy + `status`/`doctor`) is under way in the current PR; phases 2–5 are planned. Nothing here changes user-facing behaviour yet: the shell/Python path remains the reference implementation until parity tests pass, and environment variables and config files keep their current names and meanings throughout.

状态：**进行中**。第 1 阶段（核心代理 + `status`/`doctor`）正在当前 PR 中推进；第 2–5 阶段为计划。现阶段不改变任何用户可见行为：在对等测试通过之前，shell/Python 路径仍是参考实现，环境变量与配置文件在整个过程中保持现有名称与含义。

## Why Go for this layer · 为什么这一层用 Go

NestGate today is three languages by necessity, and the seams show. `bin/nestgate` is POSIX sh orchestrating processes, ports, launchd, and secrets; `lib/gate.py` is the small Python gate in front of Open WebUI that checks the shared secret; `lib/boost.py` is the Python test-time-reasoning proxy between the chat UI and LM Studio; `lab/` is Python MLX research code; `worker/` is TypeScript on Cloudflare. The sh/Python layer is the one users run all day — `up`, `down`, `status`, `doctor`, the gate, Boost — and it is exactly the layer where a single static binary pays off:

NestGate 今天因必要而有三种语言，接缝也看得见。`bin/nestgate` 是 POSIX sh，负责编排进程、端口、launchd 与密钥；`lib/gate.py` 是 Open WebUI 前面校验共享密钥的小 Python gate；`lib/boost.py` 是聊天界面与 LM Studio 之间的 Python 测试时推理代理；`lab/` 是 Python MLX 研究代码；`worker/` 是 Cloudflare 上的 TypeScript。sh/Python 这一层是用户全天运行的——`up`、`down`、`status`、`doctor`、gate、Boost——也正是单静态二进制收益最大的地方：

- **One static binary, no runtime to install or break.** Today a working install needs a suitable Python, `uv` for Open WebUI, and shell utilities behaving as expected; `doctor` spends real effort checking exactly that. A Go binary removes "which Python / which venv / did the PATH change" from the failure list, and makes `install.sh` mostly "download, verify, link".
- **The standard library is the framework.** `net/http` with `httputil.ReverseProxy`-style forwarding, SSE flushing, TLS, JSON, and process management are all stdlib. The gate and Boost are HTTP proxies with opinions; Go is built for precisely that, including streaming responses without buffering — a property the Worker side already works hard to preserve.
- **Low, predictable resident memory.** The gate and Boost sit idle next to a multi-GB model on 8–16 GB Macs. A Go process idles in the tens-of-MB range (estimate, to be measured — see the lightweight-UI doc for the same caveat); a Python interpreter plus imports is heavier and more variable. On the smallest supported Macs, every hundred MB is context window.
- **Trivial arm64 cross-compilation and distribution.** `GOOS=darwin GOARCH=arm64` from any CI runner, one artifact per release, easy checksums — the prerequisite for the Homebrew tap and signed/notarized binaries in phase 4.
- **Small supply chain.** Stdlib-first means few third-party modules to audit, pin, and update; `go.mod` is short enough to read. For a project whose pitch is "private and trustworthy on your own machine", that matters as much as performance.
- **Refactoring safety.** Static types and `go vet`/race detector across the process/port/secret handling that sh does with string interpolation. The riskiest code in NestGate is not the ML — it is "start/stop the right processes, never leak the tunnel token into a process list, bind loopback only". That code deserves a compiler.

- **单个静态二进制，没有要安装或会坏掉的运行时。** 今天能用的安装需要合适的 Python、给 Open WebUI 用的 `uv`，以及行为符合预期的 shell 工具；`doctor` 有相当一部分精力正花在检查这些上。Go 二进制把“哪个 Python / 哪个 venv / PATH 变没变”从故障清单里删掉，让 `install.sh` 基本变成“下载、校验、链接”。
- **标准库就是框架。** `net/http` 加 `httputil.ReverseProxy` 式转发、SSE 刷出、TLS、JSON、进程管理全在标准库里。gate 与 Boost 是带主见的 HTTP 代理；Go 正是为此而生，包括不缓冲的流式响应——这正是 Worker 一侧已经努力保住的性质。
- **低且可预测的常驻内存。** gate 与 Boost 在 8–16 GB Mac 上挨着数 GB 的模型空转。Go 进程空闲在数十 MB 量级（估算，待实测——与轻量界面文档同一提醒）；Python 解释器加导入更重也更飘。在最小的支持机型上，每一百 MB 都是上下文窗口。
- **arm64 交叉编译与分发简单。** 任何 CI runner 上 `GOOS=darwin GOARCH=arm64`，每次发版一个产物，校验和容易——这是第 4 阶段 Homebrew tap 与签名/公证二进制的前提。
- **供应链小。** 标准库优先意味着要审计、锁定、更新的第三方模块很少；`go.mod` 短到能读完。对一个主张“在你自己机器上私密可信”的项目，这与性能同样重要。
- **重构安全性。** 进程/端口/密钥处理在 sh 里靠字符串拼接，在 Go 里有静态类型与 `go vet`/竞态检测。NestGate 最危险的代码不是 ML——而是“启停对的进程、永不把隧道 token 漏进进程列表、只绑定回环”。这段代码值得一个编译器。

What Go is *not* for, here: it does not replace MLX, it does not run on Cloudflare Workers, and it should not grow a plugin ecosystem or a web framework. The core stays boring on purpose.

Go 在这里*不*做的事：不替代 MLX、不跑在 Cloudflare Workers 上、不应长出插件生态或 Web 框架。核心故意保持无聊。

## Why `lab/` stays Python · 为什么 `lab/` 保持 Python

`lab/` is research code: `unlock` (refusal-direction editing on MLX 4-bit models), `bench` (the full test suite and acceptance verdict), and the planned distillation pipeline (`mlx_lm.lora`). MLX and mlx-lm are Python-first; the model surgery — residual-stream measurements, orthogonalization, layer pruning experiments — lives in NumPy/MLX array code that would gain nothing from Go and lose the ecosystem. These are batch jobs a user runs deliberately (`nestgate pause` first, free the memory, run for an hour), not resident services, so interpreter overhead is irrelevant next to model weights. The Go CLI will *invoke* the lab exactly as sh does today — same entry points, same arguments, same JSON results — and treat it as a subprocess with a stable interface, not a library to port.

`lab/` 是研究代码：`unlock`（在 MLX 4-bit 模型上编辑拒答方向）、`bench`（完整测试套件与达标判定）、以及计划中的蒸馏流程（`mlx_lm.lora`）。MLX 与 mlx-lm 是 Python 优先；模型手术——残差流测量、正交化、剪层实验——活在 NumPy/MLX 数组代码里，搬到 Go 没有收益、还会失去生态。这些是用户有意运行的批处理任务（先 `nestgate pause`、腾内存、跑一小时），不是常驻服务，解释器开销相对模型权重可以忽略。Go CLI 会像今天的 sh 一样*调用* lab——相同入口、相同参数、相同 JSON 结果——把它当作接口稳定的子进程，而不是要移植的库。

## Why `worker/` stays TypeScript · 为什么 `worker/` 保持 TypeScript

The Worker runs on Cloudflare's edge runtime, where TypeScript/JavaScript is the native, best-supported language: `wrangler deploy` compiles it with no build step, KV bindings and the Assets binding are first-class, and the unit tests run the TypeScript directly under Node's test runner against in-memory KV. Go on Workers means WASM — larger cold starts, awkward bindings, worse debugging — to solve a problem the Worker does not have. The Worker is also already the most test-covered, security-sensitive surface (login, TOTP, session, file serving, Open WebUI proxying); rewriting it would risk the crown jewels for no user-visible gain. The contract between Worker and Mac stays what it is today: HTTPS through the tunnel, shared-secret header, identity headers asserted by the Worker and stripped from clients.

Worker 跑在 Cloudflare 的边缘运行时上，TypeScript/JavaScript 是原生、支持最好的语言：`wrangler deploy` 无构建步骤直接编译，KV 与 Assets 绑定是一等公民，单元测试在 Node 测试运行器下直接跑 TypeScript、对内存 KV 测试。Workers 上跑 Go 意味着 WASM——冷启动更大、绑定别扭、调试更差——去解决 Worker 根本没有的问题。Worker 也是目前测试覆盖最好、最安全敏感的表面（登录、TOTP、会话、文件服务、Open WebUI 代理）；重写它是用王冠明珠冒险、换零用户可见收益。Worker 与 Mac 之间的契约保持今天的样子：经隧道的 HTTPS、共享密钥头、Worker 断言而客户端被剥离的身份头。

## Component mapping · 组件映射

| Today · 今天 | Go core · Go 核心 | Phase · 阶段 | Notes · 说明 |
|---|---|---|---|
| `bin/nestgate` (sh): `status`, `doctor` | `nestgate status` / `doctor` in Go | 1 (in progress) | Read-only first: same checks, same fix-it messages, golden-output tests against the sh version |
| `lib/gate.py`: secret-checking gate in front of Open WebUI | Gate as a Go HTTP handler in the core proxy | 1 (in progress) | Must preserve: reject without `X-Gateway-Secret`, loopback bind, streaming pass-through, no token/secret in logs or argv |
| `bin/nestgate`: `up` / `down` / `restart`, `init`, `autostart` (launchd), `logs`, `url`/`share`, `admin`, `model recommend/pull/list`, `pause`/`resume`, `uninstall` | Same commands in Go | 2 | Process supervision, pid files, port checks; `init` stays safe to re-run and keeps existing secrets |
| `lib/boost.py`: `@cot` / `@sc3` / `@sc5` / `@verify` proxy | Boost strategies in Go | 3 | Behaviour parity measured the NestGate way: paired MMLU-Pro comparisons must not move; strategy config becomes declarative (see roadmap) |
| `install.sh` | Download + verify + link the binary; later `brew install` | 4 | Homebrew tap, signed/notarized binary, `nestgate self-update` with checksum/signature verification and rollback |
| `bin/nestgate` + `lib/*.py` (remaining) | Deleted | 5 | Only after parity tests pass in CI and one release of overlap |
| `lab/` (MLX: unlock, bench, distill) | **Stays Python**, invoked as subprocess | — | Interface frozen: CLI args in, JSON results out |
| `worker/` (TypeScript) | **Stays TypeScript** | — | Contract frozen: tunnel HTTPS, secret + identity headers |
| Chat history / files store (new, see lightweight UI) | Go core + local SQLite/files under `~/.config/nestgate/` | with lightweight UI | Pure-Go SQLite driver preferred to keep the static binary; spike in phase 1 |

| 今天 | Go 核心 | 阶段 | 说明 |
|---|---|---|---|
| `bin/nestgate`（sh）：`status`、`doctor` | Go 版 `nestgate status` / `doctor` | 1（进行中） | 先只读：相同检查、相同修复提示、对 sh 版的黄金输出测试 |
| `lib/gate.py`：Open WebUI 前校验密钥的 gate | 核心代理中的 Go HTTP handler | 1（进行中） | 必须保住：无 `X-Gateway-Secret` 即拒绝、回环绑定、流式透传、日志与 argv 中无 token/密钥 |
| `bin/nestgate`：`up`/`down`/`restart`、`init`、`autostart`（launchd）、`logs`、`url`/`share`、`admin`、`model recommend/pull/list`、`pause`/`resume`、`uninstall` | Go 版相同命令 | 2 | 进程监管、pid 文件、端口检查；`init` 仍可安全重跑且保留已有密钥 |
| `lib/boost.py`：`@cot`/`@sc3`/`@sc5`/`@verify` 代理 | Go 版 Boost 策略 | 3 | 行为对等用 NestGate 的方式量：配对 MMLU-Pro 比较不得漂移；策略配置变为声明式（见路线图） |
| `install.sh` | 下载 + 校验 + 链接二进制；之后 `brew install` | 4 | Homebrew tap、签名/公证二进制、带校验和/签名验证与回滚的 `nestgate self-update` |
| `bin/nestgate` + `lib/*.py`（剩余） | 删除 | 5 | 仅在 CI 对等测试通过且重叠一个版本之后 |
| `lab/`（MLX：unlock、bench、distill） | **保持 Python**，以子进程调用 | — | 接口冻结：CLI 参数进、JSON 结果出 |
| `worker/`（TypeScript） | **保持 TypeScript** | — | 契约冻结：隧道 HTTPS、密钥 + 身份头 |
| 对话历史 / 文件存储（新增，见轻量界面） | Go 核心 + `~/.config/nestgate/` 下本地 SQLite/文件 | 随轻量界面 | 优先纯 Go SQLite 驱动以保住静态二进制；第 1 阶段探索 |

## Phased migration · 分阶段迁移

**Phase 1 — core proxy + `status`/`doctor` (in progress in this PR).** The Go binary learns to be the gate (secret check, identity pass-through, unbuffered streaming) and to answer the two read-only questions users ask most. Read-only first is deliberate: `status`/`doctor` cannot break a running install, and their output is golden-testable against sh. Exit criteria: parity tests green in CI, gate security tests (the Go equivalents of `tests/test_gate.py`) green, and a measured idle-RSS / startup comparison published — estimates replaced by data, per project rule.

**第 1 阶段——核心代理 + `status`/`doctor`（本 PR 进行中）。** Go 二进制学会当 gate（密钥校验、身份透传、不缓冲流式），并回答用户最常问的两个只读问题。先只读是故意的：`status`/`doctor` 弄不坏正在运行的安装，其输出可对 sh 做黄金测试。退出标准：CI 对等测试全绿、gate 安全测试（`tests/test_gate.py` 的 Go 等价物）全绿，并发布实测的空闲 RSS / 启动对比——按项目规矩，估算换成数据。

**Phase 2 — `up`/`down`/`init` parity.** Process lifecycle: starting/stopping LM Studio, the web UI (Open WebUI today, lightweight UI later), gate, and cloudflared; launchd autostart; log tailing; model recommend/pull/list; `pause`/`resume`. This is the phase with real sharp edges — pid files, stale processes, port collisions, "LM Studio only restarts when named" — so it ships behind the same stubbed end-to-end test style as `tests/test_cli.sh` (stub `lms`/`uvx`/`cloudflared`, temporary `NESTGATE_HOME`, random ports), extended to run against both implementations.

**第 2 阶段——`up`/`down`/`init` 对等。** 进程生命周期：启停 LM Studio、Web 界面（今天 Open WebUI、之后轻量界面）、gate 与 cloudflared；launchd 自启；日志跟踪；模型推荐/拉取/列表；`pause`/`resume`。这是真正有锋刃的阶段——pid 文件、僵尸进程、端口冲突、“LM Studio 只在点名时重启”——所以它沿用 `tests/test_cli.sh` 的桩端到端测试风格交付（桩 `lms`/`uvx`/`cloudflared`、临时 `NESTGATE_HOME`、随机端口），并扩展为对两种实现都跑。

**Phase 3 — Boost plugins port.** `@cot`, `@sc3`/`@sc5`, `@verify` move to Go, with the strategy definitions becoming declarative config (name, prompt template, sampling, voting rule) so new strategies are data, not code — feeding the roadmap's auto-generated evaluation reports. Parity is not "looks similar": the same paired-comparison harness that judges Boost strategies judges the port, and a strategy whose score moves beyond noise does not ship.

**第 3 阶段——Boost 插件移植。** `@cot`、`@sc3`/`@sc5`、`@verify` 迁到 Go，策略定义变为声明式配置（名称、提示词模板、采样、投票规则），让新策略是数据而非代码——并喂给路线图中的自动生成评测报告。对等不是“看起来像”：评判 Boost 策略的同一套配对比较框架来评判移植，分数漂移超出噪声的策略不交付。

**Phase 4 — distribution.** Homebrew tap (`brew install nestgate`), a signed and notarized arm64 binary (no Gatekeeper right-click dance), and `nestgate self-update` that verifies checksum/signature, keeps the previous binary, and can roll back. This phase is what turns "clone a repo and run a script" into "install an app", and it is only possible because phases 1–3 produced one static binary.

**第 4 阶段——分发。** Homebrew tap（`brew install nestgate`）、签名并公证的 arm64 二进制（不用在 Gatekeeper 里右键绕行），以及校验校验和/签名、保留旧二进制、可回滚的 `nestgate self-update`。这一阶段把“克隆仓库跑脚本”变成“安装一个应用”，而它之所以可能，正是因为第 1–3 阶段产出了单个静态二进制。

**Phase 5 — retire shell/Python.** Delete `bin/nestgate` (sh) and `lib/gate.py`/`lib/boost.py` once the Go path has been the default for a release and parity tests have stayed green. `lab/` Python and `worker/` TypeScript are not retired — they are the right tools where they are. The README's Development section updates to match: `go test ./...` beside the lab and Worker test commands.

**第 5 阶段——退役 shell/Python。** Go 路径成为默认一个版本且对等测试持续全绿后，删除 `bin/nestgate`（sh）与 `lib/gate.py`/`lib/boost.py`。`lab/` 的 Python 与 `worker/` 的 TypeScript 不退役——它们在各自位置上是对的工具。README 的 Development 一节同步更新：`go test ./...` 与 lab、Worker 测试命令并列。

## Compatibility promises · 兼容承诺

- **Environment variables unchanged.** `NESTGATE_HOME`, `HF_ENDPOINT`, and everything in `~/.config/nestgate/config.env` / `secrets.env` (`WEBUI_VERSION`, `GATE_SECRET`, tunnel token, ports, mode, model) keep names, formats, and meanings. A config written by the sh version must be read correctly by the Go version and vice versa during overlap — that is a test, not a hope.
- **File layout unchanged.** `~/.config/nestgate/` keeps `config.env`, `secrets.env` (`chmod 600`), `run/` (logs and pids), `open-webui/` data, `worker-users/`. New state (chat history DB) is additive.
- **CLI surface unchanged.** Same commands, same flags, exit codes meaningful in scripts; output wording may improve only where `doctor`'s fix-it guidance gets clearer, and golden tests get updated deliberately, in the open.
- **Security invariants unchanged.** Loopback-only binds, secrets never in argv or logs, tunnel token never in process lists, gate rejects without the shared secret, `share` still refuses in `worker` mode.

- **环境变量不变。** `NESTGATE_HOME`、`HF_ENDPOINT`，以及 `~/.config/nestgate/config.env` / `secrets.env` 中的一切（`WEBUI_VERSION`、`GATE_SECRET`、隧道 token、端口、模式、模型）保持名称、格式与含义。sh 版写的配置必须被 Go 版正确读取，反之亦然（重叠期）——这是测试，不是希望。
- **文件布局不变。** `~/.config/nestgate/` 保持 `config.env`、`secrets.env`（`chmod 600`）、`run/`（日志与 pid）、`open-webui/` 数据、`worker-users/`。新状态（对话历史 DB）是增量的。
- **CLI 表面不变。** 相同命令、相同标志、退出码对脚本有意义；输出措辞只在 `doctor` 修复指引更清楚处改进，黄金测试的更新要有意为之、公开进行。
- **安全不变量不变。** 只绑定回环、密钥永不进 argv 或日志、隧道 token 永不进进程列表、gate 无共享密钥即拒绝、`share` 在 `worker` 模式仍拒绝运行。

## Risks and rollback · 风险与回滚

| Risk · 风险 | Mitigation · 缓解 |
|---|---|
| Process-management edge cases sh handled by accident (stale pids, half-started components, launchd quirks) | Stubbed end-to-end tests against both implementations; phase 2 ships opt-in (`NESTGATE_GO=1` or similar) before default |
| Streaming regression: Go proxy buffers SSE and chat feels broken | Explicit flush-per-chunk handling + a test that asserts first byte arrives before upstream completes; same property the Worker protects with `accept-encoding: identity` |
| Boost behaviour drift during port | Paired MMLU-Pro comparisons as the ship gate; declarative strategy config diffed against Python definitions |
| SQLite driver choice undermines static binary (cgo) or bloats it | Phase 1 spike: pure-Go driver vs JSONL+index; decide on measured size/startup, document the format either way |
| Signing/notarization and Homebrew tap are new operational surface (certificates, tap maintenance) | Phase 4 only, after the binary is proven; self-update keeps previous version for one-command rollback |
| Two implementations drift during overlap | Parity tests in CI are the contract; sh/Python is frozen except for bug fixes once its Go counterpart lands |
| Contributor friction: a third language in the core | Stdlib-first, small packages, `go test` in the README; lab (Python) and worker (TypeScript) contributors are unaffected |

| 风险 | 缓解 |
|---|---|
| sh 靠“意外”处理掉的进程管理边角（僵尸 pid、半启动组件、launchd 怪癖） | 对两种实现的桩端到端测试；第 2 阶段先 opt-in（如 `NESTGATE_GO=1`）再默认 |
| 流式回归：Go 代理缓冲 SSE，聊天感觉坏了 | 显式逐块 flush + 断言首字节在上游完成前到达的测试；与 Worker 用 `accept-encoding: identity` 保住的性质相同 |
| 移植中 Boost 行为漂移 | 配对 MMLU-Pro 比较作交付门；声明式策略配置与 Python 定义做 diff |
| SQLite 驱动选择破坏静态二进制（cgo）或使其臃肿 | 第 1 阶段探索：纯 Go 驱动 vs JSONL+索引；按实测体积/启动决定，任一格式都有文档 |
| 签名/公证与 Homebrew tap 是新的运维面（证书、tap 维护） | 只在第 4 阶段、二进制被证明之后；自更新保留旧版本供一键回滚 |
| 重叠期两种实现漂移 | CI 对等测试即契约；Go 对应物落地后，sh/Python 除修 bug 外冻结 |
| 贡献者摩擦：核心里第三种语言 | 标准库优先、小包、README 写明 `go test`；lab（Python）与 worker（TypeScript）贡献者不受影响 |

**Rollback, at every phase, is boring by design:** the Python/sh path stays installed and runnable until phase 5, config and secrets formats never change, and switching back is one env var or one symlink — never a data migration. If a phase fails its exit criteria, it simply does not become the default; users keep the stack that already works, and the roadmap entry stays "in progress" until the data says otherwise.

**每个阶段的回滚都故意无聊：** Python/sh 路径在第 5 阶段前一直保留可运行，配置与密钥格式永不变，切换回去是一个环境变量或一个符号链接——永不是数据迁移。若某阶段未达退出标准，它就不成为默认；用户继续用已经能用的那套，路线图条目在数据说话之前保持“进行中”。
