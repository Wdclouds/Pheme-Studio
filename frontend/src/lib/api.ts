/**
 * 后端 REST 调用（非流式部分）。
 *
 * SSE 那条流在 `useStudioStream` 里单独处理；这里只放一次性请求：
 * 健康检查、成品导出，以及 `assetUrl()` 这种只拼地址的纯函数。
 */

import type {
  AssetReadyPayload,
  AuditReportPayload,
  ChatTurn,
  DraftUpdatePayload,
  IdeateResult,
  StudioSettings,
  UploadedDoc,
} from "@/types/studio";

export interface HealthInfo {
  status: string;
  version: string;
  env_llm_configured: boolean;
  lexicon_size: number;
  lexicon_enabled: number;
  lexicon_custom: number;
}

export type HealthState = "checking" | "online" | "offline";

export async function checkHealth(baseUrl: string, signal?: AbortSignal): Promise<HealthInfo> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/api/health`, { signal });
  if (!res.ok) throw new Error(`健康检查失败：HTTP ${res.status}`);
  return (await res.json()) as HealthInfo;
}

/**
 * 拼产物地址。后端返回的是 `/api/assets/xxx.svg` 这种相对路径，
 * 必须拼上用户配置的 `apiBaseUrl` 才能在 Tauri 与局域网访问下都取到。
 */
export function assetUrl(baseUrl: string, path: string): string {
  if (!path) return "";
  if (/^https?:\/\//i.test(path)) return path;
  return `${baseUrl.replace(/\/+$/, "")}${path.startsWith("/") ? "" : "/"}${path}`;
}

export type ExportFormat = "markdown" | "html" | "json";

export interface ExportResult {
  filename: string;
  mime_type: string;
  content: string;
  byte_size: number;
}

/**
 * 请求导出并落盘。
 *
 * 用 Blob + `URL.createObjectURL` 而不是 `<a download>` 的 href 直链：
 * Tauri v2 的 WebView 对 `download` 属性支持不一致，Blob 方式在浏览器与
 * 桌面壳里行为一致。导出成功返回文件名，供界面提示。
 */
export async function exportStudio(params: {
  baseUrl: string;
  format: ExportFormat;
  title: string;
  draft: DraftUpdatePayload;
  audit: AuditReportPayload | null;
  assets: AssetReadyPayload | null;
  sessionId: string | null;
}): Promise<string> {
  const res = await fetch(`${params.baseUrl.replace(/\/+$/, "")}/api/studio/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: params.sessionId ?? "",
      title: params.title,
      format: params.format,
      article_markdown: params.draft.article_markdown,
      video_script: params.draft.video_script,
      audit_report: params.audit,
      assets: params.assets,
    }),
  });

  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`导出失败：HTTP ${res.status}${text ? ` — ${text.slice(0, 120)}` : ""}`);
  }

  const data = (await res.json()) as ExportResult;
  const blob = new Blob([data.content], { type: data.mime_type });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = data.filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // 立刻 revoke 会让部分浏览器来不及开始下载，延迟释放
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  return data.filename;
}

// ---------------------------------------------------------------------------
// 文档上传与选题会（Phase 7）
// ---------------------------------------------------------------------------

/** 后端的业务错误：`code` 用来区分「缺 Key」与真正的失败。 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(message: string, code: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

/** 从后端的错误体里抠出 code：FastAPI 的 detail 可能是字符串，也可能是对象。 */
async function readError(res: Response): Promise<ApiError> {
  let code = "http_error";
  let message = `HTTP ${res.status}`;
  try {
    const body = (await res.json()) as { detail?: unknown; code?: unknown };
    if (typeof body.code === "string") code = body.code;
    const detail = body.detail;
    if (typeof detail === "string") {
      message = detail;
    } else if (detail && typeof detail === "object") {
      const inner = detail as { code?: unknown; detail?: unknown };
      if (typeof inner.code === "string") code = inner.code;
      if (typeof inner.detail === "string") message = inner.detail;
    }
  } catch {
    /* 不是 JSON 就用状态码 */
  }
  return new ApiError(message, code, res.status);
}

/** 上传参考文档，返回 doc_id 与预览。格式或大小不合规时抛 ApiError（status 400）。 */
export async function uploadDocument(baseUrl: string, file: File): Promise<UploadedDoc> {
  const form = new FormData();
  form.append("file", file);
  // 不要手动设 Content-Type：浏览器要自己加 multipart 的 boundary
  const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/api/studio/upload`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as UploadedDoc;
}

/** 探测结果：ok=false 时 message 是给用户看的中文原因，直接展示即可。 */
export interface ProbeModelsResult {
  ok: boolean;
  latency_ms: number;
  total: number;
  models: string[];
  message: string;
}

/**
 * 验证上游连通性并列出可用模型。
 *
 * 后端刻意总是返回 200（网络/鉴权问题也是 ok=false），所以这里不把
 * 业务失败当异常抛——只有网络层真的断了才走 catch。
 */
export async function probeModels(
  apiBaseUrl: string,
  payload: { base_url: string; api_key: string; kind: "llm" | "image" },
): Promise<ProbeModelsResult> {
  const res = await fetch(`${apiBaseUrl.replace(/\/+$/, "")}/api/studio/probe-models`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as ProbeModelsResult;
}

/** 信息源测试结果：samples 只带前 2 条，够判断「搜出来的东西对不对味」。 */
export interface ProbeSearchResult {
  ok: boolean;
  provider: string;
  latency_ms: number;
  count: number;
  samples: { title: string; source: string; url: string }[];
  message: string;
}

/**
 * 测试联网信息源：跑一次真实检索。
 *
 * 与 probeModels 一样，后端总是返回 200，业务失败在 `ok=false` + `message` 里。
 */
export async function probeSearch(
  apiBaseUrl: string,
  payload: {
    search_provider: string;
    search_api_key: string;
    search_domains: string;
    llm_base_url: string;
    llm_api_key: string;
    query?: string;
  },
): Promise<ProbeSearchResult> {
  const res = await fetch(`${apiBaseUrl.replace(/\/+$/, "")}/api/studio/probe-search`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as ProbeSearchResult;
}

/** 发起一轮选题会对话。没有 Key 时后端返回 400 + code=llm_not_configured。 */
export async function ideateTopic(
  baseUrl: string,
  payload: {
    messages: ChatTurn[];
    attachmentIds: string[];
    settings: StudioSettings;
    baseOptions?: { topic: string; platform: string; tone: string; maxReviewRounds: number };
  },
): Promise<IdeateResult> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, "")}/api/studio/ideate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      messages: payload.messages,
      attachment_ids: payload.attachmentIds,
      base_options: payload.baseOptions
        ? {
            topic: payload.baseOptions.topic,
            platform: payload.baseOptions.platform,
            tone: payload.baseOptions.tone,
            max_review_rounds: payload.baseOptions.maxReviewRounds,
          }
        : null,
      settings: {
        llm_base_url: payload.settings.llm_base_url,
        llm_api_key: payload.settings.llm_api_key,
        llm_model: payload.settings.llm_model,
        enable_web_search: payload.settings.enable_web_search,
        enable_tts: payload.settings.enable_tts,
        search_provider: payload.settings.search_provider,
        search_api_key: payload.settings.search_api_key,
        search_domains: payload.settings.search_domains,
        image_api_url: payload.settings.image_api_url,
        image_api_key: payload.settings.image_api_key,
        image_api_model: payload.settings.image_api_model,
        image_scope: payload.settings.image_scope,
      },
    }),
  });
  if (!res.ok) throw await readError(res);
  return (await res.json()) as IdeateResult;
}

// ---------------------------------------------------------------------------
// 可配置合规词库
// ---------------------------------------------------------------------------

export interface LexiconRule {
  id: string;
  category: string;
  severity: "high" | "medium" | "low";
  terms: string[];
  reason: string;
  suggestion: string;
  enabled: boolean;
  is_custom: boolean;
}

export interface LexiconStats {
  total: number;
  enabled: number;
  custom: number;
  disabled: number;
  by_category: Record<string, number>;
}

export interface LexiconResponse {
  rules: LexiconRule[];
  stats: LexiconStats;
}

/** 词库请求的统一错误：把后端 detail 原样带出来，前端可直接展示。 */
async function lexiconRequest<T>(
  baseUrl: string,
  path: string,
  init?: RequestInit,
): Promise<T> {
  const res = await fetch(`${baseUrl.replace(/\/+$/, "")}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let detail = `HTTP ${res.status}`;
    try {
      const parsed = JSON.parse(text) as { detail?: unknown };
      if (parsed?.detail) {
        detail = typeof parsed.detail === "string" ? parsed.detail : JSON.stringify(parsed.detail);
      }
    } catch {
      /* body 不是 JSON 就用状态码 */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function getLexicon(baseUrl: string): Promise<LexiconResponse> {
  return lexiconRequest<LexiconResponse>(baseUrl, "/api/lexicon");
}

export function createLexiconRule(
  baseUrl: string,
  payload: {
    category: string;
    severity: "high" | "medium" | "low";
    terms: string[];
    reason?: string;
    suggestion?: string;
  },
): Promise<LexiconResponse> {
  return lexiconRequest<LexiconResponse>(baseUrl, "/api/lexicon", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function patchLexiconRule(
  baseUrl: string,
  ruleId: string,
  payload: Partial<Pick<LexiconRule, "enabled" | "category" | "severity" | "terms" | "reason" | "suggestion">>,
): Promise<LexiconResponse> {
  return lexiconRequest<LexiconResponse>(baseUrl, `/api/lexicon/${encodeURIComponent(ruleId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteLexiconRule(baseUrl: string, ruleId: string): Promise<LexiconResponse> {
  return lexiconRequest<LexiconResponse>(baseUrl, `/api/lexicon/${encodeURIComponent(ruleId)}`, {
    method: "DELETE",
  });
}

export function resetLexicon(baseUrl: string): Promise<LexiconResponse> {
  return lexiconRequest<LexiconResponse>(baseUrl, "/api/lexicon/reset", { method: "POST" });
}

// ---------------------------------------------------------------------------
// 配音
// ---------------------------------------------------------------------------

export interface VoiceOption {
  id: string;
  name: string;
  gender: string;
  style: string;
  best_for: string;
}

export function getVoices(baseUrl: string): Promise<VoiceOption[]> {
  return lexiconRequest<VoiceOption[]>(baseUrl, "/api/tts/voices");
}

export interface TTSResult {
  audio_url: string;
  duration_seconds: number;
  duration_hint: string;
  voice: string;
  provider: string;
  note: string;
}

/** 改词或换音色后重新合成一段 MP3。 */
export function synthesizeTTS(
  baseUrl: string,
  payload: { text: string; voice: string; sessionId?: string | null },
): Promise<TTSResult> {
  return lexiconRequest<TTSResult>(baseUrl, "/api/studio/tts", {
    method: "POST",
    body: JSON.stringify({
      text: payload.text,
      voice: payload.voice,
      session_id: payload.sessionId ?? "",
    }),
  });
}
