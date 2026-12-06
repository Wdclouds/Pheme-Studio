"""选题会：与总编自然对话，识别场景并产出可拍板的拟定方案。

这一层只负责「谈」，不产出稿件。它交付两样东西，都要喂给下游：
``reply``（给人看的自然语言）与 ``proposal``（给 4-Agent 引擎看的结构化共识）。
下游 ``planner`` / ``writer`` / ``reviewer`` 都靠 ``proposal`` 里的场景与切入点
决定检索侧重、写作结构与审校口径 —— 这就是「命令岛不单枪匹马」的实现方式。

场景由模型判定而不是关键词匹配：同一句话「AI 芯片出口管制」既可能是
定题深挖，也可能是国际时事，取决于总编写的方向，只有读上下文才分得准。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from config import Settings
from schemas import (
    SCENARIO_LABELS,
    ChatMessage,
    IdeateRequest,
    IdeateResponse,
    RunOptionsHint,
    ScenarioKind,
    ToolResult,
    TopicProposal,
)
from tools.llm_client import LLMClient, LLMError, LLMNotConfigured, resolve_llm
from tools.search import web_search
from tools.uploads import load_texts

logger = logging.getLogger("pheme.ideation")

# 附件进对话的额度。选题会只需要「这份文档讲什么」，不需要全文；
# 留够空间给多轮对话历史。
ATTACHMENT_CHARS_IN_CHAT = 12000

_IDEATE_SYSTEM = """你是融媒体中心的总编办策划 AI。你正在和一个人总编开会，帮他把一团模糊的想法变成可以立刻开工的选题。

对话原则：
- 说人话，像同事讨论，不要公文腔，不要列「一、二、三」这种汇报体；
- 每次回复控制在 2-4 句，先给判断再给建议，必要时提一个具体的问题推进；
- 如果总编已经说清了方向，就直接给方案，不要为了多聊几轮而反复追问；
- 你读到的附件是真实素材，可以引用其中的具体数字与结论，但**不要编造附件里没有的事实**；
- 不要输出 JSON 以外的任何解释文字（回复正文放在 reply 字段里）。

你要同时判断这次采编属于哪种场景：
- fixed（定题深挖）：题目已经明确，要做深做透，重政策依据、数据核实、逻辑链
- viral（探索火文）：要找老百姓关心、愿意转发的切口，重共鸣、具体场景、痛点
- international（国际时事）：涉及境外事件、国际比较或涉外表态，重多方立场、事实时间线、中国视角

如果开启联网且话题涉及时效性内容（近期事件、最新政策、国际动态），你会看到检索结果，请把它当作背景，不要逐条复述。

输出 JSON：
{
  "reply": "给总编的回复，2-4 句自然口语",
  "scenario": "fixed | viral | international",
  "needs_search": true/false（这个话题是否需要外部最新信息）,
  "proposal": {
    "topic": "拟定选题，一句话，可直接开工；还没定下来就留空串",
    "angle": "切入角度，说明这篇要回答什么、避开什么；还没定下来就留空串",
    "platform": "建议平台，从「微信公众号」「抖音短视频」「微信公众号 + 抖音短视频」「小红书」「新闻客户端」中选",
    "tone": "建议调性，从「权威深度」「权威深度兼顾通俗」「年轻网感」「温情叙事」「冷静克制」中选",
    "max_review_rounds": 1-3 的整数
  }
}
只输出 JSON。"""


@dataclass
class _ProposalDraft:
    """模型返回的方案原始字段，尚未收敛成 :class:`TopicProposal`。"""

    topic: str = ""
    angle: str = ""
    platform: str = ""
    tone: str = ""
    max_review_rounds: int = 2
    scenario: ScenarioKind = "fixed"

    @classmethod
    def from_dict(cls, data: object, fallback_scenario: ScenarioKind) -> "_ProposalDraft":
        """宽容解析：模型可能把字段拼错、给 null 或缺字段。"""
        if not isinstance(data, dict):
            return cls(scenario=fallback_scenario)
        return cls(
            topic=_as_text(data.get("topic")),
            angle=_as_text(data.get("angle")),
            platform=_as_text(data.get("platform")),
            tone=_as_text(data.get("tone")),
            max_review_rounds=_as_rounds(data.get("max_review_rounds")),
            scenario=_as_scenario(data.get("scenario"), fallback_scenario),
        )


def _as_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_rounds(value: object) -> int:
    """轮次收敛到 1-3；模型常给字符串或超范围值。"""
    try:
        number = int(float(str(value)))
    except (TypeError, ValueError):
        return 2
    return max(1, min(3, number))


def _as_scenario(value: object, fallback: ScenarioKind) -> ScenarioKind:
    if value in SCENARIO_LABELS:
        return value  # type: ignore[return-value]
    return fallback


@dataclass
class _ChatPlan:
    """一次 ideate 调用的中间产物。"""

    attachment_text: str = ""
    attachment_names: list[str] = field(default_factory=list)
    sources: list[ToolResult] = field(default_factory=list)
    search_note: str = ""


def _format_attachments(text: str) -> str:
    if not text:
        return "（本轮没有上传参考文档）"
    return text


def _format_history(messages: list[ChatMessage]) -> list[dict[str, str]]:
    """把前端传来的全量历史转成 OpenAI 消息格式。

    只保留最后 10 轮：再长的对话对「定题」已经没有增量信息，反而挤占附件额度。
    """
    recent = messages[-10:]
    return [
        {"role": "system" if m.role == "assistant" else "user", "content": m.content}
        for m in recent
    ]


def _hint_text(hint: RunOptionsHint | None) -> str:
    """把「人类已经手动定了的参数」写进提示词，避免 AI 擅自改掉。"""
    if hint is None:
        return "（总编尚未手动指定平台与调性，请你推荐）"
    parts: list[str] = []
    if hint.topic:
        parts.append(f"选题方向：{hint.topic}")
    if hint.platform:
        parts.append(f"平台（已定，不要改）：{hint.platform}")
    if hint.tone:
        parts.append(f"调性（已定，不要改）：{hint.tone}")
    if hint.max_review_rounds:
        parts.append(f"审校轮次（已定，不要改）：{hint.max_review_rounds}")
    return "\n".join(parts) if parts else "（总编尚未手动指定平台与调性，请你推荐）"


async def run_ideate(request: IdeateRequest, env: Settings) -> IdeateResponse:
    """执行一轮选题会对话。

    Raises:
        LLMNotConfigured: 没有可用凭据。路由层据此返回 400 + ``llm_not_configured``。
        LLMError: 模型调用失败。
    """
    # resolve_llm 抛 LLMNotConfigured 是本函数的契约之一，路由层靠它返回 400
    resolved = resolve_llm(request.settings, env)
    client = LLMClient(resolved, env)

    attachment_text, names = load_texts(request.attachment_ids, max_chars_total=ATTACHMENT_CHARS_IN_CHAT)
    plan = _ChatPlan(attachment_text=attachment_text, attachment_names=names)

    # 先用一次轻量判断决定要不要检索：让模型自己说「这个话题需要最新信息吗」
    scenario_guess = _guess_scenario(request.messages, names)
    if request.settings.enable_web_search:
        await _maybe_search(client, request, plan, scenario_guess)

    user_block = _build_user_block(request, plan, scenario_guess)
    data = await client.complete_json(
        [{"role": "system", "content": _IDEATE_SYSTEM}, {"role": "user", "content": user_block}],
        temperature=0.6,
        max_tokens=4096,
    )

    reply = _as_text(data.get("reply")) or "我还没想清楚，你能再说说这篇想解决什么吗？"
    scenario = _as_scenario(data.get("scenario"), scenario_guess)
    draft = _ProposalDraft.from_dict(data.get("proposal"), scenario)
    # 模型偶尔会在 proposal 里漏掉 scenario，以顶层为准
    draft.scenario = scenario

    proposal = _finalize_proposal(draft, request.base_options)
    return IdeateResponse(
        reply=reply,
        search_used=bool(plan.sources),
        sources=plan.sources,
        proposal=proposal,
        attachment_names=names,
    )


def _guess_scenario(messages: list[ChatMessage], names: list[str]) -> ScenarioKind:
    """检索前的粗判，只决定「这次要不要联网找时效信息」。

    真正的场景结论仍由模型在回复里给出 —— 这里宁可猜偏一点也不能不做检索：
    国际时事/热点如果不查最新动态，模型只能凭训练数据说话，很可能过时。
    """
    text = " ".join(m.content for m in messages) + " " + " ".join(names)
    international_hits = ("国际", "境外", "外媒", "出口管制", "制裁", "外交", "联合国", "美国", "欧盟", "日本", "俄")
    viral_hits = ("火", "爆", "热点", "大家关心", "老百姓", "共鸣", "刷屏", "年轻人")
    if any(word in text for word in international_hits):
        return "international"
    if any(word in text for word in viral_hits):
        return "viral"
    return "fixed"


async def _maybe_search(
    client: LLMClient, request: IdeateRequest, plan: _ChatPlan, scenario: ScenarioKind
) -> None:
    """按场景决定检索什么。拿不到就安静地空着，并在提示词里如实说明。"""
    latest = request.messages[-1].content.strip()
    query = {
        "international": f"{latest} 各方回应 官方表态 国际报道",
        "viral": f"{latest} 热议 案例 争议",
        "fixed": f"{latest} 政策 数据 官方",
    }[scenario]

    try:
        found = await web_search(
            query,
            max_results=4,
            llm_base_url=client.config.base_url,
            llm_api_key=client.config.api_key,
            search_provider=request.settings.search_provider,
            search_api_key=request.settings.search_api_key,
            search_domains=request.settings.search_domains,
        )
    except Exception as exc:  # noqa: BLE001 - 检索失败不该让整轮对话失败
        logger.info("选题会检索失败：%s", type(exc).__name__)
        plan.search_note = "联网检索未取到结果，请按已有信息判断。"
        return

    plan.sources = list(found.results)
    plan.search_note = found.note


def _build_user_block(request: IdeateRequest, plan: _ChatPlan, scenario: ScenarioKind) -> str:
    """拼出本轮给模型看的完整上下文：附件 + 检索 + 已定参数 + 对话历史。"""
    history = _format_history(request.messages)
    transcript = "\n".join(
        f"{'总编' if m['role'] == 'user' else '策划 AI'}：{m['content']}" for m in history
    )
    source_block = (
        "\n".join(f"- {s.title}（{s.source}）：{s.snippet}" for s in plan.sources)
        if plan.sources
        else "（本轮没有外部信源）"
    )
    return (
        f"【参考文档】\n{_format_attachments(plan.attachment_text)}\n\n"
        f"【联网检索】\n{source_block}\n{plan.search_note}\n\n"
        f"【总编已指定的参数】\n{_hint_text(request.base_options)}\n\n"
        f"【当前场景初判】{SCENARIO_LABELS[scenario]}\n\n"
        f"【对话】\n{transcript}\n\n"
        "请给出回复与更新后的拟定方案。"
    )


def _finalize_proposal(draft: _ProposalDraft, hint: RunOptionsHint | None) -> TopicProposal:
    """收敛成前端可渲染的方案卡。

    人工指定过的平台/调性/轮次优先于模型建议 —— 用户点开参数面板改过的东西，
    不该被下一次对话悄悄改回去。
    """
    platform = (hint.platform if hint and hint.platform else draft.platform) or "微信公众号 + 抖音短视频"
    tone = (hint.tone if hint and hint.tone else draft.tone) or "权威深度兼顾通俗"
    rounds = (hint.max_review_rounds if hint and hint.max_review_rounds else draft.max_review_rounds)
    topic = draft.topic
    angle = draft.angle
    return TopicProposal(
        topic=topic,
        scenario=draft.scenario,
        scenario_label=SCENARIO_LABELS[draft.scenario],
        angle=angle,
        platform=platform,
        tone=tone,
        max_review_rounds=_as_rounds(rounds),
        # 题目和切入角都有内容才算「可以拍板」，否则前端按钮保持禁用
        ready_to_launch=bool(topic and angle),
    )


def not_configured_payload() -> dict[str, str]:
    """路由层返回 400 时的响应体。``code`` 与 SSE 的错误码保持一致。"""
    return {
        "code": "llm_not_configured",
        "detail": "未配置 LLM API Key。请先填写模型 Key，再开始选题会。",
    }


__all__ = ["run_ideate", "not_configured_payload", "LLMNotConfigured", "LLMError"]
