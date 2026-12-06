/**
 * 「验证上游」小组件：一个按钮 + 结果状态条 + 可点击的模型胶囊列表。
 *
 * 放在设置弹窗的两处（大模型 / 生图），所以做成独立的、只认 props 的组件：
 * 它不读设置、不写 localStorage，回填动作由父组件通过 `onPick` 完成。
 *
 * 视觉沿用弹窗里的低饱和风格：成功用鼠尾草绿、失败用克制的朱红，
 * 模型胶囊默认是描边按钮、选中态才上底色，避免几十个胶囊一起变彩色。
 */

import { useMemo, useState } from "react";
import { Check, Loader2, PlugZap, TriangleAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { probeModels, type ProbeModelsResult } from "@/lib/api";

interface ProbeModelsPanelProps {
  /** 后端服务地址（不是上游端点），用于拼 `/api/studio/probe-models`。 */
  apiBaseUrl: string;
  /** 上游端点，取自当前正在编辑的输入框。 */
  baseUrl: string;
  /** 上游 Key，取自当前正在编辑的输入框。 */
  apiKey: string;
  kind: "llm" | "image";
  /** 当前生效的模型名，用来高亮选中的胶囊。 */
  currentModel: string;
  /** 点选胶囊后回填：父组件负责写进设置并持久化。 */
  onPick: (model: string) => void;
}

/** 模型多于这个数才显示过滤框，否则多一个输入框反而碍事。 */
const FILTER_THRESHOLD = 12;

export function ProbeModelsPanel({
  apiBaseUrl,
  baseUrl,
  apiKey,
  kind,
  currentModel,
  onPick,
}: ProbeModelsPanelProps) {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ProbeModelsResult | null>(null);
  const [filter, setFilter] = useState("");

  const filtered = useMemo(() => {
    if (!result?.models.length) return [];
    const keyword = filter.trim().toLowerCase();
    if (!keyword) return result.models;
    return result.models.filter((m) => m.toLowerCase().includes(keyword));
  }, [result, filter]);

  async function run() {
    setLoading(true);
    setResult(null);
    setFilter("");
    try {
      // 用正在编辑的值去探，而不是已保存的值：用户改完地址就想马上验证
      const outcome = await probeModels(apiBaseUrl, { base_url: baseUrl, api_key: apiKey, kind });
      setResult(outcome);
    } catch (err) {
      // 只有网络层失败会走到这里（后端业务失败也是 200）
      setResult({
        ok: false,
        latency_ms: 0,
        total: 0,
        models: [],
        message: `无法连接后端服务：${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setLoading(false);
    }
  }

  const showFilter = (result?.models.length ?? 0) > FILTER_THRESHOLD;

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void run()}
          disabled={loading}
          className="gap-1.5"
        >
          {loading ? <Loader2 className="size-3.5 animate-spin" /> : <PlugZap className="size-3.5" />}
          {loading ? "验证中…" : "验证上游"}
        </Button>
        <span className="text-[11px] text-muted-foreground">
          {loading ? "正在请求上游的 /models…" : "验证连通性并列出可用模型，点一下就填入"}
        </span>
      </div>

      {result && result.ok && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-[color-mix(in_oklab,var(--trace-io,#3d7a5e)_28%,transparent)] bg-[color-mix(in_oklab,var(--trace-io,#3d7a5e)_8%,transparent)] px-2.5 py-1.5 text-xs text-[var(--trace-io,#3d7a5e)]">
            <Check className="size-3.5 shrink-0" />
            <span>{result.message}</span>
          </div>

          {showFilter && (
            <Input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder={`在 ${result.total} 个模型里过滤…`}
              spellCheck={false}
              className="h-7 font-mono text-xs"
            />
          )}

          <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto pr-1">
            {filtered.length === 0 ? (
              <span className="text-xs text-muted-foreground">没有匹配「{filter}」的模型</span>
            ) : (
              filtered.map((model) => {
                const active = model === currentModel;
                return (
                  <button
                    key={model}
                    type="button"
                    onClick={() => onPick(model)}
                    title={active ? "当前使用中" : `点击填入「${model}」`}
                    aria-pressed={active}
                    className={cn(
                      "max-w-full truncate rounded-full border px-2.5 py-0.5 font-mono text-[11px] leading-5 transition-colors",
                      active
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-secondary/50 text-secondary-foreground hover:border-primary/60 hover:text-primary",
                    )}
                  >
                    {model}
                  </button>
                );
              })
            )}
          </div>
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
