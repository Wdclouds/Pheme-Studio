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
from schemas import EventType, SSEEvent, ToolResult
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

    plan, events = await _plan_with_llm(ctx, round_no)
    for ev in events:
        yield ev

    # 信源卡片：真实联网检索。关了开关就明说，不拿任何样本充数。
    if not ctx.request.settings.enable_web_search:
        sources: list[ToolResult] = list(plan.sources)
        search_note = "联网搜索已在设置中关闭，信源为策划阶段声明的待核实条目。"
    else:
        found = await web_search(f"{ctx.request.topic} 官方 政策 数据", max_results=4)
        # 检索拿到的真实结果优先；没有就用模型自己列的（它被要求标注为待核实）
        sources = found.results or list(plan.sources)
        search_note = found.note

    yield ctx.event(
        EventType.TOOL_CALL,
        "planner",
        round_no,
        {
            "tool": "web_search",
            "query": f"{ctx.request.topic} 官方 政策 数据",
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


async def _plan_with_llm(ctx: AgentContext, round_no: int) -> tuple[Plan, list[SSEEvent]]:
    """真实模式：一次 JSON 调用拿到计划。

    失败时退到**内容中性**的结构模板，而不是中断整场会话：策划挂了还能靠
    主笔按通用结构硬写，比直接报错给用户看要好。模板里不含任何具体选题的
    事实或数据，所有条目都标注为「待核实」。
    """
    events: list[SSEEvent] = [
        full_message(ctx, "planner", round_no, "正在生成选题计划与信源清单…", kind="thinking")
    ]
    assert ctx.llm is not None
    user = (
        f"选题：{ctx.request.topic}\n发布平台：{ctx.request.platform}\n"
        f"语气调性：{ctx.request.tone}\n"
        "请按系统提示的 JSON 结构输出选题计划。信源必须真实存在或明确标注为待核实。"
    )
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
        logger.warning("策划 LLM 失败：%s", exc)
        fallback = _fallback_plan(ctx.request.topic)
        events.append(
            full_message(
                ctx,
                "planner",
                round_no,
                f"模型策划失败（{exc}），改用中性结构模板继续推进；结构模板不含任何已验证事实，主笔须自行核实数据。",
                kind="warning",
            )
        )
        return fallback, events

    events.append(
        full_message(ctx, "planner", round_no, f"计划已生成：{plan.angle}", kind="statement")
    )
    return plan, events


def _fallback_plan(topic: str) -> Plan:
    """模型不可用时的最小可用计划：只有结构，没有任何具体事实。"""
    return Plan(
        angle=f"从具体场景切入，解释「{topic}」的真实进展与边界",
        audience="对该议题有基础关注的行业与政策读者",
        outline=["一个具体场景", "政策与现状", "关键约束", "成本与可行性", "冷静判断"],
        key_facts=[
            f"「{topic}」对应的权威政策文件原文与发布机构",
            "可核实的量化指标及其统计口径",
        ],
        sources=[
            ToolResult(
                title=f"「{topic}」的主管部门公告与官方通报（待补充具体标题）",
                snippet="请补充公告标题、发布机构与发布日期后再引用。",
                source="待核实",
            )
        ],
        risks=["避免绝对化表述", "数据必须标注来源与口径", "不得替主管部门下达结论"],
    )
