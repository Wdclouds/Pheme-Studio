/**
 * 「联网信息源」配置：引擎选择 + 独立 Key + 优先域名 + 连通测试。
 *
 * 存在的理由是把「搜什么」和「谁来写」解耦：文本模型可以换，信源偏好不必跟着换。
 * 组件只认 props，持久化交给父组件的 onChange。
 *
 * 视觉上延续弹窗的低饱和调：选中的引擎是描边加深的方块，测试成功是鼠尾草绿条，
 * 失败是克制红条——和「验证上游」那两处保持一致，用户不用重新学看颜色。
 */

import { useEffect, useState } from "react";
import { Check, Eye, EyeOff, Loader2, Radar, TriangleAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { probeSearch, type ProbeSearchResult } from "@/lib/api";
import type { SearchProvider } from "@/types/studio";

interface SearchSourcePanelProps {
  /** 后端服务地址，用于拼 `/api/studio/probe-search`。 */
  apiBaseUrl: string;
  provider: SearchProvider;
  apiKey: string;
  domains: string;
  /** 主模型配置：auto 模式下后端据此判断能否复用 DeepSeek 的 Key。 */
  llmBaseUrl: string;
  llmApiKey: string;
  onChange: (patch: {
    search_provider?: SearchProvider;
    search_api_key?: string;
    search_domains?: string;
  }) => void;
}

/** 引擎选项。`needsKey` 决定要不要展示 Key 输入框。 */
const PROVIDERS: { value: SearchProvider; label: string; hint: string }[] = [
  { value: "auto", label: "自动（推荐）", hint: "有 DeepSeek Key 就走它，否则落到免 Key 的 DDGS" },
  { value: "deepseek", label: "DeepSeek 检索", hint: "纯工具检索，结果带站点与日期" },
  { value: "bocha", label: "博查 Bocha", hint: "国内直连，适合中文时政与产业" },
  { value: "tavily", label: "Tavily", hint: "海外信源强，需海外网络" },
  { value: "ddgs", label: "DDGS（免 Key）", hint: "免费，速度与稳定性最弱" },
];

/** 权威信源快捷胶囊的域名串，与后端的 parse_domains 对齐。 */
const AUTHORITY_DOMAINS = "gov.cn, people.com.cn, xinhuanet.com";

export function SearchSourcePanel({
  apiBaseUrl,
  provider,
  apiKey,
  domains,
  llmBaseUrl,
  llmApiKey,
  onChange,
}: SearchSourcePanelProps) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<ProbeSearchResult | null>(null);
  const [showKey, setShowKey] = useState(false);

  // 换引擎或改 Key 后，上一次的测试结论就不再成立了，直接清掉避免误导
  useEffect(() => {
    setResult(null);
  }, [provider, apiKey, domains]);

  const needsKey = provider === "bocha" || provider === "tavily" || provider === "deepseek";

  async function run() {
    setTesting(true);
    setResult(null);
    try {
      const outcome = await probeSearch(apiBaseUrl, {
        search_provider: provider,
        search_api_key: apiKey,
        search_domains: domains,
        llm_base_url: llmBaseUrl,
        llm_api_key: llmApiKey,
        // 用一个稳定、有明确预期的话题：搜不到就说明链路有问题，而不是选题太偏
        query: "人工智能",
      });
      setResult(outcome);
    } catch (err) {
      setResult({
        ok: false,
        provider: "",
        latency_ms: 0,
        count: 0,
        samples: [],
        message: `无法连接后端服务：${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setTesting(false);
    }
  }

  const authorityActive = domains.replace(/\s/g, "") === AUTHORITY_DOMAINS.replace(/\s/g, "");

  return (
    <div className="space-y-3">
      {/* 引擎选择：两列小卡，信息比下拉框全，也不用展开 */}
      <div className="space-y-1.5">
        <Label className="text-xs text-muted-foreground">信息源引擎</Label>
        <div className="grid gap-2 sm:grid-cols-2">
          {PROVIDERS.map((item) => (
            <button
              key={item.value}
              type="button"
              onClick={() => onChange({ search_provider: item.value })}
              aria-pressed={provider === item.value}
              className={cn(
                "min-w-0 rounded-md border px-3 py-2 text-left text-xs transition-colors",
                provider === item.value
                  ? "border-primary bg-primary/10 text-foreground"
                  : "border-border bg-secondary/40 text-muted-foreground hover:border-primary/50",
              )}
            >
              <div className="font-medium">{item.label}</div>
              <div className="mt-0.5 text-[10px] leading-relaxed break-words opacity-70">{item.hint}</div>
            </button>
          ))}
        </div>
      </div>

      {needsKey && (
        <div className="space-y-1.5">
          <Label htmlFor="search-key" className="text-xs text-muted-foreground">
            检索 API Key
          </Label>
          <div className="relative">
            <Input
              id="search-key"
              type={showKey ? "text" : "password"}
              value={apiKey}
              onChange={(e) => onChange({ search_api_key: e.target.value })}
              placeholder={provider === "deepseek" ? "留空则复用上方 DeepSeek Key" : "填入该引擎的 API Key"}
              autoComplete="off"
              spellCheck={false}
              className="pr-10 font-mono text-sm"
            />
            <button
              type="button"
              onClick={() => setShowKey((v) => !v)}
              aria-label={showKey ? "隐藏检索 Key" : "显示检索 Key"}
              className="absolute inset-y-0 right-0 grid w-10 place-items-center text-muted-foreground transition-colors hover:text-foreground"
            >
              {showKey ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
            </button>
          </div>
          <p className="text-[11px] leading-relaxed text-muted-foreground">
            {provider === "deepseek"
              ? "留空则自动复用上方 DeepSeek Key（仅当主模型端点也是 DeepSeek 时）。"
              : provider === "bocha"
                ? "在博查开放平台申请，用于它的 web-search 接口。"
                : "在 Tavily 控制台申请；它的免费额度每月够测试用。"}
            {" "}只保存在这台机器的浏览器里。
          </p>
        </div>
      )}

      {/* 优先域名：输入框 + 两个一键胶囊 */}
      <div className="space-y-1.5">
        <Label htmlFor="search-domains" className="text-xs text-muted-foreground">
          优先信源域名（可选）
        </Label>
        <Input
          id="search-domains"
          value={domains}
          onChange={(e) => onChange({ search_domains: e.target.value })}
          placeholder="gov.cn, people.com.cn, xinhuanet.com"
          autoComplete="off"
          spellCheck={false}
          className="font-mono text-sm"
        />
        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => onChange({ search_domains: "" })}
            aria-pressed={!domains.trim()}
            className={cn(
              "rounded-full border px-2.5 py-0.5 text-[11px] leading-5 transition-colors",
              !domains.trim()
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border bg-secondary/50 text-secondary-foreground hover:border-primary/60 hover:text-primary",
            )}
          >
            全网不限
          </button>
          <button
            type="button"
            onClick={() => onChange({ search_domains: AUTHORITY_DOMAINS })}
            aria-pressed={authorityActive}
            className={cn(
              "rounded-full border px-2.5 py-0.5 text-[11px] leading-5 transition-colors",
              authorityActive
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border bg-secondary/50 text-secondary-foreground hover:border-primary/60 hover:text-primary",
            )}
          >
            权威政务与央媒
          </button>
        </div>
        <p className="text-[11px] leading-relaxed text-muted-foreground">
          填了就在这些站点里优先找；若一条都没命中，会自动放宽为全网结果并在说明里点明。
        </p>
      </div>

      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void run()}
          disabled={testing}
          className="gap-1.5"
        >
          {testing ? <Loader2 className="size-3.5 animate-spin" /> : <Radar className="size-3.5" />}
          {testing ? "测试中…" : "测试信息源"}
        </Button>
        <span className="text-[11px] text-muted-foreground">
          {testing ? "正在真实检索「人工智能」…" : "跑一次真实检索，看链路通不通"}
        </span>
      </div>

      {result?.ok && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 rounded-md border border-[color-mix(in_oklab,var(--trace-io,#3d7a5e)_28%,transparent)] bg-[color-mix(in_oklab,var(--trace-io,#3d7a5e)_8%,transparent)] px-2.5 py-1.5 text-xs text-[var(--trace-io,#3d7a5e)]">
            <Check className="size-3.5 shrink-0" />
            <span>
              {result.provider || "检索"} · {result.latency_ms}ms · 抓到 {result.count} 条
            </span>
          </div>
          <ul className="space-y-1 pl-1">
            {result.samples.map((s, i) => (
              <li key={i} className="truncate text-[11px] leading-relaxed text-muted-foreground">
                · {s.title}
                {s.source ? <span className="ml-1 opacity-60">（{s.source}）</span> : null}
              </li>
            ))}
          </ul>
        </div>
      )}

      {result && !result.ok && (
        <div className="flex items-start gap-1.5 rounded-md border border-destructive/30 bg-destructive/5 px-2.5 py-1.5 text-xs text-destructive">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
          <span className="leading-relaxed">{result.message}</span>
        </div>
      )}
    </div>
  );
}
