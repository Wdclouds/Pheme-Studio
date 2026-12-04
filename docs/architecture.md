# Pheme-Studio · 菲墨工坊 —— 系统架构说明

> 全国人工智能应用创新大赛 · 人民数据 OPC 创业专项赛
> 命题方向：媒体与传播 —— 融媒体采编与视听制作

本文档描述**当前仓库实际运行的实现**。凡本文提到的机制，都能在对应源码里找到；尚未来得及做的，统一记在最后一节「已知边界」，不含设想中的功能。

---

## 1. 命题与理念：为什么是「一人融媒体工作室」

### 1.1 命题背后的问题

融媒体采编的真实生产流程是四个工种的接力：策划定角度 → 主笔写稿并设计分镜 → 审校把关合规与事实 → 制作配图配音。中小机构与自媒体团队往往一个人兼任四个角色，问题不在于「写不出来」，而在于：

- **审校这一环被跳过**。人对自己刚写完的稿子有盲区，极限词、绝对化表述、替主管部门下结论这类硬伤，写的时候注意不到。
- **审校没有标准**。没有词库、没有留痕、没有「不通过就打回」的强制流程，最后变成「我觉得还行就发了」。
- **过程不可见**。一个对话框里吐出来的成品，外行看不出它经历过什么，也就无法信任它。

### 1.2 OPC 不是「一个人用 AI 写稿」

OPC（One-Person Company）在本文里的定义是：**一个人坐在总编席位，指挥若干个有明确分工的数字员工**。关键差别在于：

| 普通 AI 写作工具 | Pheme-Studio |
|---|---|
| 一个输入框 → 一段文本 | 四个工位 → 有交接、有驳回、有签发 |
| 审校是可选的一步 | 审校是**强制卡点**，不通过就回去重写 |
| 看不见过程 | 每一步的思考、工具调用、打分都实时可见 |
| 责任模糊 | 最终签发权**留在人手里**，系统只给「待签发」 |

这个项目的立论是：**AI 在融媒体里的价值不是替代写作，而是把「三审三校」这种本该有但常常被省略的流程，变成不可绕过的基础设施。**

---

## 2. 系统整体架构

### 2.1 部署形态

```
┌──────────────────────────────────────────────────────────┐
│  浏览器 / Tauri WebView                                    │
│  ┌────────────────────────────────────────────────────┐  │
│  │  React 19 + TypeScript + Tailwind v4 + shadcn/ui   │  │
│  │  ┌──────────┬─────────────┬──────────────────────┐ │  │
│  │  │ 左：选题台│ 中：协作流   │ 右：成品台 + 签发栏  │ │  │
│  │  │ +拓扑图   │ +审校卡片   │ +三格式导出          │ │  │
│  │  └──────────┴─────────────┴──────────────────────┘ │  │
│  └───────────────────────┬────────────────────────────┘  │
└──────────────────────────┼───────────────────────────────┘
                           │ HTTP + SSE（POST，流式）
                           │ CORS 白名单：5173 / 4173 / 3000 / 5273-5282 / tauri://
┌──────────────────────────▼───────────────────────────────┐
│  FastAPI（Python 3.12，uvicorn）                           │
│  ┌────────────────────────────────────────────────────┐  │
│  │ main.py        health · meta · run · export · assets│  │
│  ├────────────────────────────────────────────────────┤  │
│  │ orchestrator.py  4-Agent 状态机 + 打回重写闭环      │  │
│  ├──────────┬──────────┬──────────┬──────────────────┤  │
│  │ planner  │ writer   │ reviewer │ producer         │  │
│  ├──────────┴──────────┴──────────┴──────────────────┤  │
│  │ tools/: llm_client · compliance_rules · search    │  │
│  │         tts · image_gen · assets                  │  │
│  ├────────────────────────────────────────────────────┤  │
│  │ data/compliance_lexicon.json（23 条）              │  │
│  │ outputs/assets（产物，自动清理）                    │  │
│  └────────────────────────────────────────────────────┘  │
└──────────┬────────────────────────┬──────────────────────┘
           │ BYOK（每次请求透传）      │ edge-tts / ddgs / 生图端点
           ▼                        ▼
    用户自带的 OpenAI 兼容端点     第三方服务（可降级）
```

### 2.2 为什么是前后端分离而不是单体

三个理由，都指向同一个目标——**Tauri 桌面端要能零改动复用**：

1. 前端所有请求统一走 `apiBaseUrl`（默认 `VITE_API_BASE_URL || http://127.0.0.1:8000`），没有一处硬编码 `localhost`。桌面端打包时后端以 sidecar 进程运行在同一个回环地址，前端代码一行不用改。
2. 导出用 `Blob` + `URL.createObjectURL`，不用 `<a download>` 直链——后者在 Tauri 的 WebView 里行为不一致。
3. CORS 白名单里预先放进了 `tauri://localhost`、`http://tauri.localhost`、`https://tauri.localhost` 三种 Tauri v2 的来源形式。

### 2.3 一次完整运行的时序

```mermaid
sequenceDiagram
    autonumber
    participant U as OPC 总编（人）
    participant F as 前端（React）
    participant O as orchestrator
    participant P as planner
    participant W as writer
    participant R as reviewer
    participant D as producer
    participant X as 外部工具

    U->>F: 选题指令 + 平台/调性/轮次
    F->>O: POST /api/studio/run（SSE）
    O-->>F: session_start
    O->>P: 选题策划
    P->>X: 联网检索（可选，6s 超时）
    X-->>P: 信源 / 本地兜底
    P-->>F: 大纲 + 信源卡片
    O->>W: 第 1 轮写作（无 revision）
    W-->>F: draft_update（含违规词初稿）
    O->>R: 双轨审校
    R-->>F: audit_report（规则 10 分 / 模型 62 分）
    Note over O: 未通过 → 不进入 producer
    O-->>F: revision_trigger（问题清单回灌）
    O->>W: 第 2 轮定向重写（带 revision）
    W-->>F: draft_update（修订稿）
    O->>R: 第 2 轮审校
    R-->>F: audit_report（91 分 PASS）
    O->>D: 成品制作
    D->>X: edge-tts 合成 / 生图
    X-->>D: MP3 / 图片
    D-->>F: asset_ready
    O-->>F: human_gate（等待人类签发）
    U->>F: 点击「批准签发」
    F->>O: POST /api/studio/export
    O-->>F: {filename, mime_type, content}
    F->>U: Blob 下载
```

---

## 3. 4-Agent 协同状态机

### 3.1 四个工位

| 工位 | 源码 | 职责 | 输入 | 输出 |
|---|---|---|---|---|
| ① 选题策划 | `agents/planner.py` | 判断题型、给切入角度、列待核实数据点、出信源 | 选题 + 平台 + 调性 | `Plan`（大纲、信源、风险预判） |
| ② 主笔与分镜 | `agents/writer.py` | 写正文 + 设计短视频分镜 | `Plan` + 上一轮 `revision` | `Draft`（Markdown + 分镜表） |
| ③ 红蓝对抗审校 | `agents/reviewer.py` | 双轨评审，给结构化问题清单 | `Draft` + `Plan` | `AuditReportPayload` |
| ④ 视觉与视听执行 | `agents/producer.py` | 封面、分镜图、配音、视听元数据 | `Draft` | `AssetReadyPayload` |

### 3.2 状态机主干

状态机的实际代码在 `orchestrator.py` 的 `while round_no <= req.max_review_rounds` 循环里：

```mermaid
flowchart TD
    A[session_start] --> B[planner 选题策划]
    B --> C{有 Plan?}
    C -- 否 --> C1[抛错：选题策划未产出计划]
    C -- 是 --> D[writer 第 N 轮写作]
    D --> E{有 Draft?}
    E -- 否 --> E1[抛错：主笔未产出稿件]
    E -- 是 --> F[reviewer 双轨审校]
    F --> G{audit.passed?}
    G -- 是 --> H[approved = true, break]
    G -- 否 --> I{round >= max_review_rounds?}
    I -- 是 --> J[轮次耗尽，转人工]
    I -- 否 --> K[revision_trigger<br/>问题清单回灌给 writer]
    K --> L[round += 1]
    L --> D
    H --> M[producer 成品制作]
    J --> M
    M --> N[human_gate 人类签发卡点]
    N --> O[done]
```

### 3.3 轮次语义（容易误解，单独说明）

`max_review_rounds` 限制的是**最多审几轮**，不是「最多打回几次」。

- `max_review_rounds = 1`：写完 → 审一次 → 不管过没过都直接进成品制作 + 人工签发。选这个值就看不到打回重写。
- `max_review_rounds = 3`：最多可以经历「写 → 审 → 打回 → 写 → 审 → 打回 → 写 → 审」，第三次审完无论结果如何都转人工。

**轮次耗尽不等于放行**。工种代码里写得很明确：轮次用完时若仍有 high 级问题，`human_gate` 的消息会变成「已达最大审校轮次，仍有 N 条高风险问题，请人类总编决定：修改后发布 / 退回重写 / 不予采用」。系统不会替人做这个决定。

---

## 4. 核心机制：红蓝对抗双轨审校

这是整个项目与「一键生成」类工具的分水岭，也是评审最该看的地方。

### 4.1 双轨指的是什么

审校有两条**独立**的打分路径，结果并排呈现，不互相掩盖：

```
                        ┌─────────────────────┐
    Draft ─────────────▶│ 轨道 A：规则词库扫描 │──▶ rule_score
                        │ 确定性，字面命中即命中│    （例：10 分）
                        └─────────────────────┘
                        ┌─────────────────────┐
                 ──────▶│ 轨道 B：LLM 事实核查 │──▶ llm_score
                        │ 判断题，看导向与法律 │    （例：62 分）
                        └─────────────────────┘
                                     │
                                     ▼
                          score = min(rule, llm)
                          有 high 问题 → 直接压到 59 分以下
                          passed = (无 high) 且 (score >= 75)
```

**为什么取 min 而不是加权平均**：加权会把两类完全不同的信号揉成一个数字。规则扫出 10 分意味着「标题里就有极限词」，这是硬伤；模型给 62 分是「整体还行，但有问题」。加权平均会得到 36 分这种既不像硬伤也不像及格的数字，评审看不懂为什么被打回。取 min 让最坏的那一轨说了算，符合合规审查「短板决定结论」的性质。

**为什么带 high 就压到 59 以下**：59 与 60 的差别在观感上是「差一点」和「及格」，但一条 high 级问题（比如替主管部门宣布「已全部通过」）是可以直接导致稿件撤稿的。把「有 high」显式映射到不及格区间，避免出现「92 分但有 3 条 high」这种自相矛盾的报告。

### 4.2 轨道 A：23 条规则词库

词库在 `backend/data/compliance_lexicon.json`，`version 1.0.0`，23 条，分三类：

| 分类 | 条数 | 典型条目 |
|---|---|---|
| 极限词 / 绝对化用语 | 10 | 绝对领先、全国第一、史无前例、全球首创 |
| 规范表述 | 7 | 数据须带机构与口径、匿名信源需说明 |
| 导向与法律风险 | 6 | 替主管部门下结论、超出新闻边界 |

严重度分布：**high 13 条 / medium 9 条 / low 1 条**。每条都带 `reason`（为什么违规）与 `suggestion`（怎么改），前端直接渲染成「问题 + 建议」。

措辞层面上，词库刻意避免了「这是法律意见」的口吻——语料是公开规范的整理样本，最终判断权仍在人。

### 4.3 轨道 B：LLM 事实核查

规则扫不出「5000 亿元没有机构名称和口径」这类问题——字面上没有任何极限词，但它是一条不可核查断言。这一轨交给模型，提示词要求输出结构化 JSON：

```json
{
  "score": 0-100,
  "issues": [
    {
      "severity": "high | medium | low",
      "category": "事实 / 合规 / 导向 / 结构",
      "quote": "原稿里的原文片段",
      "reason": "为什么有问题",
      "suggestion": "怎么改"
    }
  ]
}
```

模型返回后与规则命中的问题合并去重（`_merge_issues`），进入同一份问题清单。

### 4.4 强制打回：问题清单原样回灌

审校不通过时，`revision_trigger` 事件携带完整的 `issues` 数组回到主笔：

```
reviewer.audit_report {passed: false, score: 10, issues: [13 条]}
        │
        ▼
revision_trigger {round: 2, reason: "...", issues: [13 条]}
        │
        ▼
writer.run_writer(..., revision=audit)
        │  主笔把每条 issue 的 quote + reason + suggestion
        │  当成「必须改的点」逐条处理
        ▼
draft_update（第 2 稿）
```

**这不是 UI 上播放的动画**。前端的红色回流虚线、拓扑图上的 `rejected → revising` 状态，都是后端真实事件驱动的。第二次审校的分数也是真实算出来的。

### 4.5 没有 Demo 模式：无 Key 直接报错

Phase 5 删除了一套「无 Key 自动降级到 Demo」的写死剧本（包含低空经济大纲、两版初稿、13 条固定问题、固定复审台词）。删掉的原因不是嫌麻烦：

1. 写死的剧本**不随选题变化**。实测确认：输入「生成式 AI 赋能地方非遗传承」，Demo 产出的标题是「低空经济：城市物流的绝对领先方案」——一篇与标题无关的稿子，比报错更误导人。
2. 静默降级会让用户以为自己跑的是真实模型。路演现场填错了 Key，界面上看不出任何异常，直到有人细读稿子才发现。

现在的行为：`resolve_llm()` 在请求体与 `.env` 都拿不到 Key 时抛 `LLMNotConfigured`，编排器在**任何 Agent 启动之前**就把它转成：

```
event: error   code=llm_not_configured, hint="请在右上角「设置」中填入您的 DeepSeek / OpenAI 兼容 API Key"
event: done    status=failed, rounds=0, summary="未配置模型，会话未启动。配置 API Key 后重试。"
```

流里只有这两个事件，没有 `session_start`、没有任何 Agent 活动。前端收到 `llm_not_configured` 会自动弹设置弹窗。

模型调用中途失败（401/429/超时）同样如实报 `error(code="llm_call_failed")` + `done`，**不回退到任何写死的稿件**。

---

## 5. 实时 SSE 协议

### 5.1 为什么不用 EventSource

`EventSource` 只支持 GET。本项目的 `/api/studio/run` 是 POST + JSON body（要传选题、参数、BYOK 凭据），所以前端用 `fetch` + `ReadableStream` 手工解析 SSE 帧。

### 5.2 帧格式

标准 SSE 信封，`event:` 定类型，`data:` 是一行 JSON：

```
event: agent_message
data: {"timestamp":"2026-12-01T...","agent":"writer","round":1,"payload":{...}}

```

### 5.3 前端解析器要处理的三个坑

`frontend/src/hooks/useStudioStream.ts` 里逐一处理了：

1. **跨 chunk 半帧**：网络分片会把一个 `data:` 行切成两半，必须用缓冲区拼接，直到遇到完整的 `\n\n` 边界才解析。
2. **多行 data**：SSE 规范允许一个事件有多行 `data:`，需要按 `\n` 拼回一个 JSON。
3. **增量合并**：`agent_message` 会流式逐字推送，如果每条都追加成新气泡，一场会刷出上百条。所以按 `agent + round + kind` 合并同一条消息，只在内容变化时更新。

### 5.4 11 类事件

`schemas.py` 里定义：

| 事件 | 用途 |
|---|---|
| `session_start` | 会话开始，带 session_id / 模式 / 轮次上限 |
| `agent_status` | 工位状态流转（idle / running / done / rejected / revising） |
| `tool_call` | 工具调用卡片（搜索、词库、TTS、生图） |
| `agent_message` | 思考 / 陈述 / 警告 / 赞扬，流式增量 |
| `draft_update` | 稿件更新（含轮次、字数、分镜） |
| `audit_report` | 审校报告（分数、双轨分、问题清单） |
| `revision_trigger` | 打回，携带问题清单；`from_agent` 为 `reviewer`（红军自动打回）或 `opc`（人类总编手动打回） |
| `asset_ready` | 产物就绪（封面、音频、分镜图、视听元数据、`image_configured`） |
| `human_gate` | 人类签发卡点 |
| `error` | 错误（`code` 区分 `llm_not_configured` / `llm_call_failed` / `orchestration_failed`） |
| `done` | 结束，带 final_score |

### 5.5 REST 接口清单

除两条 SSE 流之外都是普通 JSON 接口，运行时从 `app.routes` 枚举：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查，含 `env_llm_configured` 与词库统计 |
| GET | `/api/meta` | 能力自述：音色列表、画幅选项、词库摘要 |
| POST | `/api/studio/run` | 全自动创作，**SSE** |
| POST | `/api/studio/revise` | 总编带批注打回重写，**SSE** |
| POST | `/api/studio/export` | 导出 Markdown / HTML / JSON，返回内容本体而非文件流 |
| POST | `/api/studio/tts` | 改词或换音色重合成，返回 `{audio_url, duration_seconds, duration_hint, voice, provider, note}` |
| GET | `/api/tts/voices` | 四款中文神经音色（`id` / `name` / `gender` / `style` / `best_for`） |
| GET | `/api/lexicon` | 全部规则（含禁用）+ 统计 |
| POST | `/api/lexicon` | 新增自定义词条，返回 201 与最新全量列表 |
| PATCH | `/api/lexicon/{rule_id}` | 开关启用状态；自定义词条还可改内容 |
| DELETE | `/api/lexicon/{rule_id}` | 删除自定义词条（内置词条返回 400） |
| POST | `/api/lexicon/reset` | 清空自定义增量，恢复 23 条基线 |
| GET | `/api/assets/{filename}` | 产物访问，拒绝 `..` 与子目录 |

**`/api/studio/revise` 的请求体**必须带回当前版本，因为后端不持久化会话：

```json
{
  "session_id": "原会话ID", "topic": "…", "platform": "…", "tone": "…",
  "current_round": 2, "article_markdown": "当前正文", "title": "当前标题",
  "video_script": [{"scene": 1, "visual": "…", "narration": "…", "duration": "8s"}],
  "editor_feedback": "总编批注",
  "settings": { "llm_api_key": "…" }
}
```

返回的流复用同一套事件：`revision_trigger(from_agent="opc", round=current_round+1, reason=editor_feedback)` → `draft_update` → `audit_report` → `asset_ready` → `human_gate` → `done`。

**词库的分层**：基线 `data/compliance_lexicon.json` 只读（内置词条只能禁用，不能改内容或删除）；增量存 `outputs/custom_lexicon.json`，结构为 `{"disabled_builtin": [...], "custom": [...]}`。两个文件的 mtime 任何一个变化就让缓存失效，所以 `scan_text()` 每次拿到的都是最新启用状态，改完不用重启。

### 5.6 历史保留：不能用新稿覆盖初稿

这是需求里明确指出的点。前端状态里 `drafts` 和 `audits` 是**只追加**的数组，不做替换。原因是「红蓝对抗前后对比」这个核心卖点依赖它：两版并排才看得出改了什么。

### 5.7 停止机制

用 `AbortController`。这里有一个容易写错的地方：用户点了停止又立刻重开，旧流的 `finally` 会把新流的 `running` 误置为 `false`。所以 `catch (AbortError)` 和 `finally` 都加了判定：

```ts
if (abortRef.current === controller) {
  abortRef.current = null;
  setState((prev) => ({ ...prev, running: false }));
}
```

只有「我仍然是当前流」才有资格收尾。

---

## 6. 前端技术细节：跨节点引文高亮

### 6.1 问题

审校给出的 `quote` 是纯文本，比如「绝对领先」。但它在 Markdown 源码里可能落在任何位置：

```markdown
## 低空经济：城市物流的**绝对领先**方案
正文提到`绝对领先`这个词。还有 **全球首创、唯一可靠** 这种。
```

渲染成 DOM 后，「绝对领先」可能被 `<strong>` 包住，也可能被切成 `绝对` + `领先` 两个文本节点。**在 DOM 层做字符串匹配必然失败**。

### 6.2 解法：在源文本层打标记

渲染前先在 Markdown 源码里把引文包成占位标记，交给 react-markdown 渲染，最后用自定义组件还原成 `<mark>`：

```
源文本：  ...城市物流的**绝对领先**方案...
        ↓ markQuotes()
标记后：  ...城市物流的**〔〔PHEME_HL〔绝对领先〕PHEME_HL〕〕**方案...
        ↓ react-markdown
DOM：     <strong>〔〔PHEME_HL〔绝对领先〕PHEME_HL〕〕</strong>
        ↓ splitHighlights()（自定义 components）
结果：    <strong><mark>绝对领先</mark></strong>
```

标记选 `〔〔...〕〕` 而不是 `<mark>`，因为 Markdown 会把裸 HTML 当文本转义，用自定义标记只影响文本内容，不破坏语法解析。

### 6.3 嵌套标记的坑（实际踩过）

最初的实现是直接 `split(quote).join(OPEN+quote+CLOSE)`。当审校同时给出**长短包含关系**的引文时就会出问题：

```
引文列表：["全球首创、唯一可靠", "全球首创", "唯一"]
原文：    某企业宣称其技术全球首创、唯一可靠的解决方案。

第一次替换（长引文）：
  某企业宣称其技术〔〔PHEME_HL〔全球首创、唯一可靠〕PHEME_HL〕〕的解决方案。
第二次替换（"全球首创"）：
  会在已标记的区间内部再插一层 → 嵌套深度 2
第三次替换（"唯一"）：
  再套一层 → 深度 3，页面直接露出 PHEME_HL 字样
```

**修复方式**：先把文本按已有的 `OPEN…CLOSE` 区间切成「已标记 / 未标记」交替的片段数组，每个引文只作用于**未标记**的片段。长引文优先排序，短引文自然只落在剩余文本里。

这段逻辑抽到了 `frontend/src/lib/highlight.ts`（不依赖 React），所以能脱离组件直接跑测试。6 个用例覆盖：长短包含（两种传入顺序）、同一引文出现多次、跨行引文、标题里的引文、互不重叠的多条引文。**同时用旧实现跑同一组用例做对照**——旧实现确实产出嵌套深度 2 的标记，证明这些用例抓得住这个 bug。

### 6.4 渲染侧

`ArticleMarkdown.tsx` 的 `components` 里，每一类文本容器都要过一遍 `splitHighlights`：

```tsx
p:     ({ children }) => <p>{splitHighlights(children)}</p>,
li:    ({ children }) => <li>{splitHighlights(children)}</li>,
strong:({ children }) => <strong>{splitHighlights(children)}</strong>,
em:    ({ children }) => <em>{splitHighlights(children)}</em>,
h1:    ({ children }) => <h1>{splitHighlights(children)}</h1>,
h2:    ({ children }) => <h2>{splitHighlights(children)}</h2>,
h3:    ({ children }) => <h3>{splitHighlights(children)}</h3>,
blockquote: ({ children }) => <blockquote>{splitHighlights(children)}</blockquote>,
```

漏掉任何一类，那一类容器里的占位符就会原样露出来。

---

## 7. BYOK 与失败处理

### 7.1 密钥安全红线

- **代码与 Git 里没有任何 API Key**。仓库里只有 `.env.example`，全是空值或占位符。
- 密钥只认前端设置面板输入的 `llm_api_key`，存在**浏览器 localStorage**，每次请求随 body 透传给后端，用完即弃，不落盘、不写日志。
- 后端 `config.py` 支持 `.env` 作为「本地开发回退值」，但前端每次请求透传的值**永远优先**。
- 没有 Key 时**直接报错**（`llm_not_configured`），不降级、不造假稿。理由见 4.5 节。

### 7.2 三个外部依赖的处理方式

原则从「任何依赖挂掉都不能开天窗」改成了：**任何依赖挂掉都要如实说明，不发假信号**。

#### 一、联网检索（`tools/search.py`）

```
真实检索（多后端按序尝试）
    │
    ├─ duckduckgo → yahoo → brave → mojeek
    │   每个后端 3 秒上限，总预算 6 秒
    │
    ├─ 成功 → provider="ddgs"，note 写「实时联网检索（后端 xxx）」
    ├─ 超时 → provider="search-unavailable"，results=[]，note 写具体原因
    ├─ 失败 → provider="search-unavailable"，results=[]
    └─ 无结果 → provider="search-unavailable"，results=[]
```

**为什么是多后端而不是锁死一个**：实测发现 ddgs 默认的 `backend="auto"` 会挨个试 7 个引擎，一次查询能拖到 7 秒以上，正好撞上 6 秒超时；但反过来只锁 `duckduckgo` 也不行——在部分网络环境下它会被限流，直接返回 "No results found"。多后端按序尝试是实测出来的折中。

**没有本地兜底语料了**。旧版内置 4 条低空经济的「脱敏样本」，问题在于：写非遗选题的稿子会凭空引用无人机航线。拿不到就是拿不到：`results=[]`，`note` 写明「本轮不提供外部信源，正文中的关键数据请人工核对后再引用」。主笔和读者都知道这一轮手里没有外部材料。

#### 二、语音合成（`tools/tts.py`）

```
enable_tts = true
    │
    ├─ edge-tts 可用 → 按请求音色合成（白名单校验，未知值退回云希）
    │                    ├─ 成功 → 真实 MP3，provider="edge-tts:<voice>"
    │                    └─ 失败 → 换一个常用音色
    │                              └─ 再失败 → 静音 WAV，provider="placeholder"
    ├─ edge-tts 未安装 → 静音 WAV
    └─ 口播稿为空 → 静音 WAV
```

**音色白名单**：`zh-CN-YunxiNeural`（云希，新闻腔）/ `zh-CN-XiaoxiaoNeural`（晓晓，温情）/ `zh-CN-YunjianNeural`（云健，纪录片）/ `zh-CN-XiaoyiNeural`（晓伊，网感）。`resolve_voice()` 把任意输入收敛到白名单，不会把用户输入原样丢给 edge-tts。

**为什么降级用静音 WAV 而不是空 mp3**：0 字节的 mp3 会让 `<audio>` 触发 `error` 事件，前端看起来像 bug；静音 WAV 是合法音频，播放器能正常走到 `ended`。

**时长怎么来的**：`edge-tts` 的 `boundary` 参数默认是 `SentenceBoundary`，它**不返回逐词时间戳**。必须显式传 `boundary="WordBoundary"` 才能拿到每个词的 `offset`/`duration`，据此算出真实时长。拿不到时间戳时退回按语速估算（约 4 字/秒 + 8% 标点余量）。

#### 三、AI 生图（`tools/image_gen.py`）

```
用户填了 image_api_url + image_api_key？
    │
    ├─ 是 → AsyncOpenAI.images.generate()
    │        ├─ 成功 → PNG 落盘，provider="image-api"
    │        └─ 失败 → 返回 None，不产出图像
    │
    └─ 否 → 返回 None

调用方（producer）拿到 None 时：
  cover_image_url = ""，所有 storyboard image_url = ""
  image_configured = false
  provider_notes 写「未配置生图 API，请前往「设置」配置生图接口后即可生成视觉配图」
```

**只认请求体透传的 `image_api_*`**，不读 `.env` 的回退值——避免用户没主动配置就产生费用。

**为什么不再用 SVG 假装配图**：一张排版好的色块图看起来像成品，读者和评委默认「这就是 AI 画的」。现在没配置就看见「没配置」，前端显示引导提示。`image_scope` 可选 `cover_only`（默认，每场 1 张）或 `all_scenes`（封面 + 每镜一张，用 `asyncio.gather` 并发）。

### 7.3 产物目录自动清理

排练十几次后 `backend/outputs/assets/` 会堆几百个音频与图片。`tools/assets.py` 在每次生成新产物前清理：

- 文件数 > 60：按修改时间从旧到新删到 60 以内
- 修改时间早于 24 小时：一律删

只删 `assets_dir` 直接子目录下的普通文件，不递归、不删目录。

---

## 8. 向 Tauri v2（Rust 内核）的演进架构

当前实现已经按桌面端写，迁移到 Tauri v2 不是重写，而是接线。已经就位的地基：

| 已就位 | 源码位置 | 为 Tauri 解决了什么 |
|---|---|---|
| 请求统一走 `apiBaseUrl` | `lib/settings.ts` | 桌面端换端口/换地址不需要改业务代码 |
| 导出走 Blob | `lib/api.ts` | WebView 里 `<a download>` 行为不一致，Blob 是稳定的 |
| CORS 预设三种 Tauri 来源 | `config.py` | 打包后 WebView 的 Origin 不被挡 |
| 固定端口 5173 + strictPort | `vite.config.ts` | 端口漂移会导致 Origin 变化被 CORS 挡住 |

### 8.1 目标形态

```mermaid
flowchart LR
    subgraph Tauri["Tauri v2 应用（Rust 内核）"]
      W["WebView2 / WKWebView<br/>前端 dist 静态资源"]
      R["Rust 主进程<br/>窗口管理 · 更新 · 权限"]
      S["Sidecar: Python 后端<br/>uvicorn 127.0.0.1:8000"]
      W -- "HTTP + SSE" --> S
      R -- "启动/监控/退出" --> S
    end
    S -- "edge-tts / ddgs / LLM" --> NET[(外部服务)]
```

### 8.2 迁移清单

1. **前端打包**：`npm run build` 产物直接作为 Tauri 的 `frontendDist`，无需改动。
2. **后端作为 sidecar**：把 `backend/` 用 PyInstaller 打成单文件可执行，放进 Tauri 的 `externalBin`，在 Rust 侧启动与退出时一同管理。
3. **端口协商**：桌面端不该硬占 8000。启动时由 Rust 选一个空闲端口，通过 Tauri 的 `invoke` 把地址注入前端，覆盖 `apiBaseUrl` 默认值。
4. **进程健康**：Rust 侧轮询 `/api/health`，后端崩溃时自动重启并通知前端。
5. **数据落在用户目录**：`assets_dir` / `export_dir` 从 `backend/outputs/` 改为系统的 AppData 目录（`config.py` 已支持 `PHEME_ASSETS_DIR` 环境变量覆盖）。

**结论**：第 1 步是零改动的；第 2–5 步都是 Rust 侧的接线工作，现有的 Python 与 React 代码不需要动。这也是当初坚持前后端分离、坚持 `apiBaseUrl` 统一入口的原因。

---

## 9. 工程数据与实测基线

以下数字都是在本机真实跑出来的，不是估算：

| 指标 | 实测值 | 测法 |
|---|---|---|
| 无 Key 时的 `/api/studio/run` | 2 个事件：`error(llm_not_configured)` + `done` | `curl -N` 计数 |
| run / revise 全链路接线 | 事件序列完整，`human_gate` + `done` 收尾 | 测试替身 LLM（非真模型） |
| 词库 CRUD | 23 → 新增 → 禁用/启用/改词/删 → 重置回 23 | 接口 + `scan_text()` 断言 |
| 多音色真实 MP3 | 云希 5.0s / 晓伊 5.7s，帧头 `ff f3 64` | `POST /api/studio/tts` |
| 检索降级 | 本机被限流时 `results=[]`、`provider="search-unavailable"` | 真实查询 |
| 类型检查 | `pyright backend/` 0 errors | — |
| 前端构建 | 572 KB（gzip 179 KB） | `npm run build` |

> 曾经的「127 事件 / 10 分打回 / 91 分通过 / 38.95 秒音频」都是 Demo 剧本时代的数字，那些剧本已删除，旧数字不再代表当前行为。

---

## 10. 已知边界

技术评审最该看的一节——**这个系统现在不做什么**。

1. **真机 LLM 未在本仓库内验证**。需要用户自带的 API Key，由用户在浏览器设置面板亲自实测。已验证的是：无 Key 时正确报 `llm_not_configured`、不造假稿；有 Key 时的全链路接线用测试替身跑通（事件顺序、state 交接、producer 参数），但**未证明模型自由发挥时的稿件质量**。
2. **真实 AI 生图未端到端跑通**。原因同上（需要用户 Key）。已验证的是：未配置时 `image_configured=false` 且所有图片 URL 为空；`image_scope` 两条分支与 `generate_image` 接线在类型检查和测试替身下均正常。
3. **联网检索稳定性依赖第三方站点**。多后端兜底提高了成功率，但 yahoo / brave 等不是官方 API，长期可用性无法保证。本机实测这三个后端均被限流，系统会如实返回空结果。
4. **审校的「事实核查」是模型判断，不是事实数据库**。它擅长发现「缺少机构与口径」这类形式问题，不保证发现所有事实错误。文档与 UI 都明确写了：最终责任在人类总编，系统不替代三审三校制度。
5. **没有多用户与权限体系**。当前是单机单人工具，`session_id` 只做产物隔离，不做鉴权。
6. **没有持久化存储**。稿件与审校记录都在内存里，服务重启即丢。产物文件落在磁盘上，但元数据不落库。也因此 `POST /api/studio/revise` 要求前端把当前正文与分镜随请求回传。
7. **Tauri 桌面端尚未打包**。迁移所需的接口约束已经就位（见第 8 节），但 Rust 侧代码还没写。

---

## 附：源码索引

| 关注点 | 位置 |
|---|---|
| SSE 契约 | `backend/schemas.py`（11 类事件 + 请求/响应模型） |
| 状态机 | `backend/orchestrator.py`（`run_planner` → 写审循环 → `run_producer`） |
| 双轨打分 | `backend/agents/reviewer.py`（`_review_with_llm`、`score = min(rule, llm)`） |
| 规则词库 | `backend/data/compliance_lexicon.json` + `backend/tools/compliance_rules.py` |
| 检索降级 | `backend/tools/search.py`（`BACKEND_PRIORITY`、`SEARCH_TIMEOUT`） |
| 配音降级 | `backend/tools/tts.py`（`boundary="WordBoundary"`、`_pick_duration`） |
| 生图降级 | `backend/tools/image_gen.py`（`provider` 字段区分来源） |
| 产物清理 | `backend/tools/assets.py`（`prune_assets`） |
| SSE 解析 | `frontend/src/hooks/useStudioStream.ts` |
| 引文标记 | `frontend/src/lib/highlight.ts`（可独立测试） |
| 引文渲染 | `frontend/src/components/ArticleMarkdown.tsx` |
| 一键启动 | `start-dev.ps1` |
