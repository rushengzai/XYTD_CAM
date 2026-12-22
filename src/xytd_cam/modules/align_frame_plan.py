"""Align frame plan."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Dict, List, Optional, Tuple
from xytd_cam.core.genesis_client import Info
from xytd_cam.modules._align_frame_geometry import (
    matches_moved_right, matches_moved_top, unchanged_horizontals,
    frame_edges, has_x_cut_crossing_line, HorizontalLine, LayerGeometry, middle_groups, VerticalLine,
)
from xytd_cam.ui.contracts import AlignFrameContext, AlignFrameResult, LayerMeta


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
    horizontal_lines: Dict[str, Tuple[HorizontalLine, ...]] = field(default_factory=dict)
    left: float = 0.0
    right: float = 0.0
    cut_x: float = 0.0
    delta_x: float = 0.0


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
        delta_x = round(profile.xmax - reference.xmax, 6)
        need_x = abs(delta_x) >= 0.01
        cut_x = max((reference.xmin + reference.xmax) / 2, reference.xmax - 53.0)
        if abs(reference.xmin - profile.xmin) > 0.01:
            raise ValueError("模板左边界与当前 Profile 左边界不一致，无法安全对齐宽度，请核对模板位置。")
        if need_x:
            if profile.xmax - profile.xmin < 100:
                raise ValueError("目标板宽小于 100 mm，无法安全对齐宽度。")
            if cut_x + min(0.0, delta_x) <= reference.xmin + 65:
                raise ValueError("右侧结构随宽度缩窄后将进入左侧固定区域，请核对目标板宽。")
        lines = {}
        horizontal_lines = {}
        for name, layer in geometry.items():
            try:
                pair, horizontal = frame_edges(layer, reference)
            except ValueError as exc:
                raise ValueError(f"{name} 层{exc}") from exc
            if pair:
                lines[name] = pair
                horizontal_lines[name] = horizontal
            if need_x and has_x_cut_crossing_line(
                layer, cut_x, reference.ymin - 15, reference.ymax + 15, horizontal,
            ):
                raise ValueError(f"{name} 层存在跨越 X 切分线的非框线线段，无法安全自动拉宽，请核对图层。")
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
        return _AlignmentPlan(profile, tuple(geometry), lines, tuple(references), reference.ymax, cut, groups,
                              horizontal_lines, reference.xmin, reference.xmax, cut_x, delta_x)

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
    width = profile.xmax - profile.xmin
    if len(selected) == 2:
        mismatch = abs(round(selected[1].line.x - selected[0].line.x - width, 6)) >= 0.01
    else:
        mismatch = any(abs(v.line.y_top - top) <= 0.01 and abs(v.line.x - selected[0].line.x) >= 4
                       for v in legacy.verticals)
    if mismatch:
        raise ValueError("未识别到五点定位孔，仅五点定位模板支持宽度 X 自动对齐，请核对定位孔。")
    return _AlignmentPlan(profile, tuple(geometry), {frame_layer: selected}, (), top, (profile.ymin + top) / 2,
                          left=profile.xmin, right=profile.xmax)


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


def _selection_box(plan: _AlignmentPlan, limits: _Bounds) -> Tuple[str, str, str, str]:
    # X 已先行移动，最右侧辅助图元也可能超出原 LIMITS。
    return (_coord(limits.xmin - 500), _coord(plan.cut_y),
            _coord(limits.xmax + max(0.0, plan.delta_x) + 500), _coord(limits.ymax + 500))


def _selection_box_x(plan: _AlignmentPlan, limits: _Bounds) -> Tuple[str, str, str, str]:
    # 下方存放板外备件，不能沿用其他方向的 500 mm 余量。
    return (_coord(plan.cut_x), _coord(plan.profile.ymin - 15),
            _coord(limits.xmax + 500), _coord(max(limits.ymax, plan.profile.ymax) + 500))


def _after_width_move(plan: _AlignmentPlan) -> _AlignmentPlan:
    def moved(x: float) -> float:
        return x + plan.delta_x if x >= plan.cut_x else x

    lines = {name: tuple(replace(v, xs=moved(v.xs), xe=moved(v.xe),
                                line=replace(v.line, x=moved(v.line.x))) for v in pair)
             for name, pair in plan.lines.items()}
    groups = {name: tuple((moved(x), y) for x, y in points) for name, points in plan.moving_groups.items()}
    return replace(plan, lines=lines, moving_groups=groups, right=plan.profile.xmax)


def _verify_width_layer(plan: _AlignmentPlan, name: str, geometry: LayerGeometry) -> None:
    if name in plan.reference_layers and not any(
        max(abs(ref.xmin - plan.left), abs(ref.xmax - plan.profile.xmax),
            abs(ref.ymax - plan.top)) <= 0.01 for ref in geometry.references
    ):
        raise RuntimeError(f"右侧已移动，但 {name} 层五点定位孔未对齐，请核对现场。")
    for x, y in plan.moving_groups.get(name, ()):
        if not any(abs(a - x) <= 0.01 and abs(b - y) <= 0.01 for a, b in geometry.pads):
            raise RuntimeError(f"右侧已移动，但 {name} 层中部孔组位置不符，请核对现场。")
    pair = plan.horizontal_lines.get(name)
    if pair:
        if not matches_moved_right(geometry, pair, plan.profile.xmax, plan.profile.ymin, plan.top):
            raise RuntimeError(f"右侧已移动，但 {name} 层右竖框线未正确对齐，已停止重绘。")
        if not unchanged_horizontals(geometry, pair):
            raise RuntimeError(f"右侧已移动，但 {name} 层原横框线发生变化，已停止重绘。")


def _verify_height_layer(plan: _AlignmentPlan, layer: str, geometry: LayerGeometry, delta_y: float) -> None:
    if layer in plan.reference_layers and not any(
        abs(ref.ymax - plan.profile.ymax) <= 0.01 for ref in geometry.references
    ):
        raise RuntimeError(f"上半区已移动，但 {layer} 层五点定位孔未对齐，请核对现场。")
    for x, y in plan.moving_groups.get(layer, ()):
        if not any(abs(a - x) <= 0.01 and abs(b - y - delta_y) <= 0.01
                   for a, b in geometry.pads):
            raise RuntimeError(f"上半区已移动，但 {layer} 层中部孔组未完整随动，请核对现场。")
    expected = plan.lines.get(layer)
    if not expected:
        return
    if plan.reference_layers and not matches_moved_top(geometry, expected, plan.profile.ymax):
        raise RuntimeError(f"上半区已移动，但 {layer} 层顶横线未正确对齐，已停止重绘。")
    found = [item for item in geometry.verticals if abs(item.line.y_top - plan.top) <= 0.01
             and any(abs(item.line.x - old.line.x) <= 0.01 for old in expected)]
    if not found:
        raise RuntimeError(f"上半区已移动，但在 {layer} 层未重新定位到待调整的贯穿竖线，请检查图层。")
    if len(found) != len(expected):
        raise RuntimeError(f"上半区已移动，但 {layer} 层贯穿竖线数量发生变化，请检查图层。")
    for old in expected:
        if not any(replace(item, line=replace(item.line, index=old.line.index)) == old for item in found):
            raise RuntimeError(f"上半区已移动，但 {layer} 层原竖框线发生变化，已停止重绘。")


def _alignment_result(
    context: Optional[AlignFrameContext], moved_delta_x: float, moved_delta: float, stretched_h: int,
    stretched: int, progress: _TextProgress, failure: str, cleanup_errors: List[str],
) -> AlignFrameResult:
    messages = []
    if moved_delta_x:
        status = "目标尺寸" if failure or cleanup_errors else "模板框已对齐至"
        messages.append(f"{status} {context.profile_width:g}×{context.profile_height:g} mm"
                        f"（已移动 dx={moved_delta_x:+g} mm，dy={moved_delta:+g} mm，"
                        f"已重绘 {stretched_h} 条横框线、{stretched} 条竖框线）")
    elif moved_delta:
        if failure:
            messages.append(f"已平移上半区 {moved_delta:+g} mm，已调整 {stretched} 条竖框线")
        else:
            messages.append(f"模板框已对齐至 {context.profile_height:g} mm"
                            f"（移动 {moved_delta:+g} mm，已调整 {stretched} 条竖框线）")
    if progress.updated_layers:
        messages.append(f"已更新 {len(progress.updated_layers)} 层规格文字（{'、'.join(progress.updated_layers)}）")
    if progress.broken_layers:
        messages.append(f"已打散并转焊盘 {len(progress.broken_layers)} 层顶边文字（{'、'.join(progress.broken_layers)}）")
    if progress.spec_text:
        messages.append(f"已写入规格文字：{progress.spec_text}")
    if progress.skipped_layers:
        messages.append(f"未能确认待处理文字，已跳过 {'、'.join(progress.skipped_layers)}")

    ok = not (failure or cleanup_errors)
    if not ok:
        details = messages
        messages = [failure] if failure else []
        if cleanup_errors:
            messages.append("收尾失败：" + "、".join(cleanup_errors))
        if progress.active_layer:
            details.append(f"{progress.active_layer} 层{progress.active_action}已完成 {progress.completed_in_layer} 条")
        if details:
            hint = "，请核对现场，未自动重试。" if moved_delta_x else "，请核对现场后再执行。"
            messages.append("；".join(details) + hint)
    return AlignFrameResult(ok, moved_delta, stretched, "\n".join(messages) if not ok else "；".join(messages),
                            tuple(progress.updated_layers), tuple(progress.broken_layers), progress.spec_text,
                            delta_x=moved_delta_x, stretched_horizontal_lines=stretched_h)
