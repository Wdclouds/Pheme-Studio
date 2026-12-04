/**
 * 红蓝对抗审校卡片。
 *
 * 这张卡是「红蓝对抗」这个卖点的实体。设计上做了一件事：**把总分与双轨分
 * 并排放**。只给一个总分，评委看不出「规则扫出 10 分、模型给 62 分」这种分歧；
 * 并排放之后，为什么被打回就一目了然了。
 *
 * 引文高亮在右栏的正文里做（那里有全文）；这里只负责把问题说清楚。
 */

import { CheckCircle2, ChevronDown, Quote, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { cn } from "@/lib/utils";
import type { AuditIssue, AuditReportPayload, Severity } from "@/types/studio";

const SEVERITY_META: Record<Severity, { label: string; cls: string; bar: string }> = {
  high: { label: "高风险", cls: "border-destructive/50 bg-destructive/15 text-destructive", bar: "bg-destructive" },
  medium: { label: "中风险", cls: "border-primary/50 bg-primary/15 text-primary", bar: "bg-primary" },
  low: { label: "低风险", cls: "border-border bg-secondary text-muted-foreground", bar: "bg-muted-foreground" },
};

export function AuditCard({ report }: { report: AuditReportPayload }) {
  const [open, setOpen] = useState(true);
  const high = report.issues.filter((i) => i.severity === "high").length;
  const medium = report.issues.filter((i) => i.severity === "medium").length;
  const low = report.issues.filter((i) => i.severity === "low").length;

  const verdictCls = report.passed
    ? "border-success/50 bg-success/10"
    : "border-destructive/50 bg-destructive/10";

  return (
    <article className={cn("overflow-hidden rounded-lg border", verdictCls)}>
      {/* 头部：结论 + 分数 */}
      <div className="flex items-start gap-3 px-3.5 py-3">
        <span
          className={cn(
            "mt-0.5 grid size-8 shrink-0 place-items-center rounded-md border",
            report.passed
              ? "border-success/50 bg-success/15 text-success"
              : "border-destructive/50 bg-destructive/20 text-destructive",
          )}
          aria-hidden
        >
          {report.passed ? <ShieldCheck className="size-4" /> : <ShieldAlert className="size-4" />}
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-[13px] font-semibold">第 {report.round} 轮审校</span>
            <span
              className={cn(
                "rounded-sm px-1.5 py-px font-mono text-[10px] font-bold uppercase tracking-wider",
                report.passed
                  ? "bg-success/20 text-success"
                  : "bg-destructive/25 text-destructive",
              )}
            >
              {report.passed ? "放行 PASS" : "打回 REJECT"}
            </span>
            <span className="font-mono text-[11px] text-muted-foreground">
              {high > 0 && `${high} 高`}
              {medium > 0 && ` · ${medium} 中`}
              {low > 0 && ` · ${low} 低`}
            </span>
          </div>
          <p className="mt-1 text-[12px] leading-relaxed text-foreground/80">{report.summary}</p>
        </div>

        <div className="shrink-0 text-right">
          <div
            className={cn(
              "type-metric text-2xl leading-none",
              report.passed ? "text-success" : "text-destructive",
            )}
          >
            {report.score}
          </div>
          <div className="mt-0.5 font-mono text-[9px] uppercase tracking-wider text-muted-foreground">
            score
          </div>
        </div>
      </div>

      {/* 双轨分：规则 vs 模型 */}
      <div className="grid grid-cols-2 gap-px border-y border-border/50 bg-border/40">
        <DualScore
          label="规则词库"
          value={report.rule_score}
          hint="确定性扫描 · 极限词/信源缺失"
          tone="amber"
        />
        <DualScore label="模型审查" value={report.llm_score} hint="事实与合规判断" tone="cyan" />
      </div>

      {/* 问题清单 */}
      {report.issues.length > 0 && (
        <div>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="flex w-full items-center justify-between px-3.5 py-2 text-left transition-colors hover:bg-secondary/40"
            aria-expanded={open}
          >
            <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              {report.issues.length} issues
            </span>
            <ChevronDown className={cn("size-3.5 text-muted-foreground transition-transform", open && "rotate-180")} />
          </button>

          {open && (
            <ul className="divide-y divide-border/40 border-t border-border/40">
              {report.issues.map((issue, idx) => (
                <IssueRow key={`${issue.quote}-${idx}`} issue={issue} index={idx + 1} />
              ))}
            </ul>
          )}
        </div>
      )}

      {report.passed && report.issues.length === 0 && (
        <div className="flex items-center gap-2 border-t border-border/40 px-3.5 py-2.5 text-[12px] text-success">
          <CheckCircle2 className="size-3.5" />
          全部问题已关闭，可进入成品制作。
        </div>
      )}
    </article>
  );
}

function DualScore({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: number | null;
  hint: string;
  tone: "amber" | "cyan";
}) {
  return (
    <div className="bg-card/60 px-3 py-2">
      <div className="flex items-baseline justify-between">
        <span className="text-[11px] text-muted-foreground">{label}</span>
        <span
          className={cn(
            "type-metric text-sm",
            tone === "amber" ? "text-primary" : "text-chart-2",
          )}
        >
          {value ?? "—"}
        </span>
      </div>
      <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-secondary">
        <div
          className={cn("h-full rounded-full transition-all duration-700", tone === "amber" ? "bg-primary" : "bg-chart-2")}
          style={{ width: `${Math.max(0, Math.min(100, value ?? 0))}%` }}
        />
      </div>
      <div className="mt-1 text-[10px] text-muted-foreground/70">{hint}</div>
    </div>
  );
}

function IssueRow({ issue, index }: { issue: AuditIssue; index: number }) {
  const meta = SEVERITY_META[issue.severity];
  return (
    <li className="relative px-3.5 py-2.5 pl-4">
      <span className={cn("absolute inset-y-0 left-0 w-0.5", meta.bar)} aria-hidden />
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-[10px] text-muted-foreground/60">
          {String(index).padStart(2, "0")}
        </span>
        <span className={cn("rounded-sm border px-1.5 py-px text-[10px] font-medium", meta.cls)}>
          {meta.label}
        </span>
        <span className="text-[11px] text-muted-foreground">{issue.category}</span>
      </div>

      <blockquote className="mt-1.5 flex items-start gap-1.5 border-l-2 border-destructive/40 pl-2">
        <Quote className="mt-0.5 size-2.5 shrink-0 text-destructive/60" />
        <span className="text-[12px] leading-relaxed text-destructive/90 line-through decoration-destructive/40">
          {issue.quote}
        </span>
      </blockquote>

      <p className="mt-1.5 text-[11.5px] leading-relaxed text-foreground/70">{issue.reason}</p>

      <p className="mt-1 flex items-start gap-1.5 text-[11.5px] leading-relaxed text-success/90">
        <span className="mt-px shrink-0 font-mono text-[10px]">→</span>
        {issue.suggestion}
      </p>
    </li>
  );
}
