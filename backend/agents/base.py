"""Agent 之间共享的运行时上下文与事件工具。

为什么把 ``pace`` 放进上下文而不是每个 Agent 里各写一个 ``asyncio.sleep``：
事件之间的节奏要能整体调速（配置项叫 ``PHEME_DEMO_SPEED`` 是历史遗留，现在
它调的是所有流式输出的速度），实现上只改一个倍率，不必改每个 Agent。

为什么用 ``SessionState`` 而不是从 SSE 事件里反解结果：事件是给前端看的
**表示层**，Agent 之间的交接是**业务层**。混在一起会导致「给前端多一个字段
就得改三处解析」。Agent 把结果写进 ``ctx.state``，编排器直接读对象。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from schemas import AgentName, BaseModel, EventType, SSEEvent, StudioRequest, make_event
from tools.llm_client import LLMClient
from tools.uploads import load_texts

# 每个 Agent 在协作流里显示的名字，前端拓扑灯与消息气泡共用。
AGENT_LABEL: dict[str, str] = {
    "planner": "选题策划",
    "writer": "主笔 & 分镜",
    "reviewer": "红蓝对抗审校",
    "producer": "视觉与视听执行",
    "opc": "OPC 总编",
    "system": "系统",
}


@dataclass
class SessionState:
    """一场创作会话的业务状态，由编排器创建并向下传递。

    字段用 ``Any`` 而不是 ``Plan`` / ``Draft``：planner/writer/reviewer 互相引用，
    写具体类型会形成 import 环。它们都是内部对象，边界处的校验由各 Agent 自己做。
    """

    plan: Any = None  # agents.planner.Plan
    drafts: list[Any] = field(default_factory=list)  # list[agents.writer.Draft]
    audits: list[Any] = field(default_factory=list)  # list[AuditReportPayload]
    assets: Any = None  # AssetReadyPayload
    final_round: int = 0

    @property
    def last_draft(self) -> Any:  # agents.writer.Draft | None
        return self.drafts[-1] if self.drafts else None

    @property
    def last_audit(self) -> Any:
        return self.audits[-1] if self.audits else None


@dataclass
class AgentContext:
    """一次创作会话的运行时上下文。"""

    request: StudioRequest
    session_id: str
    speed: float = 1.0
    llm: LLMClient | None = None
    state: SessionState = field(default_factory=SessionState)
    _attachments: tuple[str, list[str]] | None = field(default=None, repr=False)

    @property
    def attachments(self) -> tuple[str, list[str]]:
        """参考文档的正文与文件名，首次访问时从磁盘读取。

        三个 Agent 都要用同一份素材（策划当第一手资料、主笔照着写、审校拿来核对），
        但每次会话只读一次盘：``load_texts`` 会把几万字的 JSON 读进来，重复调用
        纯属浪费。缓存放在上下文里，会话结束即释放。
        """
        if self._attachments is None:
            self._attachments = load_texts(self.request.attachment_ids)
        return self._attachments

    @property
    def attachment_text(self) -> str:
        return self.attachments[0]

    @property
    def attachment_names(self) -> list[str]:
        return self.attachments[1]

    async def pace(self, seconds: float) -> None:
        """按倍率等待。``speed`` 越大越快；下限 1ms 防止忙等。"""
        await asyncio.sleep(max(0.001, seconds / max(0.05, self.speed)))

    def event(
        self,
        event: EventType,
        agent: AgentName,
        round_no: int,
        payload: BaseModel | dict[str, Any],
    ) -> SSEEvent:
        return make_event(event, agent, round_no, payload)


async def stream_message(
    ctx: AgentContext,
    agent: AgentName,
    round_no: int,
    text: str,
    *,
    kind: str = "thinking",
    chunk_size: int = 14,
    gap: float = 0.05,
) -> AsyncIterator[SSEEvent]:
    """把一段文字拆成增量 ``agent_message``，模拟真实逐字输出。

    中文按固定字数切片而不是按词：前端只做打字机效果，切得越碎越自然；
    ``chunk_size=14`` 在 60fps 下大约每 3 帧刷新一次。
    """
    for start in range(0, len(text), chunk_size):
        piece = text[start : start + chunk_size]
        yield ctx.event(
            EventType.AGENT_MESSAGE,
            agent,
            round_no,
            {"agent": agent, "message": piece, "streaming": True, "kind": kind},
        )
        await ctx.pace(gap)


def full_message(
    ctx: AgentContext, agent: AgentName, round_no: int, text: str, kind: str = "statement"
) -> SSEEvent:
    """一次性说完的一句话（非流式）。"""
    return ctx.event(
        EventType.AGENT_MESSAGE,
        agent,
        round_no,
        {"agent": agent, "message": text, "streaming": False, "kind": kind},
    )


def status(ctx: AgentContext, agent: AgentName, round_no: int, state: str, message: str) -> SSEEvent:
    """Agent 拓扑灯状态变更。"""
    return ctx.event(
        EventType.AGENT_STATUS,
        agent,
        round_no,
        {"agent": agent, "status": state, "message": message},
    )
