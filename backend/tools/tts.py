"""播音配音生成（edge-tts，多音色）。

## 音频形态

- 合成成功：真实中文神经拟真 MP3，``provider="edge-tts:<voice>"``；
- 配音开关关闭：一条合法静音 WAV，``provider="placeholder"``（不是空 mp3，
  空字节会让 ``<audio>`` 直接触发 error，看起来像 bug）；
- 合成失败（断网、服务不可达、未装依赖）：同样返回合法静音占位，并在
  ``note`` 里写明为什么没出声、怎么修。**不假装成功**——``provider`` 会如实
  标为 ``placeholder``，调用方据此提示用户。

## 音色

``VOICES`` 是唯一白名单：请求里传的音色不在表里就退回默认云希，
``resolve_voice()`` 负责这一步，避免把用户输入的任意字符串直接丢给 edge-tts。
"""

from __future__ import annotations

import logging
import math
import wave
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("pheme.tts")

# 新闻播报音色：云希（男声，新闻腔）为首选，晓晓（女声，亲和）为备选
VOICE_PRIMARY = "zh-CN-YunxiNeural"
VOICE_FALLBACK = "zh-CN-XiaoxiaoNeural"
VOICE = VOICE_PRIMARY  # 兼容旧引用（/api/meta 会用到）

# 可选中文播音音色。id 直接等于 edge-tts 的 voice 名，前端原样回传即可。
VOICES: tuple[dict[str, str], ...] = (
    {
        "id": "zh-CN-YunxiNeural",
        "name": "云希",
        "gender": "男",
        "style": "新闻播报腔，节奏稳、字正腔圆",
        "best_for": "时政、产业、财经类深度报道",
    },
    {
        "id": "zh-CN-XiaoxiaoNeural",
        "name": "晓晓",
        "gender": "女",
        "style": "温和亲切，叙事感强",
        "best_for": "民生、文化、人物类叙事",
    },
    {
        "id": "zh-CN-YunjianNeural",
        "name": "云健",
        "gender": "男",
        "style": "低沉厚重，纪录片旁白感",
        "best_for": "调查报道、历史与人文专题",
    },
    {
        "id": "zh-CN-XiaoyiNeural",
        "name": "晓伊",
        "gender": "女",
        "style": "轻快有网感，语速偏快",
        "best_for": "短视频口播、平台化内容",
    },
)

_VOICE_IDS = frozenset(v["id"] for v in VOICES)

# 单条试听音频最多合成这么多字：够 5 个镜头口播，又不至于让评委等太久
MAX_SPEAK_CHARS = 1600
# 合成超时（秒）。edge-tts 正常 2 秒内返回，超过这个数就认为网络不行
SYNTH_TIMEOUT = 25.0


@dataclass(frozen=True)
class SpeechResult:
    """一次配音产出。``url`` 是以 ``/api/assets/`` 开头的相对路径。"""

    url: str
    filename: str
    provider: str
    note: str
    duration_seconds: float = 0.0


def resolve_voice(requested: str | None) -> str:
    """把请求里的音色收敛到白名单内；未知值退回默认云希。"""
    if requested and requested in _VOICE_IDS:
        return requested
    return VOICE_PRIMARY


def _placeholder_wav(path: Path, seconds: float = 1.0, rate: int = 22050) -> None:
    """写一个单声道 16bit 静音 WAV。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * frames)


def estimate_duration(text: str) -> float:
    """按中文播音语速估算时长，用于 WordBoundary 缺失时兜底。

    新闻播报约每秒 4.2 字（每分钟 250 字左右）；标点会带来停顿，
    所以按 4.0 字/秒再加 8% 的标点余量。
    """
    chars = len(_clean_for_speech(text))
    if chars == 0:
        return 0.0
    return round(chars / 4.0 * 1.08, 1)


async def synthesize_speech(
    text: str,
    out_dir: Path,
    basename: str,
    *,
    voice: str | None = None,
) -> SpeechResult:
    """把口播稿变成音频文件。

    Args:
        text: 待合成文本（分镜口播拼接后的全文，或用户在总编台改过的版本）。
        out_dir: 产物目录（``settings.assets_dir``）。
        basename: 不含扩展名的文件名前缀，通常带 session_id。
        voice: 目标音色 id；不在白名单内会退回默认云希。

    Returns:
        :class:`SpeechResult`；``provider`` 为 ``edge-tts:<voice>`` 或 ``placeholder``。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    spoken = text.strip()[:MAX_SPEAK_CHARS]
    if not spoken:
        path = out_dir / f"{basename}.wav"
        _placeholder_wav(path, 0.8)
        return SpeechResult(
            url=f"/api/assets/{path.name}",
            filename=path.name,
            provider="placeholder",
            note="口播稿为空，生成了占位音频。",
            duration_seconds=0.8,
        )

    primary = resolve_voice(voice)
    # 主音色之外的备选：先试另一个常用音色，最后才降级
    fallbacks = [VOICE_FALLBACK] if primary != VOICE_FALLBACK else [VOICE_PRIMARY]

    try:
        import edge_tts  # noqa: PLC0415 - 可选依赖，装没装都要能启动
    except ImportError:
        path = out_dir / f"{basename}.wav"
        _placeholder_wav(path)
        return SpeechResult(
            url=f"/api/assets/{path.name}",
            filename=path.name,
            provider="placeholder",
            note="未安装 edge-tts，使用占位音频；执行 `pip install edge-tts` 后即为真实播音。",
            duration_seconds=1.0,
        )

    clean = _clean_for_speech(spoken)
    for candidate in (primary, *fallbacks):
        result = await _synth_with_voice(edge_tts, clean, candidate, out_dir, basename, spoken)
        if result is not None:
            return result
        logger.warning("edge-tts 音色 %s 合成失败，尝试下一个", candidate)

    path = out_dir / f"{basename}.wav"
    _placeholder_wav(path)
    return SpeechResult(
        url=f"/api/assets/{path.name}",
        filename=path.name,
        provider="placeholder",
        note="edge-tts 合成失败（网络或服务不可达），已降级为占位音频；请检查网络后重试。",
        duration_seconds=1.0,
    )


async def _synth_with_voice(
    edge_tts,
    text: str,
    voice: str,
    out_dir: Path,
    basename: str,
    original_text: str,
) -> SpeechResult | None:
    """用一个音色合成；成功返回结果，失败返回 None 让调用方换下一个音色。"""
    import asyncio

    mp3_path = out_dir / f"{basename}.mp3"

    async def _run() -> tuple[int, float]:
        """返回 (字节数, 真实时长秒)。

        ``boundary`` 必须显式指定：edge-tts 默认是 ``SentenceBoundary``，
        它不返回逐词的时间戳，我们就拿不到真实时长只能靠估算。
        """
        comm = edge_tts.Communicate(text, voice, boundary="WordBoundary")
        size = 0
        word_starts: list[float] = []  # 每个词起点（秒）
        word_ends: list[float] = []  # 每个词终点（秒）
        with open(mp3_path, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                    size += len(chunk["data"])
                elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    word_starts.append(chunk["offset"] / 10_000_000)
                    word_ends.append((chunk["offset"] + chunk["duration"]) / 10_000_000)
        # 选「用时间戳算」还是「用边界算」，取大那个，避免最后一个字被截
        if word_starts:
            return size, _pick_duration(word_starts, word_ends)
        return size, 0.0

    try:
        size, duration = await asyncio.wait_for(_run(), timeout=SYNTH_TIMEOUT)
    except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001 - 任何网络/服务异常都降级
        logger.warning("edge-tts(%s) 失败：%s: %s", voice, type(exc).__name__, exc)
        mp3_path.unlink(missing_ok=True)
        return None

    # 太小的文件多半是服务返回了错误页而不是音频
    if size < 2000:
        mp3_path.unlink(missing_ok=True)
        return None

    # 真实时长优先用 WordBoundary；没有就按语速估算
    real_duration = duration if duration > 0 else estimate_duration(original_text)
    duration_note = "（按时间戳实测）" if duration > 0 else "（按语速估算）"

    return SpeechResult(
        url=f"/api/assets/{mp3_path.name}",
        filename=mp3_path.name,
        provider=f"edge-tts:{voice}",
        note=f"真实播音配音已生成（{voice}），时长约 {real_duration:.1f} 秒{duration_note}。",
        duration_seconds=round(real_duration, 1),
    )


def _clean_for_speech(text: str) -> str:
    """去掉 markdown 标记与常见符号，避免被逐字念出来。"""
    table = str.maketrans({"#": "", "*": "", "`": "", ">": "", "|": ""})
    return " ".join(text.translate(table).split())


def _pick_duration(starts: list[float], ends: list[float]) -> float:
    """从逐词时间戳里推出整段音频的时长。

    edge-tts 的最后一个 boundary 往往不覆盖尾部停顿，直接取 ``ends[-1]``
    会系统性地短半拍。所以取「最后词的终点」与「最后词的起点 + 平均词长」
    之间较大的那个，给尾部留一小段。
    """
    if not starts or not ends:
        return 0.0
    last_end = ends[-1]
    spans = [e - s for s, e in zip(starts, ends) if e > s]
    avg_span = sum(spans) / len(spans) if spans else 0.0
    return max(last_end, starts[-1] + avg_span)


def silenced_speech(out_dir: Path, basename: str, seconds: float = 0.8) -> SpeechResult:
    """配音开关关闭时用：给一条合法静音音频，而不是让 ``<audio>`` 拿不到源。"""
    path = out_dir / f"{basename}.wav"
    _placeholder_wav(path, seconds)
    return SpeechResult(
        url=f"/api/assets/{path.name}",
        filename=path.name,
        provider="placeholder",
        note="配音开关已关闭，仅保留占位音频。",
        duration_seconds=seconds,
    )


def format_duration(seconds: float) -> str:
    """把秒数格式化成「1 分 05 秒」/「48 秒」。"""
    total = int(math.ceil(seconds))
    if total < 60:
        return f"{total}s"
    return f"{total // 60}m{total % 60:02d}s"
