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

/** 生图范围：只出封面，还是每个分镜都出图（成本更高）。 */
export type ImageScope = "cover_only" | "all_scenes";

export interface LLMSettingsPayload {
  llm_base_url: string;
  llm_model: string;
  llm_api_key: string;
  enable_web_search: boolean;
  enable_tts: boolean;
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
  image_api_url: string;
  image_api_key: string;
  image_api_model: string;
  image_scope: ImageScope;
}

export interface RunOptions {
  topic: string;
  platform: string;
  tone: string;
  maxReviewRounds: number;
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
