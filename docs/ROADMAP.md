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

## Help wanted · 欢迎参与

We would love help from people who can:
- **run `nestgate bench` on other models or bigger Macs** and share the JSON results (Llama, Mistral, Qwen3.8-27B, Gemma 4 26B-A4B/31B);
- **review the method** in [FINDINGS.md](FINDINGS.md) — especially causal scope on non-Gemma architectures and the 16-layer gap between simulation and the written model;
- **add Boost strategies** and measure them with paired comparisons;
- **build the distillation pipeline** (teacher endpoint, verification filters, LoRA recipes);
- **translate** docs.

Open an issue with your hardware, model and results, or a pull request. Please keep claims tied to measurements.

欢迎这样的朋友加入：在其他模型或更大内存的 Mac 上跑 `nestgate bench` 并分享结果；审阅 FINDINGS.md 里的方法；增加 Boost 策略并做配对比较；一起搭建蒸馏流程；翻译文档。提 issue（附上硬件、模型和结果）或直接提 PR 都可以。请让每个结论都有测量数据支撑。

Research and code by XuXuClassMate together with Claude (Anthropic). · 由 XuXuClassMate 与 Claude（Anthropic）共同完成。
