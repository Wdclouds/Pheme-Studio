import { useId, useRef, useState } from 'react';
import { ArrowUp, ChevronUp, CornerDownLeft, PenLine, Plus, Square } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { PLATFORM_OPTIONS, SAMPLE_TOPICS, TONE_OPTIONS, type RunOptions } from '@/types/studio';
import './CommandIsland.css';

interface CommandIslandProps {
  options: RunOptions;
  onChange: (patch: Partial<RunOptions>) => void;
  running: boolean;
  hasDraft: boolean;
  onStart: () => boolean;
  onRevise: (feedback: string) => boolean;
  onStop: () => void;
  onNew: () => void;
}

/** 选题与批注分开保存；调用方拒绝发送（如缺少 Key）时，原文及参数仍然保留。 */
export function CommandIsland({ options, onChange, running, hasDraft, onStart, onRevise, onStop, onNew }: CommandIslandProps) {
  const [expanded, setExpanded] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [invalid, setInvalid] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const reviewMode = hasDraft && !running;
  const label = reviewMode ? '总编批注' : '选题指令';
  const value = reviewMode ? feedback : options.topic;
  const open = expanded && !running;
  const summary = `${options.platform} · ${options.tone} · ${options.maxReviewRounds} 轮`;
  const submit = () => {
    if (running) return;
    if (value.trim().length < 2) { setInvalid(true); setExpanded(true); input.current?.focus(); return; }
    if (!(reviewMode ? onRevise(feedback.trim()) : onStart())) return;
    setExpanded(false);
    setFeedback('');
    setInvalid(false);
    input.current?.blur();
  };
  return <form className="command-island" data-expanded={open} aria-label="悬浮命令岛"
    onSubmit={event => { event.preventDefault(); submit(); }}
    onKeyDown={event => {
      if (event.key === 'Escape' && !event.nativeEvent.isComposing && open) {
        event.preventDefault(); setExpanded(false); toggle.current?.focus();
      }
    }}>
    {reviewMode && <button type="button" className="command-mode-switch" onClick={() => {
      setFeedback(''); setInvalid(false); onNew(); setExpanded(true); input.current?.focus();
    }}><Plus size={12} />新建选题</button>}
    <div id={panelId} className="command-panel" inert={!open} aria-hidden={!open}>
      <div className="command-panel-clip"><div className="command-panel-inside">
        <header className="command-panel-head"><strong>{reviewMode ? '总编批注打回重写' : '选题参数'}</strong>
          <small><CornerDownLeft size={12} />发送 · Shift + Enter 换行</small></header>
        {!reviewMode && <div className="command-samples" aria-label="快捷选题">{SAMPLE_TOPICS.map(topic =>
          <Button type="button" size="sm" variant="outline" key={topic} className="rounded-full" onClick={() => { onChange({ topic }); setInvalid(false); input.current?.focus(); }}>{topic}</Button>
        )}</div>}
        {reviewMode ? <p className="command-instruction">指出需要改动的段落、分镜或事实依据。主笔将按批注修订当前稿件。</p> : <div className="command-fields">
          <label>发布平台<select value={options.platform} onChange={e => onChange({ platform: e.target.value })}>{PLATFORM_OPTIONS.map(p => <option key={p}>{p}</option>)}</select></label>
          <label>风格调性<select value={options.tone} onChange={e => onChange({ tone: e.target.value })}>{TONE_OPTIONS.map(t => <option key={t}>{t}</option>)}</select></label>
          <label>最大审校轮次<select value={options.maxReviewRounds} onChange={e => onChange({ maxReviewRounds: Number(e.target.value) })}>{[1, 2, 3].map(n => <option key={n} value={n}>{n} 轮</option>)}</select></label>
        </div>}
        {invalid && <p id={`${panelId}-error`} role="alert" className="command-error">{label}至少需要两个字。</p>}
      </div></div>
    </div>
    <div className="command-row">
      <PenLine className="command-pen" size={17} strokeWidth={1.6} aria-hidden="true" />
      <textarea ref={input} aria-label={label} aria-invalid={invalid} aria-describedby={invalid ? `${panelId}-error` : undefined}
        value={value} rows={1} disabled={running} maxLength={reviewMode ? 2000 : 200}
        placeholder={reviewMode ? '写下总编批注，打回重写…' : '输入选题，开始创作…'}
        onFocus={() => setExpanded(true)} onClick={() => setExpanded(true)}
        onChange={event => { setInvalid(false); if (reviewMode) setFeedback(event.target.value); else onChange({ topic: event.target.value }); }}
        onKeyDown={event => {
          // 中文输入法在选择候选词时也会触发 Enter，不能因此开始创作。
          if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) {
            event.preventDefault(); submit();
          }
        }} />
      <button ref={toggle} className="command-toggle" type="button" disabled={running}
        title={summary} aria-expanded={open} aria-controls={panelId} aria-label={`${open ? '收起' : '展开'}${reviewMode ? '批注说明' : '选题参数'}：${summary}`}
        onClick={() => setExpanded(previous => !previous)}>
        <span>{reviewMode ? '总编批注' : summary}</span><ChevronUp size={15} aria-hidden="true" />
      </button>
      {running ? <button className="command-submit" type="button" aria-label="停止创作" title="停止创作" onClick={onStop}><Square size={13} fill="currentColor" /></button>
        : <button className="command-submit" type="submit" aria-label={reviewMode ? '发送批注并打回重写' : '发送选题并启动创作'} title={reviewMode ? '打回重写' : '发送选题'}><ArrowUp size={20} /></button>}
    </div>
  </form>;
}
