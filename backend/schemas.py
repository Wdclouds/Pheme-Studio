"""请求体、响应体与 10 类 SSE 事件的 Pydantic 模型。

SSE 统一信封（SPEC 3.2）：每条消息为::

    event: <event_type>
    data: {"timestamp": "...", "agent": "...", "round": 1, "payload": {...}}

本模块把「信封」与「payload」分开建模：:class:`SSEEvent` 负责信封与线上
序列化，各 ``*Payload`` 负责每种事件的业务字段。前端按 ``event`` 分流，
再读 ``payload``，两边的字段名严格一致。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from fastapi.sse import format_sse_event
from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# 请求体
# ---------------------------------------------------------------------------

# 采编场景。选题会由模型判定，之后一路透传到 planner / writer / reviewer：
# - fixed：有一个明确的题目要做深，重政策依据与数据核实
# - viral：找老百姓关心、愿意转发的切口，重共鸣与案例
# - international：涉及境外事件或国际比较，重多方立场与外事口径
ScenarioKind = Literal["fixed", "viral", "international"]

SCENARIO_LABELS: dict[str, str] = {
    "fixed": "定题深挖",
    "viral": "探索火文",
    "international": "国际时事",
}


class LLMSettings(BaseModel):
    """前端设置弹窗透传的 BYOK 配置。

    所有字段都可缺省：缺省时不覆盖 ``.env`` 回退值。两者都没有 LLM Key 时
    后端不会伪造内容，而是通过 SSE 返回 ``llm_not_configured`` 让用户去配置。
    """

    model_config = ConfigDict(extra="ignore")

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    enable_web_search: bool = True
    enable_tts: bool = True

    # 联网信息源：与文本模型解耦。auto 时按可用性自动挑一个。
    search_provider: Literal["auto", "deepseek", "bocha", "tavily", "ddgs"] = "auto"
    search_api_key: str = ""
    # 逗号分隔的优先域名，如 "gov.cn, people.com.cn"；空表示全网不限
    search_domains: str = ""

    image_api_url: str = ""
    image_api_key: str = ""
    image_api_model: str = ""
    # cover_only 只出封面图；all_scenes 额外为每个分镜出图，成本更高
    image_scope: Literal["cover_only", "all_scenes"] = "cover_only"

    def masked(self) -> dict[str, Any]:
        """可安全写进日志/事件流的摘要：密钥只暴露长度。"""
        return {
            "llm_base_url": self.llm_base_url or "(env fallback)",
            "llm_model": self.llm_model or "(env fallback)",
            "llm_api_key": f"***{len(self.llm_api_key)}" if self.llm_api_key else "",
            "enable_web_search": self.enable_web_search,
            "enable_tts": self.enable_tts,
            # 检索 Key 同样只暴露长度；域名偏好不含敏感信息，原样记录便于排查
            "search_provider": self.search_provider,
            "search_api_key": f"***{len(self.search_api_key)}" if self.search_api_key else "",
            "search_domains": self.search_domains,
            "image_api_url": self.image_api_url,
            "image_scope": self.image_scope,
        }


class StudioRequest(BaseModel):
    """``POST /api/studio/run`` 的请求体。"""

    model_config = ConfigDict(extra="ignore")

    topic: str = Field(..., min_length=2, max_length=200, description="选题指令")
    platform: str = Field("微信公众号", max_length=80, description="发布平台")
    tone: str = Field("权威深度兼顾通俗", max_length=80, description="语气与调性")
    max_review_rounds: int = Field(2, ge=1, le=5, description="红蓝对抗最多打回轮数")

    # 选题会（Phase 7）产出的上下文。三项都有默认值，旧客户端不传也能跑。
    scenario: ScenarioKind = Field("fixed", description="采编场景：定题深挖 / 探索火文 / 国际时事")
    brief_context: str = Field("", max_length=4000, description="选题会达成的切入角与人类偏好")
    attachment_ids: list[str] = Field(default_factory=list, description="参考文档 ID，正文由后端读取")

    # 没有 demo 开关：永远走真实模型链路，未配置 Key 时由 SSE 的
    # llm_not_configured 事件明确告知，绝不返回写死的演示稿。
    settings: LLMSettings = Field(default_factory=LLMSettings)

    @field_validator("topic", "platform", "tone")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("topic")
    @classmethod
    def _topic_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("topic 不能为空")
        return value


# ---------------------------------------------------------------------------
# SSE 事件信封
# ---------------------------------------------------------------------------


class EventType(str, Enum):
    """SPEC 3.2 规定的 10 类事件。"""

    SESSION_START = "session_start"
    AGENT_STATUS = "agent_status"
    TOOL_CALL = "tool_call"
    AGENT_MESSAGE = "agent_message"
    DRAFT_UPDATE = "draft_update"
    AUDIT_REPORT = "audit_report"
    REVISION_TRIGGER = "revision_trigger"
    ASSET_READY = "asset_ready"
    HUMAN_GATE = "human_gate"
    ERROR = "error"
    DONE = "done"


AgentName = Literal["planner", "writer", "reviewer", "producer", "opc", "system"]
AgentStatus = Literal["idle", "running", "done", "rejected", "revising"]
ToolName = Literal["web_search", "compliance_lexicon", "tts", "image_gen"]


def _utc_now_iso() -> str:
    """带时区的 ISO8601 时间戳，前端 ``new Date()`` 可直接解析。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class SSEEvent(BaseModel):
    """一条 SSE 消息。``payload`` 用 ``Any`` 承载，序列化时按事件类型展开。"""

    model_config = ConfigDict(use_enum_values=True)

    event: EventType
    timestamp: str = Field(default_factory=_utc_now_iso)
    agent: AgentName = "system"
    round: int = Field(0, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_sse(self) -> str:
        """序列化成 ``event: x\\ndata: {...}\\n\\n``。

        分帧交给 FastAPI 自带的 :func:`fastapi.sse.format_sse_event`：它按 SSE 规范
        处理多行 data 与 ``\\r`` 等边界，手写一份迟早在这两个细节上出错。
        ``ensure_ascii=False`` 保留中文，前端 ``JSON.parse`` 无需额外解码。
        """
        body = {
            "timestamp": self.timestamp,
            "agent": self.agent,
            "round": self.round,
            "payload": self.payload,
        }
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        # model_config 里的 use_enum_values 会把 event 在校验后转成 str，
        # 所以这里两种形态都要接受。
        event_name = self.event.value if isinstance(self.event, EventType) else str(self.event)
        return format_sse_event(data_str=data, event=event_name).decode("utf-8")


def make_event(
    event: EventType,
    agent: AgentName,
    round_number: int,
    payload: BaseModel | dict[str, Any],
) -> SSEEvent:
    """构造事件并把 payload 模型转成 dict。"""
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return SSEEvent(event=event, agent=agent, round=round_number, payload=data)


# ---------------------------------------------------------------------------
# 各事件 payload
# ---------------------------------------------------------------------------


class SessionStartPayload(BaseModel):
    session_id: str
    topic: str
    platform: str
    tone: str
    max_review_rounds: int
    settings: dict[str, Any]
    version: str = "0.1.0"
    # 选题会打通后新增：前端 3 泳道追踪条与历史记录靠这两项还原「这场是怎么定下来的」
    scenario: ScenarioKind = "fixed"
    scenario_label: str = SCENARIO_LABELS["fixed"]
    attachment_names: list[str] = Field(default_factory=list)


class AgentStatusPayload(BaseModel):
    agent: AgentName
    status: AgentStatus
    message: str = ""


class ToolResult(BaseModel):
    title: str
    url: str = ""
    snippet: str = ""
    source: str = ""


class ToolCallPayload(BaseModel):
    tool: ToolName
    query: str = ""
    results: list[ToolResult] = Field(default_factory=list)
    note: str = ""


class AgentMessagePayload(BaseModel):
    """协作流里的一句话。``streaming`` 为真表示这是逐字增量。"""

    agent: AgentName
    message: str
    streaming: bool = False
    # 前端可据此决定气泡样式：thinking / statement / warning / praise
    kind: Literal["thinking", "statement", "warning", "praise", "system"] = "statement"


class VideoScene(BaseModel):
    scene: int
    visual: str
    narration: str
    duration: str


class DraftUpdatePayload(BaseModel):
    round: int
    title: str = ""
    article_markdown: str
    video_script: list[VideoScene] = Field(default_factory=list)
    word_count: int = 0
    is_revision: bool = False
    revision_notes: list[str] = Field(default_factory=list)


class AuditIssue(BaseModel):
    severity: Literal["high", "medium", "low"]
    category: str
    quote: str
    reason: str
    suggestion: str


class AuditReportPayload(BaseModel):
    round: int
    passed: bool
    score: int = Field(..., ge=0, le=100)
    issues: list[AuditIssue] = Field(default_factory=list)
    summary: str = ""
    # 规则词库与 LLM 各自的分数，便于前端展示「双审」
    rule_score: int | None = None
    llm_score: int | None = None
    source_check: dict[str, Any] = Field(default_factory=dict)


class RevisionTriggerPayload(BaseModel):
    # reviewer = 红军自动打回；opc = 人类总编手动打回（POST /api/studio/revise）
    from_agent: Literal["reviewer", "opc"] = "reviewer"
    to_agent: Literal["writer"] = "writer"
    round: int
    reason: str
    issues: list[AuditIssue] = Field(default_factory=list)


class StoryboardImage(BaseModel):
    scene: int
    prompt: str
    image_url: str
    alt: str = ""


class AssetReadyPayload(BaseModel):
    cover_image_url: str
    audio_url: str
    storyboard_images: list[StoryboardImage] = Field(default_factory=list)
    audio_duration_hint: str = ""
    provider_notes: list[str] = Field(default_factory=list)
    # 是否配置了生图 Key。false 时 cover/storyboard 的 image_url 为空字符串，
    # 前端据此显示「去设置里配置生图接口」，而不是展示一张假的配图。
    image_configured: bool = False


class HumanGatePayload(BaseModel):
    session_id: str
    message: str
    approved: bool = False


class ErrorPayload(BaseModel):
    message: str
    code: str = "internal_error"
    hint: str = ""


class DonePayload(BaseModel):
    session_id: str
    status: Literal["completed", "failed", "awaiting_human"] = "completed"
    rounds: int = 0
    final_score: int | None = None
    summary: str = ""


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


class ExportRequest(BaseModel):
    """``POST /api/studio/export``：接收成品并返回可下载内容。"""

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    title: str = "未命名稿件"
    format: Literal["markdown", "html", "json"] = "markdown"
    article_markdown: str = ""
    video_script: list[VideoScene] = Field(default_factory=list)
    audit_report: AuditReportPayload | None = None
    assets: AssetReadyPayload | None = None


class ExportResponse(BaseModel):
    """返回内容而非流：Tauri WebView 里 ``<a download>`` 行为不一致，
    前端统一用 Blob 落盘。"""

    filename: str
    mime_type: str
    content: str
    byte_size: int


# ---------------------------------------------------------------------------
# 人类总编手动打回（POST /api/studio/revise）
# ---------------------------------------------------------------------------


class RevisionRequest(BaseModel):
    """人类总编在一次审校之后，带着自己的批注把稿子打回主笔。

    正文与分镜必须随请求带上：后端不持久化会话（单机工具，重启即丢），
    所以「重写哪一版」只能由前端把当前版本回传。
    """

    model_config = ConfigDict(extra="ignore")

    session_id: str = ""
    topic: str = Field(..., min_length=2, max_length=200)
    platform: str = Field("微信公众号", max_length=80)
    tone: str = Field("权威深度兼顾通俗", max_length=80)
    current_round: int = Field(1, ge=1, le=20)
    article_markdown: str = Field(..., min_length=10)
    title: str = ""
    video_script: list[VideoScene] = Field(default_factory=list)
    editor_feedback: str = Field(..., min_length=2, max_length=2000, description="总编批注")
    # 打回重写要沿用原会话的采编场景与参考文档：改这一版的依据不能中途丢掉
    scenario: ScenarioKind = "fixed"
    brief_context: str = Field("", max_length=4000)
    attachment_ids: list[str] = Field(default_factory=list)
    settings: LLMSettings = Field(default_factory=LLMSettings)

    @field_validator("editor_feedback", "topic", "article_markdown")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("字段不能为空白")
        return cleaned


# ---------------------------------------------------------------------------
# 配音（GET /api/tts/voices, POST /api/studio/tts）
# ---------------------------------------------------------------------------


class VoiceOption(BaseModel):
    """一个可选播音音色。``id`` 即传给 edge-tts 的 voice 名。"""

    id: str
    name: str
    gender: str
    style: str
    best_for: str


class TTSRequest(BaseModel):
    """改词或换音色后重新合成一段口播。"""

    model_config = ConfigDict(extra="ignore")

    text: str = Field(..., min_length=1, max_length=2000)
    voice: str = ""
    session_id: str = ""

    @field_validator("text")
    @classmethod
    def _text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text 不能为空")
        return value


class TTSResponse(BaseModel):
    audio_url: str
    duration_seconds: float
    duration_hint: str
    voice: str
    provider: str
    note: str = ""


# ---------------------------------------------------------------------------
# 可配置合规词库（/api/lexicon）
# ---------------------------------------------------------------------------


class LexiconRule(BaseModel):
    """词库中的一条规则。内置词条只能被禁用，不能被删除或被改内容。"""

    id: str
    category: str
    severity: Literal["high", "medium", "low"]
    terms: list[str] = Field(default_factory=list)
    reason: str = ""
    suggestion: str = ""
    enabled: bool = True
    is_custom: bool = False


class LexiconStats(BaseModel):
    total: int
    enabled: int
    custom: int
    disabled: int
    by_category: dict[str, int] = Field(default_factory=dict)


class LexiconResponse(BaseModel):
    rules: list[LexiconRule]
    stats: LexiconStats


class LexiconCreateRequest(BaseModel):
    """新增自定义词条。``terms`` 至少一条；同一规则内多个词任一命中即算命中。"""

    model_config = ConfigDict(extra="ignore")

    category: str = Field(..., min_length=1, max_length=40)
    severity: Literal["high", "medium", "low"] = "medium"
    terms: list[str] = Field(..., min_length=1)
    reason: str = ""
    suggestion: str = ""

    @field_validator("terms")
    @classmethod
    def _clean_terms(cls, value: list[str]) -> list[str]:
        cleaned = [t.strip() for t in value if t and t.strip()]
        if not cleaned:
            raise ValueError("terms 至少需要一个非空词条")
        return cleaned


class LexiconPatchRequest(BaseModel):
    """开关启用状态；同时允许修改自定义词条的内容（内置词条仅可开关）。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool | None = None
    category: str | None = Field(None, max_length=40)
    severity: Literal["high", "medium", "low"] | None = None
    terms: list[str] | None = None
    reason: str | None = None
    suggestion: str | None = None

    @field_validator("terms")
    @classmethod
    def _clean_optional_terms(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [t.strip() for t in value if t and t.strip()]
        if not cleaned:
            raise ValueError("terms 至少需要一个非空词条")
        return cleaned


# ---------------------------------------------------------------------------
# 文档上传（POST /api/studio/upload）
# ---------------------------------------------------------------------------


class UploadResponse(BaseModel):
    """上传成功后回给前端的信息。全文留在磁盘，这里只给元数据与预览。"""

    doc_id: str
    filename: str
    char_count: int
    preview: str


# ---------------------------------------------------------------------------
# 选题会对话（POST /api/studio/ideate）
# ---------------------------------------------------------------------------


class ChatMessage(BaseModel):
    """选题会里的一轮对话。只区分用户与策划 AI，系统提示由后端拼。"""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("消息内容不能为空白")
        return cleaned


class TopicProposal(BaseModel):
    """策划 AI 实时维护的拟定方案。前端「拟定方案卡」直接渲染它。"""

    topic: str = ""
    scenario: ScenarioKind = "fixed"
    scenario_label: str = SCENARIO_LABELS["fixed"]
    angle: str = ""
    platform: str = "微信公众号 + 抖音短视频"
    tone: str = "权威深度兼顾通俗"
    max_review_rounds: int = Field(default=2, ge=1, le=5)
    # 只有题目与切入角都成立时才是 true，前端据此刻画「拍板」按钮的可用态
    ready_to_launch: bool = False


class RunOptionsHint(BaseModel):
    """人类已经手动指定过的参数；AI 应当尊重它们，而不是覆盖。"""

    model_config = ConfigDict(extra="ignore")

    topic: str = ""
    platform: str = ""
    tone: str = ""
    max_review_rounds: int | None = None


class IdeateRequest(BaseModel):
    """选题会的一次对话请求。``messages`` 是全量历史，后端不保存对话状态。"""

    model_config = ConfigDict(extra="ignore")

    messages: list[ChatMessage] = Field(..., min_length=1)
    attachment_ids: list[str] = Field(default_factory=list)
    base_options: RunOptionsHint | None = None
    settings: LLMSettings = Field(default_factory=LLMSettings)


class IdeateResponse(BaseModel):
    reply: str
    search_used: bool = False
    sources: list[ToolResult] = Field(default_factory=list)
    proposal: TopicProposal = Field(default_factory=lambda: TopicProposal())
    # 命中的附件文件名，前端用它核对「AI 真的读到了我传的东西」
    attachment_names: list[str] = Field(default_factory=list)


class ProbeModelsRequest(BaseModel):
    """探测上游 ``GET /models``。Key 只用于这一次请求，服务端不留存。"""

    model_config = ConfigDict(extra="ignore")

    base_url: str = ""
    api_key: str = ""
    # image 会把疑似生图模型排到列表前面，其余保持上游顺序
    kind: Literal["llm", "image"] = "llm"


class ProbeModelsResponse(BaseModel):
    """探测结果。

    ``ok=False`` 时 ``message`` 是给用户看的中文原因，前端直接展示，
    不需要再翻译一次。失败也返回 200，避免前端把「配置写错了」当成服务故障。
    """

    ok: bool
    latency_ms: int = 0
    total: int = 0
    models: list[str] = Field(default_factory=list)
    message: str = ""


class ProbeSearchRequest(BaseModel):
    """测试联网信息源。Key 只用于这一次请求，服务端不留存。"""

    model_config = ConfigDict(extra="ignore")

    search_provider: Literal["auto", "deepseek", "bocha", "tavily", "ddgs"] = "auto"
    search_api_key: str = ""
    search_domains: str = ""
    # auto 模式下判断能否复用 DeepSeek 的模型 Key
    llm_base_url: str = ""
    llm_api_key: str = ""
    query: str = "人工智能"


class ProbeSearchSample(BaseModel):
    """测试结果里展示的前几条标题，够用户判断「这个引擎给的东西对不对味」。"""

    title: str
    source: str = ""
    url: str = ""


class ProbeSearchResponse(BaseModel):
    """信息源测试结果。与 probe-models 一样，失败也是 200 + ``ok=False``。"""

    ok: bool
    provider: str = ""
    latency_ms: int = 0
    count: int = 0
    samples: list[ProbeSearchSample] = Field(default_factory=list)
    message: str = ""
