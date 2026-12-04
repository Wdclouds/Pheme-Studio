"""联网检索（ddgs），带硬超时与**诚实的空结果**降级。

设计约束：

- **硬超时 6 秒**：``DDGS().text()`` 是同步库，且它自己的超时参数不保证生效；
  这里把它扔进线程，外面用 ``asyncio.wait_for`` 卡死 6 秒。超时就放弃，
  绝不让整场 SSE 卡在一个搜不到的查询上。
- **绝不跨选题串台**：这里**没有任何本地兜底语料**。曾经的「低空经济样本」
  会让写非遗选题的稿子凭空引用无人机航线，那比没有信源更糟。
  拿不到就是拿不到：``results=[]``、``provider="search-unavailable"``，
  并在 ``note`` 里写明原因，让主笔和读者都知道这一轮没有外部信源。
- **不伪造信源**：真实检索结果的 ``source`` 标明引擎名，``url`` 是真实链接。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from schemas import ToolResult

logger = logging.getLogger("pheme.search")

# 检索硬超时：路演时没人愿意为一个信源卡片等 30 秒
SEARCH_TIMEOUT = 6.0

# 后端优先级。
#
# 这不是拍脑袋的清单，是实测出来的：ddgs 默认的 "auto" 会挨个试
# yahoo / brave / startpage / mojeek，每个都可能卡几秒，一次查询拖到 7 秒以上，
# 正好撞上我们的超时。而单一后端各有各的毛病——duckduckgo 在国内网络下容易被
# 限流（返回 "No results found"），brave 常年 405。
#
# 所以按「实测能出结果且快」的顺序逐个试，每个给独立的短超时，总预算还是 6 秒。
# 换网络环境时只要调整这个元组的顺序即可，不用改逻辑。
BACKEND_PRIORITY: tuple[str, ...] = ("duckduckgo", "yahoo", "brave", "mojeek")
# 单个后端的时间上限：不够快就换下一个，不把预算都耗在第一个上
PER_BACKEND_TIMEOUT = 3.0

# 降级时的统一提示。写清楚「没有外部信源」而不是「用了样本」——
# 前者会让主笔在写作时更谨慎，后者会让人误以为手里有真材料。
_UNAVAILABLE_NOTE = (
    "联网检索不可用（{reason}）。本轮不提供外部信源，正文中的关键数据请人工核对后再引用，"
    "或在设置中确认网络与检索依赖后重试。"
)


@dataclass(frozen=True)
class SearchResult:
    """检索结果。``provider`` 决定前端怎么标注这张卡片。"""

    results: list[ToolResult]
    provider: str
    note: str
    elapsed: float = 0.0


def _unavailable(reason: str, elapsed: float = 0.0) -> SearchResult:
    """检索拿不到结果时的返回值：空列表 + 明确原因。"""
    return SearchResult(
        results=[],
        provider="search-unavailable",
        note=_UNAVAILABLE_NOTE.format(reason=reason),
        elapsed=elapsed,
    )


async def web_search(query: str, *, max_results: int = 4) -> SearchResult:
    """检索一个查询，**保证在 SEARCH_TIMEOUT 内返回**。

    Args:
        query: 检索词。空字符串表示调用方只要一个「当前是否可用」的探测结论，
            此时不会发起网络请求，直接返回未检索的空结果。
        max_results: 最多返回条数。

    Returns:
        :class:`SearchResult`。成功时 ``provider="ddgs"``；任何失败都返回
        ``provider="search-unavailable"`` 与空的 ``results``，不抛异常。
    """
    if not query.strip() or max_results <= 0:
        return _unavailable("未提供检索词")

    try:
        from ddgs import DDGS  # noqa: PLC0415 - 可选依赖
    except ImportError:
        return _unavailable("未安装 ddgs 检索库")

    loop = asyncio.get_running_loop()
    started = loop.time()

    def _query_one(backend: str) -> list[dict]:
        # DDGS 是同步库，会被放进线程跑，避免阻塞事件循环
        return list(DDGS(timeout=int(PER_BACKEND_TIMEOUT)).text(query, max_results=max_results, backend=backend))

    raw: list[dict] = []
    used_backend = ""
    last_error = ""
    for backend in BACKEND_PRIORITY:
        remaining = SEARCH_TIMEOUT - (loop.time() - started)
        # 预算用完了就别再试下一个
        if remaining <= 0.2:
            last_error = last_error or "时间预算用尽"
            break
        try:
            got = await asyncio.wait_for(
                asyncio.to_thread(_query_one, backend),
                timeout=min(PER_BACKEND_TIMEOUT, remaining),
            )
        except asyncio.TimeoutError:
            last_error = f"{backend} 超时"
            logger.info("检索后端 %s 超时，换下一个", backend)
            continue
        except Exception as exc:  # noqa: BLE001 - 限流/解析/网络异常都换下一个后端
            last_error = f"{backend} {type(exc).__name__}"
            logger.info("检索后端 %s 失败（%s），换下一个", backend, type(exc).__name__)
            continue
        if got:
            raw, used_backend = got, backend
            break
        last_error = f"{backend} 无结果"

    elapsed = loop.time() - started
    if not raw:
        return _unavailable(last_error or "所有检索后端均无响应", elapsed)

    results: list[ToolResult] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        href = str(item.get("href", "") or item.get("url", "")).strip()
        if not title:
            continue
        results.append(
            ToolResult(
                title=title[:120],
                url=href,
                snippet=str(item.get("body", "") or item.get("snippet", "")).strip()[:240],
                source=f"ddgs · {used_backend}",
            )
        )
        if len(results) >= max_results:
            break

    if not results:
        return _unavailable("检索返回的条目均缺少标题", elapsed)

    return SearchResult(
        results=results,
        provider="ddgs",
        note=(
            f"实时联网检索（后端 {used_backend}），{len(results)} 条结果（{elapsed:.1f}s）。"
            "结果需人工核对原文与发布时间，不得直接作为事实引用。"
        ),
        elapsed=round(elapsed, 1),
    )
