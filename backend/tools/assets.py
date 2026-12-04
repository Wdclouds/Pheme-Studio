"""产物目录清理。

每次生成新产物前调用，防止排练十几次后 ``outputs/assets/`` 堆到几百个
SVG/MP3。两条规则同时生效，取并集删除：

- **数量**：文件数超过 ``max_files`` 时，按修改时间从旧到新删到限额以内；
- **时限**：修改时间早于 ``max_age_hours`` 的文件一律删掉。

保守的地方：只删 ``assets_dir`` 直接子目录下的普通文件，不递归、不删目录。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

logger = logging.getLogger("pheme.assets")

DEFAULT_MAX_FILES = 60
DEFAULT_MAX_AGE_HOURS = 24


def prune_assets(
    assets_dir: Path,
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> dict[str, int]:
    """清理产物目录，返回删了多少。

    Returns:
        ``{"removed_by_age": n, "removed_by_count": n, "remaining": n}``
    """
    stats = {"removed_by_age": 0, "removed_by_count": 0, "remaining": 0}
    if not assets_dir.is_dir():
        return stats

    files: list[tuple[Path, float]] = []
    for entry in assets_dir.iterdir():
        try:
            if entry.is_file():
                files.append((entry, entry.stat().st_mtime))
        except OSError:
            # 文件正被读取/删除中，跳过即可
            continue

    now = time.time()
    cutoff = now - max_age_hours * 3600

    # 先按时限
    survivors: list[tuple[Path, float]] = []
    for path, mtime in files:
        if mtime < cutoff:
            if _safe_unlink(path):
                stats["removed_by_age"] += 1
            continue
        survivors.append((path, mtime))

    # 再按数量：旧的先删
    if len(survivors) > max_files:
        survivors.sort(key=lambda item: item[1])
        overflow = len(survivors) - max_files
        for path, _ in survivors[:overflow]:
            if _safe_unlink(path):
                stats["removed_by_count"] += 1
        survivors = survivors[overflow:]

    stats["remaining"] = len(survivors)
    if stats["removed_by_age"] or stats["removed_by_count"]:
        logger.info(
            "产物清理：按时限删 %d，按数量删 %d，剩余 %d",
            stats["removed_by_age"],
            stats["removed_by_count"],
            stats["remaining"],
        )
    return stats


def _safe_unlink(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except OSError:
        return False
