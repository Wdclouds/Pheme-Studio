import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  ArrowUp,
  ChevronDown,
  CornerDownLeft,
  MessageSquare,
  Paperclip,
  Plus,
  Square,
  X,
} from 'lucide-react';
import { ApiError, ideateTopic, uploadDocument } from '@/lib/api';
import {
  type ChatTurn,
  type RunOptions,
  type StudioSettings,
  type ToolResult,
  type TopicProposal,
  type UploadedDoc,
} from '@/types/studio';
import './CommandIsland.css';

interface CommandIslandProps {
  options: RunOptions;
  onChange: (patch: Partial<RunOptions>) => void;
  running: boolean;
  hasDraft: boolean;
  settings: StudioSettings;
  onStart: () => boolean;
  /** 选题会拍板：把方案与附件一次性交给 4-Agent。 */
  onLaunch: (proposal: TopicProposal, attachmentIds: string[], attachmentNames: string[]) => boolean;
  onRevise: (feedback: string) => boolean;
  onStop: () => void;
  onNew: () => void;
  onOpenSettings: () => void;
}

const ACCEPTED = '.txt,.md,.pdf,.docx';
const ACCEPTED_HINT = '支持 .txt / .md / .pdf / .docx，单份不超过 10MB';

/** 把字数说成人话：附件芯片要显示「4.2k字」而不是 4280。 */
function formatChars(count: number): string {
  return count >= 1000 ? `${(count / 1000).toFixed(1)}k字` : `${count}字`;
}

/**
 * 底部悬浮命令岛。
 *
 * 只保留两条路径，参数一律不在这里调（场景 / 平台 / 调性由策划 AI 推断，
 * 审校轮次在设置弹窗里）：
 * - 聊选题：回车或「聊选题」→ 与策划 AI 对话 → 产出方案卡 → 拍板启动；
 * - 快进：`↑` 跳过对话，用默认参数直接启动 4-Agent。
 *
 * 已有稿件且空闲时是「总编批注」模式，`＋` 切回新建选题会。
 */
export function CommandIsland({
  options,
  onChange,
  running,
  hasDraft,
  settings,
  onStart,
  onLaunch,
  onRevise,
  onStop,
  onNew,
  onOpenSettings,
}: CommandIslandProps) {
  const [draft, setDraft] = useState('');
  const [feedback, setFeedback] = useState('');
  const [attachments, setAttachments] = useState<UploadedDoc[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const [dragging, setDragging] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [meetingOpen, setMeetingOpen] = useState(false);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [proposal, setProposal] = useState<TopicProposal | null>(null);
  // 联网信源：后端在 ideate 里返回 sources，展开态要给出小标签
  const [sources, setSources] = useState<ToolResult[]>([]);
  const [searchUsed, setSearchUsed] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [meetingError, setMeetingError] = useState('');

  const input = useRef<HTMLTextAreaElement>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const scrollArea = useRef<HTMLDivElement>(null);
  const meetingId = useId();

  const reviewMode = hasDraft && !running;
  const meetingEffective = meetingOpen && !running;
  // 只有 AI 真的给出了题目，才值得渲染方案卡；否则一句引导语就够
  const hasProposal = Boolean(proposal?.topic);

  // 新对话进来时把对话流滚到底：总编说话后要立刻看到 AI 的回答
  useEffect(() => {
    if (!meetingEffective) return;
    const el = scrollArea.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns, thinking, meetingEffective, hasProposal]);

  function resetMeeting() {
    setTurns([]);
    setProposal(null);
    setSources([]);
    setSearchUsed(false);
    setMeetingError('');
  }

  /** 上传一份文档。错误（格式、超限、扫描件）直接显示在附件区，不清空已经传好的。 */
  const ingest = useCallback(
    async (file: File) => {
      setUploadError('');
      setUploading(true);
      try {
        const doc = await uploadDocument(settings.apiBaseUrl, file);
        setAttachments((prev) => [...prev.filter((d) => d.doc_id !== doc.doc_id), doc]);
        // 传了文档就把选题会打开：用户丢文件进来通常是想聊这篇怎么用
        setMeetingOpen(true);
      } catch (err) {
        setUploadError(err instanceof ApiError ? err.message : `上传失败：${(err as Error).message}`);
      } finally {
        setUploading(false);
      }
    },
    [settings.apiBaseUrl],
  );

  async function talk() {
    const text = draft.trim();
    if (!text || running || thinking) return;
    // 缺 Key 时先弹设置窗，但**保留已输入的文字与附件**：
    // 用户填完 Key 回来应该能直接继续，不用重打一遍。
    if (!settings.llm_api_key.trim()) {
      onOpenSettings();
      setMeetingOpen(true);
      return;
    }
    const next: ChatTurn[] = [...turns, { role: 'user', content: text }];
    setTurns(next);
    setDraft('');
    setMeetingOpen(true);
    setThinking(true);
    setMeetingError('');
    try {
      const result = await ideateTopic(settings.apiBaseUrl, {
        messages: next,
        attachmentIds: attachments.map((d) => d.doc_id),
        settings,
        baseOptions: {
          topic: options.topic,
          platform: options.platform,
          tone: options.tone,
          maxReviewRounds: options.maxReviewRounds,
        },
      });
      setTurns((prev) => [...prev, { role: 'assistant', content: result.reply }]);
      setProposal(result.proposal);
      setSources(result.sources);
      setSearchUsed(result.search_used);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'llm_not_configured') {
        onOpenSettings();
        setMeetingError('还没有配置模型 Key，填好就能继续这场选题会。');
      } else {
        setMeetingError(err instanceof ApiError ? err.message : `对话失败：${(err as Error).message}`);
      }
    } finally {
      setThinking(false);
    }
  }

  /** 拍板：方案卡的主按钮。直接把 proposal + 附件交给 4-Agent。 */
  function launch() {
    if (!proposal || running) return;
    const ok = onLaunch(
      proposal,
      attachments.map((d) => d.doc_id),
      attachments.map((d) => d.filename),
    );
    if (!ok) return;
    setMeetingOpen(false);
    setDraft('');
  }

  /**
   * 快进：跳过对话，用默认参数直接启动。
   *
   * 场景 / 平台 / 调性用 App 里的默认值（定题深挖 / 微信公众号 + 抖音短视频 /
   * 权威深度兼顾通俗），审校轮次取设置里持久化的值。已上传的附件照样带上，
   * 否则用户传了文档却发现没用上。
   */
  function startDirect() {
    if (running) return;
    if (!settings.llm_api_key.trim()) {
      onOpenSettings();
      return;
    }
    onChange({
      attachmentIds: attachments.map((d) => d.doc_id),
      attachmentNames: attachments.map((d) => d.filename),
    });
    if (!onStart()) return;
    setMeetingOpen(false);
  }

  function submit() {
    if (running) return;
    if (reviewMode) {
      if (feedback.trim().length < 2) {
        setInvalid(true);
        input.current?.focus();
        return;
      }
      if (!onRevise(feedback.trim())) return;
      setFeedback('');
      setInvalid(false);
      input.current?.blur();
      return;
    }
    // 有文字就先聊；空着或太短按「还没写够」处理，并在输入行上方给出可见提示
    if (draft.trim().length < 2) {
      setInvalid(true);
      setMeetingOpen(true);
      input.current?.focus();
      return;
    }
    void talk();
  }

  const attachmentIds = attachments.map((d) => d.doc_id);
  const attachmentNames = attachments.map((d) => d.filename);
  // 附件变化时把 id 与文件名同步进 options，后续启动与 ideate 都以它们为准。
  // 依赖写串接字符串而不是数组引用：每次渲染 map 出的都是新数组，
  // 用数组当依赖会导致每帧都触发一次 setOptions。
  const attachmentKey = attachmentIds.join(',');
  useEffect(() => {
    onChange({ attachmentIds, attachmentNames });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attachmentKey]);

  return (
    <form
      className="command-island"
      data-expanded={meetingEffective}
      data-dragging={dragging}
      aria-label="悬浮命令岛"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      onDragOver={(event) => {
        if (running) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (running) return;
        event.preventDefault();
        setDragging(false);
        const file = event.dataTransfer.files?.[0];
        if (file) void ingest(file);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.nativeEvent.isComposing && meetingOpen) {
          event.preventDefault();
          setMeetingOpen(false);
        }
      }}
    >
      {reviewMode && (
        <button
          type="button"
          className="command-mode-switch"
          onClick={() => {
            setFeedback('');
            setInvalid(false);
            resetMeeting();
            onNew();
            setMeetingOpen(true);
            input.current?.focus();
          }}
        >
          <Plus size={12} />新建选题
        </button>
      )}

      {/* 选题会：与策划 AI 的微对话 +（产出后才有）拟定方案卡 */}
      <div id={meetingId} className="command-panel command-meeting" data-open={meetingEffective} inert={!meetingEffective} aria-hidden={!meetingEffective}>
        <div className="command-panel-clip">
          <div className="command-panel-inside">
            <header className="command-panel-head">
              <strong>选题会 · 与策划 Agent 对焦</strong>
              <span className="command-meeting-actions">
                <button type="button" onClick={resetMeeting} disabled={thinking}>清空重聊</button>
                <button type="button" onClick={() => setMeetingOpen(false)}>收起 <ChevronDown size={12} /></button>
              </span>
            </header>

            <div className="command-chat" ref={scrollArea}>
              {turns.length === 0 && !thinking && (
                <p className="command-chat-hint">
                  说说你想写什么，或先丢一份参考文档进来。我会判断这是定题深挖、探索火文还是国际时事，边聊边把方案定下来。
                </p>
              )}
              {turns.map((turn, index) => (
                <div key={index} className="command-chat-turn" data-role={turn.role}>
                  <span className="command-chat-who">{turn.role === 'user' ? '总编' : '策划'}</span>
                  <p>{turn.content}</p>
                </div>
              ))}
              {thinking && <p className="command-chat-thinking">策划 AI 正在想…</p>}
              {/* 联网信源小标签：让总编知道这套方案背后查过什么，可点开核对 */}
              {(sources.length > 0 || searchUsed) && (
                <div className="command-sources" aria-label="联网参考信源">
                  {sources.length === 0 ? (
                    <span className="command-source-tag" data-muted="true">已联网检索，但没有取到可用信源</span>
                  ) : (
                    sources.slice(0, 4).map((src, index) => {
                      const label = `${src.source || '信源'} · ${src.title}`;
                      return /^https?:\/\//i.test(src.url) ? (
                        <a
                          key={index}
                          className="command-source-tag"
                          href={src.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={src.snippet || label}
                        >
                          {label}
                        </a>
                      ) : (
                        <span key={index} className="command-source-tag" data-muted="true" title={src.snippet || label}>
                          {label}
                        </span>
                      );
                    })
                  )}
                </div>
              )}
              {meetingError && <p role="alert" className="command-error">{meetingError}</p>}
            </div>

            {attachments.length > 0 && (
              <div className="command-attachments" aria-label="已上传参考文档">
                {attachments.map((doc) => (
                  <span key={doc.doc_id} className="command-chip" title={doc.preview}>
                    <Paperclip size={11} aria-hidden="true" />
                    <span className="command-chip-name">{doc.filename}</span>
                    <small>{formatChars(doc.char_count)}</small>
                    <button
                      type="button"
                      aria-label={`移除 ${doc.filename}`}
                      onClick={() => setAttachments((prev) => prev.filter((d) => d.doc_id !== doc.doc_id))}
                    >
                      <X size={11} />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {/*
              方案卡只在 AI 真给出了题目后出现。没题目时只留一句引导语 ——
              一个灰掉的空卡片既占高度又暗示「有个表单要填」，与对话式形态相悖。
            */}
            {hasProposal && proposal ? (
              <section className="command-proposal" data-ready={proposal.ready_to_launch ? 'true' : 'false'}>
                <header>
                  <span className="command-proposal-title">拟定方案</span>
                  <span className="command-badge">{proposal.scenario_label}</span>
                  {proposal.ready_to_launch && <span className="command-badge" data-tone="pass">可拍板</span>}
                </header>
                <p className="command-proposal-topic">{proposal.topic}</p>
                {proposal.angle && <p className="command-proposal-angle">{proposal.angle}</p>}
                <dl className="command-proposal-meta">
                  <div><dt>平台</dt><dd>{proposal.platform}</dd></div>
                  <div><dt>调性</dt><dd>{proposal.tone}</dd></div>
                  <div><dt>审校</dt><dd>{proposal.max_review_rounds} 轮</dd></div>
                </dl>
                <button
                  type="button"
                  className="command-launch"
                  disabled={running || thinking}
                  onClick={launch}
                >
                  ✓ 拍板，启动 4-Agent
                </button>
              </section>
            ) : (
              <p className="command-proposal-hint">聊到有明确题目时，这里会出现拟定方案与拍板按钮。</p>
            )}
          </div>
        </div>
      </div>

      {uploadError && <p role="alert" className="command-error command-upload-error">{uploadError}</p>}

      {/* 输入太短时的可见提示：只设 aria-invalid 时用户看不出回车为什么没反应 */}
      {invalid && !reviewMode && (
        <p role="alert" className="command-inline-alert">
          请至少输入 2 个字，或先拖入一份参考文档
        </p>
      )}

      <div className="command-row">
        <input
          ref={filePicker}
          type="file"
          accept={ACCEPTED}
          className="command-file"
          tabIndex={-1}
          aria-hidden="true"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void ingest(file);
            // 清空 value，否则选同一个文件第二次不触发 change
            event.target.value = '';
          }}
        />
        <button
          type="button"
          className="command-icon"
          disabled={running || uploading}
          aria-label="上传参考文档"
          title={`${ACCEPTED_HINT}，也可以直接拖到命令岛上`}
          onClick={() => filePicker.current?.click()}
        >
          <Paperclip size={17} strokeWidth={1.7} />
        </button>

        <textarea
          ref={input}
          aria-label={reviewMode ? '总编批注' : '选题或与策划 AI 对话'}
          aria-invalid={invalid}
          value={reviewMode ? feedback : draft}
          rows={1}
          disabled={running}
          maxLength={2000}
          placeholder={
            reviewMode
              ? '写下总编批注，打回重写…'
              : attachments.length
                ? '说说这份文档能写成什么，回车聊选题…'
                : '聊想法、丢方向，或拖入参考文档（PDF / Word / MD / TXT）…'
          }
          onFocus={() => setMeetingOpen(true)}
          onClick={() => setMeetingOpen(true)}
          onChange={(event) => {
            setInvalid(false);
            if (reviewMode) {
              setFeedback(event.target.value);
            } else {
              setDraft(event.target.value);
              onChange({ topic: event.target.value });
            }
          }}
          onKeyDown={(event) => {
            // 中文输入法选词时也会触发 Enter，不能因此发出去
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing &&
              event.nativeEvent.keyCode !== 229
            ) {
              event.preventDefault();
              submit();
            }
          }}
        />

        {running ? (
          <button
            className="command-submit"
            type="button"
            aria-label="停止创作"
            title="停止创作"
            onClick={onStop}
          >
            <Square size={13} fill="currentColor" />
          </button>
        ) : (
          <>
            <button
              type="button"
              className="command-submit-pill"
              aria-label="聊选题：先和策划 AI 对焦方案"
              title="聊选题（回车）"
              onClick={() => void talk()}
              disabled={thinking}
            >
              <MessageSquare size={14} />
              <span>聊选题</span>
            </button>
            <button
              className="command-submit"
              type="button"
              aria-label={reviewMode ? '发送批注并打回重写' : '直接启动 4-Agent'}
              title={reviewMode ? '打回重写' : '跳过对话，用默认参数直接启动 4-Agent'}
              onClick={reviewMode ? submit : startDirect}
            >
              {reviewMode ? <CornerDownLeft size={18} /> : <ArrowUp size={20} />}
            </button>
          </>
        )}
      </div>
    </form>
  );
}
