/**
 * `POST /api/studio/run` 的 SSE 客户端。
 *
 * 为什么不用 `EventSource`：它只支持 GET，而本接口是 POST + JSON body。
 * 所以这里用 `fetch` 拿 `ReadableStream`，自己按 SSE 规范切帧。
 *
 * 两个容易写错的地方，这里都处理了：
 * 1. **跨 chunk 的半帧**：一个事件可能被 TCP 切成两半，`decoder.decode(value, {stream:true})`
 *    加一个 buffer，只处理以空行结尾的完整帧，剩下的留到下一次。
 * 2. **多行 data**：SSE 规范允许多条 `data:` 行，拼接时用 `\n` 连接；后端目前的
 *    载荷是单行 JSON，但按规范处理，将来换格式不会静默丢内容。
 *
 * 历史保留：`drafts` / `audits` 只追加不覆盖，右栏的「第 1 稿 vs 修订终稿」
 * 对比全靠这两个数组。
 */

import { useCallback, useMemo, useRef, useState } from "react";

import type {
  AgentName,
  AgentStatus,
  AssetReadyPayload,
  AuditReportPayload,
  DonePayload,
  DraftUpdatePayload,
  ErrorPayload,
  FeedItem,
  HumanGatePayload,
  MessageKind,
  RunOptions,
  SessionStartPayload,
  ScenarioKind,
  StudioEvent,
  StudioSettings,
  ToolCallPayload,
  WorkerAgent,
} from "@/types/studio";

export type TopologyStatus = Record<WorkerAgent, AgentStatus>;

const IDLE_TOPOLOGY: TopologyStatus = {
  planner: "idle",
  writer: "idle",
  reviewer: "idle",
  producer: "idle",
};

export interface StreamState {
  running: boolean;
  sessionId: string | null;
  sessionStart: SessionStartPayload | null;
  /** 只增不减：第 1 轮初稿永远保留，用于与终稿对比。 */
  drafts: DraftUpdatePayload[];
  audits: AuditReportPayload[];
  feed: FeedItem[];
  topology: TopologyStatus;
  /** 最近一次打回；用来驱动红色回流动画，收到下一轮 draft 后不清空（历史留痕）。 */
  revision: { round: number; reason: string; at: number } | null;
  assets: AssetReadyPayload | null;
  gate: HumanGatePayload | null;
  done: DonePayload | null;
  error: ErrorPayload | null;
  /** 后端返回 llm_not_configured 时置 true：App 据此自动弹出设置弹窗。 */
  needsLlmKey: boolean;
}

const INITIAL_STATE: StreamState = {
  running: false,
  sessionId: null,
  sessionStart: null,
  drafts: [],
  audits: [],
  feed: [],
  topology: { ...IDLE_TOPOLOGY },
  revision: null,
  assets: null,
  gate: null,
  done: null,
  error: null,
  needsLlmKey: false,
};

// 历史恢复后还可继续追加，编号不能随刷新从头计数。
const nextId = () => crypto.randomUUID();

/** 把一条流式增量并进上一条同 agent 同 kind 的消息，避免刷成上百个气泡。 */
function appendMessage(
  feed: FeedItem[],
  agent: AgentName,
  kind: MessageKind,
  text: string,
  round: number,
  at: string,
  streaming: boolean,
): FeedItem[] {
  const last = feed[feed.length - 1];
  if (
    streaming &&
    last &&
    last.type === "message" &&
    last.agent === agent &&
    last.kind === kind &&
    last.round === round
  ) {
    const merged: FeedItem = { ...last, text: last.text + text };
    return [...feed.slice(0, -1), merged];
  }
  return [...feed, { id: nextId(), type: "message", at, agent, kind, text, round }];
}

/** 按 SSE 规范切帧；返回完整事件与尚未收尾的残留。 */
function parseFrames(buffer: string): { frames: { event: string; data: string }[]; rest: string } {
  const frames: { event: string; data: string }[] = [];
  // 事件之间以空行分隔，兼容 \r\n
  const normalized = buffer.replace(/\r\n/g, "\n");
  const parts = normalized.split("\n\n");
  const rest = parts.pop() ?? "";

  for (const block of parts) {
    if (!block.trim()) continue;
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        // 规范：冒号后若有一个空格要去掉，其余原样保留
        dataLines.push(line.slice(5).replace(/^ /, ""));
      }
      // 以 ":" 开头的是注释（keep-alive），忽略
    }
    if (dataLines.length) frames.push({ event: eventName, data: dataLines.join("\n") });
  }
  return { frames, rest };
}

export function useStudioStream(settings: StudioSettings) {
  const [state, setState] = useState<StreamState>(INITIAL_STATE);
  const abortRef = useRef<AbortController | null>(null);

  const baseUrl = useMemo(() => settings.apiBaseUrl.replace(/\/+$/, ""), [settings.apiBaseUrl]);

  const apply = useCallback((evt: StudioEvent, type: string) => {
    setState((prev) => {
      const { payload } = evt;
      const round = evt.round ?? 0;

      switch (type) {
        case "session_start": {
          const p = payload as unknown as SessionStartPayload;
          return {
            ...prev,
            sessionId: p.session_id,
            sessionStart: p,
            // start() 已清空上一场；revise() 的同号 session_start 必须保留所有版本。
            gate: null,
            done: null,
            error: null,
            needsLlmKey: false,
          };
        }
        case "agent_status": {
          const p = payload as unknown as { agent: AgentName; status: AgentStatus };
          if (!(p.agent in IDLE_TOPOLOGY)) return prev;
          return {
            ...prev,
            topology: { ...prev.topology, [p.agent as WorkerAgent]: p.status },
          };
        }
        case "agent_message": {
          const p = payload as unknown as {
            agent: AgentName;
            message: string;
            streaming: boolean;
            kind: MessageKind;
          };
          return {
            ...prev,
            feed: appendMessage(prev.feed, p.agent, p.kind, p.message, round, evt.timestamp, p.streaming),
          };
        }
        case "tool_call": {
          const p = payload as unknown as ToolCallPayload;
          return {
            ...prev,
            feed: [
              ...prev.feed,
              { id: nextId(), type: "tool", at: evt.timestamp, agent: evt.agent, payload: p, round },
            ],
          };
        }
        case "draft_update": {
          const p = payload as unknown as DraftUpdatePayload;
          // 就地更新同轮终稿（成品阶段插入正文插图走这条）：
          // 替换那一稿、保留 assets、不追加新卡片，否则会出现两个 round 相同的「假轮次」。
          if (p.in_place) {
            return {
              ...prev,
              drafts: prev.drafts.map((d) => (d.round === p.round ? { ...d, ...p } : d)),
            };
          }
          // 只追加：第 1 稿必须留着给右栏做对比
          return {
            ...prev,
            drafts: [...prev.drafts, p],
            assets: null,
            gate: null,
            feed: [
              ...prev.feed,
              { id: nextId(), type: "draft", at: evt.timestamp, agent: "writer", payload: p, round },
            ],
          };
        }
        case "audit_report": {
          const p = payload as unknown as AuditReportPayload;
          return {
            ...prev,
            audits: [...prev.audits, p],
            feed: [
              ...prev.feed,
              { id: nextId(), type: "audit", at: evt.timestamp, agent: "reviewer", payload: p, round },
            ],
          };
        }
        case "revision_trigger": {
          const p = payload as unknown as { round: number; reason: string; from_agent?: "reviewer" | "opc" };
          return {
            ...prev,
            revision: { round: p.round, reason: p.reason, at: Date.now() },
            feed: [
              ...prev.feed,
              {
                id: nextId(),
                type: "revision",
                at: evt.timestamp,
                // 打回方可能是红军，也可能是人类总编
                agent: p.from_agent === "opc" ? "opc" : "reviewer",
                payload: payload as never,
                round,
              },
            ],
          };
        }
        case "asset_ready":
          return { ...prev, assets: payload as unknown as AssetReadyPayload };
        case "human_gate":
          return { ...prev, gate: payload as unknown as HumanGatePayload };
        case "error": {
          const p = payload as unknown as ErrorPayload;
          return { ...prev, error: p, needsLlmKey: prev.needsLlmKey || p.code === "llm_not_configured" };
        }
        case "done":
          return { ...prev, done: payload as unknown as DonePayload };
        default:
          return prev;
      }
    });
  }, []);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setState((prev) => ({ ...prev, running: false }));
  }, []);

  /** 把一次请求体发给某个 SSE 端点，并把所有帧喂给 apply。 */
  const streamRequest = useCallback(
    async (path: string, body: unknown, { resetFirst }: { resetFirst: boolean }) => {
      // 上一次还在跑就先停，避免两个流同时往一个状态里写
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setState((prev) =>
        resetFirst ? { ...INITIAL_STATE, running: true } : { ...prev, running: true, error: null, needsLlmKey: false },
      );

      try {
        const res = await fetch(`${baseUrl}${path}`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          body: JSON.stringify(body),
          signal: controller.signal,
        });

        if (controller.signal.aborted) return;
        if (!res.ok || !res.body) {
          // 422 之类会返回 JSON 错误体，尽量把 detail 读出来给用户
          let detail = `HTTP ${res.status}`;
          try {
            const j = (await res.json()) as { detail?: unknown };
            if (j?.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
          } catch {
            /* 忽略：body 不是 JSON 就用状态码 */
          }
          if (controller.signal.aborted) return;
          setState((prev) => ({
            ...prev,
            running: false,
            error: { message: detail, code: "http_error", hint: "检查后端服务地址与请求参数。" },
          }));
          return;
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        // eslint-disable-next-line no-constant-condition
        while (true) {
          const { done, value } = await reader.read();
          if (controller.signal.aborted) return;
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const { frames, rest } = parseFrames(buffer);
          buffer = rest;
          for (const frame of frames) {
            try {
              const evt = JSON.parse(frame.data) as StudioEvent;
              apply(evt, frame.event);
            } catch {
              // 单帧解析失败不应中断整条流；跳过它继续读
              console.warn("无法解析的 SSE 帧", frame.event, frame.data.slice(0, 120));
            }
          }
        }
        // 流结束后收尾一次：处理末尾没有空行结尾的残余帧
        buffer += decoder.decode();
        const tail = parseFrames(`${buffer}\n\n`);
        for (const frame of tail.frames) {
          try {
            apply(JSON.parse(frame.data) as StudioEvent, frame.event);
          } catch {
            /* 同上 */
          }
        }
      } catch (err) {
        if (controller.signal.aborted || (err as Error).name === "AbortError") {
          // 用户主动停止：不算错误，状态里保留已收到的内容。
          // 但只有在"我仍然是当前流"时才改 running —— 否则旧流的收尾会把
          // 新启动的那一流误标成已停止（用户点了停止又立刻重开会看到）。
          if (abortRef.current === controller) {
            abortRef.current = null;
            setState((prev) => ({ ...prev, running: false }));
          }
          return;
        }
        setState((prev) => ({
          ...prev,
          running: false,
          error: {
            message: (err as Error).message || "连接失败",
            code: "network_error",
            hint: "后端是否在运行？检查设置里的服务地址，或浏览器控制台的网络错误。",
          },
        }));
        return;
      } finally {
        // 同理：只有当前流才有资格收尾并清空引用
        if (abortRef.current === controller) {
          abortRef.current = null;
          setState((prev) => ({ ...prev, running: false }));
        }
      }
    },
    [apply, baseUrl],
  );

  const start = useCallback(
    async (options: RunOptions) => {
      await streamRequest(
        "/api/studio/run",
        {
          topic: options.topic,
          platform: options.platform,
          tone: options.tone,
          max_review_rounds: options.maxReviewRounds,
          // 选题会的产出：场景决定检索侧重与写作结构，附件是 agent 层的一手素材
          scenario: options.scenario,
          brief_context: options.briefContext,
          attachment_ids: options.attachmentIds,
          settings: {
            llm_base_url: settings.llm_base_url,
            llm_api_key: settings.llm_api_key,
            llm_model: settings.llm_model,
            enable_web_search: settings.enable_web_search,
            enable_tts: settings.enable_tts,
            search_provider: settings.search_provider,
            search_api_key: settings.search_api_key,
            search_domains: settings.search_domains,
            image_api_url: settings.image_api_url,
            image_api_key: settings.image_api_key,
            image_api_model: settings.image_api_model,
            image_scope: settings.image_scope,
          },
        },
        { resetFirst: true },
      );
    },
    [settings, streamRequest],
  );

  /**
   * 人类总编带着批注把当前稿打回主笔。
   *
   * 不清空既有状态：这一轮要接着当前时间线往下演（初稿、审校记录、产物）。
   * 后端会把回传的正文当作「上一版」基线，所以这里必须一并带上分镜。
   */
  const revise = useCallback(
    async (options: {
      topic: string;
      platform: string;
      tone: string;
      maxReviewRounds: number;
      editorFeedback: string;
      scenario: ScenarioKind;
      briefContext: string;
      attachmentIds: string[];
    }) => {
      const draft = state.drafts[state.drafts.length - 1];
      if (!draft) return;
      await streamRequest(
        "/api/studio/revise",
        {
          session_id: state.sessionId ?? "",
          topic: options.topic,
          platform: options.platform,
          tone: options.tone,
          current_round: draft.round,
          article_markdown: draft.article_markdown,
          title: draft.title,
          video_script: draft.video_script,
          editor_feedback: options.editorFeedback,
          // 打回重写沿用原会话的场景与附件：改这一版的依据不能中途丢掉
          scenario: options.scenario,
          brief_context: options.briefContext,
          attachment_ids: options.attachmentIds,
          settings: {
            llm_base_url: settings.llm_base_url,
            llm_api_key: settings.llm_api_key,
            llm_model: settings.llm_model,
            enable_web_search: settings.enable_web_search,
            enable_tts: settings.enable_tts,
            search_provider: settings.search_provider,
            search_api_key: settings.search_api_key,
            search_domains: settings.search_domains,
            image_api_url: settings.image_api_url,
            image_api_key: settings.image_api_key,
            image_api_model: settings.image_api_model,
            image_scope: settings.image_scope,
          },
        },
        { resetFirst: false },
      );
    },
    [settings, state.drafts, state.sessionId, streamRequest],
  );

  const reset = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setState(INITIAL_STATE);
  }, []);

  /** 切换历史记录只恢复数据，不恢复网络请求。 */
  const restore = useCallback((snapshot: StreamState) => {
    abortRef.current?.abort();
    abortRef.current = null;
    setState({ ...snapshot, running: false, needsLlmKey: false });
  }, []);

  const editDraft = useCallback((round: number, patch: Partial<DraftUpdatePayload>) => {
    setState(prev => {
      if (prev.running || prev.drafts.at(-1)?.round !== round) return prev;
      return { ...prev, drafts: prev.drafts.map(d => d.round === round ? { ...d, ...patch } : d) };
    });
  }, []);

  /** 请求返回时核对会话和轮次；避免切换稿件后覆盖另一场的音频。 */
  const updateAudio = useCallback((id: string, round: number, url: string, voice: string) => {
    setState(prev => {
      if (prev.sessionId !== id || prev.running || prev.drafts.at(-1)?.round !== round) return prev;
      const assets = prev.assets ?? { cover_image_url: '', audio_url: '', storyboard_images: [], audio_duration_hint: '', provider_notes: [], image_configured: false };
      return { ...prev, assets: { ...assets, audio_url: url, audiovisual_meta: assets.audiovisual_meta && { ...assets.audiovisual_meta, voice } } };
    });
  }, []);

  return { ...state, snapshot: state, start, stop, revise, reset, restore, editDraft, updateAudio };
}

export type StudioStream = ReturnType<typeof useStudioStream>;
