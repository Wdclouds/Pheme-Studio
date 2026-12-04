"""统一 LLM 客户端（BYOK）。

对应 SPEC 第 1 节红线：**任何凭据都不写死在代码里**。解析顺序永远是

1. 请求体 ``settings.llm_base_url / llm_api_key / llm_model``（前端设置弹窗）
2. ``.env`` 里的 ``PHEME_LLM_*``（本地开发回退）
3. 无可用凭据 → 抛 :class:`LLMNotConfigured`，由编排器决定退回 Demo 或报错

openai>=3.0 默认使用 HTTPX2 作为传输层，因此这里**不注入**自定义
``http_client``，避免把 1.x 的 ``httpx.AsyncClient`` 塞进 3.x 客户端。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from openai import APIError, APITimeoutError, AsyncOpenAI, AuthenticationError, RateLimitError

from config import Settings, get_settings
from schemas import LLMSettings

logger = logging.getLogger("pheme.llm")


class LLMError(RuntimeError):
    """LLM 调用失败，``hint`` 直接给前端展示。"""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class LLMNotConfigured(LLMError):
    """既没有前端 BYOK 配置、``.env`` 里也没有可用的 Key。"""


@dataclass(frozen=True)
class ResolvedLLM:
    """一次请求最终生效的模型配置。"""

    base_url: str
    api_key: str
    model: str

    @property
    def display(self) -> str:
        return f"{self.model} @ {self.base_url}"


def resolve_llm(settings: LLMSettings, env: Settings | None = None) -> ResolvedLLM:
    """前端优先、``.env`` 回退，返回本次请求要用的模型配置。"""
    env = env or get_settings()
    base_url = (settings.llm_base_url or env.llm_base_url).strip()
    api_key = (settings.llm_api_key or env.llm_api_key).strip()
    model = (settings.llm_model or env.llm_model).strip()

    if not api_key:
        raise LLMNotConfigured(
            "未配置 LLM API Key。",
            hint="请在前端「设置」中填写 Key，或在 backend/.env 中设置 PHEME_LLM_API_KEY。",
        )
    if not base_url:
        raise LLMNotConfigured(
            "未配置 LLM Base URL。",
            hint="例如 DeepSeek 填 https://api.deepseek.com/v1。",
        )
    if not model:
        raise LLMNotConfigured("未配置 LLM 模型名。", hint="例如 deepseek-flash 或 gpt-4o-mini。")
    return ResolvedLLM(base_url=base_url, api_key=api_key, model=model)


class LLMClient:
    """按 (base_url, api_key) 复用底层 AsyncOpenAI 连接池。"""

    _clients: dict[tuple[str, str], AsyncOpenAI] = {}

    def __init__(self, resolved: ResolvedLLM, env: Settings | None = None) -> None:
        self.config = resolved
        env = env or get_settings()
        key = (resolved.base_url, resolved.api_key)
        client = self._clients.get(key)
        if client is None:
            # 不传 http_client：openai 3.x 自带 HTTPX2 传输层。
            client = AsyncOpenAI(
                api_key=resolved.api_key,
                base_url=resolved.base_url,
                timeout=env.llm_timeout,
                max_retries=env.llm_max_retries,
            )
            self._clients[key] = client
        self._client = client

    # -- 基础能力 ---------------------------------------------------------

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 2400,
    ) -> str:
        """一次性取回完整回复。"""
        try:
            response = await self._client.chat.completions.create(
                model=self.config.model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except AuthenticationError as exc:
            raise LLMError(
                "模型端点拒绝了这个 API Key（401）。",
                hint="请检查 Key 是否属于该 base_url 对应的服务商。",
            ) from exc
        except RateLimitError as exc:
            raise LLMError("模型服务限流或额度不足（429）。", hint="稍后重试，或换一个模型。") from exc
        except APITimeoutError as exc:
            raise LLMError("模型调用超时。", hint="网络不稳定，可调大 PHEME_LLM_TIMEOUT。") from exc
        except APIError as exc:
            raise LLMError(f"模型调用失败：{exc}") from exc

        if not response.choices:
            raise LLMError("模型返回了空结果。")
        return (response.choices[0].message.content or "").strip()

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 2400,
    ) -> AsyncIterator[str]:
        """逐段产出的流式回复，供 SSE ``agent_message`` 打点。"""
        try:
            stream = await self._client.chat.completions.create(
                model=self.config.model,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
        except AuthenticationError as exc:
            raise LLMError("模型端点拒绝了这个 API Key（401）。", hint="检查 Key 与服务商是否匹配。") from exc
        except RateLimitError as exc:
            raise LLMError("模型服务限流或额度不足（429）。", hint="稍后重试。") from exc
        except APIError as exc:
            raise LLMError(f"模型流式调用失败：{exc}") from exc

        try:
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                piece = getattr(delta, "content", None)
                if piece:
                    yield piece
        finally:
            await stream.close()

    async def complete_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 2000,
    ) -> dict[str, Any]:
        """要求模型返回 JSON，并剥离 ```json 围栏后解析。"""
        raw = await self.complete(messages, temperature=temperature, max_tokens=max_tokens)
        return parse_json_block(raw)


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_block(raw: str) -> dict[str, Any]:
    """从模型回复中抠出第一个 JSON 对象。

    模型常在 JSON 外包 ```json 围栏或加一句「以下是结果」，这里两种都处理；
    仍然解析不了就抛错，让上层降级到规则结果，而不是把半截文本当数据。
    """
    text = raw.strip()
    fenced = _JSON_FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"data": data}
    except json.JSONDecodeError:
        pass

    # 退一步：找第一个 '{' 到最后一个 '}' 之间的片段
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else {"data": data}
        except json.JSONDecodeError as exc:
            raise LLMError("模型没有返回可解析的 JSON。", hint="将在下一轮重试或降级到规则审校。") from exc
    raise LLMError("模型没有返回可解析的 JSON。", hint="将在下一轮重试或降级到规则审校。")
