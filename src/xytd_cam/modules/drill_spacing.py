"""钻孔间距结果的分类筛选、测量快照解析与标尺定位。"""

from __future__ import annotations

import math
import re
from typing import List, Optional, Tuple

from xytd_cam.core.chklist_utils import category_entries
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.line_ruler import clear_ruler_layer, draw_ruler, plan_ruler
from xytd_cam.ui.contracts import DrillAnalysisRequest, DrillAnalysisResult, DrillSpacingFinding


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
    return tuple((key, screen, sum(counts)) for key, screen, counts in
                 spacing_category_bands(text, issues=issues, holes_only=holes_only))


def spacing_category_bands(
    text: str, *, issues: Optional[List[str]] = None, holes_only: bool = False,
) -> Tuple[Tuple[str, str, Tuple[int, ...]], ...]:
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
            targets[key] = (key, screen, counts)
    if not targets:
        problems.append("分类清单中没有可识别的孔距长度分类。")
    return tuple(item for item in targets.values() if item and sum(item[2]) > 0)


def select_spacing_severity(counts: Tuple[int, ...]) -> Tuple[str, int]:
    """同分类 ERF 区间递增，最严重的非空档包含最小孔距。"""
    if counts and counts[0] > 0:
        return "3", counts[0]
    if len(counts) >= 2 and counts[1] > 0:
        return "2", counts[1]
    return "0", sum(counts)


def _location_step(client, job: str, step: str) -> str:
    if not job or not step:
        raise ValueError("请提供有效的工单与 Step。")
    for name in client.list_steps(job):
        if name.casefold() == step.casefold():
            return name
    raise ValueError(f"工单 {job} 中不存在 Step {step}。")


def clear_spacing_ruler(client, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
    if not ruler_layer:
        return DrillAnalysisResult(True, step)
    try:
        job = (job or "").strip()
        step = _location_step(client, job, (step or "").strip())
        errors = clear_ruler_layer(client, job, step, ruler_layer)
    except (OSError, RuntimeError, ValueError, EOFError) as exc:
        errors = [str(exc)]
    return DrillAnalysisResult(not errors, step, message="；".join(errors),
                               ruler_layer=ruler_layer if errors else "")


def locate_spacing(client, request: DrillAnalysisRequest) -> DrillAnalysisResult:
    job, step = (request.job or "").strip(), (request.step or "").strip()
    ruler = request.ruler_layer or ""
    scope_errors, unit_errors, errors = [], [], []
    try:
        step = _location_step(client, job, step)
        available = {n.casefold(): n for n in drill_layers(client.list_layers(job))}
        names = re.split(r"[,;/]", f"{request.layer},{request.layer2}")
        layers = list(dict.fromkeys(available[n.strip().casefold()] for n in names
                                    if n.strip().casefold() in available))
        if len(layers) > 2:
            raise ValueError("孔距定位最多支持两个钻孔层。")
        try:
            size = float(request.size_mm or 0)
        except (ValueError, TypeError):
            size = 0
        try:
            points = tuple(map(float, (request.x1, request.y1, request.x2, request.y2)))
            plan = plan_ruler(*points, size_mm=size) if layers else None
        except (ValueError, TypeError):
            plan = None
        com = client.checked_com
        with client.command_scope(scope_errors):
            client.open_step(job, step)
            with client.working_units("mm", unit_errors):
                if layers:
                    com("affected_layer", mode="all", affected="no")
                    com("clear_layers")
                    for idx, name in enumerate(layers, 1):
                        com("display_layer", name=name, display="yes", number=str(idx))
                    com("work_layer", name=layers[0])
                if plan:
                    ruler = draw_ruler(client, job, step, layers[0], plan, ruler)
                    if len(layers) == 2:
                        com("clear_layers")
                        for idx, name in enumerate((*layers, ruler), 1):
                            com("display_layer", name=name, display="yes", number=str(idx))
                        com("work_layer", name=layers[0])
                    x1, y1, x2, y2 = points
                    x, y, span = (x1+x2)/2, (y1+y2)/2, plan.span_mm
                else:
                    if ruler:
                        errors.extend(clear_ruler_layer(client, job, step, ruler))
                        if not errors:
                            ruler = ""
                    x, y, span = float(request.x), float(request.y), 2.0
                if not all(math.isfinite(v) for v in (x, y, span)):
                    raise ValueError("孔距定位坐标无效。")
                com("zoom_area", x1=f"{x-span:.4f}", y1=f"{y-span:.4f}",
                    x2=f"{x+span:.4f}", y2=f"{y+span:.4f}")
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, EOFError) as exc:
        errors.append(f"孔距定位失败：{exc}")
    errors.extend(unit_errors)
    errors.extend(scope_errors)
    return DrillAnalysisResult(not errors, step, message="；".join(errors) or "已定位最小孔距。",
                               ruler_layer=ruler)
