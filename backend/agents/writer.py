"""② 主笔 & 分镜 Agent（蓝方）。

两种工作状态：

- **初稿（``revision=None``）**：按策划大纲写图文，并给出 4-5 个短视频分镜。
  角色设定是「追求传播力的新媒体主笔」——允许有锐度、有情绪钩子、有概括性
  判断。这样红军才有真东西可挑，「红蓝对抗」才不是走过场。
- **定向重写（``revision=AuditReportPayload``）**：不重写整篇，只针对审校或
  人类总编给出的每条意见做替换。这是「红蓝对抗」能落地的关键——如果被打回
  就是整篇重来，读者看不到「同一个作者在改同一个句子」，Red-team 也就没有
  意义了。

写作失败一律抛 :class:`LLMError`，由编排器转成 SSE ``error`` 事件。
**这里没有任何兜底稿件**：宁可让用户看见「模型调用失败」，也不给他一篇
选题对不上的假稿。
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from agents.base import AgentContext, full_message, status, stream_message
from agents.planner import Plan
from schemas import AuditReportPayload, EventType, SSEEvent, VideoScene
from tools.llm_client import LLMError

logger = logging.getLogger("pheme.writer")

# 蓝方：追求传播力，同时守住不可碰的硬线。硬线写成「不要做」，其余交给它发挥。
_WRITER_SYSTEM = """你是一家融媒体中心的主力主笔，同时在短视频平台做口播内容。你的稿子要有人愿意点开、读完、转发。

写作取向：
- 开头必须是一个具体场景或一个能让人停下来的细节，不要用「近年来」「随着……的发展」这类公文起手；
- 允许有观点、有锐度、有概括性判断——但判断要建立在可核查的事实上；
- 小标题要有信息量，读者扫一眼小标题就能知道全文骨架；
- 口播词口语化、句子短，符合短视频节奏。

{platform_hint}

硬约束（违反就会被审校打回，务必遵守）：
- 每一处具体数据都要写明来源与统计口径（据某机构《报告》/某部门通报/媒体实测）；
- 不得使用绝对化与排他性表述（全国第一、绝对领先、全球首创、唯一、史无前例、顶级、100%）；
- 不得替主管部门宣布审定、认证、批准类结论，只能引用公告原文；
- 不得把企业宣传口径直接写成新闻事实，需要写就注明「该企业称」；
- 不给投资建议、收益暗示，也不对职业群体作替代性断言。

输出一个 JSON 对象：
{{
  "title": "标题，不超过 24 字，不用问号，要有信息量",
  "article_markdown": "正文 Markdown，800-1200 字，含 ## 小标题",
  "video_script": [
    {{"scene": 1, "visual": "画面描述", "narration": "口播词，口语化，60-90 字", "duration": "8s"}}
  ]
}}
要求：video_script 4-5 个镜头，总时长 45-60 秒；第一镜必须是具体场景而非概念。
只输出 JSON。"""

# 定向重写：这里必须收敛，不能顺手把没被提问题的地方也改了。
_REWRITE_SYSTEM = """你是同一位主笔，现在按修改意见做**定向修订**。规则：

1. 只修改被指出问题的句子，其余段落一字不动——读者要能看出「改的是这一句」；
2. 每条意见都要在 revision_notes 里写「原句 → 改法 → 为什么」；
3. 意见里要求补充的具体案例/数据，如果手里没有可靠出处，就改成可核查的表述（说明应核实什么），不要编造；
4. 修改后不得引入新的绝对化用语或未标注来源的数据；
5. 若意见涉及口播时长或措辞，同步调整 video_script 对应镜头。

输出 JSON：{"title": "...", "article_markdown": "...", "video_script": [...], "revision_notes": ["..."]}
只输出 JSON。"""


@dataclass
class Draft:
    """一版稿件。"""

    round_no: int
    title: str
    article_markdown: str
    video_script: list[VideoScene] = field(default_factory=list)
    revision_notes: list[str] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        """中文字数：去掉 markdown 符号与空白后按字符计。"""
        plain = re.sub(r"[#*`>\-\s]", "", self.article_markdown)
        return len(plain)


def _platform_hint(platform: str) -> str:
    """把平台差异写成具体写作要求，而不是丢一个平台名给模型自己猜。"""
    p = platform.lower()
    if "抖音" in platform or "视频" in platform:
        return "- 主要投放短视频平台：口播占比要高，前 3 秒必须有钩子，正文可以更短更密。"
    if "小红书" in platform:
        return "- 主要投放小红书：可以用第一人称叙述，段落短，信息密度高，避免说教口吻。"
    if "公众号" in platform:
        return "- 主要投放公众号：可以展开论证，但每节不超过 300 字，用小标题分段。"
    return "- 面向新闻客户端读者：信息层级要清楚，重点前置。"


def _revision_prompt(
    ctx: AgentContext,
    plan: Plan,
    revision: AuditReportPayload,
    editor_feedback: str = "",
) -> str:
    """把审校意见 +（可选）总编批注整理成一次定向修订的 user prompt。"""
    issues_text = "\n".join(
        f"{i + 1}. [{x.severity}/{x.category}] 原句：{x.quote}\n   问题：{x.reason}\n   建议：{x.suggestion}"
        for i, x in enumerate(revision.issues)
    )
    parts = [
        f"选题：{ctx.request.topic}",
        f"平台：{ctx.request.platform}　调性：{ctx.request.tone}",
        f"上一轮总分：{revision.score}",
        f"审校意见：\n{issues_text or '（本轮无结构化审校条目，以下方总编批注为准）'}",
    ]
    if editor_feedback.strip():
        parts.append(f"人类总编批注（优先级最高，必须逐条落实）：\n{editor_feedback.strip()}")
    if plan.outline:
        parts.append(f"策划大纲（结构不要偏离）：\n" + "\n".join(f"- {x}" for x in plan.outline))
    parts.append(
        f"上一版标题：{ctx.state.last_draft.title if ctx.state.last_draft else ''}\n"
        f"上一版正文：\n{ctx.state.last_draft.article_markdown if ctx.state.last_draft else ''}\n"
        f"上一版分镜：\n"
        + "\n".join(f"{s.scene}. {s.visual} / {s.narration} ({s.duration})" for s in (ctx.state.last_draft.video_script if ctx.state.last_draft else []))
        + "\n\n请做定向修订。"
    )
    return "\n\n".join(parts)


def _draft_from_dict(data: dict, round_no: int) -> Draft:
    scenes: list[VideoScene] = []
    for idx, raw in enumerate(data.get("video_script", []), start=1):
        if not isinstance(raw, dict):
            continue
        scenes.append(
            VideoScene(
                scene=int(raw.get("scene", idx) or idx),
                visual=str(raw.get("visual", "")),
                narration=str(raw.get("narration", "")),
                duration=str(raw.get("duration", "8s")),
            )
        )
    return Draft(
        round_no=round_no,
        title=str(data.get("title", "")).strip(),
        article_markdown=str(data.get("article_markdown", "")).strip(),
        video_script=scenes,
        revision_notes=[str(x) for x in data.get("revision_notes", [])],
    )


def _scenario_brief(ctx: AgentContext) -> str:
    """把场景要求与选题会共识拼成一段写作约束。

    国际时事单独要求三段式：时间线、立场对照、中国视角。这三段缺任何一段，
    读者都无法判断「这事跟我国有什么关系」，而这是融媒体涉外报道的基本要求。
    """
    blocks: list[str] = []
    if ctx.request.scenario == "international":
        blocks.append(
            "【国际时事写作要求】本文正文必须包含三个可辨认的部分：\n"
            "1. 事实时间线：按时间顺序说清发生了什么，每条事实注明信源；\n"
            "2. 各方立场对照：至少两方的官方表态或公开报道，并标明是谁说的、在哪说的；\n"
            "3. 中国视角与产业影响：这件事对中国相关产业、行业或公众意味着什么。\n"
            "不得情绪化站队；引用未经证实的外媒单方消息时必须写「据某媒体报道」。"
        )
    elif ctx.request.scenario == "viral":
        blocks.append(
            "【传播向写作要求】开头必须是一个读者能代入的具体场景或人，"
            "不要用宏观背景起手；每一节都要落到「这对普通人意味着什么」。"
        )
    else:
        blocks.append(
            "【深挖向写作要求】切入角度要具体到可验证的细节，"
            "用数据和制度约束推进论证，避免大而全的综述与口号式总结。"
        )

    if ctx.request.brief_context:
        blocks.append(f"【选题会共识（必须遵守）】\n{ctx.request.brief_context}")
    if ctx.attachment_text:
        blocks.append(
            "【参考文档（第一手素材，文中的具体数据与结论要能回溯到它）】\n"
            f"{ctx.attachment_text}"
        )
    return "\n\n".join(blocks)


def _opening_note(ctx: AgentContext, plan: Plan) -> str:
    """主笔开工前说的一句话：把本次依据（场景、共识、文档）先说清楚。

    这段话会出现在 3 泳道追踪条的「模型」泳道里，人工复核时能一眼看出
    「这稿是照着什么写的」，而不是一段与素材无关的自述。
    """
    parts = [f"按大纲起稿：{plan.angle}。"]
    if ctx.request.scenario == "international":
        parts.append("按事实时间线—立场对照—中国视角三段推进。")
    elif ctx.request.scenario == "viral":
        parts.append("先立一个读者能代入的场景，再谈这件事跟他有什么关系。")
    else:
        parts.append("先立具体细节，再拆约束，最后给判断。")
    if ctx.request.brief_context:
        parts.append("遵循选题会共识。")
    if ctx.attachment_names:
        parts.append(f"数据以 {len(ctx.attachment_names)} 份参考文档为准。")
    return "".join(parts)


async def _write_with_llm(
    ctx: AgentContext,
    plan: Plan,
    round_no: int,
    revision: AuditReportPayload | None,
    editor_feedback: str = "",
) -> Draft:
    """调用模型写稿。任何失败都抛 :class:`LLMError`，由编排器转成 error 事件。"""
    assert ctx.llm is not None
    if revision is None:
        system = _WRITER_SYSTEM.format(platform_hint=_platform_hint(ctx.request.platform))
        user = (
            f"选题：{ctx.request.topic}\n平台：{ctx.request.platform}\n调性：{ctx.request.tone}\n\n"
            f"策划简报：\n{plan.to_brief()}\n\n"
            f"{_scenario_brief(ctx)}\n\n请据此写初稿。"
        )
        temperature = 0.75
    else:
        system = _REWRITE_SYSTEM
        user = _revision_prompt(ctx, plan, revision, editor_feedback)
        # 定向重写也要带着场景与文档，否则改着改着就把国际时事的三段式结构改没了
        user += f"\n\n{_scenario_brief(ctx)}"
        temperature = 0.3

    try:
        data = await ctx.llm.complete_json(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=temperature,
            # 定向重写要一次吐出「思考 + 1500 字正文 + 5 分镜 + 逐条修订说明」，
            # 8192 在 deepseek-flash 上实测会被推理额度吃光（finish_reason=length）
            max_tokens=16384,
        )
        draft = _draft_from_dict(data, round_no)
        if not draft.article_markdown:
            raise LLMError("模型返回的正文为空")
        if not draft.video_script:
            # 分镜缺失不算致命，但要留痕；正文能交付就继续
            logger.info("第 %d 稿模型未返回分镜", round_no)
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - 解析阶段的意外错误也归为写作失败
        raise LLMError(f"稿件解析失败：{type(exc).__name__}: {exc}") from exc
    return draft


async def run_writer(
    ctx: AgentContext,
    plan: Plan,
    round_no: int,
    revision: AuditReportPayload | None = None,
    *,
    editor_feedback: str = "",
) -> AsyncIterator[SSEEvent]:
    """产出：状态 -> ``draft_update``。

    ``revision`` 非空表示这是被打回后的重写；``round_no`` 用新轮次。
    ``editor_feedback`` 是人类总编的自定义批注，跟审校意见一起进重写 prompt。
    """
    is_revision = revision is not None
    state = "revising" if is_revision else "running"
    yield status(
        ctx,
        "writer",
        round_no,
        state,
        "按修改意见定向重写" if is_revision else "开始撰写图文与短视频分镜",
    )

    if is_revision:
        reason = "审校打回" if revision and revision.issues else "定向修订"
        if editor_feedback:
            reason = "总编批注 + " + reason
        summary = f"{reason}：共 {len(revision.issues) if revision else 0} 条结构化问题"
        if editor_feedback:
            summary += f"，另有总编批注「{editor_feedback[:40]}{'…' if len(editor_feedback) > 40 else ''}」"
        yield full_message(ctx, "writer", round_no, summary + "。开始逐条修订，不重写整篇。", kind="thinking")
    else:
        yield full_message(
            ctx,
            "writer",
            round_no,
            _opening_note(ctx, plan),
            kind="thinking",
        )

    draft = await _write_with_llm(ctx, plan, round_no, revision, editor_feedback)

    yield ctx.event(
        EventType.DRAFT_UPDATE,
        "writer",
        round_no,
        {
            "round": round_no,
            "title": draft.title,
            "article_markdown": draft.article_markdown,
            "video_script": [s.model_dump() for s in draft.video_script],
            "word_count": draft.word_count,
            "is_revision": is_revision,
            "revision_notes": draft.revision_notes,
            # 新一稿：前端追加到 drafts，并清掉上一稿的成品素材
            "in_place": False,
        },
    )
    ctx.state.drafts.append(draft)
    yield status(
        ctx,
        "writer",
        round_no,
        "done",
        f"第 {round_no} 稿完成（{draft.word_count} 字，{len(draft.video_script)} 个分镜），移交审校",
    )
