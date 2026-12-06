"""③ 红蓝对抗审校 Agent（红军）。

这一层是项目卖点，也是唯一有「否决权」的角色。它做两件互不替代的事：

1. **规则硬扫描**（:mod:`tools.compliance_rules`）：词库命中、信源缺失。结果确定、
   可复现、能逐字定位 —— 用户看到「绝对领先」这四个字被框红，是可验证的。
   词库是热更新的，用户在前端改完立刻生效。
2. **LLM 事实与合规审查**：检查规则覆盖不到的东西 —— 数字是否有出处、是否替监管
   部门下结论、是否把企业宣传当新闻事实、是否存在商业诋毁风险。

两路分数取**较低值**作为总分。理由是：模型对措辞往往宽容，而合规底线不能由模型
的「感觉」决定；反过来，模型的语篇级判断也能发现词库不可能穷举的问题。

**没有任何写死的审校结论**。模型审校失败时只报告规则扫描结果，并如实说明
「本轮仅有规则分」——用户看到的每一分都来自这次真实运行。
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator

from agents.base import AgentContext, full_message, status, stream_message
from agents.planner import Plan
from agents.writer import Draft
from schemas import SCENARIO_LABELS, AuditIssue, AuditReportPayload, EventType, SSEEvent
from tools.compliance_rules import scan_text
from tools.llm_client import LLMError
from tools.uploads import load_summaries

logger = logging.getLogger("pheme.reviewer")

_INTERNATIONAL_RULES = """

本稿是**国际时事**选题，额外执行以下口径审查（与前九条同等重要）：
8. 情绪化站队：出现「必然」「注定」「一败涂地」「阳奉阴违」这类替国家下判断的表述列 high；
9. 未证实传言：引用外媒或他方单方消息而未注明「据某媒体报道」的，列 high；
10. 缺失立场对照：全文只有一方叙述、没有至少两方的可溯源表态，列 medium；
11. 缺失中国视角：没有说清对我国相关产业、行业或公众的影响，列 medium。"""


_REVIEWER_SYSTEM = """你是融媒体中心的红队审校（红军），职责是挑错，不是点赞。输出 JSON：
{
  "score": 0-100,
  "issues": [
    {"severity": "high|medium|low", "category": "事实核查|导向与法律风险|规范表述|信源缺失|结构问题",
     "quote": "从原文逐字摘出的问题片段（不超过 30 字，必须能在原文中找到）",
     "reason": "为什么是问题，引用具体规范或逻辑漏洞",
     "suggestion": "可直接替换的修改建议"}
  ],
  "summary": "一句话结论"
}

审查顺序，先硬伤后文风：
1. 数字与结论有没有出处：每个百分比、金额、排名、时间窗都要能追到机构与口径，追不到就列「事实核查」high/medium；
2. 有没有替主管部门下审定结论（如「认证已通过」「批准落地」），必须以公告原文为准，转述即 high；
3. 绝对化与排他性用语（全国第一/绝对领先/全球首创/唯一/史无前例/顶级/100%）一律 high；
4. 企业宣传口径被写成新闻事实的，列 high，并建议注明「该企业称」；
5. 匿名信源（据悉/业内人士称/有干部表示）支撑重大判断时列 medium；
6. 投资建议、收益暗示、对特定职业群体的替代性断言，列 high；
7. 最后才看结构与文风，列 low，且不要为了凑数硬找。

quote 必须逐字来自原文，前端要用它做原文高亮，有出入就高亮不上。
评分标准：存在 1 条 high 即不超过 60 分；2 条以上 high 不超过 45 分。
只输出 JSON。"""

# 从模型回复里抠分数用：容忍 "85"、"85分"、"85.5"、"得分 85 分"、null、"优秀"
_SCORE_RE = re.compile(r"-?\d+(?:\.\d+)?")


def safe_score(value: object, default: int | None = None) -> int | None:
    """把模型返回的分数安全收敛成 0–100 的整数，解析不出来就是 ``None``。

    模型经常不老实：返回 ``"85分"``、``"得分：85 / 100"``、``85.5``、
    ``null``、甚至 ``"良好"``。直接 ``int()`` 会抛 ``ValueError``/``TypeError``
    让整场审校挂掉，所以这里先取第一个数字。

    解析不出来时返回 ``default``（默认 ``None``）。**调用方不要传规则分当默认值**：
    那会让「模型审校失败」在报告里和「模型给了同样的分」长得一模一样，
    双轨打分退化成单轨，而且看起来像通过了。

    Args:
        value: 模型给的原始值（任意类型）。
        default: 解析不出数字时的返回值；``None`` 表示「模型没有给出有效分数」。

    Returns:
        裁剪到 ``[0, 100]`` 的整数，或 ``None``。
    """
    if isinstance(value, bool):
        # bool 是 int 的子类，但 True/False 当分数没有意义
        return default
    if isinstance(value, (int, float)):
        return max(0, min(100, int(round(value))))
    if isinstance(value, str):
        match = _SCORE_RE.search(value)
        if match:
            try:
                return max(0, min(100, int(round(float(match.group(0))))))
            except (TypeError, ValueError):
                return default
    return default


def _issues_from_llm(data: dict) -> list[AuditIssue]:
    issues: list[AuditIssue] = []
    raw_issues = data.get("issues", [])
    if not isinstance(raw_issues, list):
        return issues
    for raw in raw_issues:
        if not isinstance(raw, dict):
            continue
        sev = str(raw.get("severity", "medium")).lower()
        if sev not in {"high", "medium", "low"}:
            sev = "medium"
        quote = str(raw.get("quote", "")).strip()
        if not quote:
            continue
        issues.append(
            AuditIssue(
                severity=sev,  # type: ignore[arg-type]
                category=str(raw.get("category", "事实核查")),
                quote=quote[:60],
                reason=str(raw.get("reason", "")),
                suggestion=str(raw.get("suggestion", "")),
            )
        )
    return issues


def _merge_issues(rule_issues: list[AuditIssue], llm_issues: list[AuditIssue]) -> list[AuditIssue]:
    """按 quote 去重，保留严重度更高的那条。

    规则与模型经常指出同一句话（规则说「这是极限词」，模型说「这句话没出处」），
    两条都留下会让前端 Diff 面板出现重复高亮。这里保留 high 的那条，并把两边的
    reason 合并，信息不丢。
    """
    rank = {"high": 3, "medium": 2, "low": 1}
    merged: dict[str, AuditIssue] = {}
    for issue in [*rule_issues, *llm_issues]:
        key = issue.quote.strip()
        if not key:
            continue
        existing = merged.get(key)
        if existing is None:
            merged[key] = issue
            continue
        if rank[issue.severity] > rank[existing.severity]:
            primary, secondary = issue, existing
        else:
            primary, secondary = existing, issue
        merged[key] = primary.model_copy(
            update={
                "reason": f"{primary.reason}（另一审：{secondary.reason}）"
                if secondary.reason != primary.reason
                else primary.reason
            }
        )
    return sorted(merged.values(), key=lambda i: -rank[i.severity])


def _rule_tool_payload(rule_hits: list[dict], score: int, note: str) -> dict:
    """规则扫描的 tool_call 载荷，真实模式与复审共用。"""
    return {
        "tool": "compliance_lexicon",
        "query": f"融媒体规范词库（{len(rule_hits)} 条命中）",
        "results": [
            {
                "title": hit["id"],
                "url": "",
                "snippet": f"{hit['category']} / {hit['severity']} / 命中「{hit['quote']}」",
                "source": "backend/data/compliance_lexicon.json",
            }
            for hit in rule_hits
        ],
        "note": note if note else f"规则扫描完成：命中 {len(rule_hits)} 条，规则分 {score}。",
    }


async def run_reviewer(
    ctx: AgentContext,
    draft: Draft,
    plan: Plan | None,
    round_no: int,
    *,
    max_rounds: int,
) -> AsyncIterator[SSEEvent]:
    """产出：状态 -> 规则扫描 tool_call -> ``audit_report``。

    是否打回由编排器根据 ``passed`` 决定（它还掌握剩余轮次）——Agent 只负责判断，
    不负责循环。
    """
    yield status(ctx, "reviewer", round_no, "running", "红军入场：规则词库扫描 + 事实与合规审查")

    yield full_message(
        ctx,
        "reviewer",
        round_no,
        "先跑词库硬扫描——这类问题不需要模型判断，字面命中就是命中；再让模型看数字出处与导向风险。",
        kind="thinking",
    )

    report, tool_payload = await _review(ctx, draft, plan, round_no, max_rounds)
    yield ctx.event(EventType.TOOL_CALL, "reviewer", round_no, tool_payload)

    ctx.state.audits.append(report)
    yield ctx.event(EventType.AUDIT_REPORT, "reviewer", round_no, report.model_dump())
    yield status(
        ctx,
        "reviewer",
        round_no,
        "done" if report.passed else "rejected",
        f"审校{'通过' if report.passed else '不通过'}：{report.score} 分，{len(report.issues)} 条问题",
    )


async def _review(
    ctx: AgentContext,
    draft: Draft,
    plan: Plan | None,
    round_no: int,
    max_rounds: int,
) -> tuple[AuditReportPayload, dict]:
    """规则 + LLM 双路合并，返回报告和要发出的 tool_call 载荷。"""
    # 正文 + 口播一起扫：口播里的极限词同样会被平台判违规
    rule = scan_text(draft.article_markdown + "\n" + "\n".join(s.narration for s in draft.video_script))

    data, llm_note = await _llm_review(ctx, draft, plan, round_no)
    llm_issues = _issues_from_llm(data) if data else []
    # **不**回落到规则分：模型没给出有效分数就是 None，前端显示「—」。
    # 拿规则分顶上会让「模型审校失败」和「模型给了同样的分」在报告里无法区分。
    llm_score = safe_score(data.get("score") if data else None)

    issues = _merge_issues(list(rule.issues), llm_issues)
    has_high = any(i.severity == "high" for i in issues)
    can_revise = round_no < max_rounds

    if llm_score is None:
        # 模型审校未完成：只展示规则扫描结果，且**不放行**。
        # 零假数据的底线是「没审完就是没审完」，不能拿规则分伪装成双轨通过。
        model_reviewed = False
        # 规则分仍要记录，但综合分不能冒充「双轨结论」，压到 59 以下
        score = min(rule.score, 59)
        if has_high:
            score = min(score, 59)
        passed = False
    else:
        model_reviewed = True
        # 规则分与模型分取低者：合规底线不由模型的主观宽容决定。
        score = min(rule.score, llm_score)
        if has_high:
            score = min(score, 59)
        passed = not has_high and score >= 75

    if data:
        summary = str(data.get("summary", "")).strip()
    else:
        summary = ""
    if not model_reviewed:
        summary = (
            f"模型审校未完成（{llm_note or '未返回有效分数'}），仅展示规则词库扫描结果"
            f"（规则分 {rule.score}，命中 {len(rule.hits)} 条）。本轮不判定通过。"
        )
    elif not summary:
        summary = f"规则分 {rule.score}、模型分 {llm_score}，共 {len(issues)} 条问题。"

    if has_high and can_revise:
        summary += " 存在 high 级问题，打回主笔重写。"
    elif has_high and not can_revise:
        summary += " 已达最大返工轮次，转人工总编定夺。"
    elif not model_reviewed and can_revise:
        summary += " 将在下一轮重试模型审校。"

    # 记录到 source_check，前端与日志都能看出「这轮是不是真的双轨」
    review_state = "dual" if model_reviewed else "rule_only"

    report = AuditReportPayload(
        round=round_no,
        passed=passed,
        score=score,
        issues=issues,
        summary=summary,
        rule_score=rule.score,
        llm_score=llm_score,
        source_check={
            "rule_hits": len(rule.hits),
            "llm_issues": len(llm_issues),
            "merged_issues": len(issues),
            "llm_note": llm_note,
            "review_state": review_state,
        },
    )
    hits = [
        {"id": h["id"], "category": h["category"], "severity": h["severity"], "quote": h["quote"]}
        for h in rule.hits
    ]
    return report, _rule_tool_payload(hits, rule.score, llm_note)


def _reviewer_system(ctx: AgentContext) -> str:
    """按场景拼出审校规则。

    国际时事要额外守外事与口径的规矩；这些规则不该塞进固定系统提示，
    否则跑一次定题深挖也要被问「立场对照在哪」，审校就成了噪音。
    """
    return _REVIEWER_SYSTEM + (_INTERNATIONAL_RULES if ctx.request.scenario == "international" else "")


async def _llm_review(
    ctx: AgentContext, draft: Draft, plan: Plan | None, round_no: int
) -> tuple[dict, str]:
    """调用模型做事实与导向审查。

    Returns:
        ``(data, note)``。失败时 ``data`` 为空 dict、``note`` 说明原因，
        审校降级为「仅规则分」，而不是给一个编出来的结论。
    """
    if ctx.llm is None:
        return {}, "未配置模型，本轮仅有规则分。"
    src = plan.to_brief() if plan else "（无策划简报）"
    user = (
        f"选题：{ctx.request.topic}\n平台：{ctx.request.platform}\n"
        f"采编场景：{SCENARIO_LABELS[ctx.request.scenario]}\n\n"
        f"策划阶段声明的信源与待核实点：\n{src}\n\n"
    )
    # 附件是「一手事实依据」：审校要拿它核对正文有没有歪曲或捏造文档里的数据，
    # 因此给的是能覆盖关键数字的摘要版，而不是全文（全文会挤掉正文本身）。
    if ctx.request.attachment_ids:
        summary_text, names = load_summaries(ctx.request.attachment_ids)
        if names:
            user += (
                "【一手事实依据（参考文档摘要，用于核对正文是否歪曲或捏造其数据）】\n"
                f"{summary_text}\n\n"
            )
    if ctx.request.brief_context:
        user += f"【选题会共识】\n{ctx.request.brief_context}\n\n"
    user += (
        f"待审正文：\n{draft.article_markdown}\n\n"
        f"短视频口播：\n" + "\n".join(f"{s.scene}. {s.narration}" for s in draft.video_script)
    )
    try:
        data = await ctx.llm.complete_json(
            [{"role": "system", "content": _reviewer_system(ctx)}, {"role": "user", "content": user}],
            temperature=0.1,
            # 审校要逐条输出问题（每条带 quote/reason/suggestion），思考型模型
            # 先烧推理额度：6144 实测截断、12288 通过但仍贴边，统一拉到 16384
            max_tokens=16384,
        )
        return data, ""
    except LLMError as exc:
        logger.warning("审校 LLM 失败：%s", exc)
        return {}, f"模型审校失败（{exc}），本轮仅采用规则词库结论。"


async def review_revised_draft(
    ctx: AgentContext,
    draft: Draft,
    plan: Plan | None,
    round_no: int,
    *,
    previous: AuditReportPayload | None,
) -> AsyncIterator[SSEEvent]:
    """人类总编打回重写后的复审。

    与 :func:`run_reviewer` 的差别只在「上下文」：复审要把上一轮判过的问题
    和总编批注一起给红军，让它核验「是不是真改了」，而不是只当新稿重扫一遍。
    评分与判定规则完全相同。
    """
    yield status(ctx, "reviewer", round_no, "running", "红军复审：核验上一轮问题是否真的改到位")

    if previous is not None and previous.issues:
        yield full_message(
            ctx,
            "reviewer",
            round_no,
            f"上一轮有 {len(previous.issues)} 条问题（含 {sum(1 for i in previous.issues if i.severity == 'high')} 条 high）。"
            "先逐条看新稿是否真的改了原句，再看有没有改出新问题。",
            kind="thinking",
        )

    report, tool_payload = await _review(ctx, draft, plan, round_no, max_rounds=round_no)
    yield ctx.event(EventType.TOOL_CALL, "reviewer", round_no, tool_payload)

    ctx.state.audits.append(report)
    yield ctx.event(EventType.AUDIT_REPORT, "reviewer", round_no, report.model_dump())
    yield status(
        ctx,
        "reviewer",
        round_no,
        "done" if report.passed else "rejected",
        f"复审{'通过' if report.passed else '仍未通过'}：{report.score} 分，{len(report.issues)} 条问题",
    )
