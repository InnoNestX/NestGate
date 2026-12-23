# Lightweight UI: can the built-in chat page replace Open WebUI? · 轻量界面：自建聊天页能否替代 Open WebUI？

Status: **planned / evaluation**. Nothing in this document is shipped as the default yet. Today Open WebUI is still the default chat app (`UI_MODE=openwebui`); the built-in page is the older workspace UI behind `UI_MODE=builtin`. This document inventories what that page already does, what is missing, and what it would take to make it the default — and eventually the only — UI.

状态：**计划中 / 评估阶段**。本文内容尚未成为默认方案。目前 Open WebUI 仍是默认聊天应用（`UI_MODE=openwebui`），自建页面是 `UI_MODE=builtin` 背后的旧工作区界面。本文盘点该页面已有的能力、缺失项，以及让它成为默认（最终唯一）界面需要补齐的工作。

## Why consider it · 为什么考虑这件事

NestGate's promise is a private ChatGPT on a Mac you already own, with no Docker and as little machinery as possible. Open WebUI is the heaviest remaining piece: a separate Python web app, installed through `uv`, pinned to a tested version, with its own accounts, database, uploads directory, admin panel, and upgrade cycle. It also overlaps with NestGate itself — in `worker` mode the Worker already does login (password + TOTP, rate limiting, single session), and Open WebUI then re-does accounts and sessions behind trusted identity headers, which is why `worker/src/owu.ts` and the gate secret exist at all. If the built-in page covers what people actually use, dropping Open WebUI removes a whole runtime, a whole account system, and a whole class of "which layer broke?" debugging.

NestGate 的承诺是：在你已有的 Mac 上跑一个私密的 ChatGPT，无需 Docker，尽量少装东西。Open WebUI 是剩下最重的一块：一个独立的 Python Web 应用，通过 `uv` 安装、锁定在测试过的版本，有自己的账号、数据库、上传目录、管理面板和升级周期。它还与 NestGate 本身功能重叠——`worker` 模式下 Worker 已经负责登录（密码 + TOTP、限流、单会话），Open WebUI 又在可信身份头后面重做一遍账号与会话，这正是 `worker/src/owu.ts` 和 gate 密钥存在的原因。如果自建页面能覆盖人们真正用到的功能，去掉 Open WebUI 就能少一个运行时、少一套账号系统，也少一类“到底哪一层坏了”的排查。

The counter-argument is just as real: Open WebUI is a mature, feature-rich app, and every feature NestGate re-implements is a feature NestGate must maintain. So the question is not "can we rebuild Open WebUI?" — we should not try — but "does the built-in page already cover the core loop (sign in, pick a model, chat with streaming, attach files, keep history), and are the gaps small, well-bounded pieces of work?"

反面理由同样成立：Open WebUI 是成熟、功能丰富的应用，NestGate 每重做一个功能，就多一份维护负担。所以问题不是“我们能不能重建 Open WebUI”——不该尝试——而是“自建页面是否已经覆盖核心流程（登录、选模型、流式聊天、加附件、保存历史），且缺口都是小而边界清晰的工作？”

## What already exists · 已经有什么

The inventory below is from reading `worker/src/chat_page.ts` and `worker/src/index.ts` as they are today. The page is a single server-rendered HTML document with inline CSS/JS (nonce-based CSP), served by the Worker only to signed-in users.

以下盘点来自阅读当前 `worker/src/chat_page.ts` 与 `worker/src/index.ts`。该页面是单个服务端渲染的 HTML 文档，内嵌 CSS/JS（基于 nonce 的 CSP），由 Worker 只发给已登录用户。

| Area · 方面 | Already there · 已有 | Notes · 说明 |
|---|---|---|
| Sign-in / multi-user · 登录 / 多用户 | Password + TOTP, rate limiting, TOTP replay protection, single session per user (a new sign-in kicks the old device), per-user file storage | Users live in the Worker's `USERS_JSON` secret and are managed by script; there is no sign-up or user-management UI, and no admin/user role distinction inside the built-in page (roles exist only in the Open WebUI identity mapping, `OWU_ADMINS`) |
| Streaming · 流式输出 | SSE from `/v1/chat/completions` with `stream:true`, rendered token-by-token, Stop button via `AbortController`, partial answer kept on abort | The Worker proxy passes the body through unbuffered (`accept-encoding: identity`, no content-length copied) so chunks are not held back |
| Model picker · 模型选择 | Sidebar `<select>` filled from `/v1/models`, embedding models filtered out, connection status pill | Includes Boost variants (`<model>@cot` etc.) whenever the upstream lists them; no per-chat parameters (temperature, system prompt) and the choice is not remembered |
| File upload · 文件上传 | Attach button, drag-and-drop overlay, paste-to-attach; up to 8 files/message, 20 MB each, 25 MB total; files panel with list, usage bar, preview, download, delete, re-attach | Uploads go to `/api/files`, stored per user in Cloudflare KV (`FILES`): 400 MB / 200 files quota, 30-day expiry. R2 is not enabled on the account, hence KV |
| Document extraction · 文档提取 | In the browser, lazily loaded from `worker/public/_static/`: pdf.js extracts PDF text page by page, mammoth extracts `.docx` raw text, SheetJS converts spreadsheets (`.xlsx/.xls/.ods`) to CSV per sheet; plain-text/code files read directly; images sent as `image_url` parts for vision models | Extracted text (capped at 150,000 chars) is inlined into the prompt in a fenced block. The `_static` libraries are served only to signed-in users. No server-side parsing, so documents are not processed by a third-party service |
| Markdown / code · Markdown / 代码 | Hand-rolled renderer: fenced code blocks with language label, copy and download buttons; pipe tables rendered as HTML with download-as-CSV; inline `**bold**` and `` `code` `` | No headings, lists, links, images, blockquotes, math, or syntax highlighting — see gaps below |
| Chat history · 对话历史 | In-memory `history`/`transcript` arrays for the current page session; "new chat" clears them; export current conversation to a Markdown file | **Not persisted.** Reload the page and the conversation is gone. This is the single biggest gap |
| Mobile · 移动端 | Responsive layout: below 820 px the sidebar becomes a slide-in drawer with a menu button; `100dvh` sizing; dark mode follows `prefers-color-scheme` | No PWA: no manifest, service worker, install prompt, offline shell, or push |
| Extras · 其他 | Starter suggestion cards, empty state, error rows with plain-language messages, attachment chips and preview modal | UI text is currently Chinese; the public/login pages are English |

| 方面 | 已有 | 说明 |
|---|---|---|
| 登录 / 多用户 | 密码 + TOTP、限流、TOTP 重放防护、每用户单会话（新登录踢掉旧设备）、按用户隔离的文件存储 | 用户存在 Worker 的 `USERS_JSON` 密钥中、由脚本管理；没有注册或用户管理界面，自建页面内也不区分管理员/普通用户（角色只存在于 Open WebUI 身份映射 `OWU_ADMINS` 中） |
| 流式输出 | `/v1/chat/completions` 的 SSE（`stream:true`），逐 token 渲染，停止按钮（`AbortController`），中止时保留已生成部分 | Worker 代理不缓冲地透传响应体（`accept-encoding: identity`、不复制 content-length），避免分块被扣住 |
| 模型选择 | 侧边栏下拉框由 `/v1/models` 填充，过滤掉 embedding 模型，有连接状态指示 | 上游列出时也包含 Boost 变体（`<model>@cot` 等）；没有单对话参数（温度、系统提示词），选择也不会被记住 |
| 文件上传 | 附件按钮、拖放遮罩、粘贴添加；每条消息最多 8 个文件、单个 20 MB、合计 25 MB；文件面板含列表、用量条、预览、下载、删除、重新添加 | 上传到 `/api/files`，按用户存入 Cloudflare KV（`FILES`）：配额 400 MB / 200 个文件，30 天过期。该账号未启用 R2，所以用 KV |
| 文档提取 | 在浏览器内、从 `worker/public/_static/` 懒加载：pdf.js 逐页提取 PDF 文本，mammoth 提取 `.docx` 纯文本，SheetJS 把电子表格（`.xlsx/.xls/.ods`）逐表转 CSV；纯文本/代码文件直接读取；图片以 `image_url` 形式发给视觉模型 | 提取文本（上限 150,000 字符）以代码块形式内嵌进提示词。`_static` 库只发给已登录用户。无服务端解析，文档不经第三方服务处理 |
| Markdown / 代码 | 手写渲染器：带语言标签、复制与下载按钮的围栏代码块；管道表格渲染为 HTML 并可下载 CSV；行内 `**粗体**` 与 `` `代码` `` | 没有标题、列表、链接、图片、引用、数学公式或语法高亮——见下方缺口 |
| 对话历史 | 当前页面会话内的内存数组 `history`/`transcript`；“新会话”清空；可导出当前对话为 Markdown 文件 | **不持久化。** 刷新页面对话即消失。这是最大的一个缺口 |
| 移动端 | 响应式布局：820 px 以下侧边栏变为滑出抽屉并带菜单按钮；`100dvh` 高度；深色模式跟随 `prefers-color-scheme` | 不是 PWA：无 manifest、service worker、安装提示、离线外壳或推送 |
| 其他 | 起始建议卡片、空状态、通俗易懂的错误行、附件芯片与预览弹窗 | 界面文字目前为中文；公开页/登录页为英文 |

Two things are worth calling out. First, the hard, security-sensitive parts already exist and are tested: authentication, session handling, origin checks, upload validation, and safe inline-file serving (dangerous types like HTML/SVG are never served inline). Second, document Q&A today is "extract everything, inline it, let the model read it" — which works well for one document that fits the context window, and is not RAG: there is no chunking, embedding, vector store, retrieval, or citations, so a large corpus or a 500-page PDF will hit the 150,000-char cap and the model's context limit.

有两点值得强调。第一，困难且安全敏感的部分已经存在并有测试：认证、会话处理、来源检查、上传校验、安全的文件内联服务（HTML/SVG 等危险类型永不内联）。第二，今天的文档问答是“全部提取、内嵌、让模型读”——对能装进上下文窗口的单个文档效果很好，但它不是 RAG：没有分块、嵌入、向量库、检索或引用，所以大型语料或 500 页 PDF 会撞上 150,000 字符上限和模型上下文限制。

## What is missing · 缺什么

Compared with what Open WebUI gives NestGate today (history, file upload, document Q&A, multiple users — per the README), the gaps are:

与 Open WebUI 今天为 NestGate 提供的能力（历史、文件上传、文档问答、多用户——见 README）相比，缺口是：

1. **Persistent, multi-conversation history** — list, reopen, rename, delete, search; survive reloads and device switches. Currently: none.
2. **Real RAG / knowledge bases** — chunk + embed + retrieve + cite, over many documents, instead of inlining whole extracted text.
3. **Richer markdown** — headings, lists, links, images, blockquotes, math, syntax highlighting; edit/regenerate/branch a message.
4. **Per-chat controls** — system prompt, temperature and friends; remember the last model; presets/personas if wanted.
5. **Account administration** — create/disable users and reset TOTP without editing a secret by script; an admin vs user distinction if multi-user grows.
6. **PWA polish** — installable, offline shell, home-screen icon; voice input/output and web search are Open WebUI features some users may miss (candidates for explicit non-goals, below).
7. **i18n** — the built-in page is Chinese-only while the rest of the public surface is English; pick a language strategy (follow `Accept-Language`, or a toggle) before making it the default for everyone.

1. **持久化的多对话历史**——列表、重开、重命名、删除、搜索；刷新和换设备都不丢。目前：完全没有。
2. **真正的 RAG / 知识库**——分块 + 嵌入 + 检索 + 引用，面向多文档，而不是内嵌整篇提取文本。
3. **更完整的 Markdown**——标题、列表、链接、图片、引用、数学公式、语法高亮；编辑/重新生成/分支消息。
4. **单对话控制**——系统提示词、温度等参数；记住上次模型；如需要，预设/角色。
5. **账号管理**——无需脚本改密钥即可创建/禁用用户、重置 TOTP；若多用户规模变大，需要管理员与普通用户区分。
6. **PWA 打磨**——可安装、离线外壳、主屏图标；语音输入/输出和联网搜索是部分用户可能怀念的 Open WebUI 功能（可列为明确的非目标，见下）。
7. **国际化**——自建页面只有中文，而其余公开界面是英文；在成为所有人的默认之前，先定语言策略（跟随 `Accept-Language` 或加切换开关）。

Explicit non-goals for a first lightweight release, so scope stays honest: no plugin/tool ecosystem, no image generation, no multi-backend federation, no attempt to clone Open WebUI's admin panel. If a user needs those, Open WebUI remains available during coexistence (below) — the lightweight UI wins by being small, not by being everything.

首个轻量版本的明确非目标，让范围保持诚实：不做插件/工具生态、不做图像生成、不做多后端联邦、不试图克隆 Open WebUI 的管理面板。需要这些的用户在共存期（见下）仍可用 Open WebUI——轻量界面的优势在于小，而不是无所不包。

## Gap-closing checklist, with effort sizing · 补齐清单与工作量估算

Sizes are rough estimates for one developer who knows the codebase, including tests: **S** ≈ up to 2 days, **M** ≈ 3–10 days, **L** ≈ more than 10 days or needs a design spike first. They are planning aids, not commitments.

规模为熟悉代码库的一名开发者的粗略估算（含测试）：**S** ≈ 2 天以内，**M** ≈ 3–10 天，**L** ≈ 10 天以上或需先做设计探索。它们是规划参考，不是承诺。

| # | Work · 工作 | Size · 规模 | Notes · 说明 |
|---|---|---|---|
| 1 | Chat-history API + storage on the Mac (see storage section): create/list/get/rename/delete conversations, append messages, per-user isolation | M | The keystone; everything else hangs off it. Reuse the gate-secret + identity-header pattern from `owu.ts`, with the Worker stripping client-supplied identity headers as it does today |
| 2 | Sidebar conversation list: reopen, rename, delete, search by title; auto-title from first message | M | UI + wiring to #1; search over message bodies can come later (S on top of SQLite FTS) |
| 3 | Persist model choice + per-chat system prompt / temperature | S | Store on the conversation row; send with each completion request |
| 4 | Markdown completion: headings, lists, links, blockquotes, images; syntax highlighting; math only if demand shows | M | Prefer a small, audited, bundled renderer over growing the hand-rolled one; must keep the strict CSP and escape-by-default property |
| 5 | Edit last user message / regenerate answer | S | Mostly client state once history is server-side |
| 6 | Move file storage from Cloudflare KV to the Mac (same `/api/files` shape), keep quotas and expiry | M | Removes chat-adjacent data from the cloud; decide retention (keep 30-day expiry or make it configurable) |
| 7 | RAG v1: chunk extracted text, embed with LM Studio's bundled embedding model, store vectors locally, retrieve top-k with citations | L | The only genuinely new subsystem. Design spike first: chunking, index format, re-indexing on file change. Inline-whole-document stays as the fallback for small files |
| 8 | PWA: manifest, icons, service worker for the app shell (never cache chat content), install prompt | S | Careful: the shell is authenticated HTML; cache only static assets |
| 9 | i18n: EN + 简体中文 string table, language toggle | S–M | Depends how many strings; the page already has all copy in one file, which helps |
| 10 | User administration UI (create/disable/reset TOTP) or a documented `nestgate user` CLI equivalent | M | CLI first is cheaper and matches NestGate's shape; UI only if needed |
| 11 | Import Open WebUI history (see migration) + export all history as JSON/Markdown | M | Importer reads Open WebUI's data export/SQLite; must be idempotent and dry-runnable |
| 12 | Accessibility + mobile pass: focus order, aria-live for streaming, touch targets, keyboard shortcuts | S | Partly done already (`aria-live` on the message list); needs a deliberate pass |

| # | 工作 | 规模 | 说明 |
|---|---|---|---|
| 1 | Mac 上的对话历史 API + 存储（见存储一节）：创建/列表/读取/重命名/删除对话、追加消息、按用户隔离 | M | 基石，其余都挂在它上面。复用 `owu.ts` 的 gate 密钥 + 身份头模式，Worker 照旧剥离客户端伪造的身份头 |
| 2 | 侧边栏对话列表：重开、重命名、删除、按标题搜索；用首条消息自动生成标题 | M | 界面 + 对接 #1；正文搜索可后加（在 SQLite FTS 之上为 S） |
| 3 | 记住模型选择 + 单对话系统提示词 / 温度 | S | 存在对话行上；每次补全请求时带上 |
| 4 | 补全 Markdown：标题、列表、链接、引用、图片；语法高亮；数学公式视需求 | M | 优先选小而经过审计的打包渲染器，而不是继续扩手写版；必须保持严格 CSP 与默认转义 |
| 5 | 编辑上一条用户消息 / 重新生成回答 | S | 历史上服务端后，主要是客户端状态 |
| 6 | 文件存储从 Cloudflare KV 迁到 Mac（保持 `/api/files` 形态），保留配额与过期 | M | 让聊天相关数据离开云端；需定保留策略（保留 30 天过期或改为可配置） |
| 7 | RAG v1：分块提取文本、用 LM Studio 自带嵌入模型嵌入、向量本地存储、top-k 检索并带引用 | L | 唯一真正的新子系统。先做设计探索：分块、索引格式、文件变更时重建索引。小文件保留整篇内嵌作为回退 |
| 8 | PWA：manifest、图标、应用外壳的 service worker（永不缓存聊天内容）、安装提示 | S | 注意：外壳是需认证的 HTML；只缓存静态资源 |
| 9 | 国际化：EN + 简体中文字符串表、语言切换 | S–M | 取决于字符串数量；文案都在一个文件里，有帮助 |
| 10 | 用户管理界面（创建/禁用/重置 TOTP），或等价的 `nestgate user` CLI | M | 先做 CLI 更便宜且符合 NestGate 的形态；界面视需要 |
| 11 | 导入 Open WebUI 历史（见迁移）+ 导出全部历史为 JSON/Markdown | M | 导入器读 Open WebUI 的数据导出/SQLite；须幂等、可试运行 |
| 12 | 无障碍 + 移动端打磨：焦点顺序、流式 aria-live、触控目标、键盘快捷键 | S | 已部分完成（消息列表有 `aria-live`）；需要一次专门打磨 |

A sensible "default-worthy" cut is items 1–6, 8, 9, 11 (RAG v1 and admin UI can follow). That is a few M-sized pieces — real work, but bounded, and each piece is independently shippable behind the existing `UI_MODE` flag.

一个合理的“可作默认”切分是第 1–6、8、9、11 项（RAG v1 与管理界面可随后）。这是几个 M 规模的工作——是真工作，但边界清晰，且每一块都能在现有 `UI_MODE` 开关后独立交付。

## Where should history live? · 历史应该存在哪里？

Privacy-first is NestGate's reason to exist: the model runs on your Mac, and ideally your conversations never leave it either. That principle decides most of this comparison before performance does.

隐私优先是 NestGate 存在的理由：模型跑在你的 Mac 上，理想情况下对话也永不离开它。这个原则在性能比较之前就决定了大半结论。

| Option · 方案 | Privacy · 隐私 | Pros · 优点 | Cons · 缺点 |
|---|---|---|---|
| **Local SQLite / files on the Mac, served by the Go core** (recommended) | Best: history and files stay on the Mac, next to the model; the tunnel only carries requests you make | One file to back up; FTS search built in; works in `local` mode with no Cloudflare account; no per-request cloud cost or quota; consistent with `~/.config/nestgate/` data layout | Mac must be awake/online to read history (same constraint as chatting itself — the model is there too); needs the history API exposed through the gate with the same secret+identity checks as Open WebUI today |
| Cloudflare KV / D1 / R2 | Weakest for this project: conversation content at rest in a third-party cloud, however good their security | Always available even if the Mac sleeps; D1 gives SQL + FTS; R2 suits file blobs; Worker code already uses KV for files | Contradicts the pitch; quotas/pricing become NestGate's problem; `local`-only users get nothing; another account surface to configure and explain in `doctor` |
| Browser-local (IndexedDB / localStorage) | Good: data stays on the device | Zero server work; works offline for reading | History fragments per browser/device — the exact problem persistence is meant to solve; cleared by "clear site data" (which the Worker itself sends on sign-out/kick today); no shared history between phone and laptop; storage eviction risk |

| 方案 | 隐私 | 优点 | 缺点 |
|---|---|---|---|
| **Mac 本地 SQLite / 文件，由 Go 核心提供服务**（推荐） | 最好：历史与文件留在 Mac 上、与模型同处；隧道只承载你发起的请求 | 一个文件即可备份；内置 FTS 搜索；`local` 模式无需 Cloudflare 账号也能用；无按请求计费的云成本或配额；与 `~/.config/nestgate/` 数据布局一致 | 读历史需要 Mac 醒着/在线（与聊天本身同一约束——模型也在那里）；需要通过 gate 暴露历史 API，并做与今天 Open WebUI 相同的密钥+身份校验 |
| Cloudflare KV / D1 / R2 | 对本项目最弱：对话内容静态存放在第三方云端，无论其安全性多好 | Mac 睡眠时也可用；D1 提供 SQL + FTS；R2 适合文件块；Worker 已在用 KV 存文件 | 与产品主张矛盾；配额/定价变成 NestGate 的问题；纯 `local` 用户用不上；多一层账号配置要在 `doctor` 里解释 |
| 浏览器本地（IndexedDB / localStorage） | 好：数据留在设备上 | 零服务端工作；可离线阅读 | 历史按浏览器/设备碎片化——正是持久化要解决的问题；会被“清除站点数据”抹掉（Worker 今天在登出/被踢时就发这个头）；手机与笔记本不共享历史；有存储回收风险 |

**Recommendation: local SQLite on the Mac, owned by the Go core** (see [REFACTOR-GO.md](REFACTOR-GO.md)), e.g. `~/.config/nestgate/chats.db`, with attachments as files beside it. The Worker keeps doing what it is good at — login, rate limiting, single session — and forwards authenticated history/file requests through the tunnel to the gate, which checks the shared secret and the identity the Worker asserts, exactly the trust shape `owu.ts` already implements. Browser-local storage is still useful as a *cache* (instant reopen, draft preservation), never as the source of truth. Cloudflare storage stays only for what it holds today and is good at: rate-limit counters, TOTP replay markers, session ids — small, ephemeral, non-content state. Note the honest consequence: today's KV file storage (30-day expiry) is the one place user content already sits in the cloud; item 6 above moves it home, and until then the docs should keep saying so plainly.

**推荐：Mac 本地 SQLite，由 Go 核心管理**（见 [REFACTOR-GO.md](REFACTOR-GO.md)），例如 `~/.config/nestgate/chats.db`，附件以文件形式放在旁边。Worker 继续做它擅长的事——登录、限流、单会话——并把已认证的历史/文件请求经隧道转发到 gate，gate 校验共享密钥与 Worker 断言的身份，正是 `owu.ts` 已实现的信任形态。浏览器本地存储仍可作*缓存*（秒开、保留草稿），但永不作事实来源。Cloudflare 存储只保留它今天存放且擅长的内容：限流计数、TOTP 重放标记、会话 id——小而短暂的非内容状态。也要诚实指出后果：今天的 KV 文件存储（30 天过期）是用户内容唯一已在云端的地方；上文第 6 项把它迁回家，在此之前文档应继续明说这一点。

One implementation note for the Go core: a pure-Go SQLite driver keeps the single static binary story intact (no cgo), at some binary-size cost; that trade-off belongs in the refactor doc's phase 1 spike, with a JSONL-files-plus-index fallback if SQLite proves awkward. Either way the on-disk format must be documented and exportable — users' history is theirs.

给 Go 核心的一点实现说明：纯 Go 的 SQLite 驱动能保住单静态二进制的故事（无 cgo），代价是二进制体积；这个取舍应放在重构文档第 1 阶段的探索中，若 SQLite 不顺手则回退到 JSONL 文件加索引。无论哪种，磁盘格式都必须有文档且可导出——用户的历史属于用户。

## Coexistence and migration · 共存与迁移

No flag day. The `UI_MODE` switch already exists, so the path is:

不搞一刀切。`UI_MODE` 开关已经存在，所以路径是：

1. **Run both.** Keep `UI_MODE=openwebui` as default while history/files land behind `builtin`. Ideally both UIs reachable at once during the trial (e.g. built-in at `chat.`, Open WebUI at a second hostname or path) so users can compare on their real data; if that complicates the Worker, a documented one-line flip plus restart is acceptable for the trial phase.
2. **Feature flag per install, then per user.** `UI_MODE` is per-deployment today. Before defaulting, allow a per-user override so one household member can trial the lightweight UI while others stay on Open WebUI.
3. **Import, don't strand.** Ship the importer (item 11) before flipping any default: read Open WebUI chats/uploads, write them into the local store, report counts, support `--dry-run`, and never delete the Open WebUI data. Export (JSON + Markdown) ships at the same time, so leaving is as easy as arriving.
4. **Flip the default only on evidence.** Criteria written down in advance, e.g.: history parity checklist green, importer tested on a real multi-user install, `nestgate doctor` understands both modes, and a full `nestgate bench` run is unaffected (the UI must not change model behaviour — Boost variants included).
5. **Rollback is a config change.** Because Open WebUI data is untouched and the flag is one line, rolling back is `UI_MODE=openwebui` + restart. Only after a release or two of the lightweight default — and a deprecation notice in the README — should `nestgate up` stop starting Open WebUI, and even then `nestgate uninstall`/cleanup of its data stays an explicit, asked-first step.

1. **两者并行。** 历史/文件在 `builtin` 后落地期间，保持 `UI_MODE=openwebui` 为默认。理想情况下试用期两个界面可同时访问（例如自建在 `chat.`、Open WebUI 在第二个主机名或路径），让用户用真实数据对比；若这让 Worker 变复杂，试用期可接受改一行配置加重启。
2. **先按安装、再按用户开关。** 今天 `UI_MODE` 是按部署的。改默认之前，允许按用户覆盖，让家里一个人先试轻量界面、其他人留在 Open WebUI。
3. **导入，不抛弃。** 在翻转任何默认之前先交付导入器（第 11 项）：读 Open WebUI 的对话/上传，写入本地存储，报告数量，支持 `--dry-run`，且永不删除 Open WebUI 数据。导出（JSON + Markdown）同时交付，让离开和到来一样容易。
4. **只凭证据翻转默认。** 标准事先写明，例如：历史对等清单全绿、导入器在真实多用户安装上测过、`nestgate doctor` 理解两种模式、且完整 `nestgate bench` 不受影响（界面不得改变模型行为——包括 Boost 变体）。
5. **回滚就是改配置。** 因为 Open WebUI 数据未动、开关只有一行，回滚就是 `UI_MODE=openwebui` + 重启。只有在轻量默认跑了一两个版本、且 README 发出弃用通知之后，`nestgate up` 才应停止启动 Open WebUI；即便那时，清理其数据也仍是明确询问后才做的步骤。

## Expected benefit (estimates) · 预期收益（估算）

The table below is **estimates, not measurements** — nobody has benchmarked this yet, and per NestGate's rule ("no claim without data") these numbers must be replaced by measured ones on a reference Mac (e.g. the 16 GB M1 used for FINDINGS) before they are quoted anywhere else. Directions are confident; magnitudes are placeholders to be verified.

下表是**估算，不是测量**——目前没人做过基准测试；按 NestGate 的规矩（“不拿数据说话的结论不算数”），这些数字在被引用到别处之前，必须先在参考 Mac（例如 FINDINGS 用的 16 GB M1）上换成实测值。方向可信，量级是待验证的占位。

| Dimension · 维度 | With Open WebUI (today) · 有 Open WebUI（今天） | Lightweight UI (estimate) · 轻量界面（估算） |
|---|---|---|
| Install steps · 安装步骤 | `install.sh` installs `uv`; first `up` downloads the pinned Open WebUI and its Python dependency tree; admin account seeded on first start | No `uv`/Open WebUI download for the chat path; one less pinned version to bump and test (LM Studio and cloudflared remain) |
| Resident memory · 常驻内存 | Open WebUI process tree: order of a few hundred MB idle (estimate) — meaningful on an 8–16 GB Mac next to a 4-bit model | Go core + static page: order of tens of MB (estimate); the browser does extraction/rendering |
| Startup time · 启动时间 | Python app boot + DB migrations on upgrade; seconds to tens of seconds to first usable page (estimate) | Static HTML from the Worker + Go core already running as the gate; near-instant shell, model load still dominates |
| Dependency count · 依赖数量 | Open WebUI's full Python tree (hundreds of packages, estimate) plus its frontend bundle; each upgrade is a compatibility event | Worker's bundled `_static` libs (pdf.js, mammoth, SheetJS) + Go stdlib-centred core; upgrades are NestGate's own releases |
| Accounts to reason about · 要理解的账号 | Worker users **and** Open WebUI accounts, kept in sync via trusted headers | Worker users only; one login, one session model |
| Failure modes · 故障模式 | `uv` env, Open WebUI DB, its config precedence (`ENABLE_PERSISTENT_CONFIG`), header-trust misconfiguration | Fewer moving parts; main new risk is our own history store — mitigated by export + backups of one file |

| 维度 | 有 Open WebUI（今天） | 轻量界面（估算） |
|---|---|---|
| 安装步骤 | `install.sh` 安装 `uv`；首次 `up` 下载锁定的 Open WebUI 及其 Python 依赖树；首次启动种下管理员账号 | 聊天路径不再需要 `uv`/Open WebUI 下载；少一个要升级和测试的锁定版本（LM Studio 与 cloudflared 仍在） |
| 常驻内存 | Open WebUI 进程树：空闲时数百 MB 量级（估算）——在 8–16 GB Mac 上与 4-bit 模型并存时不可忽略 | Go 核心 + 静态页面：数十 MB 量级（估算）；提取/渲染由浏览器完成 |
| 启动时间 | Python 应用启动 + 升级时 DB 迁移；到首个可用页面数秒到数十秒（估算） | Worker 发静态 HTML + Go 核心已作为 gate 运行；外壳近乎即时，模型加载仍占大头 |
| 依赖数量 | Open WebUI 的完整 Python 树（数百个包，估算）加其前端包；每次升级都是一次兼容性事件 | Worker 打包的 `_static` 库（pdf.js、mammoth、SheetJS）+ 以 Go 标准库为核心；升级即 NestGate 自己的发版 |
| 要理解的账号 | Worker 用户**和** Open WebUI 账号，靠可信头保持同步 | 只有 Worker 用户；一次登录、一套会话模型 |
| 故障模式 | `uv` 环境、Open WebUI 数据库、其配置优先级（`ENABLE_PERSISTENT_CONFIG`）、身份头信任误配 | 活动部件更少；主要新风险是我们自己的历史存储——靠导出 + 单文件备份缓解 |

How to turn estimates into data before deciding: script a cold `nestgate up` → first-token timing and idle RSS sampling for both modes on the same Mac/model, record install download sizes, and publish the numbers next to this document. If the measured benefit is small, that is also a fine answer — it would mean keeping Open WebUI and spending the effort on Boost instead.

决策前如何把估算变成数据：在同一台 Mac/模型上，脚本化测量两种模式的冷启动 `nestgate up` → 首 token 时间与空闲 RSS，记录安装下载体积，并把数字发布在本文旁边。如果实测收益很小，那也是一个很好的答案——意味着保留 Open WebUI，把精力花在 Boost 上。

## Recommendation · 建议

Proceed, in the order above, but keep Open WebUI as the default until the history + import criteria are met. The built-in page is much closer than "starting from scratch" — auth, streaming, uploads, in-browser document extraction, and a responsive shell already exist — and the missing pieces are the kind of bounded, testable work NestGate already does well. The prize is a stack that matches the pitch: LM Studio for models, a small Go core and a small Worker for everything else, and user data that lives on the user's Mac.

按上文顺序推进，但在历史 + 导入标准达成之前保持 Open WebUI 为默认。自建页面远比“从零开始”接近目标——认证、流式、上传、浏览器内文档提取、响应式外壳都已存在——缺失部分正是 NestGate 已擅长的那种边界清晰、可测试的工作。回报是一套与主张相符的技术栈：LM Studio 管模型，小巧的 Go 核心与 Worker 管其余一切，用户数据住在用户自己的 Mac 上。
