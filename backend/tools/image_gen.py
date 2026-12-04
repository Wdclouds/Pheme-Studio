"""AI 生图（OpenAI 兼容 ``/images/generations``）。

## 边界

- 配了 ``image_api_url`` + ``image_api_key``：调真实生图端点，落盘 PNG/JPG，
  ``provider="image-api"``。
- 没配：**这里不产出任何图像**，返回 ``None``，由调用方（producer）如实
  告知「未配置生图接口，去设置里配」，前端显示引导提示。
- 调用失败：同样返回 ``None``，``note`` 带上失败原因。

为什么不再用 SVG 假装配图：一张排版好的色块图看起来像成品，评委和读者会
默认「这就是 AI 画的」。没有配置就该看见「没有配置」，不能拿假图占位。
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from pathlib import Path

import httpx
from openai import AsyncOpenAI

logger = logging.getLogger("pheme.image")


@dataclass(frozen=True)
class ImageResult:
    """一张配图产出。``url`` 为 ``/api/assets/`` 相对路径。"""

    url: str
    filename: str
    provider: str
    note: str


async def generate_image(
    prompt: str,
    out_dir: Path,
    basename: str,
    *,
    api_base_url: str = "",
    api_key: str = "",
    model: str = "",
    size: str = "1024x1024",
) -> ImageResult | None:
    """生成一张配图。

    Returns:
        成功时返回 :class:`ImageResult`；未配置或调用失败返回 ``None``，
        调用方据此标记 ``image_configured`` 并给出配置引导。
    """
    if not (api_base_url and api_key):
        return None
    if not prompt.strip():
        logger.info("生图提示词为空，跳过 %s", basename)
        return None

    out_dir.mkdir(parents=True, exist_ok=True)
    return await _generate_with_api(prompt, out_dir, basename, api_base_url, api_key, model, size)


async def _generate_with_api(
    prompt: str,
    out_dir: Path,
    basename: str,
    base_url: str,
    api_key: str,
    model: str,
    size: str,
) -> ImageResult | None:
    """调用 OpenAI 兼容生图端点。

    用官方 SDK 的 ``images.generate`` 而不是手写 HTTP：鉴权头、重试、
    超时和 ``b64_json`` / ``url`` 两种返回形态都由 SDK 处理。
    """
    try:
        async with AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=120) as client:
            kwargs: dict = {"prompt": prompt, "size": size, "n": 1}
            if model:
                kwargs["model"] = model
            resp = await client.images.generate(**kwargs)  # type: ignore[call-overload]
            item = resp.data[0] if resp.data else None
    except Exception as exc:  # noqa: BLE001 - 生图失败绝不能中断成稿流程
        logger.warning("生图请求失败（%s）：%s", basename, exc)
        return None

    if item is None:
        return None

    # 返回格式随端点而变：b64_json 最常见，也有只给 url 的
    suffix = ".png"
    image_path = out_dir / f"{basename}{suffix}"
    try:
        if getattr(item, "b64_json", None):
            image_path.write_bytes(base64.b64decode(item.b64_json))
        elif getattr(item, "url", None):
            async with httpx.AsyncClient(timeout=120) as client:
                data = await client.get(item.url)
                data.raise_for_status()
                image_path.write_bytes(data.content)
        else:
            logger.warning("生图返回既无 b64_json 也无 url（%s）", basename)
            return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("生图结果落盘失败（%s）：%s", basename, exc)
        return None

    return ImageResult(
        url=f"/api/assets/{image_path.name}",
        filename=image_path.name,
        provider="image-api",
        note="AI 生图已生成。",
    )
