"""钻孔间距结果的分类筛选和测量快照解析。"""

from __future__ import annotations

import math
import re
from typing import List, Optional, Tuple

from xytd_cam.core.chklist_utils import category_entries
from xytd_cam.ui.contracts import DrillSpacingFinding


# 严格纯十进制数字（拒绝未知单位后缀、百分号、NaN/Inf 等）
_STRICT_COORD = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_STRICT_NONNEG_NUMBER = re.compile(r"^\+?(?:\d+(?:\.\d+)?|\.\d+)$")


# 仅保留 9 项真实长度间距分类，排除百分比分类 npth2rout_p，避免百分比污染微米最小距离。
DRILL_CATEGORIES: Tuple[Tuple[str, str], ...] = (
    ("via2via", "Via to Via"),
    ("via2pth", "Via to PTH"),
    ("via2npth", "Via to NPTH"),
    ("via2rout", "Via to Rout"),
    ("pth2pth", "PTH to PTH"),
    ("pth2npth", "PTH to NPTH"),
    ("pth2rout", "PTH to Rout"),
    ("npth2npth", "NPTH to NPTH"),
    ("npth2rout", "NPTH to Rout"),
)
DRILL_CATEGORY_KEYS = dict(DRILL_CATEGORIES)


def parse_spacing_snapshot(
    text: str,
    key: str,
    screen: str,
    index: int,
) -> Optional[DrillSpacingFinding]:
    """解析钻孔分析检查的 txt 快照首行：`... <key> <layer> <x> <y> <micron> ...`。

    严格校验数值格式：拒绝带未知单位后缀、百分号、负数或 NaN/Inf 的值。
    """
    lines = (text or "").strip().splitlines()
    if not lines:
        return None
    fields = lines[0].split()
    if len(fields) < 8 or fields[3] != key:
        return None
    x_raw, y_raw, dist_raw = fields[5], fields[6], fields[7]
    if (
        not _STRICT_COORD.fullmatch(x_raw)
        or not _STRICT_COORD.fullmatch(y_raw)
        or not _STRICT_NONNEG_NUMBER.fullmatch(dist_raw)
    ):
        return None
    try:
        x, y, microns = float(x_raw), float(y_raw), float(dist_raw)
    except ValueError:
        return None
    if microns < 0 or not all(math.isfinite(value) for value in (x, y, microns)):
        return None
    return DrillSpacingFinding(
        category=key,
        screen=screen,
        layer=fields[4],
        x=f"{x:.4f}",
        y=f"{y:.4f}",
        distance_um=int(round(microns)),
        index=index,
    )


def spacing_categories(text: str, *, issues: Optional[List[str]] = None,
                       holes_only: bool = False) -> Tuple[Tuple[str, str, int], ...]:
    """只选择明确有测量的长度分类。重复或损坏的分类不参与最小值比较。"""
    problems = issues if issues is not None else []
    targets = {}
    for key, screen, counts in category_entries(text):
        if not key:
            problems.append("钻孔分析分类行缺少可识别的内部名。")
            continue
        if key not in DRILL_CATEGORY_KEYS or (holes_only and key.endswith("2rout")):
            continue
        if key in targets:
            problems.append(f"孔距分类 {key} 重复，无法确认测量数。")
            targets[key] = None
        elif not counts:
            problems.append(f"孔距分类 {key} 名称或计数损坏。")
            targets[key] = None
        else:
            targets[key] = (key, screen, sum(counts))
    if not targets:
        problems.append("分类清单中没有可识别的孔距长度分类。")
    return tuple(item for item in targets.values() if item and item[2] > 0)
