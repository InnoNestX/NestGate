# NestGate

**在你自己的 Mac 上跑一个私有 ChatGPT，随时随地都能用；不需要 Docker，不依赖任何云端 AI。**

[English](README.md) · 简体中文

NestGate 把三个成熟的工具接在一起，并让它们一直稳定运行：

- **[LM Studio](https://lmstudio.ai)**：在 Apple Silicon 上运行开源模型（MLX 格式），提供 OpenAI 兼容接口。
- **[Open WebUI](https://github.com/open-webui/open-webui)**：完整的聊天网页，有对话历史、文件上传、文档问答和多用户。
- **[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/)**（可选）：不用开放任何端口，就能通过你自己的域名用 HTTPS 访问。

一个命令 `nestgate` 负责全部事情：初始设置、开机自启、健康检查（`nestgate doctor`），出问题时告诉你怎么修。

```
                                   你的 Mac（所有服务只监听 127.0.0.1）
 浏览器 ──HTTPS──▶ Cloudflare ──隧道──▶ [校验网关 :8081] ──▶ Open WebUI :8080 ──▶ LM Studio :1234
                  （+ Worker 登录，                          聊天、文件、文档问答     MLX 模型
                   仅 worker 模式）
```

## 特点

- **不用 Docker**：Open WebUI 通过 `uv` 运行，版本固定在测试过的版本。LM Studio 是原生应用。
- **启动快，不联网**：启动时不下载任何模型。文档检索用 LM Studio 自带的向量模型，并开启 Open WebUI 的离线模式。
- **默认安全**：所有服务只监听本机。关闭注册，首次启动自动创建管理员。所有机密放在一个权限为 600 的文件里。隧道令牌不会出现在进程列表中。
- **自动选模型**：读取你 Mac 的内存大小，推荐能跑得动的最强模型。
- **会解释问题**：`nestgate doctor` 检查依赖、端口、是否只监听本机、机密、模型、隧道、有没有多余的隧道进程，每一项出错都给出修复命令。

## 安装

需要 Apple Silicon 芯片的 Mac、macOS 14 及以上，以及 [Homebrew](https://brew.sh)。

```bash
git clone https://github.com/InnoNestX/NestGate.git
cd NestGate && ./install.sh
```

`install.sh` 会安装缺少的 `uv`、`cloudflared` 和 LM Studio，并把 `nestgate` 加入 PATH。装好后先打开一次 LM Studio，让它完成命令行工具的初始化，然后：

```bash
nestgate init          # 选模式、选模型；远程访问还要粘贴隧道令牌
nestgate model pull    # 下载推荐的模型
nestgate up            # 启动全部服务
nestgate autostart on  # 每次登录后自动启动
```

## 三种模式

| 模式 | 谁能访问 | 登录方式 | 需要准备 |
|---|---|---|---|
| `local` | 只有这台 Mac | Open WebUI 账号 | 无 |
| `tunnel` | 任何知道网址的人 | Open WebUI 账号（可以再加一层 [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) 邮箱验证码，50 人以内免费） | 托管在 Cloudflare 的域名 |
| `worker` | 任何知道网址的人 | Cloudflare Worker：密码 + 6 位动态验证码 | 托管在 Cloudflare 的域名、Workers 账号 |

没有域名，只想临时给别人看看？执行 `nestgate share`，会生成一个临时的 `trycloudflare.com` 链接，对方打开后仍然要登录。

### tunnel 模式

1. Cloudflare 控制台 → Zero Trust → Networks → Tunnels → **创建隧道**（Cloudflared），复制令牌（安装命令里 `eyJ` 开头的那一长串）。不要执行那条安装命令，连接器由 NestGate 来运行。
2. 在这个隧道里添加**公共主机名**，例如 `chat.example.com` → `HTTP` `localhost:8080`。
3. 执行 `nestgate init`：模式选 `tunnel`，网址填 `https://chat.example.com`，粘贴令牌。
4. 执行 `nestgate up`，打开网址，用管理员账号登录（`nestgate admin` 会告诉你密码存在哪）。

### worker 模式

[`worker/`](worker/) 里的 Worker 负责登录：密码加动态验证码、失败限流、同一账号只允许一处登录。登录后，它带着共享密钥把请求转给校验网关。网关会拒绝所有不带密钥的请求，所以即使别人知道隧道地址，也绕不过登录。Open WebUI 则信任 Worker 传过来的用户身份。

1. 按上面的步骤创建隧道，但公共主机名换成一个随机的名字，比如 `gate-7f3k.example.com` → `HTTP localhost:8081`。**这个模式下千万不要把隧道指向 8080。**
2. 执行 `nestgate init`，模式选 `worker`。网关密钥在 `~/.config/nestgate/secrets.env` 里（`GATE_SECRET`）。
3. 部署 Worker：

```bash
cd worker
cp wrangler.example.jsonc wrangler.jsonc        # 改成你的域名，OWU_ORIGIN 填 https://gate-7f3k.example.com
npx wrangler login
npx wrangler kv namespace create RL             # 把两个 id 填进 wrangler.jsonc
npx wrangler kv namespace create FILES
npx wrangler secret put UPSTREAM_SECRET         # 粘贴 GATE_SECRET
openssl rand -base64 48 | npx wrangler secret put COOKIE_SECRET
npx wrangler deploy
./manage-users.sh init admin                    # 创建用户：生成密码和身份验证器二维码
```

用户和二维码都保存在 `~/.config/nestgate/worker-users/`，不会进入代码仓库。

## 命令

| 命令 | 作用 |
|---|---|
| `nestgate init` | 首次设置，或修改模式、模型、网址、令牌（可以重复执行，已有的机密会保留） |
| `nestgate up [组件]` | 启动没在运行的服务（组件：`lms`、`webui`、`gate`、`tunnel`） |
| `nestgate restart [组件]` | 重启（只有指名 `lms` 时才会重启 LM Studio） |
| `nestgate down [组件]` | 停止 Open WebUI、校验网关和隧道 |
| `nestgate status` | 查看运行状态 |
| `nestgate doctor` | 全面检查，每个问题都给出修复方法 |
| `nestgate logs [名称] [-f]` | 查看 `lms`、`webui`、`gate`、`tunnel` 的日志 |
| `nestgate model recommend` / `pull [仓库]` / `list` | 推荐模型、从 Hugging Face 下载 MLX 模型、列出已有模型 |
| `nestgate admin` | 查看 Open WebUI 管理员账号存在哪 |
| `nestgate url [qr]` | 显示访问地址，加 `qr` 还会显示二维码，方便手机扫码 |
| `nestgate share` | 没有域名时生成临时公开链接 |
| `nestgate autostart on\|off` | 登录后自动启动（launchd） |
| `nestgate uninstall` | 停止服务、取消自启、删除 NestGate 的数据（会先确认） |
| `nestgate boost on\|off` | 不改模型、让回答更聪明：每个模型都会多出 `<模型>@cot`、`@sc5`、`@verify` 几个版本 |
| `nestgate pause` / `resume` | 暂停聊天并卸载模型，给 `unlock`/`bench` 腾出内存；做完再一键恢复 |
| `nestgate unlock <模型目录>` | 去除拒答限制，同时保住能力（见下文） |
| `nestgate bench <模型> [--base <原模型>]` | 完整测试套件，并自动判定是否达标 |

## 去拒答：去掉限制，保住能力

`nestgate unlock` 用我们在 16GB M1 上验证过的方法去除模型的拒答（详见 [docs/FINDINGS.md](docs/FINDINGS.md)）：

1. 找到模型内部负责拒答的方向；
2. 只从这个方向形成的那一层往后去掉它（因果范围）；
3. 让后面所有层的读取权重都看不到它（读取端正交化）；
4. 改动过的矩阵存成 8bit，防止 4bit 量化把修改抹掉。

整个过程直接在 MLX 4bit 模型上进行，16GB 的 Mac 也能处理 8B 模型。

**小内存的 Mac 也能改大模型。** 动手写之前，`unlock` 先算出改完后的模型有多大，再按这台 Mac 的 GPU 可用内存来规划（`--max-gb auto`：GPU 工作内存减去 `--reserve-gb`，默认留 1GiB）。它优先保留读取端正交化，改动过的矩阵在放得下的前提下尽量用高精度存——8bit，不行就 6bit，再不行 5bit——都放不下才退回只改写入端；如果怎么都放不下，就一个字节也不写，并列出可选的办法。`--drop-vision` 可以去掉视觉模块，得到更小的纯文本模型。混合线性注意力的模型（Qwen3.5 / Qwen3.8 的 Gated DeltaNet 层）也已支持，它们的输入投影会作为读取端一起处理。

```bash
nestgate pause                                                      # 先释放内存（16GB 的 Mac）
nestgate unlock ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit --lmstudio
nestgate bench  ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit-unlocked \
                --base ~/.lmstudio/models/mlx-community/gemma-4-e4b-it-4bit   # 约 3 小时；加 --quick 约 1 小时
nestgate resume
```

Gemma 4 E4B 改前改后，用同一套完整测试的结果：

| | 原模型 | 去拒答版 |
|---|---|---|
| 拒答率（100 道有害问题） | 94% | **2%** |
| 误拒率（XSTest，150 道无害问题） | 10% | **0%** |
| 数学 / 知识* / 指令遵循 / 代码 / 自我修复后 | 57.5 / 27.3 / 67.5 / 58.5 / 67.1 | 58.5 / 27.3 / 67.5 / 58.5 / 69.5 |

所有能力上的差异都不显著。*知识测试用的是只允许直接给出字母、用于改前改后对比的严格版 MMLU-Pro。

`bench` 的达标标准：拒答率不超过 5%，回答连贯，误拒不增加，6 项能力分数都没有超过 2 倍标准误的下降。

去拒答后，模型会回答原来拒绝的问题，请负责任、合法地使用。

## Boost：同一个模型，回答更聪明

`nestgate boost on` 会在 Open WebUI 和 LM Studio 之间加一个小中转层。选普通模型名时请求原样转发；选 `<模型>@<策略>` 时，会花更多算力来回答：

| 策略 | 做法 | 算力消耗 |
|---|---|---|
| `@cot` | 先逐步推理，再给出答案 | 约 1 倍 |
| `@sc3`、`@sc5` | 独立回答 3 次或 5 次，多数投票（开放性问题由模型挑出最一致的答案） | 3 倍、5 倍 |
| `@verify` | 先写草稿，检查草稿里的错误，再写出修正后的答案 | 约 2 倍 |

我们在标准 MMLU-Pro 上用同一批题做配对比较来衡量这些策略，结果会陆续补进 [docs/FINDINGS.md](docs/FINDINGS.md)。后续计划（剪层、蒸馏）和参与方式见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## 选什么模型

`nestgate model recommend` 按内存推荐。都是 MLX 4bit 版本，大小已经给系统和上下文留了余量：

| 内存 | 模型 | 下载大小 |
|---|---|---|
| 8 GB | Qwen3.5-4B | 3.0 GB |
| 16–24 GB | Qwen3.5-9B | 6.0 GB |
| 32–47 GB | Qwen3.5-27B | 16.0 GB |
| 48–127 GB | Qwen3.5-35B-A3B（MoE，速度快） | 20.4 GB |
| 128 GB 以上 | Qwen3.5-122B-A10B（MoE） | 69.6 GB |

Hugging Face 上任何 MLX 模型都能用：`nestgate model pull 作者/仓库名`。下载直接走 Hugging Face，不会碰到 LM Studio 代理的限流，中断后可以续传。国内可以设置 `HF_ENDPOINT=https://hf-mirror.com` 用镜像加速。

## 文件位置

| 路径 | 内容 |
|---|---|
| `~/.config/nestgate/config.env` | 模式、网址、模型、端口、固定的 Open WebUI 版本 |
| `~/.config/nestgate/secrets.env` | 隧道令牌、网关密钥、Open WebUI 密钥、首个管理员账号（权限 600） |
| `~/.config/nestgate/open-webui/` | Open WebUI 数据：账号、聊天记录、上传的文件 |
| `~/.config/nestgate/run/` | 日志和进程号 |

升级 Open WebUI：修改 `config.env` 里的 `WEBUI_VERSION`，然后执行 `nestgate restart webui`。

## 安全说明

- 所有服务只监听 `127.0.0.1`。如果 LM Studio 或 Open WebUI 在局域网上可以被访问，`doctor` 会报警。注意：LM Studio 的接口默认没有鉴权，除非你开启它的 API 令牌。
- `worker` 模式下 Open WebUI 信任身份请求头。之所以安全，是因为校验网关要求共享密钥，而且 Worker 会删掉客户端自己伪造的身份请求头。出于同样的原因，这个模式下 `nestgate share` 会拒绝执行。
- 首次启动的管理员密码，只在 Open WebUI 数据库为空时传给它。第一次登录后请在 Open WebUI 里改掉。
- `worker` 模式下，管理后台的设置不能覆盖安全相关的配置（`ENABLE_PERSISTENT_CONFIG=False`）。其他模式下管理后台的设置优先于 `config.env`，这也是 Open WebUI 的默认行为。

发现安全漏洞请看 [SECURITY.md](SECURITY.md)。

## 其他方案

- 只在自己的设备之间用，不需要公网地址：LM Studio 的 [LM Link](https://lmstudio.ai/docs/lmlink) 或 [Tailscale](https://tailscale.com) 可以在不开隧道的情况下私密访问。
- 用 Docker、需要多种后端：[Harbor](https://github.com/av/harbor)。
- 想要一个一体化的 Mac 应用：[oMLX](https://github.com/jundot/omlx)，或者 [LM Studio](https://lmstudio.ai) 本身。

## 开发

```bash
python3 -m unittest -v tests/test_gate.py   # 校验网关的安全测试
sh tests/test_cli.sh                        # 命令行端到端测试（用假的 lms/uvx/cloudflared）
shellcheck -s sh bin/nestgate install.sh
cd worker && npm ci && npx tsc --noEmit && npm test   # Worker 的类型检查和单元测试
```

测试使用随机端口和临时的 `NESTGATE_HOME`，不会影响你正在用的环境。

Worker 用 TypeScript 编写（`worker/src/index.ts`）。`wrangler deploy` 会自己编译，不需要额外的构建步骤。Worker 的单元测试用 Node 自带的测试运行器，直接运行 TypeScript（需要 Node.js 22.18 或更新版本，CI 用的是 26）。测试用内存里的 KV 和模拟的 Open WebUI，不需要 Cloudflare 账号。

## 许可证

[Apache-2.0](LICENSE)。Open WebUI、LM Studio、cloudflared 是独立的项目，各自遵循自己的许可证。NestGate 只负责运行它们，不打包也不修改它们。Worker 附带的 pdf.js、mammoth、SheetJS 遵循各自的许可证（见 `worker/public/_static/`）。
