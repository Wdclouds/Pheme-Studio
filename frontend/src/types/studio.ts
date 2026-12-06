/**
 * 与后端 `backend/schemas.py` 严格对齐的类型定义。
 *
 * 一个约定：后端每条 SSE 都是 `{timestamp, agent, round, payload}` 信封，
 * 本文件用 `StudioEvent` 表示信封、用各 `*Payload` 表示业务字段。字段名改了
 * 后端就同步改这里，不要在组件里自己猜。
 */

export type AgentName = "planner" | "writer" | "reviewer" | "producer" | "opc" | "system";

/** 拓扑图上的四个执行节点（`opc` / `system` 不占节点）。 */
export type WorkerAgent = "planner" | "writer" | "reviewer" | "producer";

export type AgentStatus = "idle" | "running" | "done" | "rejected" | "revising";

export type MessageKind = "thinking" | "statement" | "warning" | "praise" | "system";

export type Severity = "high" | "medium" | "low";

export type EventType =
  | "session_start"
  | "agent_status"
  | "tool_call"
  | "agent_message"
  | "draft_update"
  | "audit_report"
  | "revision_trigger"
  | "asset_ready"
  | "human_gate"
  | "error"
  | "done";

/** SSE 信封。 */
export interface StudioEvent {
  timestamp: string;
  agent: AgentName;
  round: number;
  payload: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// 各事件 payload
// ---------------------------------------------------------------------------

/** 联网信息源：与文本模型解耦，可单独指定引擎、Key 与优先域名。 */
export type SearchProvider = "auto" | "deepseek" | "bocha" | "tavily" | "ddgs";

/** 生图范围：只出封面，还是每个分镜都出图（成本更高）。 */
export type ImageScope = "cover_only" | "all_scenes";

export interface LLMSettingsPayload {
  llm_base_url: string;
  llm_model: string;
  llm_api_key: string;
  enable_web_search: boolean;
  enable_tts: boolean;
  search_provider: SearchProvider;
  search_api_key: string;
  search_domains: string;
  image_api_url: string;
  image_scope: ImageScope;
}

export interface SessionStartPayload {
  session_id: string;
  topic: string;
  platform: string;
  tone: string;
  max_review_rounds: number;
  settings: LLMSettingsPayload;
  version: string;
  /** 采编场景与参考文档名：3 泳道追踪条与历史记录靠这两项还原「这场是怎么定下来的」 */
  scenario?: ScenarioKind;
  scenario_label?: string;
  attachment_names?: string[];
}

export interface AgentStatusPayload {
  agent: AgentName;
  status: AgentStatus;
  message: string;
}

export interface ToolResult {
  title: string;
  url: string;
  snippet: string;
  source: string;
}

export interface ToolCallPayload {
  tool: "web_search" | "compliance_lexicon" | "tts" | "image_gen";
  query: string;
  results: ToolResult[];
  note: string;
}

export interface AgentMessagePayload {
  agent: AgentName;
  message: string;
  streaming: boolean;
  kind: MessageKind;
}

export interface VideoScene {
  scene: number;
  visual: string;
  narration: string;
  duration: string;
}

export interface DraftUpdatePayload {
  round: number;
  title: string;
  article_markdown: string;
  video_script: VideoScene[];
  word_count: number;
  is_revision: boolean;
  revision_notes: string[];
  /** true = 就地更新同轮终稿（如成品阶段插入正文插图），不追加新轮次、不清空 assets。 */
  in_place?: boolean;
}

export interface AuditIssue {
  severity: Severity;
  category: string;
  quote: string;
  reason: string;
  suggestion: string;
}

export interface AuditReportPayload {
  round: number;
  passed: boolean;
  score: number;
  issues: AuditIssue[];
  summary: string;
  rule_score: number | null;
  llm_score: number | null;
  source_check: Record<string, unknown>;
}

export interface RevisionTriggerPayload {
  /** reviewer = 红军自动打回；opc = 人类总编手动打回 */
  from_agent: "reviewer" | "opc";
  to_agent: "writer";
  round: number;
  reason: string;
  issues: AuditIssue[];
}

export interface StoryboardImage {
  scene: number;
  prompt: string;
  image_url: string;
  alt: string;
}

export interface AudiovisualMeta {
  aspect_ratio: string;
  estimated_duration: string;
  scene_count: number;
  bgm_mood: string;
  subtitle_safe_area: string;
  voice: string;
  publish_targets: string[];
  compliance_note: string;
}

export interface AssetReadyPayload {
  cover_image_url: string;
  audio_url: string;
  storyboard_images: StoryboardImage[];
  audio_duration_hint: string;
  provider_notes: string[];
  /** 是否配置了生图 Key；false 时封面与分镜图 URL 都是空字符串。 */
  image_configured: boolean;
  /** 后端在同一个事件上附带的扩展字段。 */
  audiovisual_meta?: AudiovisualMeta;
}

export interface HumanGatePayload {
  session_id: string;
  message: string;
  approved: boolean;
}

export interface ErrorPayload {
  message: string;
  code: string;
  hint: string;
}

export interface DonePayload {
  session_id: string;
  status: "completed" | "failed" | "awaiting_human";
  rounds: number;
  final_score: number | null;
  summary: string;
}

// ---------------------------------------------------------------------------
// 前端侧的状态模型
// ---------------------------------------------------------------------------

/**
 * 协作流里的一条记录。
 *
 * `agent_message` 的流式增量会在入队时**合并**到上一条同类消息上，而不是
 * 每条都建一个新条目 —— 否则 102 条增量会把时间线刷成 102 个气泡，读者
 * 只会看到一堆碎字。
 */
export type FeedItem =
  | {
      id: string;
      type: "message";
      at: string;
      agent: AgentName;
      kind: MessageKind;
      text: string;
      round: number;
    }
  | {
      id: string;
      type: "tool";
      at: string;
      agent: AgentName;
      payload: ToolCallPayload;
      round: number;
    }
  | {
      id: string;
      type: "audit";
      at: string;
      agent: AgentName;
      payload: AuditReportPayload;
      round: number;
    }
  | {
      id: string;
      type: "revision";
      at: string;
      agent: AgentName;
      payload: RevisionTriggerPayload;
      round: number;
    }
  | {
      id: string;
      type: "draft";
      at: string;
      agent: AgentName;
      payload: DraftUpdatePayload;
      round: number;
    };

/** 用户设置，持久化在 localStorage。 */
export interface StudioSettings {
  apiBaseUrl: string;
  llm_base_url: string;
  llm_api_key: string;
  llm_model: string;
  enable_web_search: boolean;
  enable_tts: boolean;
  search_provider: SearchProvider;
  /** 检索专用 Key；bocha / tavily 必填，deepseek 留空则复用主模型 Key */
  search_api_key: string;
  /** 逗号分隔的优先域名，如 "gov.cn, people.com.cn"；空表示全网不限 */
  search_domains: string;
  image_api_url: string;
  image_api_key: string;
  image_api_model: string;
  image_scope: ImageScope;
  /** 最大审校轮次（1–3，默认 2）。放在设置里持久化，不占用底部命令岛。 */
  max_review_rounds: number;
}

export interface RunOptions {
  topic: string;
  platform: string;
  tone: string;
  maxReviewRounds: number;
  /** 采编场景：定题深挖 / 探索火文 / 国际时事。选题会由模型判定，也可手动指定。 */
  scenario: ScenarioKind;
  /** 选题会达成的切入角与人类偏好，会一路传给 planner / writer / reviewer。 */
  briefContext: string;
  /** 参考文档 ID，正文留在后端，按 id 取用。 */
  attachmentIds: string[];
  /** 参考文档文件名，仅用于界面展示与历史还原。 */
  attachmentNames: string[];
}

export type ScenarioKind = "fixed" | "viral" | "international";

export const SCENARIO_LABELS: Record<ScenarioKind, string> = {
  fixed: "定题深挖",
  viral: "探索火文",
  international: "国际时事",
};

/** 上传成功后后端回的信息；全文留在服务端，这里只有元数据与预览。 */
export interface UploadedDoc {
  doc_id: string;
  filename: string;
  char_count: number;
  preview: string;
}

/** 选题会的一轮对话，只区分总编与策划 AI。 */
export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

/** 策划 AI 实时维护的拟定方案，命令岛「拟定方案卡」直接渲染它。 */
export interface TopicProposal {
  topic: string;
  scenario: ScenarioKind;
  scenario_label: string;
  angle: string;
  platform: string;
  tone: string;
  max_review_rounds: number;
  ready_to_launch: boolean;
}

export interface IdeateResult {
  reply: string;
  search_used: boolean;
  sources: ToolResult[];
  proposal: TopicProposal;
  attachment_names: string[];
}

export const PLATFORM_OPTIONS = [
  "微信公众号",
  "抖音短视频",
  "微信公众号 + 抖音短视频",
  "小红书",
  "新闻客户端",
] as const;

export const TONE_OPTIONS = ["权威深度", "权威深度兼顾通俗", "年轻网感", "温情叙事", "冷静克制"] as const;

/** 左侧「路演示例」的三个选题。它们只是快捷输入，不再对应任何内置演示素材。 */
export const SAMPLE_TOPICS = [
  "生成式 AI 如何参与地方非遗传承",
  "智慧养老社区如何跨越数字鸿沟",
  "县域文旅如何借短视频破圈",
] as const;
