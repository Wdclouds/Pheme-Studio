/**
 * BYOK 设置的本地持久化。
 *
 * 安全边界：Key 只写进 `localStorage`，随每次请求体透传给**用户自己配置的后端**，
 * 而那个后端就是在他本机跑的进程。代码里没有任何默认 Key，也不上报到第三方。
 *
 * `apiBaseUrl` 的默认值取自 `VITE_API_BASE_URL`——Tauri 打包时注入同一个变量即可，
 * 不需要改任何组件。
 */

import type { StudioSettings } from "@/types/studio";

const STORAGE_KEY = "pheme.studio.settings.v1";

export const API_BASE_URL: string =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, "") || "http://127.0.0.1:8000";

export const DEFAULT_SETTINGS: StudioSettings = {
  apiBaseUrl: API_BASE_URL,
  llm_base_url: "https://api.deepseek.com/v1",
  llm_api_key: "",
  llm_model: "deepseek-flash",
  enable_web_search: true,
  enable_tts: true,
  // auto：有 DeepSeek Key 就走 DeepSeek 检索，否则落到免 Key 的 ddgs
  search_provider: "auto",
  search_api_key: "",
  search_domains: "",
  image_api_url: "",
  image_api_key: "",
  image_api_model: "",
  image_scope: "cover_only",
  // 红蓝对抗最多审几轮。以前在命令岛的参数面板里改，现在收进设置弹窗，
  // 否则它会和选题会对话叠在一起，把岛台撑高。
  max_review_rounds: 2,
};

export interface VendorPreset {
  id: string;
  name: string;
  baseUrl: string;
  model: string;
  hint: string;
}

/** 四个常见 OpenAI 兼容端点。模型名填的是各家当前主流对话模型，可手改。 */
export const VENDOR_PRESETS: VendorPreset[] = [
  {
    id: "deepseek",
    name: "DeepSeek",
    baseUrl: "https://api.deepseek.com/v1",
    // deepseek-chat 已退役；当前线上是 v4.1-flash 对应的 deepseek-flash，
    // 需要更强推理时换成 deepseek-v4-pro。
    model: "deepseek-flash",
    hint: "便宜、中文好，比赛演示首选（备选 deepseek-v4-pro）",
  },
  {
    id: "siliconflow",
    name: "硅基流动",
    baseUrl: "https://api.siliconflow.cn/v1",
    model: "Qwen/Qwen2.5-72B-Instruct",
    hint: "国内直连稳定，模型选择多",
  },
  {
    id: "dashscope",
    name: "通义千问",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    model: "qwen-plus",
    hint: "阿里云百炼兼容模式",
  },
  {
    id: "openai",
    name: "OpenAI",
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
    hint: "需要海外网络与可用额度",
  },
];

export function loadSettings(): StudioSettings {
  if (typeof window === "undefined") return { ...DEFAULT_SETTINGS };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw) as Partial<StudioSettings> & { demoMode?: boolean };
    // 与默认值合并：老版本存的设置缺字段时不会变成 undefined。
    // 同时丢弃已废弃的 demoMode —— 没有 Demo 模式了，留着它只会让人以为还能切回去。
    delete parsed.demoMode;
    return { ...DEFAULT_SETTINGS, ...parsed, apiBaseUrl: parsed.apiBaseUrl || API_BASE_URL };
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveSettings(settings: StudioSettings): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // 隐私模式下 localStorage 可能抛异常；设置只在本次会话生效即可
  }
}
