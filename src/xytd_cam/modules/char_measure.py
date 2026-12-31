"""只读选区测量。分组和油墨包络沿用字符加工的几何口径。"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import replace
from statistics import median, multimode
from typing import Sequence

from xytd_cam.contracts import CharSelectionInfo

from .char_geometry import (
    DEFAULT_SPACING, _CharBox, _FeatureGeom, _TextMeta, _bbox_from_points, _connected_boxes,
    _merge_split_strokes, _parse_feature_geoms, _parse_text_metas, rotate_point_cw,
)
from .char_layout import _decide_group_orientation, _merge_overlapping_components, _split_component_groups


def _orientation(axis: str, angle: float) -> str:
    if axis == "Y":
        return "正立竖排"
    angle = abs(angle) % 180
    if not angle:
        return "横排 0°"
    if angle == 90:
        return "竖排 90°"
    return f"斜排 {angle:g}°"


def _multi(info: CharSelectionInfo, count: int) -> CharSelectionInfo:
    return replace(info, status="multi_group", group_count=count,
                   message=f"检测到 {count} 组不同位置字符，请每次只框选一组文字")


def _text_groups(metas: Sequence[_TextMeta]) -> int:
    """按文字基线投影，仅合并同向、共线且首尾相近的文字对象。"""
    rows = {}
    for m in metas:
        x, y = rotate_point_cw(m.x, m.y, 0, 0, -m.angle_deg)
        if m.mirror:
            x = -x
        rows.setdefault((round(m.angle_deg, 3), m.mirror), []).append(
            (x, y, m.x_size * max(1, len(m.text)), m.y_size)
        )
    count = 0
    for row in rows.values():
        lines = []
        for x, y, width, height in sorted(row):
            for i, (end, base, h) in enumerate(lines):
                if abs(y - base) <= max(0.01, 0.2 * min(h, height)) and x - end <= max(0.5, h, height):
                    lines[i] = max(end, x + width), base, height
                    break
            else:
                lines.append((x + width, y, height))
        count += len(lines)
    return count


def _measure_text(info: CharSelectionInfo, metas: Sequence[_TextMeta]) -> CharSelectionInfo:
    if len(metas) != info.selected_count or any(m.y_size <= 0 for m in metas):
        return replace(info, status="unsupported", message="无法读取原文字尺寸")
    groups = _text_groups(metas)
    if groups > 1:
        return _multi(info, groups)
    ref = max(metas, key=lambda m: m.y_size)
    dot = ref.w_factor * 0.3048
    count = sum(max(1, len(m.text.strip())) for m in metas)
    return replace(
        info, status="ok", group_count=1, char_count=count, height=round(ref.y_size, 3),
        dot_diameter=round(dot, 3) if 0.01 <= dot <= 5.0 else None,
        orientation_label=_orientation("X", ref.angle_deg),
        message="原文字未打散，间距保持当前值" if count > 1 else "单字无间距，保持当前值",
    )


def _diameter(geom: _FeatureGeom) -> float | None:
    match = re.fullmatch(r"[rs](\d+(?:\.\d+)?)", geom.symbol, re.I)
    if match:
        dot = float(match[1]) / 1000
        if math.isfinite(dot) and dot > 0:
            return dot
    return None


def _aligned_boxes(geoms, radii, dot, axis, angle) -> list[_CharBox]:
    aligned = []
    for g in geoms:
        points = tuple(rotate_point_cw(x, y, 0, 0, angle) for x, y in g.points)
        segments = tuple(
            (*rotate_point_cw(x, y, 0, 0, angle), *rotate_point_cw(u, v, 0, 0, angle))
            for x, y, u, v in g.segments
        )
        aligned.append(replace(g, points=points, segments=segments, bbox=_bbox_from_points(points)))
    components = _connected_boxes(aligned, radii=radii, dot_diameter=dot)
    boxes = _merge_split_strokes(list(components), axis)
    return sorted(boxes, key=lambda b: b.xmin if axis == "X" else b.ymin)


def _spacing(boxes: Sequence[_CharBox], axis: str, notes: list[str]) -> float | None:
    if len(boxes) < 2:
        notes.append("单字无间距，保持当前值")
        return None
    gap = median(
        b.ink_xmin - a.ink_xmax if axis == "X" else b.ink_ymin - a.ink_ymax
        for a, b in zip(boxes, boxes[1:])
    )
    if gap < -1e-9:
        notes.append("当前字符偏近或粘连")
    return round(max(0.0, gap), 3)


def selection_reading(work: str, selected: int, raw: str, last_token: str) -> CharSelectionInfo:
    """不同读取入口共用选区标识。同层同数量换选仍按完整 FEATURES 区分。"""
    if not work or selected <= 0:
        token = f"{work}:0"
        return CharSelectionInfo(work_layer=work, selection_token=token, changed=token != last_token)
    signature = hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    token = f"{work}:{selected}:{signature}"
    info = CharSelectionInfo(work, selected, token, changed=token != last_token)
    return measure_selection(raw, info) if info.changed else info


def measure_selection(raw: str, info: CharSelectionInfo) -> CharSelectionInfo:
    geoms = _parse_feature_geoms(raw)
    kinds = {g.kind for g in geoms}
    if not geoms or len(geoms) != info.selected_count or kinds - {"L", "A", "P", "T", "S"}:
        return replace(info, status="unsupported", message="选区图元不完整或类型不支持")
    if kinds == {"T"}:
        return _measure_text(replace(info, source_kind="text"), _parse_text_metas(raw))
    if "T" in kinds:
        return replace(info, status="unsupported", source_kind="mixed", message="原文字与图形混选，无法准确测量")

    kind = "surface" if kinds == {"S"} else "mixed" if "S" in kinds else "strokes"
    info = replace(info, source_kind=kind)
    diameters = [_diameter(g) for g in geoms]
    values = [d for d in diameters if d is not None]
    dot = median(multimode(values)) if values else 0.0
    radii = [0.0 if g.kind == "S" else (d or dot) / 2 for g, d in zip(geoms, diameters)]
    components = _merge_overlapping_components(_connected_boxes(geoms, dot_diameter=dot, radii=radii))
    groups = _split_component_groups(components, dot_diameter=dot, spacing=DEFAULT_SPACING)
    if len(groups) > 1:
        return _multi(info, len(groups))
    axis, angle = _decide_group_orientation(
        components, geoms, range(len(geoms)), direction="AUTO", text_angle_cw=None,
    )
    boxes = _aligned_boxes(geoms, radii, dot, axis, angle)
    candidates = [b for b in boxes if b.height > 1e-6]
    ref = max(candidates or boxes, key=lambda b: (b.ink_height, b.height))
    notes = []
    if kind == "surface":
        notes.append("Surface 无 D 码，保持当前值")
    elif not values:
        notes.append("无法识别线宽，D 码保持当前值")
    elif max(values) - min(values) > 0.005 + 1e-9:
        notes.append(f"含多种线宽，取主值 {dot:.3f}mm")
    spacing = _spacing(boxes, axis, notes)
    return replace(
        info, status="ok", group_count=1, char_count=len(boxes), height=round(ref.ink_height, 3),
        dot_diameter=round(dot, 3) if dot else None, spacing=spacing,
        orientation_label=_orientation(axis, angle), message="；".join(notes),
    )
