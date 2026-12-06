"""4-Agent 状态机（含红蓝对抗打回重写闭环 + 人类总编手动打回）。

两条流程共用同一套事件：

``/api/studio/run``（全自动）
    ``session_start`` → Planner → Writer(round 1) → Reviewer
       ├─ 不通过且还有轮次 → ``revision_trigger``（from_agent=reviewer）→ 定向重写 → 复审
       └─ 通过（或轮次耗尽）→ Producer → ``asset_ready`` → ``human_gate`` → ``done``

``/api/studio/revise``（总编手动打回）
    ``revision_trigger``（from_agent=opc, reason=总编批注）→ 定向重写 → 复审
    → Producer → ``asset_ready`` → ``human_gate`` → ``done``

硬约束：

1. **轮次语义**：``round`` 从 1 开始，一次「写-审」算一轮。``max_review_rounds``
   限制的是**最多审几轮**，不是「最多打回几次」。
2. **没有 Demo 分支**：只有一条真实链路。没有可用模型凭据时，第一件事就是
   返回 ``error(code="llm_not_configured")`` + ``done``，**不往下走任何 Agent**，
   更不会塞一篇写死的稿子。
3. **失败不伪装**：写作/审校调用失败向上抛，由 :meth:`SessionBase.stream`
   收敛成 ``error`` + ``done``，前端能看到真实原因。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator

from agents.base import AgentContext, SessionState, full_message, status, stream_message
from agents.planner import Plan, run_planner
from agents.producer import run_producer
from agents.reviewer import review_revised_draft, run_reviewer
from agents.writer import Draft, run_writer
from config import get_settings
from schemas import (
    SCENARIO_LABELS,
    AuditReportPayload,
    DonePayload,
    ErrorPayload,
    EventType,
    HumanGatePayload,
    RevisionRequest,
    RevisionTriggerPayload,
    SessionStartPayload,
    SSEEvent,
    StudioRequest,
)
from tools.llm_client import LLMClient, LLMError, LLMNotConfigured, resolve_llm

logger = logging.getLogger("pheme.orchestrator")

# 没有配置模型时给前端看的引导语。
# 前端收到 code=llm_not_configured 会自动打开设置弹窗 —— 两边靠这个 code 对齐。
NOT_CONFIGURED_HINT = "请在右上角「设置」中填入您的 DeepSeek / OpenAI 兼容 API Key"


class SessionBase:
    """两条流程共用的骨架：凭据检查、事件收敛、错误块拼装、收尾事件。"""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.session_id = uuid.uuid4().hex[:12]

    # -- 子类必须提供 --------------------------------------------------

    def _studio_request(self) -> StudioRequest:
        """Agent 层要用的请求体（revise 会把 RevisionRequest 投影成它）。"""
        raise NotImplementedError

    async def _run(self, ctx: AgentContext) -> AsyncIterator[SSEEvent]:
        """主流程。子类用 ``async def`` + ``yield`` 实现，是个异步生成器。"""
        raise NotImplementedError(
            "子类必须实现 _run；这条 raise 只是为了满足类型检查的返回类型推断。"
        )
        yield  # pragma: no cover - 让函数本体成为异步生成器，与子类签名一致

    def _failed_summary(self) -> str:
        """凭据缺失/异常终止时写进 ``done`` 的说明。"""
        return "会话未完成。"

    # -- 共用能力 -----------------------------------------------------

    def _build_context(self) -> AgentContext:
        """解析本次请求生效的模型配置。

        Raises:
            LLMNotConfigured: 请求体与 ``.env`` 都没有可用 Key / 端点 / 模型名。
        """
        request = self._studio_request()
        resolved = resolve_llm(request.settings, self.settings)
        return AgentContext(
            request=request,
            session_id=self.session_id,
            speed=self.settings.demo_speed,
            llm=LLMClient(resolved, self.settings),
            state=SessionState(),
        )

    def _error_and_done(
        self,
        error: ErrorPayload,
        *,
        summary: str | None = None,
        rounds: int = 0,
    ) -> list[str]:
        """``error`` + ``done`` 两个事件，是所有失败路径的统一出口。

        ``summary`` 不传就用子类给的默认描述；未配置模型这类「不是异常、只是没准备」
        的情况由调用方传更准确的说法，别让用户以为流程跑了之后崩了。

        ``rounds`` 必须传**实际已完成的轮次**：中途失败时写 0 会让前端显示「跑了 0 轮」
        却明明已经产出了初稿，用户会以为整场都没跑起来。
        """
        return [
            SSEEvent(event=EventType.ERROR, agent="system", round=0, payload=error.model_dump()).to_sse(),
            SSEEvent(
                event=EventType.DONE,
                agent="system",
                round=0,
                payload=DonePayload(
                    session_id=self.session_id,
                    status="failed",
                    rounds=rounds,
                    summary=summary or self._failed_summary(),
                ).model_dump(),
            ).to_sse(),
        ]

    async def stream(self) -> AsyncIterator[str]:
        """产出 SSE 文本块。凭据缺失与流程异常都在这里收敛成可读事件。"""
        try:
            ctx = self._build_context()
        except LLMNotConfigured as exc:
            logger.info("session %s 未配置模型：%s", self.session_id, exc)
            for chunk in self._error_and_done(
                ErrorPayload(
                    message=str(exc),
                    code="llm_not_configured",
                    hint=NOT_CONFIGURED_HINT,
                ),
                summary="未配置模型，会话未启动。配置 API Key 后重试。",
            ):
                yield chunk
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("session %s 初始化失败", self.session_id)
            for chunk in self._error_and_done(
                ErrorPayload(message=f"会话初始化失败：{exc}", code="orchestration_failed")
            ):
                yield chunk
            return

        try:
            async for event in self._run(ctx):
                yield event.to_sse()
        except asyncio.CancelledError:
            # 客户端断开（Tauri 关窗、浏览器刷新）：不再写事件，直接退出。
            logger.info("session %s cancelled by client", self.session_id)
            raise
        except LLMError as exc:
            # 模型调用失败要如实报错，绝不回退到任何写死的稿件
            logger.warning("session %s LLM 失败：%s", self.session_id, exc)
            for chunk in self._error_and_done(
                ErrorPayload(
                    message=f"模型调用失败：{exc}",
                    code="llm_call_failed",
                    hint=exc.hint or "检查 API Key、模型名与网络后重试；余额不足时换用其他兼容端点。",
                ),
                rounds=len(ctx.state.drafts),
            ):
                yield chunk
        except Exception as exc:  # noqa: BLE001 - 任何未预期错误都要变成可读事件
            logger.exception("session %s failed", self.session_id)
            for chunk in self._error_and_done(
                ErrorPayload(
                    message=f"创作流程中断：{type(exc).__name__}: {exc}",
                    code="orchestration_failed",
                    hint="检查模型端点与网络后重试。",
                ),
                rounds=len(ctx.state.drafts),
            ):
                yield chunk

    async def _emit_gate_and_done(
        self,
        ctx: AgentContext,
        round_no: int,
        audit: AuditReportPayload | None,
        *,
        gate_message: str,
    ) -> AsyncIterator[SSEEvent]:
        """人类签发卡点 + 收尾。两条流程的结尾完全相同。"""
        await ctx.pace(0.25)
        yield full_message(ctx, "opc", round_no, gate_message, kind="statement")
        yield ctx.event(
            EventType.HUMAN_GATE,
            "opc",
            round_no,
            HumanGatePayload(session_id=self.session_id, message=gate_message).model_dump(),
        )
        yield ctx.event(
            EventType.DONE,
            "system",
            round_no,
            DonePayload(
                session_id=self.session_id,
                status="awaiting_human",
                rounds=len(ctx.state.drafts),
                final_score=audit.score if audit else None,
                summary=gate_message,
            ).model_dump(),
        )


class Orchestrator(SessionBase):
    """一场全自动创作会话（``POST /api/studio/run``）。"""

    def __init__(self, request: StudioRequest) -> None:
        super().__init__()
        self.request = request

    def _studio_request(self) -> StudioRequest:
        return self.request

    def _failed_summary(self) -> str:
        return "会话异常终止。"

    async def _run(self, ctx: AgentContext) -> AsyncIterator[SSEEvent]:
        req = self.request

        # ---------- 0. 会话开始 ----------
        yield ctx.event(
            EventType.SESSION_START,
            "system",
            0,
            SessionStartPayload(
                session_id=self.session_id,
                topic=req.topic,
                platform=req.platform,
                tone=req.tone,
                max_review_rounds=req.max_review_rounds,
                settings=req.settings.masked(),
                scenario=req.scenario,
                scenario_label=SCENARIO_LABELS[req.scenario],
                attachment_names=ctx.attachment_names,
            ),
        )
        await ctx.pace(0.15)

        opening = (
            f"选题收到：{req.topic}。平台 {req.platform}，调性 {req.tone}，"
            f"最多 {req.max_review_rounds} 轮审校。"
        )
        if ctx.attachment_names:
            opening += f"本轮以 {len(ctx.attachment_names)} 份参考文档为素材。"
        async for ev in stream_message(ctx, "opc", 0, opening, kind="statement"):
            yield ev
        await ctx.pace(0.15)

        # ---------- 1. 选题策划 ----------
        async for event in run_planner(ctx):
            yield event
        plan: Plan | None = ctx.state.plan
        if plan is None:
            raise RuntimeError("选题策划未产出计划")

        # ---------- 2. 写 -> 审 循环 ----------
        round_no = 1
        revision: AuditReportPayload | None = None
        approved = False
        final_audit: AuditReportPayload | None = None
        # 循环至少跑一次（max_review_rounds >= 1），但声明在循环外，
        # 让类型检查器和读者都清楚「成品制作用的是最后一次写出来的稿」
        draft: Draft | None = None

        while round_no <= req.max_review_rounds:
            if revision is not None:
                yield ctx.event(
                    EventType.REVISION_TRIGGER,
                    "reviewer",
                    round_no,
                    RevisionTriggerPayload(
                        round=round_no,
                        reason=revision.summary,
                        issues=revision.issues,
                    ).model_dump(),
                )
                yield full_message(
                    ctx,
                    "opc",
                    round_no,
                    f"第 {round_no - 1} 轮审校 {revision.score} 分，不通过。"
                    f"红军意见已转给主笔，开始第 {round_no} 轮定向重写。",
                    kind="warning",
                )
                await ctx.pace(0.3)

            async for event in run_writer(ctx, plan, round_no, revision):
                yield event
            draft = ctx.state.last_draft
            if draft is None:
                raise RuntimeError("主笔未产出稿件")

            async for event in run_reviewer(ctx, draft, plan, round_no, max_rounds=req.max_review_rounds):
                yield event

            audit = ctx.state.last_audit
            if audit is None:
                raise RuntimeError("审校未产出报告")
            final_audit = audit

            if audit.passed:
                approved = True
                break
            if round_no >= req.max_review_rounds:
                break

            revision = audit
            round_no += 1

        # ---------- 3. 成品制作 ----------
        if draft is None:
            raise RuntimeError("无可用稿件，无法进入成品制作")
        async for event in run_producer(ctx, draft):
            yield event

        # ---------- 4. 人类签发卡点 ----------
        if approved:
            gate_message = "审校已通过，等待人类总编最终签发"
        else:
            high_count = sum(1 for i in (final_audit.issues if final_audit else []) if i.severity == "high")
            gate_message = (
                f"已达最大审校轮次（{req.max_review_rounds} 轮），仍有 {high_count} 条高风险问题，"
                "请人类总编决定：修改后发布 / 退回重写 / 不予采用"
            )

        async for event in self._emit_gate_and_done(ctx, round_no, final_audit, gate_message=gate_message):
            yield event


class RevisionSession(SessionBase):
    """人类总编手动打回（``POST /api/studio/revise``）。

    与全自动流程共用「重写 → 复审 → 视听 → 签发」，差别只在入口：
    打回理由来自人（``editor_feedback``），而不是红军的审校报告。
    """

    def __init__(self, request: RevisionRequest) -> None:
        super().__init__()
        self.revision_request = request
        if request.session_id:
            # 沿用原会话号，前端才能把这一轮挂回同一条时间线
            self.session_id = request.session_id

    def _studio_request(self) -> StudioRequest:
        """把 RevisionRequest 投影成 Agent 层认的 StudioRequest。

        Agent 只关心 topic/platform/tone/settings，审校逻辑不需要复制一份。
        """
        r = self.revision_request
        return StudioRequest(
            topic=r.topic,
            platform=r.platform,
            tone=r.tone,
            max_review_rounds=1,
            # 打回重写沿用原会话的场景与附件：改这一版的依据不能中途丢掉
            scenario=r.scenario,
            brief_context=r.brief_context,
            attachment_ids=list(r.attachment_ids),
            settings=r.settings,
        )

    def _failed_summary(self) -> str:
        return "按批注重写未完成。"

    async def _run(self, ctx: AgentContext) -> AsyncIterator[SSEEvent]:
        r = self.revision_request
        round_no = r.current_round + 1

        # 把前端回传的当前版本灌进 state：主笔与审校都要拿它做「改前 / 改后」对照
        baseline = Draft(
            round_no=r.current_round,
            title=r.title,
            article_markdown=r.article_markdown,
            video_script=list(r.video_script),
        )
        ctx.state.drafts.append(baseline)

        yield ctx.event(
            EventType.SESSION_START,
            "system",
            0,
            SessionStartPayload(
                session_id=self.session_id,
                topic=r.topic,
                platform=r.platform,
                tone=r.tone,
                max_review_rounds=round_no,
                settings=r.settings.masked(),
                scenario=r.scenario,
                scenario_label=SCENARIO_LABELS[r.scenario],
                attachment_names=ctx.attachment_names,
            ),
        )
        await ctx.pace(0.12)

        # ---------- 人类总编打回 ----------
        async for ev in stream_message(
            ctx,
            "opc",
            round_no,
            f"总编批注：{r.editor_feedback}。打回主笔，按批注定向重写。",
            kind="warning",
        ):
            yield ev
        yield ctx.event(
            EventType.REVISION_TRIGGER,
            "opc",
            round_no,
            RevisionTriggerPayload(
                from_agent="opc",
                round=round_no,
                reason=r.editor_feedback,
            ).model_dump(),
        )
        await ctx.pace(0.3)

        # 重写要以「上一版」为基线，而 revise 拿不到上一轮审校对象；
        # 造一份只含轮次信息的占位报告，让主笔走定向改写而不是重写整篇。
        previous = AuditReportPayload(round=r.current_round, passed=False, score=70)
        plan = Plan(
            angle=f"按总编批注修订：{r.editor_feedback[:40]}",
            audience="该议题的目标读者",
            outline=[],
            key_facts=[],
            sources=[],
            risks=["严格按总编批注落实，不得引入未经验证的数据"],
        )
        ctx.state.plan = plan

        async for event in run_writer(ctx, plan, round_no, previous, editor_feedback=r.editor_feedback):
            yield event
        draft: Draft | None = ctx.state.last_draft
        if draft is None:
            raise RuntimeError("主笔未产出重写稿")

        # ---------- 复审 ----------
        async for event in review_revised_draft(ctx, draft, plan, round_no, previous=None):
            yield event
        audit = ctx.state.last_audit
        if audit is None:
            raise RuntimeError("复审未产出报告")

        # ---------- 视听 + 签发 ----------
        async for event in run_producer(ctx, draft):
            yield event

        if audit.passed:
            gate_message = "按总编批注重写后审校通过，等待人类总编最终签发"
        else:
            high_count = sum(1 for i in audit.issues if i.severity == "high")
            gate_message = (
                f"按批注重写后仍有 {high_count} 条高风险问题，请人类总编决定："
                "继续修改 / 再次打回 / 不予采用"
            )

        async for event in self._emit_gate_and_done(ctx, round_no, audit, gate_message=gate_message):
            yield event
