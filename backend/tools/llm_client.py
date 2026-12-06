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

from openai import (
    APIError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
)

from config import Settings, get_settings
from schemas import LLMSettings

logger = logging.getLogger("pheme.llm")

# 思考型模型（deepseek-flash 这类默认带推理的）会先把额度花在 reasoning_content 上，
# 上限偏小会让正文被截断甚至 content 为空。两个默认值都按「够用且不浪费」给足。
DEFAULT_MAX_TOKENS = 4096
DEFAULT_JSON_MAX_TOKENS = 16384


class LLMError(RuntimeError):
    """LLM 调用失败，``hint`` 直接给前端展示。"""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.hint = hint


class LLMNotConfigured(LLMError):
    """既没有前端 BYOK 配置、``.env`` 里也没有可用的 Key。"""


@dataclass(frozen=True)
class Completion:
    """一次非流式补全的原始结果。

    ``finish_reason == "length"`` 表示被 ``max_tokens`` 截断；
    ``reasoning_chars`` 是思考型模型推理过程的长短，用来判断额度花在哪了。
    """

    content: str
    finish_reason: str
    reasoning_chars: int = 0


def _as_llm_error(exc: Exception) -> LLMError:
    """把 openai 的异常翻译成带中文提示的 :class:`LLMError`。

    只带异常类型与状态信息，不拼接请求内容——SDK 的异常对象里挂着含
    Authorization 头的请求。
    """
    if isinstance(exc, AuthenticationError):
        return LLMError(
            "模型端点拒绝了这个 API Key（401）。",
            hint="请检查 Key 是否属于该 base_url 对应的服务商。",
        )
    if isinstance(exc, RateLimitError):
        return LLMError("模型服务限流或额度不足（429）。", hint="稍后重试，或换一个模型。")
    if isinstance(exc, APITimeoutError):
        return LLMError("模型调用超时。", hint="网络不稳定，可调大 PHEME_LLM_TIMEOUT。")
    if isinstance(exc, APIError):
        return LLMError(f"模型调用失败：{exc}")
    return LLMError(f"模型调用失败：{type(exc).__name__}")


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

    async def _request(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        max_tokens: int,
        response_format: dict[str, str] | None = None,
    ) -> Completion:
        """发一次补全请求，原样返回内容与结束原因。

        这里**不翻译异常**：``complete_json`` 需要识别 ``BadRequestError``
        来降级 ``response_format``，翻译成 LLMError 就丢掉这个信息了。
        """
        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        response = await self._client.chat.completions.create(**kwargs)
        if not response.choices:
            return Completion("", "")
        choice = response.choices[0]
        content = (choice.message.content or "").strip()
        # 思考型模型把推理过程放在这个字段；截断时它通常很长，是排查的关键线索
        reasoning = getattr(choice.message, "reasoning_content", None) or ""
        return Completion(content, choice.finish_reason or "", len(reasoning))

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.7,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        """一次性取回完整回复。"""
        try:
            result = await self._request(messages, temperature=temperature, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001 - 统一翻译成带 hint 的 LLMError
            raise _as_llm_error(exc) from exc

        if not result.content:
            raise LLMError("模型返回了空结果。")
        if result.finish_reason == "length":
            # 不抛错（调用方也许能接受截断），但必须留痕，否则表现为「莫名少了一半」
            logger.warning(
                "模型输出被截断：max_tokens=%d finish_reason=length len=%d reasoning=%d",
                max_tokens,
                len(result.content),
                result.reasoning_chars,
            )
        return result.content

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
        max_tokens: int = DEFAULT_JSON_MAX_TOKENS,
    ) -> dict[str, Any]:
        """要求模型返回 JSON，解析失败或被截断时自动重试一次。

        三处针对思考型模型的加固：

        - 默认 ``max_tokens=16384``：deepseek-flash 这类模型会先把额度花在推理上，
          2000/8192 实测都会导致 JSON 只剩半截（定向重写这类长输出尤甚）。
        - 默认带 ``response_format={"type": "json_object"}``；个别第三方端点不认
          这个参数会回 400，此时自动去掉它重发，而不是让整轮直接失败。
        - 解析失败（含空内容、``finish_reason=length``）重试 1 次，并把
          ``finish_reason`` 与 ``len(raw)`` 记进日志——不带 Key，便于排查。
        """
        use_json_format = True
        last_error: LLMError | None = None

        for attempt in (1, 2):
            result, use_json_format = await self._request_json_mode(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                use_format=use_json_format,
            )

            if result.content and result.finish_reason != "length":
                try:
                    return parse_json_block(result.content)
                except LLMError as exc:
                    last_error = exc

            logger.warning(
                "第 %d 次 JSON 输出不可用：finish_reason=%s len=%d reasoning=%d",
                attempt,
                result.finish_reason or "(none)",
                len(result.content),
                result.reasoning_chars,
            )
            if result.finish_reason == "length":
                last_error = LLMError(
                    "模型的输出被截断了（finish_reason=length），JSON 不完整。",
                    hint=(
                        f"本次上限 max_tokens={max_tokens}。思考型模型会先消耗推理额度，"
                        "可换非思考模型，或在本服务商允许范围内继续调大上限。"
                    ),
                )

        if last_error is None:
            last_error = LLMError("模型没有返回可解析的 JSON。", hint="已在本次请求内重试一次。")
        raise last_error

    async def _request_json_mode(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        max_tokens: int,
        use_format: bool,
    ) -> tuple[Completion, bool]:
        """带 ``response_format`` 请求；端点不认它就摘掉重发一次。

        Returns:
            (补全结果, 这一次是否真的用了 ``response_format``)。
            调用方把第二个值传回下一次尝试，避免每次都撞同一个 400。
        """
        while True:
            try:
                result = await self._request(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"} if use_format else None,
                )
                return result, use_format
            except BadRequestError as exc:
                if use_format:
                    logger.info("端点不支持 response_format（%s），去掉后重试", type(exc).__name__)
                    use_format = False
                    continue
                raise _as_llm_error(exc) from exc
            except Exception as exc:  # noqa: BLE001 - 统一翻译成带 hint 的 LLMError
                raise _as_llm_error(exc) from exc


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
