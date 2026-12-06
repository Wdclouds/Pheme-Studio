<div align="center">

# Pheme-Studio · 菲墨工坊

**Agent-Native 一人融媒体指挥舱**

一个人坐在总编席位，通过对话与文档指挥四个有分工、会驳回、能出图配音、最终由你签字的数字员工。

<br/>

`第二届全国人工智能应用创新大赛 · 人民数据 OPC 创业专项赛（本科生组）`
`赛道：媒体与传播 —— 融媒体采编与视听制作`

</div>

---

## 一、项目定位与解决的核心痛点

融媒体采编本质上是四个工种的严格接力：**选题策划 → 主笔与分镜 → 三审三校 → 视觉与视听制作**。  
在 OPC（One-Person Company，一人公司）模式下，一个人兼任四个工种时，最先被妥协的永远是**合规审校**与**多源核查**：

- **人有盲区**：自己写完的稿件，极限词、绝对化断言、未注明口径的数据、替主管部门下结论等硬伤往往视而不见。
- **过程黑盒**：传统“单框问答套壳”直接吐出成品，看不出信源从哪来、经历过什么审核、改了哪几句，媒体机构不敢用。
- **表单割裂**：真实编辑部不是填下拉框下单，而是总编把一份政策白皮书或一个模糊想法丢给策划，边聊边把切入角和风险定下来。

**Pheme-Studio 的核心主张：AI 在融媒体里的价值不是替代人类写稿，而是把「三审三校」「红蓝对抗」「多源溯源」变成一人工作室里不可绕过的基础设施，同时把最终签发权牢牢留在人类手里。**

---

## 二、与传统“AI 写作套壳”的本质区别

| 维度 | 传统 AI 写作工具 | Pheme-Studio（菲墨工坊） |
| :--- | :--- | :--- |
| **选题入口** | 静态表单 / 单轮提示词 | **底部悬浮 AI 选题会**：自然对话 + 拖入 PDF/Word/MD/TXT 文档，AI 自动识别「定题深挖 / 探索火文 / 国际时事」并生成可拍板方案 |
| **协作形态** | 黑盒一次性生成 | **4-Agent 状态机 + SSE 实时流**：74px 3 泳道纯色块追踪条 + 1 对 1 双向联动高亮日志，每步思考、工具调用、裁决全程透明 |
| **审校机制** | 无审校或仅靠模型客气打分 | **红蓝对抗双轨审校（强制卡点）**：23 条热更新确定性词库 + LLM 事实/导向核查，双轨取 `min`，不通过强制打回主笔定向重写 |
| **人机协同** | 生成即结束 | **并排 Diff 标红对比 + 在线编辑 + 总编批注手动打回重写 + 4 音色一键重配音 + 人类签发后导出** |
| **零假数据** | 失败时塞占位稿或假图 | **100% 真实链路**：无 Key 明确引导配置、检索/生图/审校失败如实呈现，绝不伪装通过或用假数据顶替 |

---

## 三、核心架构与 Multi-Agent 工作流

```mermaid
flowchart TD
    U(["OPC 人类总编<br/>自然对话 / 拖入 PDF·Word·MD·TXT"]) --> I["底部悬浮命令岛 · AI 选题会<br/>自动识别场景：定题深挖 / 探索火文 / 国际时事"]
    I -->|"拍板启动（携带文档全文与共识）"| P

    subgraph team["四个自主协同数字员工（SSE 实时推流）"]
        P["① 选题策划 Agent<br/>DeepSeek 检索 / 多源核查 / 拆解大纲"]
        W["② 主笔与分镜 Agent<br/>深度图文 + 短视频口播分镜"]
        R{"③ 红蓝对抗审校 Agent<br/>规则词库 + LLM 双轨取 min"}
        V["④ 视觉与视听执行 Agent<br/>2K AI 封面·正文插图 + 4 音色播音 MP3"]
    end

    P --> W
    W --> R
    R -->|"不通过：revision_trigger<br/>问题清单回灌定向修订"| W
    R -->|"通过（无 high 且总分 >= 75）"| V
    V --> G(["人类总编签发卡点 human_gate"])
    G -->|"不满意：总编输入批注手动打回"| W
    G -->|"批准签发"| E["一键导出 Markdown / HTML / JSON"]

    style R fill:#FDF2F2,stroke:#C53030,color:#9B1C1C
    style G fill:#EEF6F2,stroke:#2E6A51,color:#1E4635
```

### 核心卖点一：红蓝对抗双轨审校（短板决定结论）

```text
                     ┌──────────────────────────────┐
   Draft ───────────▶│ 轨道 A：确定性规则词库扫描    │──▶ rule_score
                     │ 23 条基线 + 在线热更新自定义  │    字面命中即扣分
                     └──────────────────────────────┘
                     ┌──────────────────────────────┐
              ──────▶│ 轨道 B：LLM 事实与导向复核    │──▶ llm_score
                     │ 查数据口径、信源、外事与边界  │    （思考模型 16K 预算防截断）
                     └──────────────────────────────┘
                                   │
                                   ▼
                score = min(rule_score, llm_score)
                任一条 high 级硬伤 → 总分直接压至 59 以下
                模型轨失败 → llm_score = null 且绝不放行（零伪装）
                passed = (无 high) 且 (双轨均有效) 且 (score >= 75)
```

- **真实打回重写**：不通过时后端发出 `revision_trigger`，把逐条违规原句、规范依据与修改建议回灌给主笔做**定向修订**（保留原有叙事，只改问题句并输出逐条修订说明）。
- **跨节点引文标红 & 并排 Diff**：前端保留全部历史稿件，支持左右并排对比「第 1 稿违规原句标红 vs 修订终稿」。

### 核心卖点二：纯白极简指挥舱与 3 泳道追踪条

```text
+======================================================================================+
|                                     Pheme-Studio                            [⚙ 设置] |
+======+===============================================================================+
| 历史 |  [ 上区：74px 3 泳道纯色块追踪条（4 阶段纵线分隔 + 双竖线 |■| 游标） ]         |
| 侧栏 |   输入/产出  ■ ■              ■        ■(红·打回)   ■                ■        |
| (可  |   模型         ■ ■ ■     ■ ■    ■ ■         ■ ■       ■ ■     ■               |
|  收  |   工具           ■                    ■                    ■ ■                |
|  起  +-------------------------------------------------------------------------------+
|  为  |  [ 双向联动高亮日志：收缩 3 行 / 展开 10 行，点色块联动日志，点日志定位游标 ]  |
|  48px|   ● 第 1 轮  [审校]  规则分 100 / 模型分 57，8 条问题，触发打回重写  [展开 ▾] |
|  窄  +-------------------------------------------------------------------------------+
|  条) |  [ 下区：超大纯白宽屏编辑与签发工作台 ]                                        |
|      |   [深度图文稿] [分镜与配音] [合规报告]      [并排 Diff] [在线编辑] [✓ 签发] [导出] |
| [+新]|   · 图文：2K AI 封面 + 正文段落后自动回嵌 AI 概念插图 + 违规原句标红           |
| 历史1|   · 分镜：口播词在线微调 + 4 款中文新闻/温情/纪录片/网感音色一键重合成 MP3     |
| 历史2|   · 合规：双轨评分卡片 + 完整问题台账                                          |
|      |                                                                               |
| [🛡] |              ╭────────────────────────────────────────────────╮               |
| 词库 |              │ [📎 传文档]  聊选题、丢方向，或输入总编批注... [▶]│ <- 可伸缩命令岛 |
+======+==============╰────────────────────────────────────────────────╯===============+
```

---

## 四、快速启动

### 方式一：Windows 一键启动（推荐）

前置环境：**Python 3.11 / 3.12+** 与 **Node.js 18+**（脚本会自动创建虚拟环境并安装项目依赖，同时自动为国内主流大模型域名配置 `NO_PROXY`，避免本地代理导致的连接失败）。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-dev.ps1
```

常用参数：
```powershell
.\start-dev.ps1 -SkipInstall    # 依赖已装好，极速直启
.\start-dev.ps1 -BackendOnly    # 仅启动后端
.\start-dev.ps1 -FrontendOnly   # 仅启动前端
```

### 方式二：手动启动（macOS / Linux / 自定义）

```bash
# 1. 启动后端（FastAPI）
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000

# 2. 启动前端（另开终端）
cd frontend
npm ci
npm run dev
```

打开浏览器访问：**http://localhost:5173**（后端健康检查：`http://127.0.0.1:8000/api/health`）。

---

## 五、BYOK 密钥配置与上游验证（零硬编码安全设计）

项目坚持 **BYOK（Bring Your Own Key）** 原则：源码与 Git 仓库中**不含任何真实 API Key**，所有凭据仅保存在用户本机浏览器 `localStorage` 中，并在每次请求时透传给本地后端。

点击页面右上角 **「设置」**：
1. **语言模型（必填）**：支持任意 OpenAI 兼容接口（内置 DeepSeek / 硅基流动 / 通义千问 / OpenAI 预设，推荐 DeepSeek 地址 `https://api.deepseek.com/v1`，填 Key 后点击 **「验证上游」** 即可自动拉取并点选 `deepseek-flash` 或 `deepseek-v4-pro`）。
2. **生图模型（可选）**：支持火山引擎方舟（`https://ark.cn-beijing.volces.com/api/v3`，Seedream 自动适配 `2K` 高清输出）、智谱 CogView 等 OpenAI 兼容 `/images/generations` 端点，同样支持点击 **「验证上游」** 自动筛选并点选生图模型；支持「仅封面 + 正文插图」或「含全部分镜图」。
3. **联网信息源（可选，默认自动）**：支持 **DeepSeek 官方纯工具检索**（`/v1/tools/search`，自动复用 DeepSeek Key，毫秒级返回权威中文信源）、**博查 Bocha**、**Tavily**、**DDGS（免 Key）**，支持配置权威信源域名偏好（如 `gov.cn, people.com.cn, xinhuanet.com`）与一键 **「测试信息源」**。
4. **中文播音配音（免费免 Key）**：内置 `edge-tts` 四款微软神经拟真中文音色（云希新闻男声 / 晓晓温情女声 / 云健纪录片男声 / 晓伊网感女声），开箱即用。

---

## 六、目录结构

```text
Pheme-Studio/
├── README.md                        # 本说明文档
├── .env.example                     # 可选服务端回退配置模板（不含任何真实 Key）
├── start-dev.ps1                    # Windows 一键检测、安装与防代理启动脚本
├── backend/                         # Python FastAPI + 4-Agent 异步编排后端
│   ├── main.py                      # 16 个 REST / SSE 路由入口与三格式防 XSS 导出
│   ├── orchestrator.py              # 4-Agent 状态机（全自动流 + 总编手动打回流）
│   ├── schemas.py                   # 请求体、响应体与 11 类 SSE 事件模型
│   ├── agents/                      # planner / writer / reviewer / producer 四个数字员工
│   ├── tools/                       # llm_client / ideation / uploads / search / compliance_rules / tts / image_gen / probe / assets
│   └── data/compliance_lexicon.json # 23 条融媒体合规审查基线词库
├── frontend/                        # Vite + React + TypeScript + Tailwind CSS 纯白指挥舱
│   └── src/
│       ├── components/              # HeaderBar / HistorySidebar / LexiconDrawer / PipelineRibbon / OutputWorkspace / CommandIsland / SettingsModal / ProbeModelsPanel / SearchSourcePanel
│       ├── hooks/                   # useStudioStream (POST SSE) / useStudioHistory
│       └── lib/                     # api / settings / highlight
└── docs/
    ├── architecture.md              # 盲审级技术架构说明书（含 Tauri v2 桌面端迁移规划）
    └── demo_cases.md                # 路演测试选题与 3 分钟演示解说词
```

---

## 七、技术栈与扩展能力

- **后端**：Python 3.12 · FastAPI · Uvicorn · OpenAI SDK (`AsyncOpenAI`) · `httpx` · `edge-tts` · `ddgs` · `pypdf` · `python-docx` · `markdown-it-py`
- **前端**：Vite · React 19 · TypeScript · Tailwind CSS · shadcn/ui · `lucide-react` · `react-markdown`
- **桌面端平滑演进（Tauri v2 / Rust 内核）**：前端已通过 `VITE_API_BASE_URL` 解耦后端地址、导出采用纯 Blob 落盘不依赖浏览器下载属性、后端 CORS 已放行 `tauri://localhost`，后续可直接封装为原生桌面客户端。

---

## 八、原创性与数据合规声明

- 本项目为团队原创开发，前后端源码、Agent 编排状态机、合规词库规则引擎与界面交互均为自主构建。
- 系统仅使用公开网络检索信息及用户主动上传的本地参考文档，**不包含任何未授权抓取数据或隐私数据**；所有模型 API 凭据均由用户通过 BYOK 自行配置并仅留存本地。
- AI 审校与写作能力仅作为融媒体采编辅助设施，系统在工作流末端强制设置 `human_gate`，最终事实核查与内容签发责任归属于人类总编。
