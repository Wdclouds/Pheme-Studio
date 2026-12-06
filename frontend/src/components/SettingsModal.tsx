/**
 * BYOK 设置弹窗。
 *
 * 每个字段都直接写进 `localStorage`（由外层 `onChange` 负责持久化），
 * 关掉弹窗不会丢。Key 用密码框 + 显隐切换，并在旁边写清楚它去哪了——
 * 「只存在这台机器的浏览器里」这句必须让用户看见，否则没人敢填。
 */

import { useEffect, useState } from "react";
import {
  Cpu,
  Eye,
  EyeOff,
  Gauge,
  Globe,
  Image as ImageIcon,
  KeyRound,
  Link2,
  Search,
  Volume2,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { DEFAULT_SETTINGS, VENDOR_PRESETS } from "@/lib/settings";
import { ProbeModelsPanel } from "@/components/ProbeModelsPanel";
import { SearchSourcePanel } from "@/components/SearchSourcePanel";
import { cn } from "@/lib/utils";
import type { StudioSettings } from "@/types/studio";

interface SettingsModalProps {
  open: boolean;
  settings: StudioSettings;
  onOpenChange: (open: boolean) => void;
  onChange: (patch: Partial<StudioSettings>) => void;
}

/** 一个带图标、标题、说明的设置分组，避免每个 section 自己堆 div。 */
function FieldGroup({
  icon,
  title,
  desc,
  children,
}: {
  icon: React.ReactNode;
  title: string;
  desc?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-3 border-t border-border/70 pt-5 first:border-0 first:pt-0">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 text-muted-foreground">{icon}</span>
        <div>
          <h3 className="text-sm font-semibold">{title}</h3>
          {desc && <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{desc}</p>}
        </div>
      </div>
      <div className="space-y-3 pl-[26px]">{children}</div>
    </section>
  );
}

export function SettingsModal({ open, settings, onOpenChange, onChange }: SettingsModalProps) {
  const [showKey, setShowKey] = useState(false);

  // 关弹窗时重置显隐，避免下次打开时 Key 裸露
  useEffect(() => {
    if (!open) setShowKey(false);
  }, [open]);

  const activeVendor = VENDOR_PRESETS.find(
    (v) => v.baseUrl === settings.llm_base_url && v.model === settings.llm_model,
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] max-w-2xl gap-0 overflow-y-auto p-0">
        <DialogHeader className="border-b border-border/70 px-6 py-5">
          <DialogTitle className="flex items-center gap-2">
            <Cpu className="size-4 text-primary" />
            模型与工具设置
          </DialogTitle>
          <DialogDescription>
            自带密钥（BYOK）。所有配置只保存在这台机器的浏览器 localStorage 中，随请求直接发给你本机运行的后端，
            不经过任何第三方服务器。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5 px-6 py-5">
          <FieldGroup
            icon={<Link2 className="size-4" />}
            title="后端服务地址"
            desc="默认读取 VITE_API_BASE_URL。Tauri 打包时注入同一个变量即可，无需改代码。"
          >
            <Input
              value={settings.apiBaseUrl}
              onChange={(e) => onChange({ apiBaseUrl: e.target.value })}
              placeholder="http://127.0.0.1:8000"
              spellCheck={false}
              className="font-mono text-sm"
            />
          </FieldGroup>

          <FieldGroup
            icon={<KeyRound className="size-4" />}
            title="语言模型（OpenAI 兼容）"
            desc="必需。不填就无法开始创作——后端会直接报错，不会退回演示稿。支持 DeepSeek / 硅基流动 / 通义千问 / OpenAI 等任何兼容端点。"
          >
            {/* 厂商预设 */}
            <div className="flex flex-wrap gap-2">
              {VENDOR_PRESETS.map((vendor) => {
                const active = activeVendor?.id === vendor.id;
                return (
                  <button
                    key={vendor.id}
                    type="button"
                    title={vendor.hint}
                    onClick={() => onChange({ llm_base_url: vendor.baseUrl, llm_model: vendor.model })}
                    className={cn(
                      "rounded-md border px-3 py-1.5 text-xs font-medium transition-colors",
                      active
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-secondary/60 text-secondary-foreground hover:border-primary/60 hover:text-primary",
                    )}
                  >
                    {vendor.name}
                  </button>
                );
              })}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="llm-base-url" className="text-xs text-muted-foreground">
                  Base URL
                </Label>
                <Input
                  id="llm-base-url"
                  value={settings.llm_base_url}
                  onChange={(e) => onChange({ llm_base_url: e.target.value })}
                  placeholder="https://api.deepseek.com/v1"
                  spellCheck={false}
                  className="font-mono text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="llm-model" className="text-xs text-muted-foreground">
                  模型名
                </Label>
                <Input
                  id="llm-model"
                  value={settings.llm_model}
                  onChange={(e) => onChange({ llm_model: e.target.value })}
                  placeholder="deepseek-flash"
                  spellCheck={false}
                  className="font-mono text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="llm-key" className="text-xs text-muted-foreground">
                  API Key
                </Label>
                <div className="relative">
                  <Input
                    id="llm-key"
                    type={showKey ? "text" : "password"}
                    value={settings.llm_api_key}
                    onChange={(e) => onChange({ llm_api_key: e.target.value })}
                    placeholder="sk-..."
                    autoComplete="off"
                    spellCheck={false}
                    className="pr-10 font-mono text-sm"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((v) => !v)}
                    aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                    className="absolute inset-y-0 right-0 grid w-10 place-items-center text-muted-foreground transition-colors hover:text-foreground"
                  >
                    {showKey ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
                  </button>
                </div>
              </div>
            </div>

            {/* 验证上游：拉取 /models，点胶囊直接回填模型名。用正在编辑的值去探，
                这样改完地址不用先保存就能验证。 */}
            <ProbeModelsPanel
              apiBaseUrl={settings.apiBaseUrl}
              baseUrl={settings.llm_base_url}
              apiKey={settings.llm_api_key}
              kind="llm"
              currentModel={settings.llm_model}
              onPick={(model) => onChange({ llm_model: model })}
            />

            <p className="rounded-md border border-border/70 bg-secondary/40 px-3 py-2 text-xs leading-relaxed text-muted-foreground">
              仅存在于本地浏览器（localStorage），不会写入代码或提交到 Git。
              {settings.llm_api_key && (
                <span className="ml-1 text-foreground">
                  当前已填写 {settings.llm_api_key.length} 个字符。
                </span>
              )}
            </p>
          </FieldGroup>

          <FieldGroup
            icon={<Globe className="size-4" />}
            title="联网信息源"
            desc="检索与文本模型解耦：换写作模型不必重置信源，也可以单独指定权威站点优先。"
          >
            <SearchSourcePanel
              apiBaseUrl={settings.apiBaseUrl}
              provider={settings.search_provider}
              apiKey={settings.search_api_key}
              domains={settings.search_domains}
              llmBaseUrl={settings.llm_base_url}
              llmApiKey={settings.llm_api_key}
              onChange={onChange}
            />
          </FieldGroup>

          <FieldGroup
            icon={<Search className="size-4" />}
            title="工具开关"
            desc="影响 Agent 在流程中调用的能力。未配置或不可用时会如实说明，不会用假数据补齐。"
          >
            <div className="space-y-3">
              <ToggleRow
                icon={<Search className="size-4" />}
                title="联网搜索"
                desc="选题策划阶段的信源检索（检索不可用时返回空结果，不拿无关样本充数）"
                checked={settings.enable_web_search}
                onCheckedChange={(v) => onChange({ enable_web_search: v })}
              />
              <ToggleRow
                icon={<Volume2 className="size-4" />}
                title="播音配音"
                desc="生成中文口播音频（未装 edge-tts 时给静音占位，可试听）"
                checked={settings.enable_tts}
                onCheckedChange={(v) => onChange({ enable_tts: v })}
              />
            </div>
          </FieldGroup>

          <FieldGroup
            icon={<Gauge className="size-4" />}
            title="红蓝对抗审校"
            desc="主笔与审校最多来回几轮。轮次越多越稳，也越慢越贵——不通过会按审校意见定向重写，而不是重写整篇。"
          >
            <div className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">最大审校轮次</Label>
              <div className="flex gap-2">
                {(
                  [
                    [1, "1 轮", "最快，审校不过也直接进签发"],
                    [2, "2 轮", "默认：一次打回重写足够"],
                    [3, "3 轮", "最严，适合重要稿件"],
                  ] as const
                ).map(([value, label, hint]) => (
                  <button
                    key={value}
                    type="button"
                    title={hint}
                    onClick={() => onChange({ max_review_rounds: value })}
                    className={cn(
                      "flex-1 rounded-md border px-3 py-2 text-left text-xs transition-colors",
                      settings.max_review_rounds === value
                        ? "border-primary bg-primary/10 text-foreground"
                        : "border-border bg-secondary/40 text-muted-foreground hover:border-primary/50",
                    )}
                  >
                    <div className="font-medium">{label}</div>
                    <div className="mt-0.5 text-[10px] opacity-70">{hint}</div>
                  </button>
                ))}
              </div>
            </div>
          </FieldGroup>

          <FieldGroup
            icon={<ImageIcon className="size-4" />}
            title="生图端点（可选）"
            desc="不填则不生成任何配图：封面与分镜会保留画面描述并提示去配置，不会用 SVG 假图占位。"
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="image-url" className="text-xs text-muted-foreground">
                  接口地址
                </Label>
                <Input
                  id="image-url"
                  value={settings.image_api_url}
                  onChange={(e) => onChange({ image_api_url: e.target.value })}
                  placeholder="https://api.example.com/v1"
                  spellCheck={false}
                  className="font-mono text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="image-model" className="text-xs text-muted-foreground">
                  模型名
                </Label>
                <Input
                  id="image-model"
                  value={settings.image_api_model}
                  onChange={(e) => onChange({ image_api_model: e.target.value })}
                  placeholder="gpt-image-1"
                  spellCheck={false}
                  className="font-mono text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="image-key" className="text-xs text-muted-foreground">
                  API Key
                </Label>
                <Input
                  id="image-key"
                  type="password"
                  value={settings.image_api_key}
                  onChange={(e) => onChange({ image_api_key: e.target.value })}
                  placeholder="可选"
                  autoComplete="off"
                  spellCheck={false}
                  className="font-mono text-sm"
                />
              </div>
            </div>

            {/* 验证上游：生图端点通常返回几十个模型，后端会把疑似生图的排前面 */}
            <ProbeModelsPanel
              apiBaseUrl={settings.apiBaseUrl}
              baseUrl={settings.image_api_url}
              apiKey={settings.image_api_key}
              kind="image"
              currentModel={settings.image_api_model}
              onPick={(model) => onChange({ image_api_model: model })}
            />

            {/* 生图范围：直接决定这一场会花掉多少张图，所以放在端点配置旁边 */}
            <div className="space-y-1.5">
              <Label className="text-xs text-muted-foreground">生图范围</Label>
              <div className="flex gap-2">
                {(
                  [
                    ["cover_only", "只出封面", "每场 1 张，成本最低"],
                    ["all_scenes", "封面 + 每个分镜", "张数等于镜头数 + 1"],
                  ] as const
                ).map(([value, label, hint]) => (
                  <button
                    key={value}
                    type="button"
                    title={hint}
                    onClick={() => onChange({ image_scope: value })}
                    className={cn(
                      // min-w-0 + 断行：两列平分宽度时，长说明不能把卡片撑破
                      "min-w-0 flex-1 rounded-md border px-3 py-2 text-left text-xs transition-colors",
                      settings.image_scope === value
                        ? "border-primary bg-primary/10 text-foreground"
                        : "border-border bg-secondary/40 text-muted-foreground hover:border-primary/50",
                    )}
                  >
                    <div className="truncate font-medium">{label}</div>
                    {/* 说明文字允许换行，行高放松一点，两列并排时不会叠字 */}
                    <div className="mt-1 text-[10px] leading-snug break-words opacity-70">{hint}</div>
                  </button>
                ))}
              </div>
            </div>
          </FieldGroup>
        </div>

        <DialogFooter className="flex-row items-center justify-between gap-3 border-t border-border/70 px-6 py-4 sm:justify-between">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onChange({ ...DEFAULT_SETTINGS, apiBaseUrl: settings.apiBaseUrl })}
          >
            恢复默认
          </Button>
          <Button onClick={() => onOpenChange(false)}>完成</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ToggleRow({
  icon,
  title,
  desc,
  checked,
  onCheckedChange,
}: {
  icon: React.ReactNode;
  title: string;
  desc: string;
  checked: boolean;
  onCheckedChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-4 rounded-md border border-border/70 bg-secondary/30 px-3 py-2.5">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 text-muted-foreground">{icon}</span>
        <div>
          <div className="text-sm font-medium">{title}</div>
          <div className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{desc}</div>
        </div>
      </div>
      <Switch checked={checked} onCheckedChange={onCheckedChange} aria-label={title} />
    </div>
  );
}
