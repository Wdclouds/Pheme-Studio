"""联网检索：按设置里选的引擎路由，带硬超时与**诚实的空结果**降级。

通道（由 ``search_provider`` 决定）：

- **DeepSeek 纯工具检索**：``POST https://api.deepseek.com/v1/tools/search``。
  优先用独立的 ``search_api_key``；留空时若主模型端点就是 DeepSeek，复用 ``llm_api_key``。
- **博查 Bocha**：``POST https://api.bochaai.com/v1/web-search``，Bearer 鉴权。
- **Tavily**：``POST https://api.tavily.com/search``，key 走请求体，支持 ``include_domains``。
- **ddgs**：免 Key 的多后端检索，逻辑与以前一致。

共同的设计约束：

- **硬超时**：绝不让整场 SSE 卡在一个搜不到的查询上。
- **绝不跨选题串台**：这里**没有任何本地兜底语料**。拿不到就是拿不到：
  ``results=[]``、``provider="search-unavailable"``，并在 ``note`` 里写明原因。
- **不伪造信源**：``source`` 标明引擎与站点，``url`` 是真实链接。
- **域名偏好不能把查询拼坏**：``site:`` 过滤在部分引擎上会把结果打到 0。
  所以带过滤检索为空时会**自动去掉过滤再试一次**，宁可放宽范围也不交白卷。
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Literal

import httpx

from schemas import ToolResult

logger = logging.getLogger("pheme.search")

# 检索硬超时：路演时没人愿意为一个信源卡片等 30 秒
SEARCH_TIMEOUT = 6.0
# 单次 HTTP 检索的超时：比 ddgs 宽一点，它一次就返回，不必逐后端试
HTTP_SEARCH_TIMEOUT = 8.0

DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
BOCHA_SEARCH_URL = "https://api.bochaai.com/v1/web-search"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
# 判断是不是 DeepSeek 端点用的子串。用户可能填 api.deepseek.com 或带 /v1 的完整地址。
DEEPSEEK_HOST_MARK = "deepseek.com"

SearchProvider = Literal["auto", "deepseek", "bocha", "tavily", "ddgs"]

# 引擎的中文名，前端「测试信息源」直接显示
PROVIDER_LABELS: dict[str, str] = {
    "deepseek-search": "DeepSeek 检索",
    "bocha": "博查 Bocha",
    "tavily": "Tavily",
    "ddgs": "DDGS",
}

# 后端优先级。
#
# 这不是拍脑袋的清单，是实测出来的：ddgs 默认的 "auto" 会挨个试
# yahoo / brave / startpage / mojeek，每个都可能卡几秒，一次查询拖到 7 秒以上，
# 正好撞上我们的超时。而单一后端各有各的毛病——duckduckgo 在国内网络下容易被
# 限流（返回 "No results found"），brave 常年 405。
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


def _failed(reason: str, elapsed: float = 0.0) -> SearchResult:
    """显式指定的引擎失败：不回退，如实说明（用户选了它就该看到它的真实状态）。"""
    return SearchResult(results=[], provider="search-error", note=reason, elapsed=elapsed)


def parse_domains(raw: str) -> list[str]:
    """把「gov.cn, people.com.cn」这类输入拆成干净的域名列表。

    容忍中英文逗号、分号、空格，以及误把 ``https://`` 或路径一起贴进来的情况。
    只保留看起来像域名的 token（含点），其余丢弃——拼进查询词里的东西必须干净。
    """
    out: list[str] = []
    for token in re.split(r"[,;，；\s]+", raw or ""):
        host = token.strip().lower()
        if not host:
            continue
        host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", host)
        host = host.split("/", 1)[0].split(":", 1)[0]
        if "." not in host or len(host) < 4:
            continue
        if host not in out:
            out.append(host)
    return out


def _apply_site_filter(query: str, domains: list[str]) -> str:
    """给查询词附加 ``site:`` 过滤。

    单个域名用 ``site:x``；多个域名用 ``(site:a OR site:b)``——这是各家都认的写法。
    调用方必须在 0 结果时去掉过滤重试，见 :func:`web_search`。
    """
    if not domains:
        return query
    if len(domains) == 1:
        return f"{query} site:{domains[0]}"
    clauses = " OR ".join(f"site:{d}" for d in domains)
    return f"{query} ({clauses})"


def _pack(results: list[ToolResult], key: str, elapsed: float, extra: str = "") -> SearchResult:
    """成功返回：结果 + 一行说明（引擎名、条数、耗时、核对提醒）。"""
    label = PROVIDER_LABELS.get(key, key)
    note = f"{label}，{len(results)} 条结果（{elapsed:.1f}s）。结果需人工核对原文与发布时间，不得直接作为事实引用。"
    if extra:
        note = f"{extra}{note}"
    return SearchResult(results=results, provider=key, note=note, elapsed=round(elapsed, 1))


# ---------------------------------------------------------------------------
# 1. DeepSeek 纯工具检索
# ---------------------------------------------------------------------------


async def deepseek_search(query: str, *, max_results: int, api_key: str) -> SearchResult:
    """调 DeepSeek 纯工具检索端点。

    Returns:
        成功 ``provider="deepseek-search"``；失败 ``provider="search-error"``
        与空结果，由调用方决定是否回退。不抛异常。
    """
    started = asyncio.get_running_loop().time()
    try:
        async with httpx.AsyncClient(timeout=HTTP_SEARCH_TIMEOUT) as client:
            response = await client.post(
                DEEPSEEK_SEARCH_URL,
                json={"query": query},
                headers={"Authorization": f"Bearer {api_key}"},
            )
    except httpx.TimeoutException:
        logger.info("DeepSeek 检索超时")
        return _failed("DeepSeek 检索超时", 0.0)
    except Exception as exc:  # noqa: BLE001 - 网络/协议异常一律交给调用方处理
        logger.info("DeepSeek 检索失败（%s）", type(exc).__name__)
        return _failed(f"DeepSeek 检索失败（{type(exc).__name__}）", 0.0)

    elapsed = asyncio.get_running_loop().time() - started
    if response.status_code == 401:
        return _failed("DeepSeek 检索鉴权失败（HTTP 401），检查 Key 是否有效", elapsed)
    if response.status_code != 200:
        logger.info("DeepSeek 检索返回 HTTP %s", response.status_code)
        return _failed(f"DeepSeek 检索返回 HTTP {response.status_code}", elapsed)

    try:
        payload = response.json()
    except ValueError:
        return _failed("DeepSeek 检索返回非 JSON", elapsed)

    raw = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or not raw:
        return _failed("DeepSeek 检索无结果", elapsed)

    results: list[ToolResult] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        site = str(item.get("site_name", "")).strip()
        # date 可能缺失或为 null；直接 str(None)[:10] 会得到字面量 "None"
        raw_date = item.get("date")
        date = str(raw_date).strip()[:10] if raw_date else ""
        source = " · ".join(part for part in (site, date) if part)
        results.append(
            ToolResult(
                title=title[:120],
                url=str(item.get("url", "")).strip(),
                snippet=str(item.get("summary", "")).strip()[:300],
                source=source,
            )
        )
        if len(results) >= max_results:
            break

    if not results:
        return _failed("DeepSeek 检索结果均缺少标题", elapsed)
    return _pack(results, "deepseek-search", elapsed)


# ---------------------------------------------------------------------------
# 2. 博查 Bocha
# ---------------------------------------------------------------------------


async def bocha_search(query: str, *, max_results: int, api_key: str) -> SearchResult:
    """调博查 Web Search API（Bearer 鉴权）。

    响应里条目在 ``data.webPages.value``，字段是 ``name / url / snippet / siteName``。
    """
    started = asyncio.get_running_loop().time()
    try:
        async with httpx.AsyncClient(timeout=HTTP_SEARCH_TIMEOUT) as client:
            response = await client.post(
                BOCHA_SEARCH_URL,
                json={"query": query, "count": max_results, "summary": True},
                headers={"Authorization": f"Bearer {api_key}"},
            )
    except httpx.TimeoutException:
        return _failed("博查检索超时", 0.0)
    except Exception as exc:  # noqa: BLE001
        logger.info("博查检索失败（%s）", type(exc).__name__)
        return _failed(f"博查检索失败（{type(exc).__name__}）", 0.0)

    elapsed = asyncio.get_running_loop().time() - started
    if response.status_code in (401, 403):
        return _failed(f"博查鉴权失败（HTTP {response.status_code}），检查 Key 是否有效", elapsed)
    if response.status_code != 200:
        return _failed(f"博查返回 HTTP {response.status_code}", elapsed)

    try:
        payload = response.json()
    except ValueError:
        return _failed("博查返回非 JSON", elapsed)

    data = payload.get("data") if isinstance(payload, dict) else None
    pages = data.get("webPages") if isinstance(data, dict) else None
    raw = pages.get("value") if isinstance(pages, dict) else None
    if not isinstance(raw, list) or not raw:
        # 博查在「没有命中」时也会 200，只是列表为空
        return _failed("博查无结果", elapsed)

    results: list[ToolResult] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("name", "")).strip()
        if not title:
            continue
        site = str(item.get("siteName", "")).strip()
        raw_date = item.get("datePublished")
        date = str(raw_date).strip()[:10] if raw_date else ""
        source = " · ".join(part for part in (site, date) if part)
        results.append(
            ToolResult(
                title=title[:120],
                url=str(item.get("url", "")).strip(),
                snippet=str(item.get("snippet", "")).strip()[:300],
                source=source,
            )
        )
        if len(results) >= max_results:
            break

    if not results:
        return _failed("博查结果均缺少标题", elapsed)
    return _pack(results, "bocha", elapsed)


# ---------------------------------------------------------------------------
# 3. Tavily
# ---------------------------------------------------------------------------


async def tavily_search(
    query: str, *, max_results: int, api_key: str, domains: list[str]
) -> SearchResult:
    """调 Tavily。它的 ``include_domains`` 是原生参数，不需要往查询词里拼 ``site:``。"""
    started = asyncio.get_running_loop().time()
    body: dict[str, object] = {
        "api_key": api_key,
        "query": query,
        "max_results": max_results,
        "search_depth": "basic",
    }
    if domains:
        body["include_domains"] = domains

    try:
        async with httpx.AsyncClient(timeout=HTTP_SEARCH_TIMEOUT) as client:
            response = await client.post(TAVILY_SEARCH_URL, json=body)
    except httpx.TimeoutException:
        return _failed("Tavily 检索超时", 0.0)
    except Exception as exc:  # noqa: BLE001
        logger.info("Tavily 检索失败（%s）", type(exc).__name__)
        return _failed(f"Tavily 检索失败（{type(exc).__name__}）", 0.0)

    elapsed = asyncio.get_running_loop().time() - started
    if response.status_code in (401, 403):
        return _failed(f"Tavily 鉴权失败（HTTP {response.status_code}），检查 Key 是否有效", elapsed)
    if response.status_code != 200:
        return _failed(f"Tavily 返回 HTTP {response.status_code}", elapsed)

    try:
        payload = response.json()
    except ValueError:
        return _failed("Tavily 返回非 JSON", elapsed)

    raw = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or not raw:
        return _failed("Tavily 无结果", elapsed)

    results: list[ToolResult] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        url = str(item.get("url", "")).strip()
        # Tavily 不给站点名，从 URL 里取主机名当来源
        host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url).split("/", 1)[0]
        results.append(
            ToolResult(
                title=title[:120],
                url=url,
                snippet=str(item.get("content", "")).strip()[:300],
                source=host or "Tavily",
            )
        )
        if len(results) >= max_results:
            break

    if not results:
        return _failed("Tavily 结果均缺少标题", elapsed)
    extra = "已限定优先域名。" if domains else ""
    return _pack(results, "tavily", elapsed, extra)


# ---------------------------------------------------------------------------
# 4. ddgs
# ---------------------------------------------------------------------------


async def _ddgs_search(query: str, *, max_results: int) -> SearchResult:
    """ddgs 多后端检索。"""
    try:
        from ddgs import DDGS  # noqa: PLC0415 - 可选依赖
    except ImportError:
        return _failed("未安装 ddgs 检索库")

    loop = asyncio.get_running_loop()
    started = loop.time()

    def _query_one(backend: str) -> list[dict]:
        # DDGS 是同步库，会被放进线程跑，避免阻塞事件循环
        return list(DDGS(timeout=int(PER_BACKEND_TIMEOUT)).text(query, max_results=max_results, backend=backend))

    raw: list[dict] = []
    used_backend = ""
    for backend in BACKEND_PRIORITY:
        remaining = SEARCH_TIMEOUT - (loop.time() - started)
        # 预算用完了就别再试下一个
        if remaining <= 0.2:
            break
        try:
            got = await asyncio.wait_for(
                asyncio.to_thread(_query_one, backend),
                timeout=min(PER_BACKEND_TIMEOUT, remaining),
            )
        except asyncio.TimeoutError:
            logger.info("检索后端 %s 超时，换下一个", backend)
            continue
        except Exception as exc:  # noqa: BLE001 - 限流/解析/网络异常都换下一个后端
            logger.info("检索后端 %s 失败（%s），换下一个", backend, type(exc).__name__)
            continue
        if got:
            raw, used_backend = got, backend
            break

    elapsed = loop.time() - started
    if not raw:
        return _failed("所有 ddgs 后端均无结果", elapsed)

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
        return _failed("检索返回的条目均缺少标题", elapsed)

    return _pack(results, "ddgs", elapsed)


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------


def _deepseek_key(search_api_key: str, llm_base_url: str, llm_api_key: str) -> str:
    """DeepSeek 检索该用哪把 Key：优先独立配置，留空时复用同端点的模型 Key。"""
    if search_api_key.strip():
        return search_api_key.strip()
    if llm_api_key.strip() and DEEPSEEK_HOST_MARK in llm_base_url.lower():
        return llm_api_key.strip()
    return ""


async def _search_with_domains(
    query: str,
    *,
    max_results: int,
    domains: list[str],
    runner,
) -> SearchResult:
    """带域名过滤先试一次，0 结果时去掉过滤重试。

    ``site:`` 过滤在不少引擎上会把结果打到 0（尤其是把多个 site 用 OR 连起来时）。
    用户填优先域名是想要「优先」，不是「只要这些」——所以宁可放宽也不再交白卷。
    """
    if domains:
        filtered = await runner(_apply_site_filter(query, domains))
        if filtered.results:
            return filtered
        logger.info("带 site: 过滤无结果（%s），去掉过滤重试", filtered.note)
        relaxed = await runner(query)
        if relaxed.results:
            # 说明里点明「过滤没命中，已放宽」，避免用户以为域名偏好生效了
            return SearchResult(
                results=relaxed.results,
                provider=relaxed.provider,
                note=f"优先域名未命中，已放宽为全网结果。{relaxed.note}",
                elapsed=relaxed.elapsed,
            )
        return relaxed
    return await runner(query)


async def web_search(
    query: str,
    *,
    max_results: int = 4,
    llm_base_url: str = "",
    llm_api_key: str = "",
    search_provider: str = "auto",
    search_api_key: str = "",
    search_domains: str = "",
) -> SearchResult:
    """按配置检索一个查询，**保证在超时内返回**。

    Args:
        query: 检索词。空字符串直接返回未检索的空结果，不发请求。
        max_results: 最多返回条数。
        llm_base_url / llm_api_key: 主模型配置，``auto`` 时用来判断能否复用 DeepSeek Key。
        search_provider: ``auto | deepseek | bocha | tavily | ddgs``。
        search_api_key: 检索专用 Key（bocha / tavily 必填，deepseek 可选）。
        search_domains: 逗号分隔的优先域名；空表示全网不限。

    Returns:
        :class:`SearchResult`。只有显式选了 ``tavily`` / ``bocha`` 且失败时返回
        ``provider="search-error"``（如实报错，不偷偷换引擎）；``auto`` 失败会回退 ddgs。
    """
    if not query.strip() or max_results <= 0:
        return _unavailable("未提供检索词")

    domains = parse_domains(search_domains)
    provider = (search_provider or "auto").strip().lower()

    # --- 显式指定 Tavily：原生 include_domains，不走 site: 拼接 ---
    if provider == "tavily":
        key = search_api_key.strip()
        if not key:
            return _failed("已选择 Tavily，但没有填写它的 API Key")
        return await tavily_search(query, max_results=max_results, api_key=key, domains=domains)

    # --- 显式指定博查 ---
    if provider == "bocha":
        key = search_api_key.strip()
        if not key:
            return _failed("已选择博查，但没有填写它的 API Key")
        return await _search_with_domains(
            query,
            max_results=max_results,
            domains=domains,
            runner=lambda q: bocha_search(q, max_results=max_results, api_key=key),
        )

    # --- 显式指定 ddgs ---
    if provider == "ddgs":
        return await _search_with_domains(
            query,
            max_results=max_results,
            domains=domains,
            runner=lambda q: _ddgs_search(q, max_results=max_results),
        )

    # --- DeepSeek：显式选择，或 auto 且具备条件 ---
    ds_key = _deepseek_key(search_api_key, llm_base_url, llm_api_key)
    use_deepseek = provider == "deepseek" or (provider == "auto" and bool(ds_key))

    if use_deepseek:
        if not ds_key:
            return _failed("已选择 DeepSeek 检索，但既没有填它的 Key，主模型也不是 DeepSeek")
        found = await _search_with_domains(
            query,
            max_results=max_results,
            domains=domains,
            runner=lambda q: deepseek_search(q, max_results=max_results, api_key=ds_key),
        )
        if found.results or provider == "deepseek":
            # 显式选了 DeepSeek 就如实返回它的结果（包括失败），不偷偷换成 ddgs
            return found
        logger.info("auto 模式下 DeepSeek 检索未成功（%s），回退 ddgs", found.note)

    # --- auto 的回退 / 显式 ddgs ---
    return await _search_with_domains(
        query,
        max_results=max_results,
        domains=domains,
        runner=lambda q: _ddgs_search(q, max_results=max_results),
    )


__all__ = [
    "web_search",
    "deepseek_search",
    "bocha_search",
    "tavily_search",
    "parse_domains",
    "PROVIDER_LABELS",
    "SearchResult",
    "SearchProvider",
]
