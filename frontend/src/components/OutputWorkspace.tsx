import { useEffect, useRef, useState } from "react";
import { AudioLines, BookOpen, CheckCheck, Columns2, FileText, ImageOff, Pencil, ShieldCheck } from "lucide-react";
import { ArticleMarkdown, HighlightedText } from "./ArticleMarkdown";
import { Button } from "./ui/button";
import { Textarea } from "./ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { assetUrl, exportStudio, getVoices, synthesizeTTS, type ExportFormat, type VoiceOption } from "@/lib/api";
import type { StreamState } from "@/hooks/useStudioStream";
import type { AssetReadyPayload, AuditReportPayload, DraftUpdatePayload, StudioSettings } from "@/types/studio";
import "./OutputWorkspace.css";

interface WorkspaceProps {
  state: StreamState;
  settings: StudioSettings;
  approved: boolean;
  onApprove: () => void;
  onOpenSettings: () => void;
  onEditDraft: (round: number, patch: Partial<DraftUpdatePayload>) => void;
  onAudio: (sessionId: string, round: number, url: string, voice: string) => void;
}

export function OutputWorkspace(props: WorkspaceProps) {
  return <SessionWorkspace key={props.state.sessionId ?? "new"} {...props} />;
}

/** null 表示跟随最新稿；手动选择历史版本时只读，不混用终稿素材。 */
function SessionWorkspace({state, settings, approved, onApprove, onEditDraft, onAudio, onOpenSettings}: WorkspaceProps) {
  const [tab, setTab] = useState("article");
  const [round, setRound] = useState<number | null>(null);
  const [diff, setDiff] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [notice, setNotice] = useState("");
  const latest = state.drafts[state.drafts.length - 1];
  const first = state.drafts[0];
  const current = state.drafts.find(d => d.round === round) ?? latest;
  const isLatest = !!current && current === latest;
  const editable = isLatest && !state.running;
  const assets = isLatest ? state.assets : null;
  const audit = state.audits.find(a => a.round === current?.round) ?? null;
  const imageConfigured = state.assets?.image_configured ?? !!(settings.image_api_key.trim() && settings.image_api_url.trim());
  const canApprove = editable && !approved && !!state.gate && state.gate.session_id === state.sessionId;

  async function download(format: ExportFormat) {
    if (!current || exporting) return;
    setExporting(true);
    setNotice("");
    try {
      const filename = await exportStudio({baseUrl: settings.apiBaseUrl, format, title: current.title, draft: current, audit, assets, sessionId: state.sessionId});
      setNotice(`已导出 ${filename}`);
    } catch (error) { setNotice(`导出失败：${(error as Error).message}`); }
    finally { setExporting(false); }
  }

  return <section className="output-workspace" aria-label="成品工作台"><Tabs value={tab} onValueChange={setTab}>
    <div className="output-toolbar">
      <TabsList className="output-tabs" aria-label="成品类型">
        <TabsTrigger value="article"><FileText />深度图文稿</TabsTrigger>
        <TabsTrigger value="video"><AudioLines />分镜与配音</TabsTrigger>
        <TabsTrigger value="audit"><ShieldCheck />合规报告</TabsTrigger>
      </TabsList>
      <div className="output-actions">
        {current && <select aria-label="稿件版本" disabled={tab === 'audit' || (tab === 'article' && diff)} value={current.round} onChange={e => setRound(+e.target.value === latest.round ? null : +e.target.value)}>
          {state.drafts.map(d => <option key={d.round} value={d.round}>第 {d.round} 稿{d === latest ? ' · 最新' : ''}</option>)}
        </select>}
        {state.drafts.length > 1 && <Button size="sm" variant={diff && tab === 'article' ? 'secondary' : 'ghost'} aria-pressed={diff && tab === 'article'} onClick={() => {setDiff(tab !== 'article' || !diff); setTab('article'); setRound(null);}}><Columns2 />并排 Diff 对比</Button>}
        <Button size="sm" variant="outline" disabled={!canApprove} onClick={onApprove}><CheckCheck />{approved && isLatest ? '已签发' : '批准签发'}</Button>
        <select aria-label="导出格式" disabled={!current || exporting} value="" onChange={e => void download(e.target.value as ExportFormat)}>
          <option disabled value="">{exporting ? '正在导出' : '导出'}</option><option value="markdown">Markdown</option><option value="html">HTML</option><option value="json">JSON</option>
        </select>
      </div>
    </div>
    {notice && <p className={notice.startsWith('导出失败') ? 'output-error' : 'output-note'} role="status">{notice}</p>}
    {!current ? <div className="output-empty">
      <img className="output-empty-photo" src="/editorial-desk.jpg" alt="一张印着分栏版面、旁边放着钢笔的编辑校样" width={1200} height={800} loading="lazy" />
      <span className="output-kicker">EDITORIAL DESK</span>
      <h2>{state.running ? '正在准备第一份稿件' : '从一个选题开始'}</h2>
      <p>{state.running ? '主笔提交初稿后，即可在这里阅读正文与分镜。' : '在下方输入选题，图文稿、分镜与审校记录将在此汇集。'}</p>
    </div> : <div className="output-pages pb-28">
      <TabsContent value="article">
        {diff && first !== latest ? <div className="output-comparison">
          <Paper draft={first} label="初稿 · 审校标记" baseUrl={settings.apiBaseUrl} audit={state.audits.find(a => a.round === first.round)}/>
          <Paper draft={latest} label="修订终稿" baseUrl={settings.apiBaseUrl} />
        </div> : <div className="output-reading">
          {imageConfigured && assets?.cover_image_url ? <AssetImage key={assets.cover_image_url} src={assetUrl(settings.apiBaseUrl, assets.cover_image_url)} alt={`${current.title} · 封面`} /> : !imageConfigured && <ImageGuide onOpen={onOpenSettings}/>}
          <Paper key={current.round} draft={current} label={isLatest ? '最新稿件' : '历史版本 · 只读'} baseUrl={settings.apiBaseUrl} audit={audit ?? undefined} onEdit={editable ? onEditDraft : undefined} />
        </div>}
      </TabsContent>
      <TabsContent value="video"><Storyboard key={`${settings.apiBaseUrl}:${current.round}`} draft={current} assets={assets} baseUrl={settings.apiBaseUrl} sessionId={state.sessionId} imageConfigured={imageConfigured} onOpenSettings={onOpenSettings} onEdit={editable ? onEditDraft : undefined} onAudio={onAudio}/></TabsContent>
      <TabsContent value="audit"><AuditLedger audits={state.audits} /></TabsContent>
    </div>}
  </Tabs></section>;
}

/** 两种阅读布局共享纸面；编辑值直接写入流状态，不再另存一份正文。 */
function Paper({draft, label, audit, onEdit, baseUrl}: {draft: DraftUpdatePayload; label: string; audit?: AuditReportPayload; onEdit?: WorkspaceProps['onEditDraft']; baseUrl: string}) {
  const [editing, setEditing] = useState(false);
  const quotes = audit?.issues.map(i => i.quote) ?? [];
  return <article className="output-paper">
    <header><div className="output-byline"><span className="output-kicker">第 {draft.round} 稿 / {label}</span>
      {onEdit && <Button size="sm" variant="ghost" aria-pressed={editing} onClick={() => setEditing(!editing)}>{editing ? <BookOpen /> : <Pencil />}{editing ? '阅读模式' : '在线编辑'}</Button>}
    </div>
    <h2><HighlightedText text={draft.title} quotes={quotes}/></h2>
    <p className="output-note">{draft.word_count} 字{editing && onEdit ? ' · 修改同步至当前稿件' : ''}</p></header>
    {editing && onEdit ? <Textarea rows={16} className="output-editor" aria-label="编辑正文 Markdown" value={draft.article_markdown} onChange={e => onEdit(draft.round, {article_markdown: e.target.value, word_count: [...e.target.value.replace(/\s/g, '')].length})} /> : <ArticleMarkdown markdown={draft.article_markdown} quotes={quotes} baseUrl={baseUrl} />}
    {!!draft.revision_notes.length && <aside className="output-revisions"><h3>本轮修订说明</h3><ul>{draft.revision_notes.map((note, i) => <li key={i}>{note}</li>)}</ul></aside>}
  </article>;
}

function AssetImage({src, alt}: {src: string; alt: string}) {
  const [failed, setFailed] = useState(false);
  return failed ? <p className="output-note"><ImageOff className="mr-2 inline size-4"/>图片加载失败，请检查素材地址。</p> : <img className="output-image" src={src} alt={alt} loading="lazy" onError={() => setFailed(true)} />;
}

function ImageGuide({onOpen}: {onOpen: () => void}) {
  return <button type="button" className="output-image-guide" onClick={onOpen}><ImageOff className="size-4"/>未配置生图 API<span>前往设置 →</span></button>;
}

interface StoryboardProps {
  draft: DraftUpdatePayload; assets: AssetReadyPayload | null; baseUrl: string; sessionId: string | null;
  imageConfigured: boolean; onOpenSettings: () => void; onEdit?: WorkspaceProps['onEditDraft']; onAudio: WorkspaceProps['onAudio'];
}

/** 合成只提交可见稿件的最新口播。响应带回发起时的会话和轮次，由上层再次核对。 */
function Storyboard({draft, assets, baseUrl, sessionId, imageConfigured, onOpenSettings, onEdit, onAudio}: StoryboardProps) {
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [chosen, setChosen] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  const meta = assets?.audiovisual_meta;
  const voice = chosen || voices.find(v => v.id === meta?.voice)?.id || voices[0]?.id || '';
  const narration = draft.video_script.map(s => s.narration.trim()).filter(Boolean).join('\n');
  const tooLong = [...narration].length > 2000;
  useEffect(() => {
    let ignored = false;
    active.current = true;
    getVoices(baseUrl).then(data => { if (!ignored) setVoices(data); }).catch(err => { if (!ignored) setMessage(`音色列表加载失败：${err.message}`); });
    return () => { ignored = true; active.current = false; };
  }, [baseUrl]);
  async function synthesize() {
    if (!sessionId || !onEdit || !narration || tooLong || busy || !voice) return;
    setBusy(true); setMessage('');
    try {
      const result = await synthesizeTTS(baseUrl, {text: narration, voice, sessionId});
      if (!active.current) return;
      onAudio(sessionId, draft.round, result.audio_url, result.voice);
      setMessage(result.provider === 'placeholder' ? result.note : `配音已更新 · ${result.duration_hint}`);
    } catch (err) { if (active.current) setMessage(`合成失败：${(err as Error).message}`); }
    finally { if (active.current) setBusy(false); }
  }
  return <div className="output-video">
    <span className="output-kicker">AUDIOVISUAL / 第 {draft.round} 稿</span><h2>分镜与配音</h2>
    <div className="output-production">
      <dl>{[['画幅',meta?.aspect_ratio],['BGM 情绪',meta?.bgm_mood],['字幕安全区',meta?.subtitle_safe_area]].map(([name,value]) => <div key={name}><dt>{name}</dt><dd>{value || '暂无制作参数'}</dd></div>)}</dl>
      <div className="output-voice"><label>播音音色 <select aria-label="播音音色" disabled={!onEdit || busy || !voices.length} value={voice} onChange={e => setChosen(e.target.value)}>
        {!voices.length && <option value="">暂无可选音色</option>}{voices.map(v => <option key={v.id} value={v.id}>{v.name} · {v.style}</option>)}
      </select></label><Button size="sm" disabled={!onEdit || !voice || !sessionId || !narration || tooLong || busy} onClick={() => void synthesize()}><AudioLines />{busy ? '正在合成…' : '重新合成配音'}</Button></div>
      {tooLong && <p className="output-error">整段口播超过 2,000 字，请精简后再合成。</p>}
      {message && <p className="output-note" role="status">{message}</p>}
      {assets?.audio_url && <><audio key={assets.audio_url} aria-label="配音试听" src={assetUrl(baseUrl, assets.audio_url)} controls preload="metadata"/>{assets.audio_url.endsWith('.wav') && <p className="output-note">静音占位 · 当前没有真实播音。</p>}</>}
    </div>
    {!imageConfigured && <ImageGuide onOpen={onOpenSettings} />}
    {!draft.video_script.length && <p className="output-note">本稿暂无分镜。</p>}
    {draft.video_script.map((s, i) => {
      const image = imageConfigured && assets?.storyboard_images.find(image => image.scene === s.scene && image.image_url);
      return <article className="output-shot" key={s.scene}>
        <header><span className="output-kicker">SHOT {String(s.scene).padStart(2, '0')}</span><span className="output-note">{s.duration}</span></header>
        {image && <AssetImage key={image.image_url} src={assetUrl(baseUrl, image.image_url)} alt={image.alt || `第 ${s.scene} 镜配图`} />}
        <p>{s.visual}</p><label>口播文案{onEdit ? <Textarea value={s.narration} disabled={busy} rows={2} aria-label={`第 ${s.scene} 镜口播文案`} onChange={e => onEdit(draft.round, {video_script: draft.video_script.map((scene, j) => j === i ? {...scene, narration: e.target.value} : scene)})} /> : <span className="block text-foreground">{s.narration}</span>}</label>
      </article>;
    })}
  </div>;
}

/** 台账保持审校时的快照，与当前阅读的版本相互独立。 */
function AuditLedger({audits}: {audits: AuditReportPayload[]}) {
  const latest = audits[audits.length - 1];
  if (!latest) return <p className="output-note">暂无审校报告，审校结束后可查看双轨评分。</p>;
  return <div className="output-audit"><span className="output-kicker">COMPLIANCE / 第 {latest.round} 轮</span><h2>双轨评分概览</h2>
    <dl className="output-scores">{[['规则词库', latest.rule_score], ['模型核查', latest.llm_score], ['综合评分', latest.score]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? '—'}<small> / 100</small></dd></div>)}</dl>
    <h3>各轮评分对比</h3><div className="output-table-scroll"><table><thead><tr>{['轮次','结论','规则分','模型分','综合分','审校摘要'].map(s => <th key={s}>{s}</th>)}</tr></thead>
      <tbody>{audits.map(a => <tr key={a.round}><th>第 {a.round} 轮</th><td><span className={a.passed ? 'output-pass' : 'output-reject'}>{a.passed ? '通过' : '打回'}</span></td><td>{a.rule_score ?? '—'}</td><td>{a.llm_score ?? '—'}</td><td>{a.score}</td><td>{a.summary}</td></tr>)}</tbody></table></div>
    <h3>完整问题台账</h3><div className="output-table-scroll"><table><thead><tr>{['轮次','等级','类别','原句','理由','修改建议'].map(s => <th key={s}>{s}</th>)}</tr></thead>
      <tbody>{audits.flatMap(a => a.issues.length ? a.issues.map((issue, i) => <tr key={`${a.round}:${i}`}><th>第 {a.round} 轮</th><td><span className={issue.severity === 'high' ? 'output-reject' : 'output-low'}>{{high:'高', medium:'中', low:'低'}[issue.severity]}</span></td><td>{issue.category}</td><td>{issue.quote}</td><td>{issue.reason}</td><td>{issue.suggestion}</td></tr>) : <tr key={a.round}><th>第 {a.round} 轮</th><td colSpan={5}>本轮未发现问题。</td></tr>)}</tbody></table></div>
    {audits.filter(a => Object.keys(a.source_check).length > 0).map(a => <details key={a.round} className="output-source"><summary>第 {a.round} 轮信源核查</summary><dl>{Object.entries(a.source_check).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd></div>)}</dl></details>)}
  </div>;
}
