<div align="center">

# Pheme-Studio · 菲墨工坊

**一人融媒体指挥舱**

一个人坐在总编席位，指挥四个有分工、会驳回、要你签字的数字员工。

<br/>

`第二届全国人工智能应用创新大赛 · 人民数据 OPC 创业专项赛`
`赛道：媒体与传播 —— 融媒体采编与视听制作`

</div>

---

## 这个项目解决什么问题

融媒体采编是四个工种的接力：**策划定角度 → 主笔写稿并设计分镜 → 审校把关 → 制作配图配音**。

一个人兼任四个角色时，最先被砍掉的一定是审校。不是不想做，是：

- **人有盲区**。自己刚写完的稿子，极限词、绝对化表述、替主管部门下结论这类硬伤，写的时候根本注意不到。
- **没有标准**。没有词库、没有留痕、没有「不通过就打回」的强制流程，最后变成「我觉得还行就发了」。
- **过程不可见**。对话框里吐出来的成品，外行看不出它经历过什么，也就无法信任它。

**Pheme-Studio 的立论是：AI 在融媒体里的价值不是替代写作，而是把「三审三校」这种本该有、却常常被省略的流程，变成不可绕过的基础设施。**

---

## 和「一键生成」类工具的根本区别

| | 普通 AI 写作工具 | Pheme-Studio |
|---|---|---|
| 交互形态 | 一个输入框 → 一段文本 | 四个工位 → 有交接、有驳回、有签发 |
| 审校 | 可选，或者没有 | **强制卡点**，不通过进不了成品制作 |
| 审校依据 | 模型的「感觉」 | 23 条确定性词库扫描 + 模型事实核查，**双轨打分** |
| 过程 | 看不见 | 每步思考、工具调用、评分实时可见 |
| 责任 | 模糊 | 最终签发权**留在人手里**，系统只给「待签发」 |

---

## 核心机制：红蓝对抗双轨审校

这是整个项目的分水岭，也是演示时最该看的 30 秒。

```
                     ┌──────────────────────────┐
   Draft ───────────▶│ 轨道 A：规则词库扫描       │──▶ rule_score
                     │ 23 条 · 字面命中即命中      │   （例：10 分）
                     └──────────────────────────┘
                     ┌──────────────────────────┐
              ──────▶│ 轨道 B：LLM 事实核查       │──▶ llm_score
                     │ 判断题 · 看导向与法律      │   （例：62 分）
                     └──────────────────────────┘
                                 │
                                 ▼
              score = min(规则分, 模型分)
              任一条 high 级问题 → 直接压到 59 以下
              passed = (无 high) 且 (score ≥ 75)
```

**为什么取 min 而不是加权平均**：加权会把两类完全不同的信号揉成一个数字。规则扫出 10 分意味着「标题里就有极限词」，这是硬伤。取 min 让最坏的那一轨说了算 —— 符合合规审查「短板决定结论」的性质。

**为什么并排展示两个分**：只给一个总分，看不出「规则扫出 10 分、模型给 62 分」这种分歧；并排放，为什么被打回就一目了然。

**打回是真的打回**：`revision_trigger` 把问题清单原样回灌给主笔，主笔按条目定向修改，不是重写一篇新稿。前端的红色回流动画由后端真实事件驱动。

---

## 工作流

```mermaid
flowchart TD
    A([OPC 总编 · 人类]) -->|选题指令 + 平台/调性/轮次| B

    subgraph agents["四个数字员工"]
        B[① 选题策划<br/>角度 · 信源 · 风险预判]
        C[② 主笔与分镜<br/>图文 + 短视频口播]
        D{③ 红蓝对抗审校<br/>规则 + 模型 双轨}
        E[④ 视觉与视听执行<br/>封面 · 分镜 · 配音]
    end

    B --> C
    C --> D
    D -->|通过：score 不低于 75 且无 high| E
    D -->|不通过：revision_trigger<br/>问题清单回灌| C
    E --> F([人类总编签发<br/>human_gate])
    F -->|批准| G[导出 Markdown / HTML / JSON]

    style D fill:#3a1f1f,stroke:#ff695e,color:#fff
    style F fill:#1f3a29,stroke:#4cb86a,color:#fff
```

---

## 三栏指挥舱

```
┌─────────────────┬──────────────────────┬────────────────────┐
│  选题台          │   Live 协作流         │   成品台            │
│  ─────────────  │   ──────────────     │   ──────────────   │
│  · 选题指令      │   · 四个工位的实时思考 │   · 深度图文稿       │
│  · 3 个示例选题  │   · 工具调用卡片      │   · 分镜与配音       │
│  · 平台/调性/轮次│   · 红蓝对抗审校卡片  │   · 合规审计报告     │
│                 │   · 问题清单标红      │                    │
│  4-Agent 拓扑    │                      │   人类签发栏         │
│  ①→②→③→④        │                      │   · 批准签发         │
│  ⬑ 红色回流 ⬐    │                      │   · MD / HTML / JSON│
└─────────────────┴──────────────────────┴────────────────────┘
```

---

## 一键启动

### Windows

需要 **Python 3.12+** 和 **Node.js 18+**（脚本不替你装这两个，只装项目级依赖）。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-dev.ps1
```

脚本会：检测 `backend\.venv` 与 `frontend\node_modules`（缺失则按需安装）→ 分别在新窗口启动前后端 → 等就绪 → 打印地址 → 自动打开浏览器。

常用参数：

```powershell
.\start-dev.ps1 -SkipInstall    # 依赖已装好，直接启动（最快）
.\start-dev.ps1 -BackendOnly    # 只起后端
.\start-dev.ps1 -FrontendOnly   # 只起前端
```

已经有一个健康的后端在跑时，脚本会自动复用它而不是抢端口报错。

### 手动启动（macOS / Linux / 想自己控制）

```bash
# 后端
cd backend
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000

# 前端（另开一个终端）
cd frontend
npm ci
npm run dev
```

打开 **http://localhost:5173**　·　后端健康检查 **http://127.0.0.1:8000/api/health**

> 需要配一个模型 API Key 才能跑完整流程（见下一节）。没配时后端会直接报 `llm_not_configured`，不会用演示稿顶替。

---

## BYOK：用你自己的模型

代码与 Git 里**没有任何密钥**。只认你在设置面板里填的凭据。

1. 点顶栏「模型与工具设置」
2. 选一个厂商预设（DeepSeek / 硅基流动 / 通义千问 / OpenAI），会自动填好 `base_url` 和默认模型
3. 填入你的 API Key
4. 关闭弹窗，在左栏输入选题并启动

关于密钥的三件事：

- 只存在**你自己浏览器**的 `localStorage`，每次请求随 body 透传给本机后端，用完即弃；
- 不写入代码、不提交到 Git、不落盘、不打日志；
- 没有 Key 时**无法开始创作**：后端返回 `llm_not_configured`，前端弹出设置弹窗。系统不会用演示稿顶替。

---

## 依赖不可用时怎么办：说清楚，不发假信号

Phase 5 之后这条原则改了。旧版本「任何依赖挂掉都不开天窗」意味着用假数据填坑——本地语料、SVG 假图、写死剧本。现在一律如实说明：

| 能力 | 正常路径 | 不可用时 | 界面上怎么看出来 |
|---|---|---|---|
| **LLM** | 你的 BYOK 凭据 | `error(code="llm_not_configured")` + `done`，不启动任何 Agent | 前端自动弹出设置弹窗 |
| **联网检索** | ddgs 多后端（duckduckgo → yahoo → brave → mojeek），总预算 6 秒 | `results=[]`、`provider="search-unavailable"` | 信源卡片的 `note` 写明原因 |
| **语音合成** | edge-tts 四款中文神经音色，真实 MP3 | 备用音色 → 合法静音 WAV | 分镜面板标「占位音频」 |
| **AI 生图** | 你填了 `image_api_url` + key → `images.generate()` | 不出图，URL 为空 | 显示「去设置里配置生图接口」 |

**为什么改**：旧版无 Key 时自动降级到写死的演示稿，选非遗也能跑出低空经济的文章——一篇与标题无关的稿子，比一条明确的报错更有害。

---

## 技术细节里值得一提的两点

### 跨节点引文高亮

审校给出的 `quote` 是纯文本，但它在 Markdown 里可能被任何行内结构切开：

```markdown
## 低空经济：城市物流的**绝对领先**方案
```

渲染成 DOM 后，「绝对领先」会被 `<strong>` 包住 —— 在 DOM 层做字符串匹配必然失败。

解法是在 **Markdown 源码层**先打占位标记，渲染后再还原成 `<mark>`：

```
源文本  ...城市物流的**绝对领先**方案...
   ↓ markQuotes()
标记后  ...城市物流的**〔〔PHEME_HL〔绝对领先〕PHEME_HL〕〕**方案...
   ↓ react-markdown + 自定义 components
结果    <strong><mark>绝对领先</mark></strong>
```

难点在**长短包含的引文**：同时给出「全球首创」和「全球首创、唯一可靠」时，天真的 `split().join()` 会在已标记区间里再套一层，页面直接露出占位符。修复方式是先把文本切成「已标记 / 未标记」交替片段，只在未标记段做替换。这段逻辑抽到了 `frontend/src/lib/highlight.ts`，可以脱离 React 独立测试。

### POST + SSE

`/api/studio/run` 是 POST + JSON body（要传选题、参数、凭据），`EventSource` 只支持 GET，所以用 `fetch` + `ReadableStream` 手工解析。要处理三个坑：跨 chunk 的半帧、多行 `data:`、以及流式增量合并（不合并会刷出上百个气泡）。

---

## 目录结构

```text
Pheme-Studio/
├── start-dev.ps1            # Windows 一键启动
├── docs/
│   ├── architecture.md      # 系统架构说明（盲审级）
│   └── demo_cases.md        # 路演剧本与 3 分钟时间轴
├── backend/                 # FastAPI · Python 3.12
│   ├── main.py              # health / meta / run(SSE) / export / assets
│   ├── config.py            # 环境变量与默认值
│   ├── schemas.py           # 请求体 + 11 类 SSE 事件模型
│   ├── orchestrator.py      # 4-Agent 状态机 + 打回重写闭环
│   ├── agents/              # planner / writer / reviewer / producer
│   ├── tools/               # llm_client · compliance_rules · search
│   │                        # tts · image_gen · assets
│   ├── data/
│   │   └── compliance_lexicon.json   # 23 条规范词库
│   └── outputs/assets/      # 产物（自动清理，超 60 个删最旧）
└── frontend/                # React 19 + TS + Tailwind v4 + shadcn/ui
    └── src/
        ├── components/      # HeaderBar · TopicControlPanel · AgentTopologyBar
        │                    # WarRoomFeed · AuditCard · ArticleMarkdown
        │                    # OutputPreviewPanel · SettingsModal
        ├── hooks/
        │   └── useStudioStream.ts    # POST SSE 解析 + AbortController
        └── lib/
            ├── highlight.ts          # 引文标记（可独立测试）
            ├── settings.ts           # localStorage 持久化
            └── api.ts                # health / export / assetUrl
```

---

## 技术栈

**后端**　Python 3.12 · FastAPI · Pydantic v2 · OpenAI SDK（兼容任意端点）· edge-tts · ddgs · uvicorn

**前端**　React 19 · TypeScript · Vite 7 · Tailwind CSS v4 · shadcn/ui · lucide-react · react-markdown

**协议**　HTTP + Server-Sent Events（POST 流式）

**演进方向**　Tauri v2（Rust 内核）桌面端 —— 接口约束已就位：请求统一走 `apiBaseUrl`、导出走 `Blob`、CORS 已预设三种 Tauri 来源

---

## 合规与原创声明

- **仓库内不含任何真实密钥。** `.env`、`ai-workspace/`、`backend/outputs/`、`.mrdayone/`、`node_modules/`、`backend/.venv/` 均已列入 `.gitignore`。
- **系统不替代三审三校制度。** 合规词库为公开规范的整理样本，仅用于辅助审校提示，不构成法律意见；最终签发责任在人类总编。
- **审校的事实核查是模型判断，不是事实数据库。** 它擅长发现「缺少机构与统计口径」这类形式问题，不保证发现所有事实错误。
- **没有 Demo 剧本，也不造假稿。** 未配置 API Key 时后端直接返回 `llm_not_configured`，不会用写死的低空经济稿代替；联网检索不可用时返回空结果，不拿无关样本充数；未配置生图时不出图，不拿 SVG 冒充。
- 本项目为参赛作品，代码与文档由团队原创；依赖的开源库遵循各自许可证。

---

## 已知边界

技术评审最该看的一节 —— **这个系统现在不做什么**：

| | 现状 |
|---|---|
| 真机 LLM | 需自带 Key；未配置时直接报 `llm_not_configured`，不降级、不造假稿 |
| AI 生图 | 同上；未配置时不出图（URL 为空 + 引导提示），不用 SVG 冒充；真实生图请求未端到端跑通 |
| 联网检索 | 依赖第三方站点；被限流时如实返回空结果并在 note 说明，不用别的选题的样本充数 |
| 多用户与权限 | 无。当前是单机单人工具，`session_id` 只做产物隔离不做鉴权 |
| 持久化 | 无。稿件与审校记录在内存，服务重启即丢；产物文件落盘但元数据不落库 |
| Tauri 桌面端 | 未打包。接口约束已就位，Rust 侧代码尚未编写 |

---

<div align="center">

**详细实现见 [docs/architecture.md](docs/architecture.md)　·　演示流程见 [docs/demo_cases.md](docs/demo_cases.md)**

<br/>

© 2026 Pheme-Studio　|　参赛作品，仅供大赛评审与学习交流使用

</div>
