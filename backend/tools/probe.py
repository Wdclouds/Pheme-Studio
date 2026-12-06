"""上游连通性探测：拉取 OpenAI 兼容端点的模型列表。

设置弹窗里的「验证上游」用它。设计要点：

- **复用 openai SDK**：``AsyncOpenAI(...).models.list()`` 已经处理了 URL 拼接、
  鉴权头、响应校验和错误分类，与 ``tools/llm_client.py`` 走同一条代码路径。
  这里只保留产品逻辑：中文提示、去重、生图模型排序。
- **绝不返回 500**：所有失败都收敛成 ``ok=False`` + 一句能看懂的中文原因。
  这是一次探测，用户点它是想知道「配得对不对」，不是想看到堆栈。
- **绝不泄漏 Key**：``api_key`` 只交给 SDK，不进日志、不进响应、不进异常字符串。
  异常只记 ``type(exc).__name__``——SDK 的异常对象里挂着含 Authorization 的请求。
"""

from __future__ import annotations

import logging
import time
from typing import Literal

from tools.search import web_search
from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    NotFoundError,
    PermissionDeniedError,
)

logger = logging.getLogger("pheme.probe")

# 单次探测的超时。用户点了一下按钮在等，10 秒已经算很久了。
PROBE_TIMEOUT = 10.0

# 生图模型的识别词。命中任意一个就算「可能是生图模型」。
# 覆盖：火山方舟 seedream / 硅基流动 flux、kolors / 智谱 cogview /
# OpenAI dall-e、gpt-image / 阿里通义 wanx、qwen-image / 通用的 sd、t2i、image。
IMAGE_HINTS: tuple[str, ...] = (
    "seedream",
    "seededit",
    "flux",
    "cogview",
    "cogvideo",
    "kolors",
    "dall-e",
    "dalle",
    "gpt-image",
    "wanx",
    "image",
    "t2i",
    "text2image",
    "stable-diffusion",
    "sd3",
    "sdxl",
)

ModelKind = Literal["llm", "image"]


def _normalize_base_url(base_url: str) -> str:
    """补协议、去尾部斜杠。

    用户常填 ``api.deepseek.com/v1``（漏 http://）或带一个尾斜杠，
    两者都该能用。返回空字符串表示地址不可用。
    """
    url = (base_url or "").strip()
    if not url:
        return ""
    if not url.lower().startswith(("http://", "https://")):
        url = f"https://{url}"
    return url.rstrip("/")


def _looks_like_image_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return any(hint in lowered for hint in IMAGE_HINTS)


def _order_for_kind(models: list[str], kind: ModelKind) -> list[str]:
    """``kind="image"`` 时把疑似生图模型提前，其余保持上游原顺序。

    用稳定排序：同类之间仍然是上游返回的顺序，不去打乱用户熟悉的排列。
    """
    if kind != "image":
        return models
    return sorted(models, key=lambda m: 0 if _looks_like_image_model(m) else 1)


def _fail(message: str, *, latency_ms: int = 0) -> dict:
    """统一的失败返回。不抛异常，让路由层永远拿得到 200 + ok=false。"""
    return {
        "ok": False,
        "latency_ms": latency_ms,
        "total": 0,
        "models": [],
        "message": message,
    }


async def probe_models(base_url: str, api_key: str, kind: ModelKind = "llm") -> dict:
    """探测上游的模型列表，返回连通状态与模型名。

    Args:
        base_url: 用户填的端点地址（可省略协议，可带尾斜杠）。
        api_key: 该端点的 Key。**只交给 SDK，绝不落日志。**
        kind: ``llm`` 保持上游顺序；``image`` 把疑似生图模型排到前面。

    Returns:
        与 ``ProbeModelsResponse`` 对应的字典。任何失败都是 ``ok=False``，
        不抛异常、不返回 500。
    """
    url = _normalize_base_url(base_url)
    key = (api_key or "").strip()

    if not url:
        return _fail("请先填写接口地址，例如 https://api.deepseek.com/v1")
    if not key:
        return _fail("请先填写 API Key，验证需要它去请求上游")

    # 只记主机名：URL 理论上可能带查询参数，Key 更不能进日志
    host = url.split("//", 1)[-1].split("/", 1)[0]
    started = time.perf_counter()

    # 探测不要重试：用户点了按钮在等，2 次重试只会让失败更慢
    client = AsyncOpenAI(api_key=key, base_url=url, timeout=PROBE_TIMEOUT, max_retries=0)
    try:
        page = await client.models.list()
    except AuthenticationError:
        return _fail(
            "鉴权失败（HTTP 401）。检查 API Key 是否正确、是否属于这个端点。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except PermissionDeniedError:
        return _fail(
            "没有权限读取模型列表（HTTP 403）。这个 Key 可能被限制了范围。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except NotFoundError:
        return _fail(
            f"该地址没有 /models 接口（HTTP 404）。多数端点要求地址以 /v1 结尾，"
            f"当前请求的是 {url}/models。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except APITimeoutError:
        return _fail(
            f"连接 {host} 超时（{PROBE_TIMEOUT:.0f} 秒）。检查地址是否可访问，"
            "国内端点建议在 NO_PROXY 里设为直连。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except APIConnectionError:
        return _fail(
            f"无法连接 {host}。确认地址拼写，以及该域名是否需要走代理。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except APIError as exc:
        # 只记类型名：SDK 的异常对象带着含 Authorization 的请求
        logger.info("探测 %s 失败：%s", host, type(exc).__name__)
        status = getattr(exc, "status_code", None)
        if status == 404:
            return _fail(
                f"该地址没有 /models 接口（HTTP 404）。多数端点要求地址以 /v1 结尾，"
                f"当前请求的是 {url}/models。",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        if isinstance(status, int):
            return _fail(
                f"上游返回 HTTP {status}。确认端点地址与账户状态。",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        return _fail(
            "上游返回的数据不符合 OpenAI 的 /models 格式，可能不是兼容端点。",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001 - 探测不该因为任何异常变成 500
        logger.info("探测 %s 异常：%s", host, type(exc).__name__)
        return _fail(
            f"请求 {host} 失败：{type(exc).__name__}",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    latency = int((time.perf_counter() - started) * 1000)

    models: list[str] = []
    seen: set[str] = set()
    for item in page.data:
        model_id = (item.id or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append(model_id)

    if not models:
        return _fail("上游连通，但返回的模型列表是空的。", latency_ms=latency)

    models = _order_for_kind(models, kind)
    return {
        "ok": True,
        "latency_ms": latency,
        "total": len(models),
        "models": models,
        "message": f"上游连通（{latency}ms），共发现 {len(models)} 个模型",
    }


async def probe_search(
    *,
    search_provider: str = "auto",
    search_api_key: str = "",
    search_domains: str = "",
    llm_base_url: str = "",
    llm_api_key: str = "",
    query: str = "人工智能",
) -> dict:
    """跑一次真实检索，给设置里的「测试信息源」用。

    与 :func:`probe_models` 同一个原则：**永远返回 200 + ok 标志**，失败的原因
    写在 ``message`` 里给人看，不抛异常、不泄漏 Key。

    ``auto`` 模式下如果没有任何 Key 也没有 DeepSeek 端点，会落到免 Key 的 ddgs——
    这不是失败，而是恰好演示了「自动」会选什么。

    Returns:
        与 ``ProbeSearchResponse`` 对应的字典。
    """
    text = (query or "").strip() or "人工智能"
    started = time.perf_counter()

    try:
        found = await web_search(
            text,
            max_results=3,
            llm_base_url=llm_base_url,
            llm_api_key=llm_api_key,
            search_provider=search_provider,
            search_api_key=search_api_key,
            search_domains=search_domains,
        )
    except Exception as exc:  # noqa: BLE001 - 测试接口不该因为任何异常变成 500
        logger.info("信息源测试异常：%s", type(exc).__name__)
        return {
            "ok": False,
            "provider": "",
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "count": 0,
            "samples": [],
            "message": f"检索失败：{type(exc).__name__}",
        }

    latency = int((time.perf_counter() - started) * 1000)
    # 引擎名取结果里的 provider（ddgs / deepseek-search / bocha / tavily）
    if not found.results:
        return {
            "ok": False,
            "provider": found.provider,
            "latency_ms": latency,
            "count": 0,
            "samples": [],
            "message": found.note,
        }

    return {
        "ok": True,
        "provider": found.provider,
        "latency_ms": latency,
        "count": len(found.results),
        "samples": [
            {"title": r.title, "source": r.source, "url": r.url} for r in found.results[:2]
        ],
        "message": found.note,
    }


__all__ = ["probe_models", "probe_search", "IMAGE_HINTS", "ModelKind"]
