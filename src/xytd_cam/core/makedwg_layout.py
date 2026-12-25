"""单体图工艺分组、排版与只读预览。所有长度使用毫米。"""

from __future__ import annotations

import math
from dataclasses import replace
import re
from itertools import zip_longest
from typing import Mapping, Optional, Sequence, Tuple

from xytd_cam.core.makedwg_frame import (
    CLEAR_BOX_ASPECT, DEFAULT_FILL_RATIO, DWG_PRINT_CLEAR_WIDTH, build_reference_frame_segments,
    compute_frame_placement, layout_aspect, validate_frame_variant, _simsun_measurement,
)
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgFrameConfig, MakeDwgLayoutPreview, MakeDwgPreviewCell, MakeDwgRequest, SmtBom,
    MakeDwgLabel,
)

from .makedwg_groups import (
    _classify, classify_makedwg_layer, filter_smt_layers, GAP_MM, GROUP_GAP_MM, _Groups,
    is_smt_group_mirrored, _LAYER_ALIASES, MAKEDWG_LAYER_GROUPS, MAX_COLS_PER_GROUP_ROW, _Plan,
    _SMT_BOTTOM_LAYERS, smt_cell_groups, SMT_FIXED_LAYERS, smt_group_label, smt_group_title,
    SMT_MERGE_PAIRS, SMT_PROCESS_KEYS, SMT_PROCESS_LAYERS, protected_drawing_layers,
    smt_output_layers, smt_process_key, smt_process_members,
)

AUTO_LABEL_HEIGHT_SCALE = 1.5
OUTLINE_SOURCES = ("profile", "gko")


def resolve_outline_source(request: MakeDwgRequest) -> str:
    source = getattr(request, "outline_source", "profile")
    if not isinstance(source, str) or source not in OUTLINE_SOURCES:
        raise ValueError("外形来源仅支持 profile 或 gko。")
    if getattr(request, "frame_variant", "dwg") == "smt" and source != "profile":
        raise ValueError("贴片图不支持切换外形来源。")
    return source


def group_layers_for_makedwg(layers: Sequence[LayerMeta]) -> _Groups:
    """每层仅分类一次，同组同优先级保持矩阵原序，保留同名输入。"""
    buckets = [[] for _ in MAKEDWG_LAYER_GROUPS]
    for layer in layers:
        group, _, _, rank = classify_makedwg_layer(layer)
        buckets[group].append((rank, layer))
    result = []
    for (key, title), entries in zip(MAKEDWG_LAYER_GROUPS, buckets):
        if entries:
            entries.sort(key=lambda entry: entry[0])
            result.append((key, title, tuple(layer for _, layer in entries)))
    return tuple(result)


def sort_layers_for_makedwg(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    return tuple(layer for _, _, members in group_layers_for_makedwg(layers) for layer in members)


def _rows(groups: _Groups, cols: int, col_gap: float, group_gap: float, *, share=True):
    """短组可以整组接在上一组之后，超长组从新行折行。"""
    row = []
    for _, _, members in groups:
        if row and (not share or len(members) > cols - len(row)):
            yield row
            row = []
        for index, layer in enumerate(members):
            if len(row) == cols:
                yield row
                row = []
            row.append((layer, group_gap if index == 0 else col_gap))
    if row:
        yield row


def build_layout_plan(layers: Sequence[LayerMeta], max_cols: int = MAX_COLS_PER_GROUP_ROW) -> Tuple[Tuple[LayerMeta, int, int], ...]:
    """兼容旧接口的分组行列索引。预览和生成使用自适应毫米坐标。"""
    if max_cols < 1:
        raise ValueError("max_cols 必须大于等于 1")
    rows = _rows(group_layers_for_makedwg(layers), max_cols, 0, 0, share=False)
    return tuple((layer, y, x) for y, row in enumerate(rows) for x, (layer, _) in enumerate(row))


def _column_positions(
    rows: Sequence[Sequence[Tuple[LayerMeta, float]]], sizes: Mapping[str, Tuple[float, float]],
) -> Tuple[Tuple[float, ...], float]:
    offsets = []
    width = 0.0
    for entries in zip_longest(*rows):
        cells = [cell for cell in entries if cell is not None]
        if offsets:
            width += max(gap for _, gap in cells)
        offsets.append(width)
        width += max(sizes[layer.name][0] for layer, _ in cells)
    return tuple(offsets), width


def _best_plan(groups, sizes, target_aspect, column_candidates, col_gap, row_gap, group_gap,
               *, align_columns=True, stretch_limits=None) -> _Plan:
    """共用试排与评分，只有旧版显式组距接口按行紧排。"""
    best_score = (math.inf, math.inf, math.inf)
    best_plan = ()
    for cols in column_candidates:
        rows = list(_rows(groups, cols, col_gap, group_gap))

        plan = []
        column_x, width = _column_positions(rows, sizes) if align_columns else ((), 0.0)
        height = 0.0
        for row_index, row in enumerate(rows):
            if row_index:
                height += row_gap
            row_width = row_height = 0.0
            for col, (layer, spacing) in enumerate(row):
                cell_w, cell_h = sizes[layer.name]
                if column_x:
                    x = column_x[col]
                else:
                    if col:
                        row_width += spacing
                    x = row_width
                    row_width += cell_w
                plan.append((layer, x, -height, col, row_index))
                row_height = max(row_height, cell_h)
            width = max(width, row_width)
            height += row_height
        # 按净空区宽高归一化，省略所有候选共享的净空区高度。
        score = (max(width / target_aspect, height), width * height, len(rows))
        if score < best_score:
            best_score = score
            best_plan = tuple(plan)
            raw_w, raw_h = width, height
            col_count = max(map(len, rows))
            row_count = len(rows)

    if not best_plan:
        raise ValueError("无法在有限尺寸范围内生成排版。")
    extra_col = extra_row = 0.0
    if stretch_limits:
        limit_x, limit_y = stretch_limits
        target_h = max(raw_w / target_aspect, raw_h)
        target_w = target_h * target_aspect
        if col_count > 1 and target_w > raw_w:
            extra_col = min((target_w - raw_w) / (col_count - 1), limit_x)
        if row_count > 1 and target_h > raw_h:
            extra_row = min((target_h - raw_h) / (row_count - 1), limit_y)
    return tuple((layer, x + col * extra_col, y - row * extra_row) for layer, x, y, col, row in best_plan)


def _adaptive_plan(
    groups: _Groups, sizes: Mapping[str, Tuple[float, float]], target_aspect: float, *,
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
    a4: bool = False,
) -> _Plan:
    """预览与实排共用已排序的分组，同一列按最大宽度对齐。"""
    if not groups:
        return ()
    dimensions = [sizes[layer.name] for _, _, members in groups for layer in members]
    count = len(dimensions)
    avg_w = sum(w for w, _ in dimensions) / count
    avg_h = sum(h for _, h in dimensions) / count
    columns = (min(max_cols, count),) if max_cols > 0 else range(1, count + 1)
    stretch_limits = None
    auto_stretch = col_gap_mm is None and row_gap_mm is None and groups[0][0] != "smt"
    if a4:
        # A4 上按单元大小留白，避免短板被原先 25 mm 的最小间距挤小。
        col_gap = avg_w * 0.06 if col_gap_mm is None else col_gap_mm
        row_gap = avg_h * 0.16 if row_gap_mm is None else row_gap_mm
        group_gap = col_gap
        if auto_stretch:
            stretch_limits = avg_w * 0.24, avg_h * 0.17
    else:
        col_gap = max(25.0, round(0.08 * avg_w, 1)) if col_gap_mm is None else col_gap_mm
        row_gap = max(25.0, round(0.25 * avg_h, 1)) if row_gap_mm is None else row_gap_mm
        group_gap = col_gap
        if auto_stretch:
            group_gap = max(45.0, round(col_gap * 1.5, 1))
            stretch_limits = max(group_gap * 2.0, avg_w * 0.45), max(row_gap * 2.5, avg_h * 0.8)
    plan = _best_plan(groups, sizes, target_aspect, columns, col_gap, row_gap, group_gap,
                      stretch_limits=stretch_limits)
    return _center_last_row(plan, sizes) if a4 and groups[0][0] != "smt" else plan


def _center_last_row(plan, sizes):
    """末行按实际占宽整体平移，保留列间距及名称与产品的相对位置。"""
    last_y = plan[-1][2]
    last = [x + sizes[layer.name][0] for layer, x, y in plan if y == last_y]
    if len(last) == len(plan):
        return plan
    width = max(x + sizes[layer.name][0] for layer, x, _ in plan)
    shift = (width - max(last)) / 2
    return tuple((layer, x + shift if y == last_y else x, y) for layer, x, y in plan)


def build_adaptive_layout_plan(
    layers: Sequence[LayerMeta], cell_w: float, cell_h: float, *, gap_mm: Optional[float] = None,
    group_gap_mm: Optional[float] = None, target_aspect: float = CLEAR_BOX_ASPECT,
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
) -> Tuple[Tuple[LayerMeta, float, float], ...]:
    """返回单元格左上角的毫米偏移，显式间距沿用原排布。"""
    values = (cell_w, cell_h, *(
        gap for gap in (gap_mm, group_gap_mm, col_gap_mm, row_gap_mm) if gap is not None
    ))
    if not all(math.isfinite(value) and value >= 0 for value in values):
        raise ValueError("排布单元尺寸和间距必须为有限非负数。")
    if not math.isfinite(target_aspect) or target_aspect <= 0:
        raise ValueError("排布目标宽高比必须为有限正数。")
    if not isinstance(max_cols, int) or isinstance(max_cols, bool) or max_cols < 0:
        raise ValueError("列数必须为非负整数。")
    if not layers:
        return ()
    groups = group_layers_for_makedwg(layers)
    sizes = {layer.name: (cell_w, cell_h) for layer in layers}
    if gap_mm is not None or group_gap_mm is not None:
        gap = GAP_MM if gap_mm is None else gap_mm
        group_gap = GROUP_GAP_MM if group_gap_mm is None else group_gap_mm
        return _best_plan(groups, sizes, target_aspect, range(1, len(layers) + 1),
                          gap, gap, group_gap, align_columns=False)
    return _adaptive_plan(groups, sizes, target_aspect, col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm,
                          max_cols=max_cols)


def drawing_plan(units, layers, sizes, request, aspect, *, col_gap_mm, row_gap_mm, max_cols, a4_ratio=None):
    """排版槽包含名称净空，图形坐标仍是左上角，Y 向上。"""
    reps = tuple(layers[u.members[0]] for u in units)
    groups = (("dwg", "单体图", reps),)
    options = dict(col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm, max_cols=max_cols, a4=a4_ratio is not None)
    if not request.show_labels:
        return _adaptive_plan(groups, sizes, aspect, **options), ()
    for value in (request.label_height_mm, request.label_gap_mm):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("名称字高和间距必须是非负有限数值。")
    # 同一张图共用字高，长名称扩展所在列，不缩放产品。
    short = min(min(sizes[r.name]) for r in reps)
    height = request.label_height_mm or max(0.01, short * 0.065 * AUTO_LABEL_HEIGHT_SCALE)
    with _simsun_measurement() as measure:
        metrics = [measure(u.title) for u in units]
    font_ratio = max(h for w, h in metrics)
    # DXF 字高以大写字母为基准。按 A4 实际净宽及自动倍率反推宋体字身，
    # 重新试排以计入文字本身的占位。限制迭代和增幅，避免超长名称循环撑大画布。
    auto_height = a4_ratio is not None and not request.label_height_mm
    limit = math.inf
    for attempt in range(4):
        box = height * font_ratio * 1.1
        gap = request.label_gap_mm or height
        slots = {}
        for rep, (width_ratio, _) in zip(reps, metrics):
            w, h = sizes[rep.name]
            slots[rep.name] = max(w, height * width_ratio * 1.08), h + gap + box
        positions = _adaptive_plan(groups, slots, aspect, **options)
        if not auto_height or attempt == 3:
            break
        width = max(x + slots[r.name][0] for r, x, _ in positions)
        depth = max(-y + slots[r.name][1] for r, _, y in positions)
        paper_scale = max(width, depth * aspect) / (DWG_PRINT_CLEAR_WIDTH * a4_ratio)
        target = min(limit, max(0.01, 3.0 * AUTO_LABEL_HEIGHT_SCALE * paper_scale / font_ratio))
        if attempt == 0:
            limit = target * 1.5
        if math.isclose(target, height, rel_tol=0.001):
            break
        height = target
    plan, labels = [], []
    for (rep, x, y), unit in zip(positions, units):
        width = slots[rep.name][0]
        center = x + width / 2
        plan.append((rep, center - sizes[rep.name][0] / 2, y - gap - box))
        labels.append(MakeDwgLabel(unit.title, center, y - box / 2, width, height, box))
    return tuple(plan), tuple(labels)


def relabel(units, labels):
    if len(units) != len(labels):
        raise ValueError("图形数量已变，请重新生成。")
    if all(u.title == label.text for u, label in zip(units, labels)):
        return labels
    with _simsun_measurement() as measure:
        for unit, label in zip(units, labels):
            w, h = measure(unit.title)
            if w * label.height > label.width or h * label.height > label.box_height:
                raise ValueError("名称超出预留位置，请重新生成。")
    return tuple(replace(label, text=unit.title) for unit, label in zip(units, labels))


def build_layout_preview(
    layers: Sequence[LayerMeta], sizes: Mapping[str, Tuple[float, float]], *,
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
    rotation_deg: int = 0, outline_size: Tuple[float, float] = (0.0, 0.0),
    target_aspect: float = CLEAR_BOX_ASPECT,
    outline_offsets: Optional[Mapping[str, Tuple[float, float]]] = None,
    add_frame: bool = False, frame_config: Optional[MakeDwgFrameConfig] = None,
    variant: str = "dwg", bom: Optional[SmtBom] = None, units=(), request=None,
) -> MakeDwgLayoutPreview:
    """按当前排板规则生成只读预览：单元左上角归一化到 (0, 0)，单位毫米。"""
    validate_frame_variant(variant)
    framed = add_frame and (frame_config is None or frame_config.enabled)
    ratio = frame_config.max_fill_ratio if frame_config else DEFAULT_FILL_RATIO
    aspect = layout_aspect(variant, bom, framed) if target_aspect == CLEAR_BOX_ASPECT else target_aspect
    if not math.isfinite(aspect) or aspect <= 0:
        raise ValueError("排布目标宽高比必须为有限正数。")
    display_names = {}
    mirrored_map = {}
    if variant == "smt":
        by_name = {layer.name: layer for layer in layers}
        unit_defs = smt_cell_groups(tuple(layer.name for layer in layers))
        merged_sizes = {}
        merged_offsets = {} if outline_offsets is not None else None
        merged_layers = []
        titles = {}
        for rep, members in unit_defs:
            member_metas = tuple(by_name[name] for name in members)
            for name in members:
                if name not in sizes and rep not in sizes:
                    raise ValueError(f"{name} 排布单元尺寸必须为有限正数。")
            if rep in sizes and all(name not in sizes for name in members if name != rep):
                unit_size = sizes[rep]
                if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(v) and v > 0 for v in unit_size):
                    raise ValueError(f"{rep} 排布单元尺寸必须为有限正数。")
                merged_sizes[rep] = unit_size
                if merged_offsets is not None:
                    merged_offsets[rep] = outline_offsets.get(rep, (0.0, 0.0))
            else:
                widths = []
                heights = []
                for name in members:
                    try:
                        w_val, h_val = sizes[name]
                        valid = all(math.isfinite(v) and v > 0 for v in (w_val, h_val))
                    except (KeyError, ValueError, TypeError, OverflowError):
                        valid = False
                    if not valid:
                        raise ValueError(f"{name} 排布单元尺寸必须为有限正数。")
                    widths.append(w_val)
                    heights.append(h_val)
                merged_sizes[rep] = (max(widths), max(heights))
                if merged_offsets is not None:
                    merged_offsets[rep] = (
                        max(outline_offsets.get(name, (0.0, 0.0))[0] for name in members),
                        max(outline_offsets.get(name, (0.0, 0.0))[1] for name in members),
                    )
            rep_meta = by_name[rep]
            merged_layers.append(rep_meta)
            display_names[rep] = smt_group_label(members)
            mirrored_map[rep] = is_smt_group_mirrored(member_metas)
            titles[rep] = smt_group_title(member_metas)
        groups = (("smt", "贴片图", tuple(merged_layers)),) if merged_layers else ()
        sizes = merged_sizes
        outline_offsets = merged_offsets
    else:
        for layer in layers:
            try:
                width, height = sizes[layer.name]
                valid = all(math.isfinite(value) and value > 0 for value in (width, height))
            except (KeyError, ValueError, TypeError, OverflowError):
                valid = False
            if not valid:
                raise ValueError(f"{layer.name} 排布单元尺寸必须为有限正数。")
        if units:
            titles = {u.members[0]: u.title for u in units}
            mirrored_map = {u.members[0]: u.side == "bottom" for u in units}
            display_names = {u.members[0]: " + ".join(u.members) for u in units}
        else:
            groups = group_layers_for_makedwg(layers)
            titles = {layer.name: title for _, title, members in groups for layer in members}
    options = dict(col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm, max_cols=max_cols)
    labels = ()
    if units:
        plan, labels = drawing_plan(units, {l.name: l for l in layers}, sizes, request, aspect,
                                    a4_ratio=ratio if framed else None, **options)
        labels = tuple(replace(label, y=-label.y) for label in labels)
    else:
        plan = _adaptive_plan(groups, sizes, aspect, a4=framed, **options)
    rotated = rotation_deg % 180 == 90
    outline_w, outline_h = (round(float(value), 4) for value in outline_size)
    if not plan:
        return MakeDwgLayoutPreview(
            ok=True, rotation_deg=rotation_deg, outline_width=outline_w, outline_height=outline_h,
        )
    min_x = 0.0 if labels else min(x for _, x, _ in plan)
    cells = []
    row_counts: dict = {}
    max_right = max((label.x + label.width / 2 for label in labels), default=0.0)
    max_bottom = 0.0
    for layer, x, y in plan:
        width, height = sizes[layer.name]
        left = round(x - min_x, 4)
        top = round(-y, 4)
        cells.append(MakeDwgPreviewCell(
            display_names.get(layer.name, layer.name), left, top, round(float(width), 4), round(float(height), 4),
            rotated=rotated, mirrored=mirrored_map.get(layer.name, layer.side.strip().lower() == "bottom"),
            group=titles[layer.name],
            outline_x=outline_offsets[layer.name][0] if outline_offsets else 0.0,
            outline_y=outline_offsets[layer.name][1] if outline_offsets else 0.0,
        ))
        row_key = round(top, 3)
        row_counts[row_key] = row_counts.get(row_key, 0) + 1
        max_right = max(max_right, left + width)
        max_bottom = max(max_bottom, top + height)
    frame = {}
    if framed:
        # 预览、参考框和 DXF 共用净空区宽高计算，预览再换算到向下坐标系。
        placement = compute_frame_placement((0.0, 0.0, max_right, max_bottom), max_fill_ratio=ratio,
                                            variant=variant, bom=bom)
        outer = placement.outer_bounds
        frame = dict(
            frame_applied=True,
            frame_scale=round(placement.scale, 6),
            frame_outer_width=round(outer[2] - outer[0], 4),
            frame_outer_height=round(outer[3] - outer[1], 4),
            frame_segments=tuple(
                (round(x0, 4), round(max_bottom - y0, 4), round(x1, 4), round(max_bottom - y1, 4))
                for x0, y0, x1, y1 in build_reference_frame_segments(placement)
            ),
        )
        if placement.table:
            ox, oy = placement.origin_x, max_bottom - placement.origin_y
            sx, sy = placement.scale_x, placement.scale_y
            frame["bom_text"] = tuple((ox + a*sx, oy - d*sy, (c-a)*sx, (d-b)*sy, text)
                                      for a, b, c, d, text in placement.table.text)
    return MakeDwgLayoutPreview(
        ok=True, cells=tuple(cells), width=round(max_right, 4), height=round(max_bottom, 4),
        outline_width=outline_w, outline_height=outline_h, rotation_deg=rotation_deg,
        columns=max(row_counts.values()) if row_counts else 0, rows=len(row_counts), units=units, labels=labels, **frame,
    )


def clip_smt_outside(request: MakeDwgRequest) -> bool:
    """裁剪仅用于贴片图。旧客户端的单体图请求也可能带有默认开启的开关。"""
    return request.frame_variant == "smt" and request.clip_outside


def _layout_options(
    request: MakeDwgRequest,
) -> Tuple[Optional[float], Optional[float], int, Optional[int]]:
    """解析前端排板参数：0 间距 / 0 列数 / -1 旋转角均表示自动。"""
    def gap(label: str, value: float) -> Optional[float]:
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{label}必须为非负有限数值（mm）。")
        return round(float(value), 6) if value > 0 else None

    col_gap = gap("列间距", request.col_gap_mm)
    row_gap = gap("行间距", request.row_gap_mm)
    max_cols = request.max_cols
    if isinstance(max_cols, bool) or not isinstance(max_cols, int) or max_cols < 0:
        raise ValueError("列数必须为非负整数（0 表示自动）。")
    rotation = request.rotation_deg
    if isinstance(rotation, bool) or not isinstance(rotation, int) or rotation not in (-1, 0, 90, 180, 270):
        raise ValueError("旋转角度必须为自动、0°、90°、180° 或 270°。")
    if request.mirror_mode not in ("mirror", "y_mirror") or type(request.clip_outside) is not bool:
        raise ValueError("底层镜像方向或外形裁剪开关无效。")
    return col_gap, row_gap, max_cols, (None if rotation < 0 else rotation)
