import { useEffect, useState, type FormEvent } from "react";
import { BookOpen, Plus, RotateCcw, Search } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { createLexiconRule, deleteLexiconRule, getLexicon, patchLexiconRule, resetLexicon, type LexiconResponse, type LexiconRule } from "@/lib/api";
import "./LexiconDrawer.css";

type Props = { open: boolean; onOpenChange: (value: boolean) => void; baseUrl: string };
type Editor = { kind: "edit"; rule: LexiconRule } | { kind: "create" };
type Action = Editor | { kind: "reset" } | { kind: "delete"; rule: LexiconRule };
type RuleBody = Parameters<typeof createLexiconRule>[1];
const riskLabel = { high: "高风险", medium: "中风险", low: "低风险" };

/** 打开时才请求词库；不同后端地址不能共用上次打开的规则快照。 */
export function LexiconDrawer({ open, onOpenChange, baseUrl }: Props) {
  return <Sheet open={open} onOpenChange={onOpenChange}>
    <SheetContent className="lexicon-sheet w-full gap-0 sm:max-w-[34rem]">
      <SheetHeader className="shrink-0 border-b px-5 py-5 pr-12 sm:px-7">
        <p className="lexicon-eyebrow"><BookOpen size={14} aria-hidden />EDITORIAL STANDARDS</p>
        <SheetTitle>合规红线词库</SheetTitle>
        <SheetDescription>管理审校规则，修改将用于下一次词库扫描。</SheetDescription>
      </SheetHeader>
      {open && <LexiconPanel key={baseUrl} baseUrl={baseUrl} />}
    </SheetContent>
  </Sheet>;
}

/** 接口的每次写操作都返回完整词库；用同一份返回值更新统计和列表。 */
function LexiconPanel({ baseUrl }: { baseUrl: string }) {
  const [data, setData] = useState<LexiconResponse | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [action, setAction] = useState<Action | null>(null);

  useEffect(() => {
    let current = true;
    setError("");
    getLexicon(baseUrl).then(next => { if (current) setData(next); }).catch(e => {
      if (current) setError(`无法读取词库：${e.message}`);
    });
    return () => { current = false; };
  }, [baseUrl, reload]);

  async function apply(request: () => Promise<LexiconResponse>, message: string) {
    setBusy(true); setError(""); setNotice("");
    try {
      setData(await request());
      setAction(null); setNotice(message);
    } catch (e) {
      setError(`操作失败：${e instanceof Error ? e.message : String(e)}`);
    } finally { setBusy(false); }
  }
  function openAction(next: Action | null) {
    setError(""); setNotice(""); setAction(next);
  }
  const search = query.trim().toLowerCase();
  const rules = data?.rules.filter(rule =>
    [rule.category, rule.reason, rule.suggestion, ...rule.terms, riskLabel[rule.severity],
      rule.is_custom ? "自定义" : "内置", rule.enabled ? "已启用" : "已停用", rule.severity]
      .some(value => value.toLowerCase().includes(search))
  ) ?? [];
  if (!data) return <div className="p-6 text-sm text-muted-foreground">
    {error ? <><p role="alert" className="lexicon-error">{error}</p>
      <Button variant="outline" onClick={() => setReload(n => n + 1)}>重试</Button></>
      : <p role="status">正在读取词库…</p>}
  </div>;
  return <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 pb-6 sm:px-7">
    <dl className="lexicon-stats" aria-label="词库统计">
      {([["总条数", data.stats.total], ["已启用", data.stats.enabled], ["自定义", data.stats.custom]] as const).map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
    </dl>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <Button size="sm" disabled={busy} onClick={() => openAction({ kind: "create" })}><Plus data-icon="inline-start" />新增词条</Button>
      <Button size="sm" variant="ghost" disabled={busy} onClick={() => openAction({ kind: "reset" })}><RotateCcw data-icon="inline-start" />恢复默认</Button>
    </div>
    <div className="relative my-4">
      <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted-foreground" aria-hidden />
      <Input type="search" aria-label="搜索词库" placeholder="搜索命中词、类别或规则说明" className="pl-9" value={query} onChange={e => setQuery(e.target.value)} />
    </div>
    {!action && error && <p role="alert" className="lexicon-error">{error}</p>}
    <p role="status" className="mb-2 text-xs text-muted-foreground">{busy ? "正在更新…" : notice ? `${notice} · ` : ""}{`显示 ${rules.length} 条规则`}</p>
    {rules.length === 0 && <p className="border-t py-6 text-sm text-muted-foreground">{search ? "未找到匹配的规则，请试试其他关键词。" : "当前没有规则。"}</p>}
    <ul className="divide-y border-y">{rules.map(rule => <li key={rule.id} className="lexicon-rule">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold">{rule.category}</h3>
          <Badge variant="secondary" className="lexicon-risk" data-risk={rule.severity}>{riskLabel[rule.severity]}</Badge>
          <span className="text-xs text-muted-foreground">{rule.is_custom ? "自定义" : "内置"}</span>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          {rule.enabled ? "已启用" : "已停用"}
          <Switch checked={rule.enabled} disabled={busy} aria-label={`${rule.category} · ${rule.terms[0]} 的启用状态`}
            onCheckedChange={enabled => void apply(() => patchLexiconRule(baseUrl, rule.id, { enabled }), enabled ? "词条已启用" : "词条已停用")} />
        </div>
      </div>
      <p className="lexicon-terms" aria-label="命中词">{rule.terms.join(" · ")}</p>
      <dl className="lexicon-detail"><dt>理由</dt><dd>{rule.reason || "未填写"}</dd><dt>建议</dt><dd>{rule.suggestion || "未填写"}</dd></dl>
      {rule.is_custom && <div className="mt-2 flex gap-2">
        <Button size="sm" variant="outline" disabled={busy} onClick={() => openAction({ kind: "edit", rule })}>编辑</Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => openAction({ kind: "delete", rule })}>删除</Button>
      </div>}
    </li>)}</ul>
    {action && <Dialog open onOpenChange={next => { if (!next && !busy) openAction(null); }}>
      <DialogContent showCloseButton={!busy} className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{({ create: "新增词条", edit: "编辑词条", delete: "删除自定义词条？", reset: "恢复默认词库？" })[action.kind]}</DialogTitle>
          <DialogDescription>{action.kind === "reset" ? `将删除全部 ${data.stats.custom} 条自定义规则，重新启用内置规则。此操作不可撤销。`
            : action.kind === "delete" ? `将从审校词库中移除「${action.rule.terms.join(" · ")}」。此操作不可撤销。`
            : "任一命中词出现在稿件中时，审校将记录这条规则。"}</DialogDescription>
        </DialogHeader>
        {error && <p role="alert" className="lexicon-error">{error}</p>}
        {action.kind === "create" || action.kind === "edit" ? <RuleForm
          rule={action.kind === "edit" ? action.rule : undefined} busy={busy} cancel={() => openAction(null)}
          save={payload => void apply(() => action.kind === "edit" ? patchLexiconRule(baseUrl, action.rule.id, payload)
            : createLexiconRule(baseUrl, payload), action.kind === "edit" ? "已保存词条修改" : "已新增词条")} />
          : <DialogFooter>
            <Button variant="outline" disabled={busy} onClick={() => openAction(null)}>取消</Button>
            <Button disabled={busy} onClick={() => void apply(() => action.kind === "reset"
              ? resetLexicon(baseUrl) : deleteLexiconRule(baseUrl, action.rule.id), action.kind === "reset" ? "已恢复默认词库" : "已删除词条")}>
              {busy ? "正在更新…" : action.kind === "reset" ? "确认恢复默认" : "确认删除"}
            </Button>
          </DialogFooter>}
      </DialogContent>
    </Dialog>}
  </div>;
}

/** 按行拆分命中词，保留短语里的逗号与空格；失败时保留输入以便重试。 */
function RuleForm({ rule, busy, save, cancel }: {
  rule?: LexiconRule; busy: boolean; save: (body: RuleBody) => void; cancel: () => void;
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const category = String(values.get("category")).trim();
    const terms = String(values.get("terms")).split(/\r?\n/).map(t => t.trim()).filter(Boolean);
    if (!category || !terms.length) {
      const field = form.elements.namedItem(!category ? "category" : "terms") as HTMLInputElement | HTMLTextAreaElement;
      field.setCustomValidity(!category ? "请填写规则类别。" : "请至少填写一个命中词。");
      field.reportValidity();
      return;
    }
    save({ category, terms, severity: values.get("severity") as LexiconRule["severity"],
      reason: String(values.get("reason")).trim(), suggestion: String(values.get("suggestion")).trim() });
  }
  return <form onSubmit={submit}>
    <fieldset disabled={busy} className="lexicon-form">
      <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-3">
        <label>类别<Input name="category" required maxLength={40} placeholder="如：绝对化表述" defaultValue={rule?.category}
          onInput={e => e.currentTarget.setCustomValidity("")} /></label>
        <label>严重度<select name="severity" defaultValue={rule?.severity ?? "medium"}>
          {Object.entries(riskLabel).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
      </div>
      <label>命中词<Textarea name="terms" required placeholder="每行一个命中词" defaultValue={rule?.terms.join("\n")}
        aria-describedby="lexicon-terms-hint" onInput={e => e.currentTarget.setCustomValidity("")} /></label>
      <p id="lexicon-terms-hint">每行一个词或短语，至少填写一项。</p>
      <label>理由（选填）<Textarea name="reason" defaultValue={rule?.reason} placeholder="这类表述为何需要审校？" /></label>
      <label>建议（选填）<Textarea name="suggestion" defaultValue={rule?.suggestion} placeholder="建议如何修改？" /></label>
      <DialogFooter><Button type="button" variant="outline" onClick={cancel}>取消</Button>
        <Button type="submit">{busy ? "正在保存…" : "保存词条"}</Button></DialogFooter>
    </fieldset>
  </form>;
}
