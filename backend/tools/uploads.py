"""上传文档的解析与暂存。

为什么把解析结果落盘而不是放进内存：文档要跨请求使用 —— 用户先上传，随后
在选题会里聊几轮，最后才启动 4-Agent。这三个动作是三次独立的 HTTP 请求，
进程内缓存一旦重启或换 worker 就断链。落成 ``{doc_id}.json`` 后，任何一步
都能按 id 取回全文。

清理复用 :func:`tools.assets.prune_assets`：同一套「超过 60 个 / 超过 24 小时
删最旧」的规则，避免两处各写一份清理逻辑、日后只改了一处。

解析只取**纯文本**，不保留版式与图片：下游是「喂给模型当素材」，版式信息只会
白占上下文。
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from pathlib import Path

from config import get_settings
from tools.assets import prune_assets

logger = logging.getLogger("pheme.uploads")

# 单文件上限 10MB。再大就不是「参考文档」而是整本书，解析与上下文都撑不住。
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

# 支持的扩展名 -> 人类可读的类型名（用于错误提示）
SUPPORTED_SUFFIXES: dict[str, str] = {
    ".txt": "纯文本",
    ".md": "Markdown",
    ".pdf": "PDF",
    ".docx": "Word 文档",
}

# 预览长度：给前端在附件芯片与方案卡里展示用，不必回传全文
PREVIEW_CHARS = 200


class UploadError(ValueError):
    """上传被拒绝。``message`` 直接展示给用户。"""


def _decode_text(raw: bytes) -> str:
    """按常见中文编码依次尝试，避免 GBK 文档变成一串乱码。

    顺序是 utf-8 → utf-8-sig（带 BOM）→ gb18030（兼容 GBK/GB2312）。
    全都失败才退回 utf-8 + replace，宁可留几个替换符也不要直接报错。
    """
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_pdf(raw: bytes) -> str:
    """逐页抽文字。扫描件没有文字层，抽出来是空串 —— 交回上层提示用户。"""
    from pypdf import PdfReader  # noqa: PLC0415 - 可选依赖

    reader = PdfReader(io.BytesIO(raw))
    pages: list[str] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - 单页解析失败不该丢弃整份文档
            logger.info("PDF 第 %d 页抽取失败：%s", index, type(exc).__name__)
            continue
        if text.strip():
            pages.append(text.strip())
    return "\n\n".join(pages)


def _extract_docx(raw: bytes) -> str:
    """抽取段落与表格单元格。

    只取 ``document.paragraphs`` 会漏掉表格里的数据，而白皮书、报告类文档
    的核心数字常常正好在表里。
    """
    from docx import Document  # noqa: PLC0415 - 可选依赖

    document = Document(io.BytesIO(raw))
    blocks: list[str] = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            # 合并单元格会在 row.cells 里重复出现，去重后仍保留顺序
            deduped = list(dict.fromkeys(c for c in cells if c))
            if deduped:
                blocks.append(" | ".join(deduped))
    return "\n".join(blocks)


def extract_text(filename: str, raw: bytes) -> str:
    """按扩展名解析出纯文本。

    Raises:
        UploadError: 扩展名不支持、文件为空，或解析后没有任何可读文字。
    """
    if not raw:
        raise UploadError("上传的文件是空的。")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise UploadError(f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限。")

    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        supported = " / ".join(SUPPORTED_SUFFIXES)
        raise UploadError(f"不支持的文件格式 {suffix or '（无扩展名）'}，仅支持 {supported}。")

    try:
        if suffix in (".txt", ".md"):
            text = _decode_text(raw)
        elif suffix == ".pdf":
            text = _extract_pdf(raw)
        else:
            text = _extract_docx(raw)
    except UploadError:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏的文件要变成可读提示
        raise UploadError(f"解析失败：{type(exc).__name__}: {exc}") from exc

    cleaned = text.strip()
    if not cleaned:
        if suffix == ".pdf":
            raise UploadError("这份 PDF 没有可提取的文字层（可能是扫描件），请换成文字版或直接粘贴内容。")
        raise UploadError("文档里没有可提取的文字。")
    return cleaned


def save_document(filename: str, raw: bytes) -> dict:
    """解析并落盘，返回给前端的元信息。

    Returns:
        ``{"doc_id", "filename", "char_count", "preview"}``（不含全文，全文留在磁盘）
    """
    settings = get_settings()
    settings.ensure_dirs()

    text = extract_text(filename, raw)
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    record = {
        "doc_id": doc_id,
        "filename": Path(filename).name,
        "char_count": len(text),
        "text": text,
        "preview": text[:PREVIEW_CHARS],
    }
    target = settings.uploads_dir / f"{doc_id}.json"
    target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    # 每存一份就清一次：超过 60 份或 24 小时的旧文档自动消失
    stats = prune_assets(settings.uploads_dir, max_files=60, max_age_hours=24)
    if stats["removed_by_count"] or stats["removed_by_age"]:
        logger.info("上传文档清理：%d 份被移除，剩余 %d", 
                    stats["removed_by_count"] + stats["removed_by_age"], stats["remaining"])

    return {
        "doc_id": doc_id,
        "filename": record["filename"],
        "char_count": record["char_count"],
        "preview": record["preview"],
    }


def _doc_path(doc_id: str) -> Path:
    """把 doc_id 收敛成确定路径，拒绝任何路径分隔符。"""
    if not doc_id.startswith("doc_") or not doc_id.replace("_", "").isalnum():
        raise UploadError(f"非法的文档 ID：{doc_id}")
    return get_settings().uploads_dir / f"{doc_id}.json"


def load_document(doc_id: str) -> dict | None:
    """按 id 取回文档记录；不存在或已过期清理返回 ``None``。"""
    try:
        path = _doc_path(doc_id)
    except UploadError:
        return None
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("读取上传文档 %s 失败：%s", doc_id, exc)
        return None
    return data if isinstance(data, dict) else None


def load_texts(doc_ids: list[str], *, max_chars_total: int = 24000) -> tuple[str, list[str]]:
    """把若干附件拼成一段素材文本，返回 ``(正文, 文件名列表)``。

    多个附件之间用分隔标题隔开，模型才能分辨数字出自哪一份文档。
    ``max_chars_total`` 是总额度：先到先得，超出部分截断并注明，防止一份
    大文档把整个上下文吃光。``doc_ids`` 里取不到的 id 静默跳过 —— 那通常
    意味着文档超过 24 小时被清理了，不该因此让整次请求失败。
    """
    texts: list[str] = []
    names: list[str] = []
    budget = max_chars_total
    for doc_id in doc_ids:
        record = load_document(doc_id)
        if record is None:
            continue
        name = str(record.get("filename", doc_id))
        body = str(record.get("text", ""))
        names.append(name)
        if budget <= 0:
            texts.append(f"《{name}》（已省略：超出本次上下文额度）")
            continue
        clipped = body[:budget]
        budget -= len(clipped)
        if len(clipped) < len(body):
            clipped += "\n…（后文已截断）"
        texts.append(f"【附件：{name}】\n{clipped}")
    return "\n\n".join(texts), names


def load_summaries(doc_ids: list[str], *, max_chars_each: int = 600) -> tuple[str, list[str]]:
    """附件摘要版，供审校做事实核查依据（不需要全文那么长）。"""
    texts: list[str] = []
    names: list[str] = []
    for doc_id in doc_ids:
        record = load_document(doc_id)
        if record is None:
            continue
        name = str(record.get("filename", doc_id))
        body = str(record.get("text", ""))
        names.append(name)
        texts.append(f"【附件：{name}】\n{body[:max_chars_each]}")
    return "\n\n".join(texts), names
