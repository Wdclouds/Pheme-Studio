"""① 选题策划 Agent。

职责：把 OPC 的一句选题变成可执行的大纲 —— 角度、受众、结构、必须核实的
数据点、信源清单。它**不写正文**，只交付写作约束，这样审校阶段才能拿
「计划里的信源」去核对「正文里的断言」。

只有一条链路：真实模型。模型不可用时退到一份**内容中性**的结构模板
（结构骨架 + 从选题派生的待核实项），不编造事实、不引用任何具体选题的样本。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from agents.base import AgentContext, full_message, status, stream_message
from schemas import SCENARIO_LABELS, EventType, SSEEvent, ToolResult
from tools.llm_client import LLMError
from tools.search import web_search

logger = logging.getLogger("pheme.planner")

_PLANNER_SYSTEM = """你是融媒体中心的资深选题策划。你的输出必须是一个 JSON 对象，字段如下：
{
  "angle": "差异化切入角度，一句话",
  "audience": "目标受众画像，一句话",
  "outline": ["一级标题1", "一级标题2", "一级标题3", "一级标题4"],
  "key_facts": ["必须核实的核心数据点1", "..."],
  "sources": [{"title": "信源标题", "url": "", "snippet": "该信源能支撑什么", "source": "机构或栏目名"}],
  "risks": ["报道风险1", "..."]
}
要求：outline 为 4-5 项；key_facts 3-5 项且都要标注需要什么口径；sources 3-5 条，
优先官方通报、主管部门公告、上市公司公告、权威智库报告；risks 聚焦合规与事实风险。
只输出 JSON，不要任何解释文字。"""


@dataclass
class Plan:
    """选题计划，Writer 与 Reviewer 都消费它。"""

    angle: str
    audience: str
    outline: list[str]
    key_facts: list[str]
    sources: list[ToolResult] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)

    def to_brief(self) -> str:
        """给 Writer 的提示词片段。"""
        outline = "\n".join(f"{i + 1}. {item}" for i, item in enumerate(self.outline))
        facts = "\n".join(f"- {item}" for item in self.key_facts)
        srcs = "\n".join(f"- {s.title}（{s.source}）：{s.snippet}" for s in self.sources)
        return (
            f"切入角度：{self.angle}\n"
            f"目标受众：{self.audience}\n"
            f"结构大纲：\n{outline}\n"
            f"必须核实的数据点：\n{facts}\n"
            f"可用信源：\n{srcs}\n"
            f"需规避的风险：{'；'.join(self.risks) if self.risks else '无'}"
        )


async def run_planner(ctx: AgentContext) -> AsyncIterator[SSEEvent]:
    """产出：agent_status -> 检索 -> 计划摘要。"""
    round_no = 0
    yield status(ctx, "planner", round_no, "running", "选题策划开始拆解选题与信源")

    # 选题会带来的附件是「第一手素材」，要在提示里说清它的地位：
    # 模型默认更信自己的记忆，不说清楚就会把文档里的真实数据当参考而忽略。
    if ctx.attachment_names:
        yield full_message(
            ctx,
            "planner",
            round_no,
            f"已载入 {len(ctx.attachment_names)} 份参考文档（{'、'.join(ctx.attachment_names)}），"
            "以其中的数据与结论为第一手依据，不另外编造。",
            kind="statement",
        )

    plan, events = await _plan_with_llm(ctx, round_no)
    for ev in events:
        yield ev

    # 信源卡片：真实联网检索。关了开关就明说，不拿任何样本充数。
    query = _search_query(ctx)
    if not ctx.request.settings.enable_web_search:
        sources: list[ToolResult] = list(plan.sources)
        search_note = "联网搜索已在设置中关闭，信源为策划阶段声明的待核实条目。"
    else:
        found = await web_search(
            query,
            max_results=4,
            llm_base_url=ctx.llm.config.base_url if ctx.llm else "",
            llm_api_key=ctx.llm.config.api_key if ctx.llm else "",
            # 信息源与文本模型解耦：用户可以在设置里单独指定引擎、Key 与优先域名
            search_provider=ctx.request.settings.search_provider,
            search_api_key=ctx.request.settings.search_api_key,
            search_domains=ctx.request.settings.search_domains,
        )
        # 检索拿到的真实结果优先；没有就用模型自己列的（它被要求标注为待核实）
        sources = found.results or list(plan.sources)
        search_note = found.note

    yield ctx.event(
        EventType.TOOL_CALL,
        "planner",
        round_no,
        {
            "tool": "web_search",
            "query": query,
            "results": [s.model_dump() for s in sources],
            "note": search_note,
        },
    )
    await ctx.pace(0.3)

    yield full_message(
        ctx,
        "planner",
        round_no,
        f"策划完成。切入角度：{plan.angle}。大纲 {len(plan.outline)} 节、待核实数据 {len(plan.key_facts)} 项、"
        f"信源 {len(plan.sources)} 条。移交主笔。",
        kind="statement",
    )
    ctx.state.plan = plan
    yield status(ctx, "planner", round_no, "done", "选题与信源清单已移交主笔")


def _plan_to_dict(plan: Plan) -> dict:
    return {
        "angle": plan.angle,
        "audience": plan.audience,
        "outline": plan.outline,
        "key_facts": plan.key_facts,
        "sources": [s.model_dump() for s in plan.sources],
        "risks": plan.risks,
    }


def plan_from_dict(data: dict) -> Plan:
    return Plan(
        angle=str(data.get("angle", "")),
        audience=str(data.get("audience", "")),
        outline=[str(x) for x in data.get("outline", [])],
        key_facts=[str(x) for x in data.get("key_facts", [])],
        sources=[
            ToolResult(
                title=str(s.get("title", "")),
                url=str(s.get("url", "")),
                snippet=str(s.get("snippet", "")),
                source=str(s.get("source", "")),
            )
            for s in data.get("sources", [])
            if isinstance(s, dict)
        ],
        risks=[str(x) for x in data.get("risks", [])],
    )


def _search_query(ctx: AgentContext) -> str:
    """按场景决定检索词。

    三种场景要的信源完全不同，用同一个「官方 政策 数据」的模板去搜国际时事，
    拿回来的全是无关内容：
    - fixed：官方政策与权威数据，用来给核心数字找口径；
    - viral：近期热议与具体案例，用来找共鸣点；
    - international：多方官方表态 + 国际公开报道，避免只用单一信源。
    """
    topic = ctx.request.topic
    if ctx.request.scenario == "international":
        return f"{topic} 各方官方表态 国际报道 时间线"
    if ctx.request.scenario == "viral":
        return f"{topic} 近期热议 真实案例"
    return f"{topic} 官方 政策 数据"


async def _plan_with_llm(ctx: AgentContext, round_no: int) -> tuple[Plan, list[SSEEvent]]:
    """真实模式：一次 JSON 调用拿到计划。

    失败时直接抛 :class:`LLMError`，由编排器转成 SSE ``error`` 并中断整场会话。

    之前这里会降级为「内容中性的结构模板」继续推进，但实测下来那等于把一份
    没有任何已验证事实的大纲交给主笔，最后产出一篇看着完整、实则全是待核实的稿子。
    不做假稿是这个项目的底线，所以宁可当场中断让用户看到真实原因。
    """
    events: list[SSEEvent] = [
        full_message(ctx, "planner", round_no, "正在生成选题计划与信源清单…", kind="thinking")
    ]
    assert ctx.llm is not None
    user = (
        f"选题：{ctx.request.topic}\n发布平台：{ctx.request.platform}\n"
        f"语气调性：{ctx.request.tone}\n"
        f"采编场景：{SCENARIO_LABELS[ctx.request.scenario]}\n"
    )
    if ctx.request.scenario == "international":
        user += (
            "这是国际时事选题：大纲里必须包含事实时间线、各方立场与本方口径，"
            "信源要覆盖多方官方表态而不是只引一方。\n"
        )
    elif ctx.request.scenario == "viral":
        user += "这是面向大众的传播选题：切入角度要落在具体的人与场景上，避免宏观概念。\n"
    else:
        user += "这是定题深挖：切入角度要具体到可验证的细节，避免大而全的综述。\n"

    if ctx.request.brief_context:
        user += f"\n【选题会共识（必须遵守）】\n{ctx.request.brief_context}\n"
    if ctx.attachment_text:
        # 明确标注这是第一手素材：模型会优先相信自己据此产出的计划
        user += (
            "\n【参考文档正文（第一手素材，key_facts 与 sources 必须优先从中提炼）】\n"
            f"{ctx.attachment_text}\n"
        )
    user += "\n请按系统提示的 JSON 结构输出选题计划。信源必须真实存在或明确标注为待核实。"
    try:
        data = await ctx.llm.complete_json(
            [
                {"role": "system", "content": _PLANNER_SYSTEM},
                {"role": "user", "content": user},
            ]
        )
        plan = plan_from_dict(data)
        if not plan.outline:
            raise LLMError("模型返回的大纲为空")
    except LLMError as exc:
        # 不降级、不造假稿：交给编排器中断并向前端报错
        logger.warning("策划 LLM 失败，中断本场：%s", exc)
        raise

    events.append(
        full_message(ctx, "planner", round_no, f"计划已生成：{plan.angle}", kind="statement")
    )
    return plan, events
