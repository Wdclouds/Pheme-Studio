/**
 * 后端 REST 调用（非流式部分）。
 *
 * SSE 那条流在 `useStudioStream` 里单独处理；这里只放一次性请求：
 * 健康检查、成品导出，以及 `assetUrl()` 这种只拼地址的纯函数。
 */

import type {
  AssetReadyPayload,
  AuditReportPayload,
  DraftUpdatePayload,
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
