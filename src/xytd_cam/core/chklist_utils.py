"""Genesis 检查表探针目录定位、分类清单解析与临时文件清理（零 Qt / 零 shapely 依赖）。"""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

DEFAULT_PROBE_DIR = Path("C:/genesis/share/tmp")
_CATEGORY_LINE = re.compile(
    r"""^\.category\s+(['"])([^'"]*)\1\s+(['"])([^'"]*)\3\s+(.+)$""",
    re.I,
)
_CATEGORY_HEAD = re.compile(r"""^\.category\b\s*['"]?\s*([\w.-]*)""", re.I)


def genesis_roots() -> Tuple[Path, ...]:
    """推断 Genesis 数据根目录（`fw/jobs` 与 `share/tmp` 所在目录）。"""
    roots: List[Path] = []
    for value in (os.environ.get("GENESIS_DIR"), os.environ.get("GENESIS_EDIR")):
        text = (value or "").strip()
        if not text:
            continue
        base = Path(text)
        for candidate in (base, base.parent):
            if candidate not in roots:
                roots.append(candidate)
    for candidate in (Path("C:/genesis"), Path("D:/genesis"), Path("E:/genesis")):
        if candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def resolve_probe_dir(
    probe_dir: Optional[Path] = None,
    *,
    default_dir: Path = DEFAULT_PROBE_DIR,
    roots: Optional[Sequence[Path]] = None,
) -> Path:
    """解析检查表分类清单与快照的临时落盘目录。"""
    if probe_dir is not None and probe_dir != default_dir:
        return probe_dir
    search_roots = genesis_roots() if roots is None else roots
    for root in search_roots:
        for candidate in (root / "share" / "tmp", root / "tmp"):
            if candidate.is_dir():
                return candidate
    return default_dir if probe_dir is None else probe_dir


def category_entries(text: str) -> Iterator[Tuple[str, str, Tuple[int, ...]]]:
    """保留损坏行的分类名。空计数元组表示解析失败，(0,) 表示明确零处。"""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        match = _CATEGORY_LINE.match(line)
        if not match:
            head = _CATEGORY_HEAD.match(line)
            if head:
                yield head[1], "", ()
            continue
        key, screen = match[2].strip(), match[4].strip()
        fields = match[5].split()
        counts: tuple[int, ...] = ()
        if key and screen and fields and all(v.isascii() and v.isdecimal() for v in fields):
            counts = tuple(map(int, fields))
        yield key, screen, counts


def category_rows(text: str) -> Iterator[Tuple[str, str, Tuple[int, ...]]]:
    """兼容仅消费有效行的调用方，保留各档计数。"""
    for key, screen, counts in category_entries(text):
        if counts:
            yield key, screen, counts


def parse_category_catalog(text: str) -> List[Tuple[str, str, int]]:
    """汇总各档计数。损坏的分类行按缺失处理，不得将其当成零处。"""
    return [(key, screen, sum(counts)) for key, screen, counts in category_rows(text)]


def cleanup_probe_entries(entries: Iterable[Path]) -> None:
    """静默清理临时探针文件或目录，不覆盖主流程异常。"""
    for entry in entries:
        try:
            if entry.is_dir():
                shutil.rmtree(str(entry), ignore_errors=True)
            elif entry.exists():
                entry.unlink()
        except OSError:
            logger.warning("清理临时文件失败：%s", entry, exc_info=True)
