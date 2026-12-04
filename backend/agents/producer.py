"""④ 视觉与视听执行 Agent。

审校通过后才进场。它把文字稿变成**可交付的视听成品**：封面、分镜配图、
试听音频，以及一份给后期/发布用的视听元数据（画幅、时长、BGM 情绪、字幕
安全区、推荐音色）。

## 没有一条参数是写死的

画幅、BGM 情绪、字幕安全区、推荐音色、封面提示词都由一次轻量 LLM 调用按
**当前选题与平台**给出。只有那一次调用失败时，才退到「平台 → 参数」的极简
映射（依然按平台变，不是固定一套）。曾经写死的「克制电子氛围垫底」会让
非遗选题也配上电子乐，那正是这一轮要清掉的东西。

## 配图与配音的诚实边界

- **配图**：没配生图 Key 就返回空 URL + ``image_configured=false``，并给出
  配置引导。不生成 SVG 假装配图 —— 假图比没有图更误导。
- **配音**：走真实 edge-tts；失败时返回合法静音占位并如实标注 ``placeholder``。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from agents.base import AgentContext, full_message, status, stream_message
from agents.writer import Draft
from schemas import AssetReadyPayload, EventType, SSEEvent, StoryboardImage
from tools.assets import prune_assets
from tools.image_gen import ImageResult, generate_image
from tools.tts import VOICES, format_duration, resolve_voice, silenced_speech, synthesize_speech

logger = logging.getLogger("pheme.producer")

_VA = """你是融媒体机构的视听制作负责人。你要为一条已经通过审校的稿件做视听策划。
只输出 JSON：
{
  "thinking": ["2-3 句制作思路，必须结合本条选题的实际内容，不要泛泛而谈"],
  "aspect_ratio": "按平台给的画幅建议，如 9:16（抖音）/ 16:9（公众号内嵌）",
  "bgm_mood": "配乐情绪与乐器建议，一句话，必须贴合选题题材",
  "subtitle_safe_area": "字幕安全区，说明底部/顶部留白比例与原因",
  "recommended_voice": "从给定音色 id 中选一个",
  "cover_prompt": "给文生图模型的封面画面描述，120 字以内，写清主体、场景、光线、构图与风格"
}
音色只能从这些 id 里选：__VOICES__
只输出 JSON。"""

# 用占位符替换而不是 str.format：提示词里本来就有大量 JSON 花括号，
# format() 会把它们当成占位符直接抛 KeyError（视听策划于是永远退回兜底映射）。
_VA_VOICE_SLOT = "__VOICES__"

_VOICE_LABELS = "；".join(f"{v['id']}（{v['name']}·{v['best_for']}）" for v in VOICES)


def _audiovisual_meta(
    draft: Draft,
    platform: str,
    *,
    aspect_ratio: str,
    bgm_mood: str,
    subtitle_safe_area: str,
    voice_id: str,
) -> dict:
    """给发布环节的视听元数据。时长从分镜的 ``8s`` 这类字符串累加得出。"""
    total = 0
    for scene in draft.video_script:
        digits = "".join(ch for ch in scene.duration if ch.isdigit())
        total += int(digits) if digits else 8
    voice_name = next((v["name"] for v in VOICES if v["id"] == voice_id), voice_id)
    return {
        "aspect_ratio": aspect_ratio,
        "estimated_duration": f"{total}s",
        "scene_count": len(draft.video_script),
        "bgm_mood": bgm_mood,
        "subtitle_safe_area": subtitle_safe_area,
        "voice": f"{voice_name}（{voice_id}）",
        "publish_targets": [p.strip() for p in platform.replace("+", "/").split("/") if p.strip()],
        "compliance_note": "发布前需经总编签发；涉数据表述随片附信源链接。",
    }


# ---------------------------------------------------------------------------
# 视听策划：LLM 优先，平台映射兜底
# ---------------------------------------------------------------------------


def _platform_defaults(platform: str, tone: str, topic: str) -> dict:
    """LLM 不可用时的最小映射：**按平台与调性变**，不是固定一套。

    这是兜底而不是主路径，所以只保证「方向不出错」，细节交给模型。
    """
    if "抖音" in platform or "视频" in platform:
        aspect, safe, voice = "9:16（竖版短视频）", "底部 18% 留白，避开平台信息栏与点赞按钮", "zh-CN-XiaoyiNeural"
    elif "小红书" in platform:
        aspect, safe, voice = "3:4 / 9:16（竖版）", "底部 15% 与顶部 12% 留白，避开平台标题栏", "zh-CN-XiaoyiNeural"
    elif "新闻" in platform:
        aspect, safe, voice = "16:9（新闻客户端横版）", "底部 12% 留白，给台标与滚动字幕条", "zh-CN-YunjianNeural"
    else:
        aspect, safe, voice = "16:9（公众号内嵌横版）", "底部 15% 留白，避开微信内嵌播放控件", "zh-CN-YunxiNeural"

    # 调性影响配乐与音色：严肃题材上纪录片男声，网感题材上轻快女声
    if "网感" in tone or "年轻" in tone:
        bgm, voice = "节奏明快的轻电子与前卫鼓点，避免沉重弦乐", "zh-CN-XiaoyiNeural"
    elif "温情" in tone or "叙事" in tone:
        bgm, voice = "钢琴与弦乐为主的温情旋律，克制不煽情", "zh-CN-XiaoxiaoNeural"
    elif "克制" in tone or "冷静" in tone:
        bgm, voice = "低密度氛围铺底与单音色乐器，留白多、不打情绪点", "zh-CN-YunjianNeural"
    else:
        bgm = "与选题题材匹配的器乐配乐，中低频铺底，避免强鼓点压住口播"
    return {
        "thinking": [
            f"按{platform}的平台特性定画幅与字幕安全区，先保证手机上看得清。",
            f"配乐按「{tone}」的调性走：{bgm}。",
            "封面要能在信息流里被一眼认出，画面描述写进生图提示词。",
        ],
        "aspect_ratio": aspect,
        "bgm_mood": bgm,
        "subtitle_safe_area": safe,
        "recommended_voice": voice,
        "cover_prompt": (
            f"新闻深度报道封面，主题：{topic}。"
            "主体清晰、强对比、大量留白，深色背景配暖色强调，编辑设计感，不出现具体人物面孔。"
        ),
    }


async def _plan_audiovisual(ctx: AgentContext, draft: Draft) -> tuple[dict, str]:
    """LLM 动态规划视听参数；失败返回平台映射与一行说明。

    Returns:
        ``(plan_dict, note)``。``note`` 非空表示这轮走的是兜底映射。
    """
    fallback = _platform_defaults(ctx.request.platform, ctx.request.tone, ctx.request.topic)

    if ctx.llm is None:
        return fallback, "未配置模型，视听参数按平台与调性映射生成。"

    narration = "\n".join(f"{s.scene}. {s.visual}｜{s.narration}" for s in draft.video_script)
    user = (
        f"选题：{ctx.request.topic}\n平台：{ctx.request.platform}\n调性：{ctx.request.tone}\n"
        f"稿件标题：{draft.title}\n正文摘要：{draft.article_markdown[:900]}\n\n"
        f"分镜：\n{narration}\n\n请给出本条视频的视听策划。"
    )
    try:
        data = await ctx.llm.complete_json(
            [
                {"role": "system", "content": _VA.replace(_VA_VOICE_SLOT, _VOICE_LABELS)},
                {"role": "user", "content": user},
            ],
            temperature=0.4,
            max_tokens=900,
        )
    except Exception as exc:  # noqa: BLE001 - 策划失败不能让整场制作挂掉
        logger.warning("视听策划 LLM 失败：%s", exc)
        return fallback, f"视听策划模型调用失败（{type(exc).__name__}），已按平台与调性映射生成参数。"

    voice = resolve_voice(str(data.get("recommended_voice", "")))
    thinking = data.get("thinking")
    return (
        {
            "thinking": [str(t) for t in thinking] if isinstance(thinking, list) and thinking else fallback["thinking"],
            "aspect_ratio": str(data.get("aspect_ratio") or fallback["aspect_ratio"]),
            "bgm_mood": str(data.get("bgm_mood") or fallback["bgm_mood"]),
            "subtitle_safe_area": str(data.get("subtitle_safe_area") or fallback["subtitle_safe_area"]),
            "recommended_voice": voice,
            "cover_prompt": str(data.get("cover_prompt") or fallback["cover_prompt"]),
        },
        "",
    )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


async def run_producer(ctx: AgentContext, draft: Draft) -> AsyncIterator[SSEEvent]:
    """产出：状态 -> 视听策划 -> 生图 -> 配音 -> ``asset_ready``。"""
    round_no = draft.round_no
    yield status(ctx, "producer", round_no, "running", "视觉与视听执行开始制作封面、分镜与配音")

    assets_dir: Path = _assets_dir()
    slug = f"{ctx.session_id}-r{round_no}"
    # 生成前先清理：排练多轮后不让目录无限增长（超 60 个或超 24 小时的删最旧）
    prune_assets(assets_dir)

    plan, plan_note = await _plan_audiovisual(ctx, draft)
    for line in plan["thinking"]:
        async for ev in stream_message(ctx, "producer", round_no, line, kind="thinking"):
            yield ev
        await ctx.pace(0.25)
    if plan_note:
        yield full_message(ctx, "producer", round_no, plan_note, kind="warning")

    # --- 封面 ---
    image_cfg = _image_config(ctx)
    image_configured = image_cfg is not None
    cover: ImageResult | None = None
    cover_note = ""
    if image_configured:
        assert image_cfg is not None
        cover = await generate_image(
            plan["cover_prompt"], assets_dir, f"{slug}-cover", **image_cfg
        )
        if cover is None:
            cover_note = "封面生图请求失败（端点或额度问题），本轮未产出封面图。"
        else:
            cover_note = cover.note
    else:
        cover_note = "未配置生图 API，请前往「设置」配置生图接口后即可生成视觉配图。"

    # --- 分镜图 ---
    storyboard: list[StoryboardImage] = []
    if not image_configured:
        # 不生成任何假配图，只保留画面描述供后期对照
        storyboard = [
            StoryboardImage(
                scene=s.scene,
                prompt=s.visual,
                image_url="",
                alt=f"第 {s.scene} 镜：{s.visual[:30]}",
            )
            for s in draft.video_script
        ]
    elif ctx.request.settings.image_scope == "all_scenes":
        assert image_cfg is not None
        results = await asyncio.gather(
            *[
                generate_image(
                    _scene_prompt(s.visual, s.narration),
                    assets_dir,
                    f"{slug}-scene{s.scene:02d}",
                    **image_cfg,
                )
                for s in draft.video_script
            ],
            return_exceptions=True,
        )
        for scene, result in zip(draft.video_script, results):
            img = result if isinstance(result, ImageResult) else None
            storyboard.append(
                StoryboardImage(
                    scene=scene.scene,
                    prompt=scene.visual,
                    image_url=img.url if img else "",
                    alt=f"第 {scene.scene} 镜：{scene.visual[:30]}",
                )
            )
    else:
        storyboard = [
            StoryboardImage(
                scene=s.scene,
                prompt=s.visual,
                image_url="",
                alt=f"第 {s.scene} 镜：{s.visual[:30]}",
            )
            for s in draft.video_script
        ]

    generated_images = (1 if cover else 0) + sum(1 for s in storyboard if s.image_url)
    yield ctx.event(
        EventType.TOOL_CALL,
        "producer",
        round_no,
        {
            "tool": "image_gen",
            "query": draft.title,
            "results": [
                *(
                    [{"title": f"封面 · {cover.provider}", "url": cover.url, "snippet": cover.note, "source": "producer"}]
                    if cover
                    else []
                ),
                *[
                    {"title": f"分镜 {s.scene}", "url": s.image_url, "snippet": s.prompt[:60], "source": "producer"}
                    for s in storyboard
                    if s.image_url
                ],
            ],
            "note": cover_note if not image_configured else f"本轮生成 {generated_images} 张图。{cover_note}",
        },
    )
    await ctx.pace(0.25)

    # --- 配音 ---
    voice_id = resolve_voice(plan["recommended_voice"])
    narration = "\n".join(s.narration for s in draft.video_script)
    if ctx.request.settings.enable_tts:
        speech = await synthesize_speech(narration, assets_dir, f"{slug}-voice", voice=voice_id)
    else:
        speech = silenced_speech(assets_dir, f"{slug}-voice")

    real_duration = speech.duration_seconds if speech.duration_seconds > 0 else None
    audio_hint = format_duration(real_duration) if real_duration else ""
    yield ctx.event(
        EventType.TOOL_CALL,
        "producer",
        round_no,
        {
            "tool": "tts",
            "query": f"{len(narration)} 字口播稿 · {voice_id}",
            "results": [{"title": speech.provider, "url": speech.url, "snippet": speech.note, "source": "producer"}],
            "note": speech.note,
        },
    )
    await ctx.pace(0.25)

    meta = _audiovisual_meta(
        draft,
        ctx.request.platform,
        aspect_ratio=plan["aspect_ratio"],
        bgm_mood=plan["bgm_mood"],
        subtitle_safe_area=plan["subtitle_safe_area"],
        voice_id=voice_id,
    )
    # 有真实时长就用真实时长：分镜表的估算值和实际音频不一致，一点播放器就露馅
    if real_duration:
        meta["estimated_duration"] = f"{format_duration(real_duration)}（音频实测）"

    provider_notes = [cover_note, speech.note]

    payload = AssetReadyPayload(
        cover_image_url=cover.url if cover else "",
        audio_url=speech.url,
        storyboard_images=storyboard,
        audio_duration_hint=audio_hint or meta["estimated_duration"],
        provider_notes=provider_notes,
        image_configured=image_configured,
    )
    ctx.state.assets = payload
    ctx.state.final_round = round_no

    event = ctx.event(EventType.ASSET_READY, "producer", round_no, payload.model_dump())
    event.payload["audiovisual_meta"] = meta
    yield event

    if image_configured:
        media_summary = f"封面 1 张、分镜配图 {sum(1 for s in storyboard if s.image_url)} 张"
    else:
        media_summary = "配图未生成（未配置生图 API）"
    yield full_message(
        ctx,
        "producer",
        round_no,
        f"成品已打包：{media_summary}、"
        f"{'真实播音音频 1 条（' + format_duration(real_duration) + '）' if real_duration else '试听音频 1 条'}。移交总编签发。",
        kind="praise",
    )
    yield status(ctx, "producer", round_no, "done", "视听成品就绪，等待人类总编签发")


def _image_config(ctx: AgentContext) -> dict | None:
    """取出可用的生图配置；没配完整就返回 None（调用方只给配置引导，不造假图）。

    只认请求体透传的 ``settings.image_*``：BYOK 的红线是「用户填了才用」，
    不去偷偷读 ``.env`` 里的回退值，避免演示时莫名其妙产生费用。
    """
    s = ctx.request.settings
    if s.image_api_url and s.image_api_key:
        return {
            "api_base_url": s.image_api_url,
            "api_key": s.image_api_key,
            "model": s.image_api_model,
            "size": "1024x1536",  # 竖版，贴近公众号封面与手机首屏
        }
    return None


def _scene_prompt(visual: str, narration: str) -> str:
    """给分镜图生图用的提示词：画面描述 + 口播基调，避免生成无关图片。"""
    return (
        f"短视频分镜画面：{visual}。口播内容基调：{narration[:80]}。"
        "写实摄影风格，自然光，构图干净，无文字水印，不出现可识别的真实人物面孔。"
    )


def _assets_dir() -> Path:
    """产物目录：从配置读，保证与 ``main.py`` 的静态挂载一致。"""
    from config import get_settings  # 延迟导入，避免 agents 层依赖 config 初始化

    settings = get_settings()
    settings.ensure_dirs()
    return settings.assets_dir
