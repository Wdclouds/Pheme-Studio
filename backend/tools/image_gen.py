"""AI 生图（OpenAI 兼容 ``/images/generations``）。

## 边界

- 配了 ``image_api_url`` + ``image_api_key``：调真实生图端点，落盘图片，
  ``provider="image-api"``。
- 没配：**这里不产出任何图像**，返回 ``ImageAttempt(None, 原因)``，由调用方
  （producer）如实告知「未配置生图接口，去设置里配」。
- 调用失败：同样不产出图像，但 ``error`` 带上**真实的失败原因**（HTTP 状态码
  + 端点返回的错误信息摘要，脱敏后），不再用「端点或额度问题」笼统掩盖。

为什么不再用 SVG 假装配图：一张排版好的色块图看起来像成品，评委和读者会
默认「这就是 AI 画的」。没有配置就该看见「没有配置」，不能拿假图占位。

## 尺寸自适应

各家的 ``size`` 取值并不统一。火山方舟的 Seedream 认 ``2K`` / ``4K`` 这类档位
而不是像素值，传 ``1024x1536`` 会直接 400；而 OpenAI 与多数兼容端点又只认
``WxH``。所以按端点挑一个**优先值**，被 400 打回来时再**去掉 size** 让服务端
用它的默认值 —— 比猜第二组像素值更可靠。
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from openai import AsyncOpenAI, BadRequestError

logger = logging.getLogger("pheme.image")

# 火山方舟 / Seedream 认档位而不是像素值；其余端点用像素
SEEDREAM_SIZE = "2K"
DEFAULT_SIZE = "1024x1024"

# 失败原因里可能出现这些，一旦出现就整段替换，避免把 Key 带进事件流
_KEY_PATTERN = re.compile(r"(sk-[A-Za-z0-9_\-]{4,}|Bearer\s+[A-Za-z0-9_\-\.]{8,})")


@dataclass(frozen=True)
class ImageResult:
    """一张成功的配图。``url`` 为 ``/api/assets/`` 相对路径。"""

    url: str
    filename: str
    provider: str
    note: str


@dataclass(frozen=True)
class ImageAttempt:
    """一次生图的完整结果：成功图（或 None）与失败原因。

    把「没生成出来」和「为什么没生成出来」放在一起返回，调用方才能把真实原因
    写进 ``tool_call`` 与 ``provider_notes``，而不是自己编一句笼统的。
    """

    result: ImageResult | None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.result is not None


def _looks_like_seedream(base_url: str, model: str) -> bool:
    """火山方舟端点或 Seedream 系列模型 → 用档位尺寸。"""
    haystack = f"{base_url} {model}".lower()
    return "volces.com" in haystack or "seedream" in haystack


def _scrub(text: str) -> str:
    """去掉可能混进错误信息里的 Key / Bearer 串。"""
    return _KEY_PATTERN.sub("[REDACTED]", text)


def _describe_error(exc: Exception) -> str:
    """把异常翻成一句能定位问题的中文，带 HTTP 状态码，脱敏。

    刻意不拼接异常对象的 ``str()`` 全文（SDK 的异常里挂着含 Authorization 头的
    请求对象），只取状态码与服务端返回的错误摘要。
    """
    if isinstance(exc, BadRequestError):
        body = getattr(exc, "body", None)
        detail = ""
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "")
            elif err:
                detail = str(err)
        detail = _scrub(detail)[:180]
        return f"HTTP 400 参数错误" + (f"：{detail}" if detail else "")
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}（下载生成的图片失败）"
    if isinstance(exc, httpx.TimeoutException):
        return "请求超时"
    return f"{type(exc).__name__}"


async def generate_image(
    prompt: str,
    out_dir: Path,
    basename: str,
    *,
    api_base_url: str = "",
    api_key: str = "",
    model: str = "",
    size: str = "",
) -> ImageAttempt:
    """生成一张配图。

    Args:
        size: 显式指定尺寸；留空时按端点自适应（Seedream → ``2K``，其余 → 像素）。

    Returns:
        :class:`ImageAttempt`。未配置、提示词为空、端点报错都不会抛异常，
        失败原因放在 ``error`` 里交给调用方转述。
    """
    if not (api_base_url and api_key):
        return ImageAttempt(None, "未配置生图 API")
    if not prompt.strip():
        logger.info("生图提示词为空，跳过 %s", basename)
        return ImageAttempt(None, "生图提示词为空")

    preferred = size.strip() or (SEEDREAM_SIZE if _looks_like_seedream(api_base_url, model) else DEFAULT_SIZE)
    out_dir.mkdir(parents=True, exist_ok=True)
    return await _generate_with_api(
        prompt, out_dir, basename, api_base_url, api_key, model, preferred, _looks_like_seedream(api_base_url, model)
    )


async def _generate_with_api(
    prompt: str,
    out_dir: Path,
    basename: str,
    base_url: str,
    api_key: str,
    model: str,
    preferred_size: str,
    allow_drop_size: bool,
) -> ImageAttempt:
    """调用 OpenAI 兼容生图端点；400 时去掉 ``size`` 重试一次。

    用官方 SDK 的 ``images.generate`` 而不是手写 HTTP：鉴权头、重试、超时和
    ``b64_json`` / ``url`` 两种返回形态都由 SDK 处理。
    """
    try:
        async with AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120, max_retries=0) as client:
            item, error = await _request_image(
                client,
                prompt=prompt,
                model=model,
                size=preferred_size,
                allow_drop_size=allow_drop_size,
                basename=basename,
            )
    except Exception as exc:  # noqa: BLE001 - 生图失败绝不能中断成稿流程
        reason = _describe_error(exc)
        logger.warning("生图请求失败（%s）：%s", basename, reason)
        return ImageAttempt(None, reason)

    if item is None:
        return ImageAttempt(None, error or "端点没有返回图片数据")

    # 返回格式随端点而变：b64_json 最常见，也有只给 url 的
    image_path = out_dir / f"{basename}.png"
    try:
        if getattr(item, "b64_json", None):
            image_path.write_bytes(base64.b64decode(item.b64_json))
        elif getattr(item, "url", None):
            async with httpx.AsyncClient(timeout=120) as http:
                data = await http.get(item.url)
                data.raise_for_status()
                image_path.write_bytes(data.content)
        else:
            return ImageAttempt(None, "端点返回既无 b64_json 也无 url")
    except Exception as exc:  # noqa: BLE001
        reason = f"结果落盘失败：{_describe_error(exc)}"
        logger.warning("生图结果落盘失败（%s）：%s", basename, reason)
        return ImageAttempt(None, reason)

    return ImageAttempt(
        ImageResult(
            url=f"/api/assets/{image_path.name}",
            filename=image_path.name,
            provider="image-api",
            note="AI 生图已生成。",
        )
    )


async def _request_image(
    client: AsyncOpenAI,
    *,
    prompt: str,
    model: str,
    size: str,
    allow_drop_size: bool,
    basename: str,
) -> tuple[Any | None, str]:
    """发一次生图请求；400 且允许时去掉 size 再试。

    Returns:
        ``(data[0], "")`` 成功；``(None, 原因)`` 失败。
    """
    def build(with_size: bool) -> dict:
        kwargs: dict = {"prompt": prompt, "n": 1}
        if model:
            kwargs["model"] = model
        if with_size:
            kwargs["size"] = size
        return kwargs

    try:
        resp = await client.images.generate(**build(True))  # type: ignore[call-overload]
        return (resp.data[0] if resp.data else None), ""
    except BadRequestError as exc:
        if not allow_drop_size:
            return None, _describe_error(exc)
        # 400 最常见的原因就是端点不认这个 size；去掉它让服务端用默认值
        logger.info("生图端点不接受 size=%s（%s），去掉后重试", size, basename)
        try:
            resp = await client.images.generate(**build(False))  # type: ignore[call-overload]
            return (resp.data[0] if resp.data else None), ""
        except Exception as retry_exc:  # noqa: BLE001
            return None, _describe_error(retry_exc)
    except Exception as exc:  # noqa: BLE001
        return None, _describe_error(exc)
