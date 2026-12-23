# Roadmap · 路线图

NestGate aims to make a small local model as useful as possible on hardware people already own: private, unrestricted, measurably capable, and getting better over time. Every change is judged by the same full test suite (`nestgate bench`) — no claim without data.

NestGate 的目标：在大家已有的硬件上，让本地小模型尽可能好用——私密、无限制、能力可测量，而且持续进步。每一项改动都用同一套完整测试（`nestgate bench`）评判，不拿数据说话的结论不算数。

## Done · 已完成

| Version | What | 内容 |
|---|---|---|
| 0.1 | Private chat stack on a Mac: LM Studio + Open WebUI + Cloudflare Tunnel, no Docker | Mac 上的私有聊天全套，无需 Docker |
| 0.2 | Worker login in TypeScript with unit tests | Worker 登录改用 TypeScript，补充单元测试 |
| 0.3 | `unlock`: refusal removal that keeps capability (causal scope + read-side orthogonalization, 8-bit edited layers); `bench`: full suite + acceptance verdict; `boost`: test-time reasoning proxy; `pause`/`resume` | 去拒答且能力不降；完整测试与达标判定；推理增强中转层；暂停/恢复 |

Results so far: [docs/FINDINGS.md](FINDINGS.md) — Gemma 4 E4B refusals 94% → 2%, false refusals 10% → 0%, no measurable capability loss on six benchmarks, on a 16 GB M1.

## Next · 接下来

### 1. Boost: smarter answers without changing the model · 不改模型，提升答题能力

Test-time compute: step-by-step reasoning, self-consistency voting, draft-check-revise, option elimination, few-shot from the same subject. Measured on standard MMLU-Pro with paired comparisons (McNemar) on the same questions, then the full suite for the winner.

测试时计算：逐步推理、多次投票、自检修正、排除法、同学科示例。用标准 MMLU-Pro 做配对比较，胜出的策略再跑完整测试。

### 2. Smaller and faster: layer pruning · 剪掉冗余层

Gemma 4 E4B layers 30–38 change the residual stream by only 2–4% each. Remove them progressively, heal with LoRA if needed, keep the largest cut that passes the acceptance check.

Gemma 4 E4B 第 30～38 层每层只改变 2～4% 的信号。逐步剪掉，必要时用 LoRA 修复，保留能通过达标判定的最大剪裁量。

### 3. Distillation (needs a bigger machine) · 蒸馏（需要更大内存的机器）

`nestgate distill`: a larger open model (e.g. Gemma 4 26B-A4B or 31B, licenses permitting) writes answers and reasoning on verifiable tasks; answers that pass checks (tests, exact answers) become LoRA training data for the small model. Planned stages:

1. teacher generation through the same OpenAI-compatible endpoint Boost uses (teacher can run on another machine or a rented GPU);
2. automatic filtering with the bench checkers (only verified answers are kept);
3. LoRA training with `mlx_lm.lora` on Apple Silicon;
4. acceptance with `nestgate bench --base`.

Only teachers whose license allows training other models are supported; outputs of closed commercial models are not used.

`nestgate distill`：用更大的开源模型（如 Gemma 4 26B-A4B 或 31B，以许可证允许为前提）在可验证任务上生成答案和推理过程，只保留通过检验的答案（测试通过、答案正确），作为小模型的 LoRA 训练数据。教师模型可以跑在另一台机器或租用的 GPU 上。只支持许可证允许训练其他模型的教师，不使用闭源商业模型的输出。

### 4. Self-improvement on verifiable tasks · 在可验证任务上自我进化

The model generates code and solutions, checks them automatically, trains on what passes, repeats. Distributed evaluation: volunteers' machines evaluate candidates in parallel and report scores.

模型自己生成代码和解答、自动检验，只用通过的结果训练自己，循环进行。分布式评测：志愿者的机器并行评测候选模型并回报分数。

### 5. More models · 更多模型

Architecture checks already pass for Qwen3.5/3.8 (dense, MoE, hybrid attention), Gemma 4 (E-series, dense, MoE), gpt-oss and Mistral Small 3.2. Real-weight validation is done for Qwen3.5-2B and Gemma 4 E4B; others need contributors with the hardware.

架构测试已覆盖 Qwen3.5/3.8、Gemma 4、gpt-oss、Mistral Small 3.2。真实权重验证完成了 Qwen3.5-2B 和 Gemma 4 E4B，其余模型欢迎有相应硬件的朋友参与验证。

## Platform · 平台

The model work above sits on a platform — CLI, gate, Boost proxy, login, chat UI — that should be as small and boring as possible, so the interesting effort goes into the model. These entries are about that platform. Statuses are honest: **in progress** means code is being written now, **planned** means designed or scoped but not started. Nothing here is done until it ships and is measured.

上面的模型工作坐落在一个平台上——CLI、gate、Boost 代理、登录、聊天界面——这个平台应该尽可能小而无聊，让有意思的精力花在模型上。本节条目都关于这个平台。状态如实标注：**进行中**指代码正在写，**计划中**指已设计或已界定范围但未开始。这里没有任何一项在交付并测量之前算完成。

| Item · 条目 | Status · 状态 |
|---|---|
| Go core refactor (CLI / gate / Boost) · Go 核心重构（CLI / gate / Boost） | In progress · 进行中 |
| Lightweight UI replacing Open WebUI · 轻量界面替代 Open WebUI | Planned · 计划中 |
| Homebrew tap + signed/notarized binary + self-update · Homebrew tap + 签名/公证二进制 + 自更新 | Planned · 计划中 |
| Passkey / WebAuthn login alongside TOTP · 与 TOTP 并行的 Passkey / WebAuthn 登录 | Planned · 计划中 |
| Local status page (observability) · 本地状态页（可观测性） | Planned · 计划中 |
| Boost declarative strategy config + auto-generated evaluation reports · Boost 声明式策略配置 + 自动生成评测报告 | Planned · 计划中 |
| Bench results registry / leaderboard · Bench 结果注册表 / 排行榜 | Planned · 计划中 |

### Go core refactor · Go 核心重构 — in progress · 进行中

Replace the sh CLI (`bin/nestgate`) and the Python gate/Boost (`lib/gate.py`, `lib/boost.py`) with a single static Go binary: stdlib HTTP, low resident memory next to the model, trivial arm64 cross-compilation, small supply chain. `lab/` stays Python (MLX) and `worker/` stays TypeScript (Cloudflare). Phase 1 — core proxy plus `status`/`doctor` — is in progress now; then `up`/`down`/`init` parity, the Boost port, distribution, and finally retiring shell/Python. The Python/sh path remains the reference until parity tests pass, and environment variables do not change. Full plan: [REFACTOR-GO.md](REFACTOR-GO.md).

用单个静态 Go 二进制替代 sh CLI（`bin/nestgate`）与 Python 的 gate/Boost（`lib/gate.py`、`lib/boost.py`）：标准库 HTTP、挨着模型也低常驻内存、arm64 交叉编译简单、供应链小。`lab/` 保持 Python（MLX），`worker/` 保持 TypeScript（Cloudflare）。第 1 阶段——核心代理加 `status`/`doctor`——正在进行；随后是 `up`/`down`/`init` 对等、Boost 移植、分发，最后退役 shell/Python。在对等测试通过之前 Python/sh 路径仍是参考实现，环境变量不变。完整计划：[REFACTOR-GO.md](REFACTOR-GO.md)。

### Lightweight UI replacing Open WebUI · 轻量界面替代 Open WebUI — planned · 计划中

The Worker already ships a built-in chat page (`UI_MODE=builtin`): streaming, model picker, file upload with in-browser document extraction (pdf.js / mammoth / SheetJS), per-user files. What it lacks is persistent multi-conversation history, real RAG, and PWA polish. Plan: close those gaps with history and files stored locally on the Mac (SQLite via the Go core — data stays home), run both UIs side by side behind the existing flag, ship an Open WebUI history importer, and only flip the default on measured evidence. Open WebUI stays available throughout coexistence; rollback is one config line. Evaluation, gap checklist with effort sizing, and storage comparison: [LIGHTWEIGHT-UI.md](LIGHTWEIGHT-UI.md).

Worker 已经带一个自建聊天页（`UI_MODE=builtin`）：流式输出、模型选择、文件上传加浏览器内文档提取（pdf.js / mammoth / SheetJS）、按用户隔离的文件。它缺的是持久化多对话历史、真正的 RAG 和 PWA 打磨。计划：补齐这些缺口，历史与文件本地存在 Mac 上（经 Go 核心的 SQLite——数据留在家里），两个界面在现有开关后并行运行，交付 Open WebUI 历史导入器，只凭实测证据翻转默认。共存期 Open WebUI 一直可用；回滚就是改一行配置。评估、带工作量估算的缺口清单与存储对比：[LIGHTWEIGHT-UI.md](LIGHTWEIGHT-UI.md)。

### Homebrew tap + signed binary + self-update · Homebrew tap + 签名二进制 + 自更新 — planned · 计划中

Once the Go core is one static binary (phase 4 of the refactor): `brew install` from a NestGate tap, a signed and notarized arm64 build so Gatekeeper does not block first run, and `nestgate self-update` with checksum/signature verification, previous-version retention, and one-command rollback. Goal: installing NestGate feels like installing an app, not cloning a repo and running a script — while `git clone` + `install.sh` keeps working for contributors.

Go 核心成为单个静态二进制后（重构第 4 阶段）：从 NestGate tap `brew install`、签名并公证的 arm64 构建让 Gatekeeper 不拦首次运行、以及带校验和/签名验证、保留旧版本、可一键回滚的 `nestgate self-update`。目标：安装 NestGate 像安装一个应用，而不是克隆仓库跑脚本——同时 `git clone` + `install.sh` 对贡献者继续可用。

### Passkey / WebAuthn login alongside TOTP · 与 TOTP 并行的 Passkey 登录 — planned · 计划中

Add passkeys (WebAuthn) as a second-factor / sign-in option next to today's password + TOTP in the Worker, not instead of it: TOTP stays as the fallback that works everywhere, passkeys make the common case one biometric tap and are phishing-resistant by construction. Needs care with the existing single-session model, credential storage per user, recovery when a device is lost, and the same rate-limiting/replay discipline TOTP has today. No passwords or TOTP secrets are weakened or removed in the process.

在 Worker 现有的密码 + TOTP 之外增加 passkey（WebAuthn）作为第二因素 / 登录选项，而不是替代它：TOTP 保留为处处可用的回退，passkey 让常见情况只需一次生物识别点按，且构造上抗钓鱼。需要仔细处理现有的单会话模型、按用户的凭据存储、设备丢失时的恢复，以及与今天 TOTP 相同的限流/重放纪律。过程中不削弱或移除任何密码与 TOTP 密钥。

### Local status page · 本地状态页 — planned · 计划中

A small observability page served locally (loopback / behind the same login): which model is loaded, memory use, request counts and latency, Boost strategy hit rate and cost multiplier, component health (LM Studio, gate, tunnel), recent errors with the same fix-it guidance `doctor` prints. All data stays on the Mac — no telemetry, no phone-home; if it is ever shareable, it is because the user exported it. This is also the measuring instrument for other roadmap claims (idle memory, startup time), so numbers replace estimates.

一个本地提供的小型可观测页面（回环 / 同一登录之后）：当前加载的模型、内存使用、请求数与延迟、Boost 策略命中率与成本倍数、组件健康（LM Studio、gate、隧道）、带与 `doctor` 相同修复指引的近期错误。所有数据留在 Mac 上——无遥测、无回传；若将来可分享，那是因为用户主动导出。它也是其他路线图主张（空闲内存、启动时间）的测量仪器，让数字替代估算。

### Boost declarative config + evaluation reports · Boost 声明式配置 + 评测报告 — planned · 计划中

Make Boost strategies data instead of code — a declarative config (name, prompt template, sampling parameters, voting/selection rule, cost budget) that the Go Boost port consumes — and auto-generate an evaluation report page per strategy from the paired-comparison runs: same questions, McNemar result, cost multiplier, verdict. New strategies (Next §1) then arrive with their evidence attached, and FINDINGS-style reporting stops being hand-assembled. A strategy without a generated report does not become a default.

让 Boost 策略成为数据而非代码——一份声明式配置（名称、提示词模板、采样参数、投票/选择规则、成本预算），由 Go 版 Boost 消费——并从配对比较运行中为每个策略自动生成评测报告页：相同题目、McNemar 结果、成本倍数、判定。新策略（Next §1）届时自带证据到来，FINDINGS 式报告不再手工拼装。没有生成报告的策略不成为默认。

### Bench results registry / leaderboard · Bench 结果注册表 / 排行榜 — planned · 计划中

Volunteers already run `nestgate bench` on hardware and models we do not have; today results travel as JSON attached to issues. Plan: a registry that accepts those JSON results (validated against the bench schema, with hardware/model/version recorded), and a public leaderboard aggregated from them — refusals, over-refusal, capability scores, acceptance verdict — so "which model on which Mac" is answered with community data instead of guesswork. Sharing is opt-in and explicit (the JSON contains scores and hardware, never prompts or chats), entries are reproducible by re-running the same bench, and the board shows sample sizes so small-n results are not oversold. This also feeds distributed evaluation (Next §4).

志愿者已经在我们没有的硬件与模型上跑 `nestgate bench`；今天结果以 JSON 附件形式随 issue 传递。计划：一个注册表，接收这些 JSON 结果（按 bench schema 校验，记录硬件/模型/版本），以及一个由它们聚合的公开排行榜——拒答率、误拒率、能力分数、达标判定——让“哪台 Mac 配哪个模型”由社区数据而非猜测回答。分享是明确 opt-in 的（JSON 只含分数与硬件，永不含提示词或对话），条目可通过重跑同一 bench 复现，榜单显示样本量以免小样本被过度解读。这也为分布式评测（Next §4）供数。

## Help wanted · 欢迎参与

We would love help from people who can:

- **run `nestgate bench` on other models or bigger Macs** and share the JSON results (Llama, Mistral, Qwen3.8-27B, Gemma 4 26B-A4B/31B);
- **review the method** in [FINDINGS.md](FINDINGS.md) — especially causal scope on non-Gemma architectures and the 16-layer gap between simulation and the written model;
- **add Boost strategies** and measure them with paired comparisons;
- **build the distillation pipeline** (teacher endpoint, verification filters, LoRA recipes);
- **test the Go core against the shell/Python path** — parity bugs, `doctor` output on real installs, process-lifecycle edge cases;
- **trial the lightweight UI** (`UI_MODE=builtin`) and report what you miss from Open WebUI, so the gap checklist is driven by use, not guesses;
- **review the passkey design** when it lands — WebAuthn recovery flows are where good intentions go to die;
- **translate** docs.

Open an issue with your hardware, model and results, or a pull request. Please keep claims tied to measurements.

欢迎这样的朋友加入：在其他模型或更大内存的 Mac 上跑 `nestgate bench` 并分享结果；审阅 FINDINGS.md 里的方法；增加 Boost 策略并做配对比较；一起搭建蒸馏流程；把 Go 核心与 shell/Python 路径对照测试（对等 bug、真实安装上的 `doctor` 输出、进程生命周期边角）；试用轻量界面（`UI_MODE=builtin`）并告诉我们你怀念 Open WebUI 的什么，让缺口清单由使用而非猜测驱动；在 passkey 设计落地时审阅它；翻译文档。提 issue（附上硬件、模型和结果）或直接提 PR 都可以。请让每个结论都有测量数据支撑。

Research and code by XuXuClassMate together with Claude (Anthropic). · 由 XuXuClassMate 与 Claude（Anthropic）共同完成。
