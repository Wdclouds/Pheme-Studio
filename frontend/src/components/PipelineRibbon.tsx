import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, ExternalLink, X } from 'lucide-react';
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type { StreamState } from '@/hooks/useStudioStream';
import type { AgentName, AuditIssue, FeedItem, MessageKind, WorkerAgent } from '@/types/studio';
import './PipelineRibbon.css';

type StageId = WorkerAgent;
type LaneId = 'io' | 'model' | 'tool';
type BlockTone = 'io' | 'model' | 'tool' | 'alert';

interface TraceEntry {
  id: string;
  stage: StageId;
  lane: LaneId;
  tone: BlockTone;
  badge: string;
  round: number;
  roundLabel: string | null;
  summary: string;
  tooltipTitle: string;
  at: string;
  item: FeedItem | null;
  errorDetail?: { message: string; code: string; hint: string };
}

const STAGES: readonly { id: StageId; code: string; title: string }[] = [
  { id: 'planner', code: '01', title: '选题策划' },
  { id: 'writer', code: '02', title: '主笔与分镜' },
  { id: 'reviewer', code: '03', title: '红蓝对抗审校' },
  { id: 'producer', code: '04', title: '视觉与视听' },
];

const LANES: readonly { id: LaneId; label: string; hint: string }[] = [
  { id: 'io', label: '输入', hint: '指令 / 大纲 / 成稿 / 裁决 / 打回' },
  { id: 'model', label: '模型', hint: 'Agent 思考与发言' },
  { id: 'tool', label: '工具', hint: '检索 / 词库 / 生图 / 配音' },
];

const LEGEND_ITEMS: readonly { tone: BlockTone; label: string }[] = [
  { tone: 'io', label: '输入/产出' },
  { tone: 'model', label: '模型' },
  { tone: 'tool', label: '工具' },
  { tone: 'alert', label: '警示/打回' },
];

const TOOL_LABELS = {
  web_search: '联网检索',
  compliance_lexicon: '合规词库',
  tts: '语音合成',
  image_gen: '图像生成',
} as const;

const MESSAGE_LABELS: Record<MessageKind, string> = {
  thinking: '思考',
  statement: '发言',
  praise: '确认',
  warning: '提醒',
  system: '通知',
};

const AGENT_BADGE: Record<AgentName, string> = {
  planner: '策划',
  writer: '主笔',
  reviewer: '审校',
  producer: '执行',
  opc: '总编',
  system: '系统',
};

function resolveStage(item: FeedItem, prevStage: StageId): StageId {
  if (item.agent === 'planner' || item.agent === 'writer' || item.agent === 'reviewer' || item.agent === 'producer') {
    return item.agent;
  }
  if (item.type === 'tool') {
    if (item.payload.tool === 'web_search') return 'planner';
    if (item.payload.tool === 'compliance_lexicon') return 'reviewer';
    return 'producer';
  }
  if (item.type === 'revision') return 'reviewer';
  if (item.agent === 'opc') {
    if (item.round === 0) return 'planner';
    return item.type === 'message' ? 'producer' : 'reviewer';
  }
  return prevStage;
}

function resolveLaneAndTone(item: FeedItem): { lane: LaneId; tone: BlockTone } {
  if (item.type === 'tool') {
    return { lane: 'tool', tone: 'tool' };
  }
  if (item.type === 'revision') {
    return { lane: 'io', tone: 'alert' };
  }
  if (item.type === 'audit') {
    return { lane: 'io', tone: item.payload.passed ? 'io' : 'alert' };
  }
  if (item.type === 'draft') {
    return { lane: 'io', tone: 'io' };
  }
  // message 类型：opc 指令/签发、praise 确认或明确计划产出归入「输入/产出」，其余归入「模型」
  const isPlanOutput = item.agent === 'planner' && item.kind === 'statement' && item.text.startsWith('计划已生成');
  if (item.agent === 'opc' || item.kind === 'praise' || item.kind === 'system' || isPlanOutput) {
    return { lane: 'io', tone: 'io' };
  }
  // 只有明确的打回警告（与审校不通过联动）使用克制朱红，其余提示保留模型色
  if (item.kind === 'warning' && item.agent === 'reviewer' && /打回|未通过|重写/.test(item.text)) {
    return { lane: 'model', tone: 'alert' };
  }
  return { lane: 'model', tone: 'model' };
}

function resolveBadge(item: FeedItem): string {
  if (item.type === 'revision') return '打回';
  if (item.type === 'tool') return '工具';
  if (item.type === 'audit') return '审校';
  if (item.type === 'draft') return '主笔';
  return AGENT_BADGE[item.agent];
}

function formatSingleLine(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

function summarizeItem(item: FeedItem): string {
  switch (item.type) {
    case 'message': {
      const prefix = item.kind === 'thinking' ? '思考：' : '';
      return `${prefix}${formatSingleLine(item.text)}`;
    }
    case 'tool': {
      const name = TOOL_LABELS[item.payload.tool];
      const detail = formatSingleLine(item.payload.note || item.payload.query || '');
      return detail ? `${name} · ${detail}` : name;
    }
    case 'draft': {
      const tag = item.payload.is_revision ? '修订稿' : '初稿';
      return `${tag}《${item.payload.title}》(${item.payload.word_count} 字 · ${item.payload.video_script.length} 分镜)`;
    }
    case 'audit': {
      const verdict = item.payload.passed ? '通过' : '未通过';
      const detail = formatSingleLine(item.payload.summary || '');
      return `${item.payload.score} 分 ${verdict}${detail ? ` · ${detail}` : ''}`;
    }
    case 'revision': {
      const actor = item.agent === 'opc' ? '总编批注打回' : '红军审校打回';
      return `${actor} → 主笔修订：${formatSingleLine(item.payload.reason)}`;
    }
  }
}

/** 将 SSE feed（及未入流的错误态）映射为 1 对 1 的色块与日志条目。 */
function buildTraceEntries(state: StreamState): TraceEntry[] {
  const entries: TraceEntry[] = [];
  let prevStage: StageId = 'planner';
  let lastRound: number | null = null;

  for (const item of state.feed) {
    const stage = resolveStage(item, prevStage);
    prevStage = stage;
    const { lane, tone } = resolveLaneAndTone(item);
    const badge = resolveBadge(item);
    const summary = summarizeItem(item);

    let roundLabel: string | null = null;
    if (item.round !== lastRound) {
      roundLabel = item.round > 0 ? `第 ${item.round} 轮` : '准备';
      lastRound = item.round;
    }

    entries.push({
      id: item.id,
      stage,
      lane,
      tone,
      badge,
      round: item.round,
      roundLabel,
      summary,
      tooltipTitle: `[${badge}] ${item.round > 0 ? `第 ${item.round} 轮` : '准备'}`,
      at: item.at,
      item,
    });
  }

  if (state.error) {
    const errRound = state.drafts.at(-1)?.round ?? 0;
    const roundLabel = errRound !== lastRound ? (errRound > 0 ? `第 ${errRound} 轮` : '异常') : null;
    entries.push({
      id: '__session_error__',
      stage: prevStage,
      lane: 'io',
      tone: 'alert',
      badge: '错误',
      round: errRound,
      roundLabel,
      summary: formatSingleLine([state.error.message, state.error.hint].filter(Boolean).join(' · ')),
      tooltipTitle: `[错误] ${state.error.code || 'runtime_error'}`,
      at: new Date().toISOString(),
      item: null,
      errorDetail: state.error,
    });
  }

  return entries;
}

function describeFeedItem(item: FeedItem) {
  switch (item.type) {
    case 'message':
      return {
        tone: item.kind === 'praise' ? 'io' : 'model',
        label: `${AGENT_BADGE[item.agent]} · ${MESSAGE_LABELS[item.kind]}`,
        text: item.text,
      };
    case 'tool':
      return {
        tone: 'tool',
        label: `工具 · ${TOOL_LABELS[item.payload.tool]}`,
        text: item.payload.note || item.payload.query,
      };
    case 'draft':
      return {
        tone: 'io',
        label: item.payload.is_revision ? '修订稿已提交' : '初稿已提交',
        text: item.payload.title,
      };
    case 'audit':
      return {
        tone: item.payload.passed ? 'io' : 'alert',
        label: `${item.payload.score} 分 · ${item.payload.passed ? '通过' : '未通过'}`,
        text: item.payload.summary,
      };
    case 'revision':
      return {
        tone: 'alert',
        label: item.agent === 'opc' ? '总编批注打回' : `第 ${item.payload.round} 轮打回 → 主笔修订`,
        text: item.payload.reason,
      };
  }
}

function IssuesList({ issues }: { issues: AuditIssue[] }) {
  if (!issues.length) return null;
  return (
    <ul className="trace-issues">
      {issues.map((issue, index) => (
        <li key={index}>
          <span className="trace-badge" data-tone={issue.severity === 'high' ? 'alert' : 'model'}>
            {issue.severity} · {issue.category}
          </span>
          {issue.quote && <blockquote>{issue.quote}</blockquote>}
          <p>{issue.reason}</p>
          {issue.suggestion && (
            <p>
              <strong>建议：</strong>
              {issue.suggestion}
            </p>
          )}
        </li>
      ))}
    </ul>
  );
}

/** 仅改造主舞台上区：3 泳道纯色块追踪条 + 1 对 1 双向联动高亮日志列表。 */
export function PipelineRibbon({ state }: { state: StreamState }) {
  const entries = useMemo(() => buildTraceEntries(state), [state]);
  const [pinnedId, setPinnedId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [detailEntryId, setDetailEntryId] = useState<string | null>(null);

  const trackScrollRef = useRef<HTMLDivElement | null>(null);
  const logScrollRef = useRef<HTMLDivElement | null>(null);
  const prevSessionRef = useRef<string | null>(state.sessionId);
  const prevCountRef = useRef<number>(entries.length);

  // 切换会话或清空时重置手动锁定和详情弹窗
  useEffect(() => {
    if (prevSessionRef.current !== state.sessionId) {
      prevSessionRef.current = state.sessionId;
      setPinnedId(null);
      setDetailEntryId(null);
    }
  }, [state.sessionId]);

  const activeEntry = useMemo(() => {
    if (!entries.length) return null;
    if (pinnedId) {
      const found = entries.find((e) => e.id === pinnedId);
      if (found) return found;
    }
    return entries[entries.length - 1];
  }, [entries, pinnedId]);

  const activeId = activeEntry?.id ?? null;

  // 当事件增长且处于自动跟随时，平滑滚动日志列表到最新行；
  // 切换历史快照（从 0 跳到多条）时也把日志滚动到当前选中行。
  useEffect(() => {
    const countChanged = entries.length !== prevCountRef.current;
    prevCountRef.current = entries.length;
    if (!activeId || !countChanged) return;
    if (!pinnedId || state.running) {
      scrollLogToEntry(activeId, state.running ? 'smooth' : 'auto');
    }
  }, [entries.length, activeId, pinnedId, state.running]);

  function scrollLogToEntry(entryId: string, behavior: ScrollBehavior = 'smooth') {
    const container = logScrollRef.current;
    if (!container) return;
    const row = container.querySelector<HTMLElement>(`[data-entry-id="${CSS.escape(entryId)}"]`);
    if (!row) return;
    // 只用最小滚动量：把该行推入视口就停，避免居中后 3 行窗口只露 2 行完整行
    const rowTop = row.offsetTop;
    const rowBottom = rowTop + row.offsetHeight;
    const viewTop = container.scrollTop;
    const viewBottom = viewTop + container.clientHeight;
    if (rowTop < viewTop) {
      container.scrollTo({ top: rowTop, behavior });
    } else if (rowBottom > viewBottom) {
      container.scrollTo({ top: rowBottom - container.clientHeight, behavior });
    }
  }

  function scrollTrackToEntry(entryId: string) {
    const container = trackScrollRef.current;
    if (!container) return;
    const slot = container.querySelector<HTMLElement>(`[data-slot-id="${CSS.escape(entryId)}"]`);
    if (!slot) return;
    // sticky 标签列宽 44px，计算色块相对可视区域的水平居中位置
    const stickyOffset = 44;
    const slotLeft = slot.offsetLeft;
    const slotWidth = slot.offsetWidth;
    const visibleWidth = container.clientWidth - stickyOffset;
    const targetLeft = slotLeft - stickyOffset - visibleWidth / 2 + slotWidth / 2;
    container.scrollTo({ left: Math.max(0, targetLeft), behavior: 'smooth' });
  }

  function handleSelectBlock(entry: TraceEntry) {
    const isLast = entries[entries.length - 1]?.id === entry.id;
    setPinnedId(isLast && state.running ? null : entry.id);
    requestAnimationFrame(() => scrollLogToEntry(entry.id, 'smooth'));
  }

  function handleSelectLogRow(entry: TraceEntry) {
    const alreadyActive = activeId === entry.id;
    const isLast = entries[entries.length - 1]?.id === entry.id;
    setPinnedId(isLast && state.running ? null : entry.id);
    requestAnimationFrame(() => scrollTrackToEntry(entry.id));
    if (alreadyActive) {
      setDetailEntryId(entry.id);
    }
  }

  const entriesByStage = useMemo(() => {
    const grouped: Record<StageId, TraceEntry[]> = {
      planner: [],
      writer: [],
      reviewer: [],
      producer: [],
    };
    for (const entry of entries) {
      grouped[entry.stage].push(entry);
    }
    return grouped;
  }, [entries]);

  const detailEntry = useMemo(
    () => (detailEntryId ? entries.find((e) => e.id === detailEntryId) ?? null : null),
    [detailEntryId, entries],
  );

  const isActiveStage = (stageId: StageId) => {
    const st = state.topology[stageId];
    return state.running && (st === 'running' || st === 'revising');
  };

  return (
    <section className="trace-panel" aria-label="采编进程追踪与实时日志">
      {/* 1. 顶部：3 泳道纯色块追踪条（~64-74px） */}
      <div className="trace-timeline">
        <div className="trace-legend-bar">
          <span className="trace-legend-title">采编进程时间轴</span>
          <div className="trace-legend-items" aria-label="色块图例">
            {LEGEND_ITEMS.map((item) => (
              <span key={item.tone} className="trace-legend-item">
                <i className="trace-legend-swatch" data-tone={item.tone} aria-hidden="true" />
                {item.label}
              </span>
            ))}
          </div>
        </div>

        <div className="trace-matrix-scroll" ref={trackScrollRef}>
          <div className="trace-matrix" role="region" aria-label="3 泳道纯色块追踪轨道">
            {/* 左侧固定极窄 3 行标签列 */}
            <div className="trace-y-axis" aria-hidden="true">
              <div className="trace-y-corner" />
              {LANES.map((lane) => (
                <div key={lane.id} className="trace-y-label" title={lane.hint}>
                  {lane.label}
                </div>
              ))}
            </div>

            {/* 4 个阶段列（纵向细线分隔） */}
            <div className="trace-stages">
              {STAGES.map((stage) => {
                const stageEntries = entriesByStage[stage.id];
                const active = isActiveStage(stage.id);
                return (
                  <div key={stage.id} className="trace-stage-col" data-running={active ? 'true' : 'false'}>
                    <div className="trace-stage-head">
                      <span className="trace-stage-code">{stage.code}</span>
                      <span className="trace-stage-name">{stage.title}</span>
                      {active && <span className="trace-stage-live" aria-label="进行中" />}
                    </div>
                    <div className="trace-stage-lanes">
                      {/* 泳道横线背景层 */}
                      <div className="trace-lane-grid" aria-hidden="true">
                        {LANES.map((lane) => (
                          <div key={lane.id} className="trace-lane-track" />
                        ))}
                      </div>

                      {/* 时间槽：每个事件占一个垂直时间槽，保证双竖线游标 |■| 不切穿他行色块 */}
                      <div className="trace-slots">
                        {stageEntries.map((entry) => {
                          const isSelected = entry.id === activeId;
                          return (
                            <div
                              key={entry.id}
                              data-slot-id={entry.id}
                              data-active={isSelected ? 'true' : 'false'}
                              className="trace-slot"
                            >
                              {LANES.map((lane) => (
                                <div key={lane.id} className="trace-slot-cell">
                                  {entry.lane === lane.id && (
                                    <Tooltip>
                                      <TooltipTrigger asChild>
                                        <button
                                          type="button"
                                          className="trace-block"
                                          data-tone={entry.tone}
                                          data-active={isSelected ? 'true' : 'false'}
                                          aria-label={`${entry.tooltipTitle}：${entry.summary}`}
                                          aria-pressed={isSelected}
                                          onClick={() => handleSelectBlock(entry)}
                                        />
                                      </TooltipTrigger>
                                      <TooltipContent
                                        side="bottom"
                                        sideOffset={6}
                                        className="pointer-events-none max-w-[280px] text-left leading-snug"
                                      >
                                        <p className="font-medium">{entry.tooltipTitle}</p>
                                        <p className="mt-0.5 line-clamp-2 opacity-90">{entry.summary}</p>
                                      </TooltipContent>
                                    </Tooltip>
                                  )}
                                </div>
                              ))}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {/* 2. 下方：1 对 1 双向联动高亮日志列表 */}
      <div className="trace-log-section" data-expanded={expanded ? 'true' : 'false'}>
        <div className="trace-log-bar">
          <span className="trace-log-meta">
            {entries.length > 0 ? `过程日志 · ${entries.length} 条` : '过程日志'}
            {pinnedId && state.running && (
              <button
                type="button"
                className="trace-follow-btn"
                onClick={() => {
                  setPinnedId(null);
                  const latest = entries[entries.length - 1];
                  if (latest) {
                    requestAnimationFrame(() => {
                      scrollLogToEntry(latest.id, 'smooth');
                      scrollTrackToEntry(latest.id);
                    });
                  }
                }}
              >
                跟随最新
              </button>
            )}
          </span>
          <button
            type="button"
            className="trace-expand-btn"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? (
              <>
                收起 <ChevronUp size={13} aria-hidden="true" />
              </>
            ) : (
              <>
                展开 <ChevronDown size={13} aria-hidden="true" />
              </>
            )}
          </button>
        </div>

        <div className="trace-log-scroll" ref={logScrollRef}>
          {entries.length === 0 ? (
            <p className="trace-log-empty">等待选题指令，可在底部命令岛输入选题开始</p>
          ) : (
            <ol className="trace-log-list">
              {entries.map((entry) => {
                const isSelected = entry.id === activeId;
                return (
                  <li
                    key={entry.id}
                    data-entry-id={entry.id}
                    data-active={isSelected ? 'true' : 'false'}
                    className="trace-log-row"
                  >
                    <button
                      type="button"
                      className="trace-log-row-btn"
                      onClick={() => handleSelectLogRow(entry)}
                      aria-current={isSelected ? 'true' : undefined}
                    >
                      <span className="trace-row-dot" data-tone={entry.tone} aria-hidden="true" />
                      <span className="trace-row-round">{entry.roundLabel ?? ''}</span>
                      <span className="trace-badge" data-tone={entry.tone}>
                        [{entry.badge}]
                      </span>
                      <span className="trace-row-text">{entry.summary}</span>
                    </button>
                    <button
                      type="button"
                      className="trace-detail-btn"
                      aria-label={`查看「${entry.badge}」事件详情`}
                      onClick={(e) => {
                        e.stopPropagation();
                        const isLast = entries[entries.length - 1]?.id === entry.id;
                        setPinnedId(isLast && state.running ? null : entry.id);
                        requestAnimationFrame(() => scrollTrackToEntry(entry.id));
                        setDetailEntryId(entry.id);
                      }}
                    >
                      详情
                    </button>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      </div>

      {/* 事件详情抽屉（完整保留思考正文 / 工具信源卡片 / 审校逐条问题详情） */}
      <Sheet open={Boolean(detailEntry)} onOpenChange={(open) => !open && setDetailEntryId(null)}>
        <SheetContent showCloseButton={false} className="w-full gap-0 sm:max-w-[490px]">
          {detailEntry && (
            <>
              <SheetHeader className="border-b px-6 py-5 pr-16">
                <span className="trace-sheet-kicker">
                  {STAGES.find((s) => s.id === detailEntry.stage)?.code}{' '}
                  {STAGES.find((s) => s.id === detailEntry.stage)?.title}
                  {detailEntry.round > 0 ? ` · 第 ${detailEntry.round} 轮` : ''}
                </span>
                <SheetTitle className="flex items-center gap-2">
                  <span className="trace-badge" data-tone={detailEntry.tone}>
                    [{detailEntry.badge}]
                  </span>
                  <span>事件详情</span>
                </SheetTitle>
                <SheetDescription>
                  <time dateTime={detailEntry.at}>
                    {new Date(detailEntry.at).toLocaleTimeString('zh-CN', { hour12: false })}
                  </time>
                  {' · '}
                  {LANES.find((l) => l.id === detailEntry.lane)?.label}泳道
                </SheetDescription>
              </SheetHeader>
              <SheetClose type="button" aria-label="关闭事件详情" className="trace-sheet-close">
                <X size={18} />
              </SheetClose>
              <div className="trace-sheet-body">
                {/* 策划阶段详情里最先展示「这场是怎么定下来的」：场景与挂载的参考文档 */}
                {detailEntry.stage === 'planner' && (state.sessionStart?.scenario_label || state.sessionStart?.attachment_names?.length) && (
                  <div className="trace-context-card">
                    <span className="trace-badge" data-tone="io">
                      {state.sessionStart?.scenario_label ?? '定题深挖'}
                    </span>
                    {state.sessionStart?.attachment_names?.length ? (
                      <p>
                        参考文档：{state.sessionStart.attachment_names.join('、')}
                      </p>
                    ) : (
                      <p>本场没有挂载参考文档。</p>
                    )}
                  </div>
                )}
                {detailEntry.errorDetail ? (
                  <div className="trace-sheet-card" data-tone="alert">
                    <strong>{detailEntry.errorDetail.code || '执行异常'}</strong>
                    <p>{detailEntry.errorDetail.message}</p>
                    {detailEntry.errorDetail.hint && (
                      <p className="trace-sheet-muted">建议：{detailEntry.errorDetail.hint}</p>
                    )}
                  </div>
                ) : (
                  detailEntry.item && <EventDetailBody item={detailEntry.item} notes={detailEntry.stage === 'producer' ? state.assets?.provider_notes ?? [] : []} />
                )}
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </section>
  );
}

function EventDetailBody({ item, notes }: { item: FeedItem; notes: string[] }) {
  const meta = describeFeedItem(item);
  return (
    <div className="trace-detail-content">
      <div className="trace-detail-head">
        <span className="trace-badge" data-tone={meta.tone}>
          {meta.label}
        </span>
      </div>

      {item.type === 'tool' && item.payload.query && (
        <p className="trace-detail-query">
          <strong>调用参数：</strong>
          {item.payload.query}
        </p>
      )}

      {(item.type !== 'tool' || item.payload.note) && <p className="trace-detail-text">{meta.text}</p>}

      {item.type === 'tool' &&
        item.payload.results.map((result, index) => (
          <div key={index} className="trace-source-card">
            {result.source && <small>{result.source}</small>}
            {/^[Hh][Tt][Tt][Pp][Ss]?:\/\//.test(result.url) ? (
              <a href={result.url} target="_blank" rel="noopener noreferrer">
                {result.title}
                <ExternalLink size={12} />
              </a>
            ) : (
              <strong>{result.title}</strong>
            )}
            {result.snippet && <p>{result.snippet}</p>}
          </div>
        ))}

      {item.type === 'audit' && (
        <p className="trace-detail-meta">
          规则分 {item.payload.rule_score ?? '—'}　·　模型分 {item.payload.llm_score ?? '—'}
        </p>
      )}

      {(item.type === 'audit' || item.type === 'revision') && <IssuesList issues={item.payload.issues} />}

      {item.type === 'draft' && (
        <div className="trace-detail-draft-meta">
          <small>
            {item.payload.word_count} 字 · {item.payload.video_script.length} 个分镜
          </small>
          {item.payload.revision_notes.map((note, index) => (
            <p key={index}>{note}</p>
          ))}
        </div>
      )}

      {notes.length > 0 && (
        <div className="trace-source-card">
          <strong>制作说明</strong>
          {notes.map((note, i) => (
            <p key={i}>{note}</p>
          ))}
        </div>
      )}
    </div>
  );
}
