"""融媒体规范词库扫描器（红军的「硬规则」一翼）+ 可配置热更新。

它是审校 Agent 的第一道闸：不依赖模型、结果确定、可解释。LLM 审查负责
「为什么不对」这层判断，词库负责「哪几个字不该出现」这层事实，两者合并
成 SPEC 3.2 的 ``audit_report.issues``。

## 两层词库

- **基线** ``data/compliance_lexicon.json``：随仓库发布、**只读**，共 23 条。
  内置词条只能被禁用，不能被删除或被改内容——基线是合规定义的锚点。
- **自定义增量** ``outputs/custom_lexicon.json``：用户在前端增删改与开关状态，
  落在已忽略的文件里，不污染 Git。结构：

  ``{"disabled_builtin": ["limit-005", ...], "custom": [ {...}, ... ]}``

`scan_text()` 每次调用都读当前生效的合并结果（按文件 mtime 判缓存），
所以改完词库立刻作用于下一次审校，不需要重启后端。

## 匹配规则

- 词条匹配用 **字面包含**（一条规则可以有多个 ``terms``，任一命中即算命中），
  不做分词。中文分词对「绝对领先全国」这种短语反而会把词切碎，而规范审校
  关心的就是原始字串。
- 同一词条只报第一次出现，避免一篇稿子里「据悉」出现十次就刷十条问题。
- 信源缺失检测按**句子**判断：含百分比/金额/量级断言且整句无信源指示词时给
  一条提示。它只是提示，severity 固定为 low，避免误伤大量正常数据引用。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from schemas import AuditIssue

logger = logging.getLogger("pheme.lexicon")

BASE_DIR = Path(__file__).resolve().parent.parent
LEXICON_PATH = BASE_DIR / "data" / "compliance_lexicon.json"
# 自定义增量放在 outputs/ 下：该目录已在 .gitignore 中，重启不丢、不会进版本库
CUSTOM_PATH = BASE_DIR / "outputs" / "custom_lexicon.json"

# 一条 issue 大约扣多少分。规则命中的是「确定性差错」，权重高于 LLM 的主观点评，
# 这样即使模型宽容，硬规则也能把稿子压到及格线以下。
_SEVERITY_PENALTY = {"high": 14, "medium": 7, "low": 3}

# 量化断言：百分比、金额、倍数、明确量级。命中才去做信源检查。
_QUANT = re.compile(r"(\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*(?:亿元|万元|亿|万|台|架|架次|公里|次)|\d+\s*倍)")
# 句子切分：中文句末标点 + 换行
_SENTENCE_SPLIT = re.compile(r"[。！？!?\n]+")

# 写文件与读合并结果的互斥锁：SSE 会话里可能同时有多个审校在读
_WRITE_LOCK = threading.Lock()


@dataclass(frozen=True)
class LexiconEntry:
    """合并后的一条生效规则（基线 + 自定义 + 开关状态）。"""

    id: str
    category: str
    severity: str
    terms: tuple[str, ...]
    reason: str
    suggestion: str
    enabled: bool = True
    is_custom: bool = False

    def find(self, text: str) -> str | None:
        """返回命中片段（取第一次出现），未命中返回 None。"""
        for term in self.terms:
            if term and term in text:
                return term
        return None

    def to_public(self) -> dict[str, Any]:
        """给 REST 接口的形态（不含内部匹配实现）。"""
        return {
            "id": self.id,
            "category": self.category,
            "severity": self.severity,
            "terms": list(self.terms),
            "reason": self.reason,
            "suggestion": self.suggestion,
            "enabled": self.enabled,
            "is_custom": self.is_custom,
        }


@dataclass(frozen=True)
class ScanResult:
    """扫描结果：问题列表 + 规则分 + 命中统计。"""

    issues: list[AuditIssue]
    score: int
    hits: list[dict[str, Any]]
    scanned_chars: int

    @property
    def worst_severity(self) -> str:
        for level in ("high", "medium", "low"):
            if any(i.severity == level for i in self.issues):
                return level
        return "none"


# ---------------------------------------------------------------------------
# 读：基线 + 自定义增量
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> dict[str, Any]:
    """读 JSON；文件不存在或损坏时返回空 dict，不让一个坏文件废掉整个审校。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("词库文件 %s 读取失败：%s", path, exc)
        return {}
    return raw if isinstance(raw, dict) else {}


def _baseline_entries(raw: dict[str, Any]) -> list[LexiconEntry]:
    entries: list[LexiconEntry] = []
    for item in raw.get("entries", []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        # 基线里每条只有一个 term；自定义词条才会有多个。统一收成 tuple。
        term = str(item.get("term", "")).strip()
        entries.append(
            LexiconEntry(
                id=str(item["id"]),
                category=str(item.get("category", "规范表述")),
                severity=str(item.get("severity", "medium")),
                terms=(term,) if term else (),
                reason=str(item.get("reason", "")),
                suggestion=str(item.get("suggestion", "")),
                enabled=True,
                is_custom=False,
            )
        )
    return entries


def _custom_raw() -> dict[str, Any]:
    """读自定义增量；缺字段时补默认，避免手改坏的 JSON 让接口 500。"""
    raw = _read_json(CUSTOM_PATH)
    disabled = raw.get("disabled_builtin", [])
    custom = raw.get("custom", [])
    return {
        "disabled_builtin": [str(x) for x in disabled] if isinstance(disabled, list) else [],
        "custom": [x for x in custom if isinstance(x, dict)] if isinstance(custom, list) else [],
    }


def _custom_entries(raw: dict[str, Any]) -> list[LexiconEntry]:
    entries: list[LexiconEntry] = []
    for item in raw.get("custom", []):
        terms = item.get("terms", [])
        if not isinstance(terms, list):
            terms = [item.get("term", "")]
        cleaned = tuple(str(t).strip() for t in terms if str(t).strip())
        if not item.get("id") or not cleaned:
            continue
        entries.append(
            LexiconEntry(
                id=str(item["id"]),
                category=str(item.get("category", "自定义")),
                severity=str(item.get("severity", "medium")),
                terms=cleaned,
                reason=str(item.get("reason", "")),
                suggestion=str(item.get("suggestion", "")),
                enabled=bool(item.get("enabled", True)),
                is_custom=True,
            )
        )
    return entries


def _signature() -> tuple[float, float]:
    """两个文件各自的 mtime。任何一个被写，签名就变，缓存随之失效。"""
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    return (_mtime(LEXICON_PATH), _mtime(CUSTOM_PATH))


_CACHE: dict[str, Any] = {"signature": None, "entries": (), "signals": (), "metadata": {}}


def load_lexicon() -> tuple[tuple[LexiconEntry, ...], tuple[str, ...]]:
    """返回当前生效的**全部**规则（含被禁用的）与信源信号词。

    含被禁用的规则是为了让管理接口能如实列出「这条现在关着」；
    ``scan_text`` 自己会跳过 ``enabled=False`` 的条目。
    """
    signature = _signature()
    if _CACHE["signature"] == signature:
        return _CACHE["entries"], _CACHE["signals"]

    base_raw = _read_json(LEXICON_PATH)
    custom_raw = _custom_raw()
    disabled = set(custom_raw["disabled_builtin"])

    base = [
        replace(entry, enabled=entry.id not in disabled)
        for entry in _baseline_entries(base_raw)
    ]
    entries = tuple([*base, *_custom_entries(custom_raw)])
    signals = tuple(base_raw.get("source_missing", {}).get("signal_words", []))
    metadata = {
        "version": base_raw.get("version", ""),
        "updated": base_raw.get("updated", ""),
        "source_note": base_raw.get("source_note", ""),
    }

    _CACHE.update(signature=signature, entries=entries, signals=signals, metadata=metadata)
    return entries, signals


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------


def _find_missing_source(text: str, signals: tuple[str, ...]) -> list[AuditIssue]:
    """找出「有硬数据却没有信源指示词」的句子。

    只对含量化断言的句子生效；报告最多 3 条，避免把整篇文章变成信源清单。
    """
    issues: list[AuditIssue] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        sentence = sentence.strip()
        if len(sentence) < 8 or not _QUANT.search(sentence):
            continue
        if any(sig in sentence for sig in signals):
            continue
        issues.append(
            AuditIssue(
                severity="low",
                category="信源缺失",
                quote=sentence[:40] + ("…" if len(sentence) > 40 else ""),
                reason="该句含具体数字或量级断言，但句内没有可追溯的信源（据…/公告/报告/数据显示）。",
                suggestion="补上发布机构与时间，例如「据某市交通运输局 2026 年 11 月通报」。",
            )
        )
        if len(issues) >= 3:
            break
    return issues


def scan_text(text: str, *, include_source_check: bool = True) -> ScanResult:
    """对一篇稿件做规则扫描，**实时**使用当前启用的规则。

    Args:
        text: 待审稿件的纯文本（markdown 也可，标点会参与句子切分）。
        include_source_check: 是否做信源缺失检测；分镜口播等短文本可关掉。

    Returns:
        :class:`ScanResult`，``score`` 从 100 向下扣，按 severity 加权。
    """
    entries, signals = load_lexicon()
    issues: list[AuditIssue] = []
    hits: list[dict[str, Any]] = []
    penalty = 0

    for entry in entries:
        if not entry.enabled or not entry.terms:
            continue
        quote = entry.find(text)
        if quote is None:
            continue
        issues.append(
            AuditIssue(
                severity=entry.severity,  # type: ignore[arg-type]
                category=entry.category,
                quote=quote,
                reason=entry.reason,
                suggestion=entry.suggestion,
            )
        )
        hits.append(
            {
                "id": entry.id,
                "term": quote,
                "quote": quote,
                "severity": entry.severity,
                "category": entry.category,
            }
        )
        penalty += _SEVERITY_PENALTY.get(entry.severity, 5)

    if include_source_check:
        source_issues = _find_missing_source(text, signals)
        issues.extend(source_issues)
        penalty += _SEVERITY_PENALTY["low"] * len(source_issues)

    score = max(0, 100 - penalty)
    return ScanResult(issues=issues, score=score, hits=hits, scanned_chars=len(text))


# ---------------------------------------------------------------------------
# 管理接口的读写
# ---------------------------------------------------------------------------


def _stats(entries: tuple[LexiconEntry, ...]) -> dict[str, Any]:
    by_category: dict[str, int] = {}
    for entry in entries:
        by_category[entry.category] = by_category.get(entry.category, 0) + 1
    enabled = sum(1 for e in entries if e.enabled)
    return {
        "total": len(entries),
        "enabled": enabled,
        "custom": sum(1 for e in entries if e.is_custom),
        "disabled": len(entries) - enabled,
        "by_category": by_category,
    }


def list_rules() -> dict[str, Any]:
    """全部规则（含禁用）+ 统计。"""
    entries, _ = load_lexicon()
    return {
        "rules": [e.to_public() for e in entries],
        "stats": _stats(entries),
    }


def _write_custom(payload: dict[str, Any]) -> None:
    """原子写自定义增量，并让缓存失效。"""
    CUSTOM_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CUSTOM_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CUSTOM_PATH)
    _CACHE["signature"] = None


def _new_id() -> str:
    return f"custom-{uuid.uuid4().hex[:8]}"


def create_rule(
    *,
    category: str,
    severity: str,
    terms: list[str],
    reason: str = "",
    suggestion: str = "",
) -> dict[str, Any]:
    """追加一条自定义词条并立即生效。"""
    with _WRITE_LOCK:
        raw = _custom_raw()
        rule = {
            "id": _new_id(),
            "category": category.strip() or "自定义",
            "severity": severity if severity in _SEVERITY_PENALTY else "medium",
            "terms": [t.strip() for t in terms if t.strip()],
            "reason": reason.strip(),
            "suggestion": suggestion.strip(),
            "enabled": True,
        }
        raw["custom"].append(rule)
        _write_custom(raw)
    logger.info("新增自定义词条 %s（%s）", rule["id"], "/".join(rule["terms"]))
    return _get_public(rule["id"])


def patch_rule(rule_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """开关启用状态；自定义词条还允许改内容。内置词条不可改内容。

    Raises:
        KeyError: 规则不存在。
        ValueError: 试图修改内置词条的内容。
    """
    with _WRITE_LOCK:
        raw = _custom_raw()
        for item in raw["custom"]:
            if str(item.get("id")) != rule_id:
                continue
            if patch.get("enabled") is not None:
                item["enabled"] = bool(patch["enabled"])
            for field in ("category", "severity", "reason", "suggestion"):
                if patch.get(field) is not None:
                    item[field] = str(patch[field]).strip()
            if patch.get("terms") is not None:
                item["terms"] = [str(t).strip() for t in patch["terms"] if str(t).strip()]
            _write_custom(raw)
            return _get_public(rule_id)

        # 不在自定义里：可能是内置词条
        entries, _ = load_lexicon()
        builtin = next((e for e in entries if e.id == rule_id and not e.is_custom), None)
        if builtin is None:
            raise KeyError(rule_id)

        content_fields = ("category", "severity", "terms", "reason", "suggestion")
        if any(patch.get(f) is not None for f in content_fields):
            raise ValueError("内置词条只能启用/禁用，不能修改内容；如需改判据请新增自定义词条。")

        disabled = set(raw["disabled_builtin"])
        if patch.get("enabled") is True:
            disabled.discard(rule_id)
        elif patch.get("enabled") is False:
            disabled.add(rule_id)
        raw["disabled_builtin"] = sorted(disabled)
        _write_custom(raw)
    return _get_public(rule_id)


def delete_rule(rule_id: str) -> None:
    """删除自定义词条。内置词条不可删（只能禁用）。

    Raises:
        KeyError: 规则不存在。
        ValueError: 目标是内置词条。
    """
    with _WRITE_LOCK:
        raw = _custom_raw()
        kept = [item for item in raw["custom"] if str(item.get("id")) != rule_id]
        if len(kept) == len(raw["custom"]):
            entries, _ = load_lexicon()
            if any(e.id == rule_id and not e.is_custom for e in entries):
                raise ValueError("内置词条不可删除，只能禁用。")
            raise KeyError(rule_id)
        raw["custom"] = kept
        _write_custom(raw)
    logger.info("删除自定义词条 %s", rule_id)


def reset_lexicon() -> dict[str, Any]:
    """清空全部自定义增量，恢复 23 条默认基线。"""
    with _WRITE_LOCK:
        _write_custom({"disabled_builtin": [], "custom": []})
    logger.info("词库已重置为默认基线")
    return list_rules()


def _get_public(rule_id: str) -> dict[str, Any]:
    entries, _ = load_lexicon()
    for entry in entries:
        if entry.id == rule_id:
            return entry.to_public()
    raise KeyError(rule_id)


def lexicon_summary() -> dict[str, Any]:
    """给健康检查 / 元信息接口用的词库摘要。"""
    entries, signals = load_lexicon()
    stats = _stats(entries)
    return {
        "total": stats["total"],
        "enabled": stats["enabled"],
        "custom": stats["custom"],
        "disabled": stats["disabled"],
        "by_category": stats["by_category"],
        "source_signal_words": list(signals),
        "path": str(LEXICON_PATH),
        "custom_path": str(CUSTOM_PATH),
        "version": _CACHE["metadata"].get("version", ""),
    }
