"""Align frame plan."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from math import isfinite
from typing import Dict, List, Optional, Tuple
from xytd_cam.core.genesis_client import Info
from xytd_cam.modules._align_frame_geometry import frame_lines, LayerGeometry, middle_groups, VerticalLine
from xytd_cam.ui.contracts import LayerMeta


_LAYER = "mk"
_TEXT = re.compile(r"^\s*(?:#\d+\s+)?#T\s+([^']+?)\s+'((?:\\.|[^'\\])*)'")
_SPEC_RE = re.compile(r"\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+(?=\s*PCS/PNL\b)", re.IGNORECASE)
_LINE_MARGIN = 0.1
_TEXT_MARGIN = 0.3
_BREAK_LAYERS = {"ct", "cb", "ym-1", "ym-2"}
_NO_PROFILE = "当前 Step 未定义有效的拼板外形（Profile），无法计算目标高度。"


@dataclass(frozen=True)
class _Bounds:
    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True)
class _AlignmentPlan:
    profile: _Bounds
    layers: Tuple[str, ...]
    lines: Dict[str, Tuple[VerticalLine, ...]]
    reference_layers: Tuple[str, ...]
    top: float
    cut_y: float
    moving_groups: Dict[str, Tuple[Tuple[float, float], ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class _TextFeature:
    x: float
    y: float
    fontname: str
    polarity: str
    angle: float
    mirror: str
    x_size: float
    y_size: float
    w_factor: float
    text: str


@dataclass
class _TextProgress:
    updated_layers: List[str] = field(default_factory=list)
    broken_layers: List[str] = field(default_factory=list)
    skipped_layers: List[str] = field(default_factory=list)
    spec_text: str = ""
    active_layer: str = ""
    active_action: str = ""
    completed_in_layer: int = 0


def _read_bounds(info: Info, prefix: str) -> Optional[_Bounds]:
    try:
        values = [float(info[prefix + field]) for field in ("xmin", "ymin", "xmax", "ymax")]
    except (KeyError, TypeError, ValueError):
        return None
    xmin, ymin, xmax, ymax = values
    if not all(isfinite(value) for value in values) or xmin > xmax or ymin > ymax:
        return None
    return _Bounds(xmin, ymin, xmax, ymax)


def _alignment_plan(
    profile: _Bounds, geometry: Dict[str, LayerGeometry], frame_layer: str,
) -> _AlignmentPlan:
    references = {name: layer.references for name, layer in geometry.items() if layer.references}
    if references:
        reference = next(iter(references.values()))[0]
        for name, candidates in references.items():
            for candidate in candidates:
                if any(abs(a - b) > 0.01 for a, b in (
                    (reference.xmin, candidate.xmin), (reference.xmax, candidate.xmax),
                    (reference.ymax, candidate.ymax), (reference.inset, candidate.inset),
                )):
                    raise ValueError(f"{name} 层五点定位基准冲突，请核对模板位置。")
        lines = {}
        for name, layer in geometry.items():
            try:
                pair = frame_lines(layer, reference)
            except ValueError as exc:
                raise ValueError(f"{name} 层{exc}") from exc
            if pair:
                lines[name] = pair
        groups = {}
        fixed_group = False
        for name, layer in geometry.items():
            moving, fixed = middle_groups(layer, reference)
            if moving:
                groups[name] = moving
            fixed_group |= fixed
        cut = (reference.ymin + reference.ymax) / 2
        if groups:
            # 整组跟随顶部。框选边界留出最大孔半径和余量，避免中线穿过同一组。
            lowest = min(y for points in groups.values() for _, y in points)
            cut = min(cut, lowest - 2.0)
            # 底部组含相邻标记笔画。缩短后必须仍有空间将两组分开。
            fixed_height = 62.5 if reference.inset > 3 else 94.5
            fixed_top = reference.ymin + (fixed_height if fixed_group else 5.0)
            if lowest - 2.0 + min(0.0, profile.ymax - reference.ymax) <= fixed_top:
                raise ValueError("中部孔组随顶边移动后将进入底部固定区域，请核对目标板高。")
        return _AlignmentPlan(profile, tuple(geometry), lines, tuple(references), reference.ymax, cut, groups)

    # 兼容仅有旧 mk 竖框线的模板，不能将任意层的长线当作边框。
    legacy = geometry.get(frame_layer)
    candidates = [
        item for item in (legacy.verticals if legacy else ())
        if min(abs(item.line.x - x) for x in (profile.xmin, profile.xmax)) <= 2.0
    ]
    if not candidates:
        raise ValueError("未识别到五点定位孔，也未检测到从底边延伸的旧模板竖框线。")
    top = max(item.line.y_top for item in candidates)
    selected = tuple(sorted((item for item in candidates if abs(item.line.y_top - top) <= 0.01),
                            key=lambda item: item.line.x))
    if len(selected) > 2 or (len(selected) == 2 and selected[1].line.x - selected[0].line.x < 4):
        raise ValueError(f"{frame_layer} 层存在重叠或不唯一的旧模板竖框线。")
    return _AlignmentPlan(profile, tuple(geometry), {frame_layer: selected}, (), top, (profile.ymin + top) / 2)


def _coord(value: float) -> str:
    return f"{value:.15g}"


def _parse_text_features(text: str) -> Tuple[_TextFeature, ...]:
    features = []
    for record in text.splitlines():
        match = _TEXT.match(record)
        if not match:
            continue
        raw_fields, content = match.groups()
        fields = raw_fields.split()
        if len(fields) not in (8, 9):
            continue
        x, y, font, polarity, orientation, *mirror_field, x_size, y_size, w_factor = fields
        try:
            tx, ty, xs, ys, weight = map(float, (x, y, x_size, y_size, w_factor))
            if mirror_field:
                mirror_code = mirror_field[0].upper()
                if mirror_code not in ("Y", "N"):
                    continue
                angle = float(orientation) % 360
                mirrored = mirror_code == "Y"
            else:
                orient = int(orientation)
                if not 0 <= orient <= 7:
                    continue
                angle = (orient % 4) * 90
                mirrored = orient >= 4
        except ValueError:
            continue
        if not all(isfinite(value) for value in (tx, ty, xs, ys, weight, angle)):
            continue
        features.append(_TextFeature(tx, ty, font, "negative" if polarity.upper() == "N" else "positive",
                                     angle, "yes" if mirrored else "no", xs, ys, weight, content))
    return tuple(features)


def _fmt_dim(value: float) -> str:
    if abs(value - round(value)) < 0.005:
        return str(round(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def replace_spec_text(original: str, width: float, height: float, pcs: int) -> str:
    return _SPEC_RE.sub(f"{_fmt_dim(width)}*{_fmt_dim(height)}*{pcs}", original, count=1)


def _is_break_text(feature: _TextFeature, mid_y: float) -> bool:
    return feature.y > mid_y and "-fk" in feature.text.lower()


def _is_break_layer(layer: LayerMeta) -> bool:
    return layer.name.lower() in _BREAK_LAYERS and (layer.layer_type or "").lower() != "drill"


def _as_list(value: Optional[object]) -> List[str]:
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) and value else []
