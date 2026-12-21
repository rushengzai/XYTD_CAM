"""单体图工艺分组、排版与只读预览。所有长度使用毫米。"""

from __future__ import annotations

import math
from dataclasses import replace
import re
from itertools import zip_longest
from typing import Mapping, Optional, Sequence, Tuple

from xytd_cam.core.makedwg_frame import (
    CLEAR_BOX_ASPECT, DEFAULT_FILL_RATIO, build_reference_frame_segments, clear_box_aspect,
    compute_frame_placement, validate_frame_variant, _simsun_measurement,
)
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgFrameConfig, MakeDwgLayoutPreview, MakeDwgPreviewCell, MakeDwgRequest, SmtBom,
    MakeDwgLabel,
)

_Groups = Tuple[Tuple[str, str, Tuple[LayerMeta, ...]], ...]
_Plan = Tuple[Tuple[LayerMeta, float, float], ...]

MAX_COLS_PER_GROUP_ROW = 4
GAP_MM = 20.0
GROUP_GAP_MM = 40.0

# 贴片图固定四层与两组合并规则：顶层 GW-GTP+GW-GTO 为一组，底层 GW-GBP+GW-GBO 为一组。
SMT_FIXED_LAYERS: Tuple[str, ...] = ("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo")
SMT_MERGE_PAIRS: Tuple[Tuple[str, ...], ...] = (
    ("gw-gtp", "gw-gto"),
    ("gw-gbp", "gw-gbo"),
)
_SMT_BOTTOM_LAYERS = frozenset(("gw-gbp", "gw-gbo"))


def filter_smt_layers(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    """按固定四层顺序筛选贴片图源层（大小写不敏感）。"""
    by_key = {}
    for layer in layers:
        key = layer.name.strip().lower()
        if key not in by_key:
            by_key[key] = layer
    return tuple(by_key[key] for key in SMT_FIXED_LAYERS if key in by_key)


def smt_cell_groups(names: Sequence[str]) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    """按贴片图两组合并口径分组，返回 (代表层名, 成员层名元组)。"""
    lowered = {}
    for name in names:
        key = name.strip().lower()
        if key not in lowered:
            lowered[key] = name
    groups = []
    for pair in SMT_MERGE_PAIRS:
        members = tuple(lowered[key] for key in pair if key in lowered)
        if members:
            groups.append((members[0], members))
    used = {name for _, members in groups for name in members}
    for name in names:
        if name not in used:
            groups.append((name, (name,)))
    return tuple(groups)


def is_smt_group_mirrored(members: Sequence[LayerMeta]) -> bool:
    """组内任一层为底层（side=bottom 或属于 GW-GBP/GW-GBO）则整组镜像。"""
    return any(
        member.side.strip().lower() == "bottom" or member.name.strip().lower() in _SMT_BOTTOM_LAYERS
        for member in members
    )


def smt_group_title(members: Sequence[LayerMeta]) -> str:
    return "底层贴片" if is_smt_group_mirrored(members) else "顶层贴片"


def smt_group_label(members: Sequence[str]) -> str:
    return " + ".join(members)

MAKEDWG_LAYER_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("signal", "线路层"),
    ("solder_mask_cover", "阻焊（覆盖膜）"),
    ("solder_mask_ink", "阻焊油墨"),
    ("green_oil", "绿油"),
    ("silk_screen", "丝印"),
    ("solder_paste", "锡膏"),
    ("emi", "电磁膜"),
    ("drill", "钻孔"),
    ("rout", "外形 / 成型"),
    ("other", "其他 / 辅料"),
)


def _classify(group_index: int, rank: Tuple[int, int]) -> Tuple[int, str, str, Tuple[int, int]]:
    group_id, group_title = MAKEDWG_LAYER_GROUPS[group_index]
    return group_index, group_id, group_title, rank


_LAYER_ALIASES = {
    name: _classify(group, rank)
    for aliases, group, rank in (
        ('ct', 1, (0, 0)),
        ('cb', 1, (2, 0)),
        ('ly1 ly-1 ly_1', 3, (0, 1)),
        ('ly2 ly-2 ly_2', 3, (2, 2)),
        ('ym-1 ym1 ym_1', 6, (0, 1)),
        ('ym-2 ym2 ym_2', 6, (2, 2)),
        ('gtl t top l1 g1 comp component', 0, (0, 0)),
        ('gbl b bot bottom sold solder', 0, (2, 0)),
        ('gts tsm sm-t sm_t mask-t mask_t solder_mask_top', 2, (0, 0)),
        ('gbs bsm sm-b sm_b mask-b mask_b solder_mask_bottom', 2, (2, 0)),
        ('gto to sst ss-t ss_t silk-t silk_t gw-gto', 4, (0, 0)),
        ('gbo bo ssb ss-b ss_b silk-b silk_b gw-gbo', 4, (2, 0)),
        ('gtp tp spt sp-t sp_t paste-t paste_t gw-gtp', 5, (0, 0)),
        ('gbp bp spb sp-b sp_b paste-b paste_b gw-gbp', 5, (2, 0)),
        ('drl drill pth npth slot via', 7, (1, 0)),
        ('gko', 8, (1, 0)),
        ('mk', 8, (1, 1)),
        ('ko outline rout profile mill vcut', 8, (1, 2)),
    )
    for name in aliases.split()
}


def classify_makedwg_layer(layer: LayerMeta) -> Tuple[int, str, str, Tuple[int, int]]:
    name = layer.name.strip().lower()
    if name in _LAYER_ALIASES:
        return _LAYER_ALIASES[name]
    for pattern, group, offset, minimum, maximum in (
        (r"[lg](\d+)", 0, 0, 2, None),
        (r"(?:in|inner|mid|sig)[-_]?(\d+)", 0, 0, 0, None),
        (r"(\d+)", 0, 0, 2, 99),
        (r"(?:vcc|gnd|pwr|plane)[-_]?(\d*)", 0, 10000, 0, None),
        (r"(?:f|(?:drl|drill)[-_]?)(\d+)", 7, 0, 0, None),
        (r"gm(\d+)", 8, 10, 0, None),
    ):
        match = re.fullmatch(pattern, name)
        if match:
            number = int(match[1] or 0)
            if minimum <= number and (maximum is None or number <= maximum):
                return _classify(group, (1, offset + number))
    # 未命中明确常规工艺命名，一律归入第 10 组「其他 / 辅料」，保持原 Matrix 相对顺序
    return _classify(9, (1, 0))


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
) -> _Plan:
    """预览与实排共用已排序的分组，同一列按最大宽度对齐。"""
    if not groups:
        return ()
    dimensions = [sizes[layer.name] for _, _, members in groups for layer in members]
    count = len(dimensions)
    avg_w = sum(w for w, _ in dimensions) / count
    avg_h = sum(h for _, h in dimensions) / count
    col_gap = max(25.0, round(0.08 * avg_w, 1)) if col_gap_mm is None else col_gap_mm
    row_gap = max(25.0, round(0.25 * avg_h, 1)) if row_gap_mm is None else row_gap_mm
    columns = (min(max_cols, count),) if max_cols > 0 else range(1, count + 1)
    # 贴片图只有正反面一组，按板尺寸取间距，不再用两面之间的空隙填满图框。
    if col_gap_mm is None and row_gap_mm is None and groups[0][0] != "smt":
        group_gap = max(45.0, round(col_gap * 1.5, 1))
        stretch_limits = max(group_gap * 2.0, avg_w * 0.45), max(row_gap * 2.5, avg_h * 0.8)
    else:
        # 贴片图或显式指定间距时，保留上述间距。
        group_gap = col_gap
        stretch_limits = None
    return _best_plan(groups, sizes, target_aspect, columns, col_gap, row_gap, group_gap,
                      stretch_limits=stretch_limits)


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


def drawing_plan(units, layers, sizes, request, aspect, *, col_gap_mm, row_gap_mm, max_cols):
    """排版槽包含名称净空，图形坐标仍是左上角，Y 向上。"""
    reps = tuple(layers[u.members[0]] for u in units)
    groups = (("dwg", "单体图", reps),)
    options = dict(col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm, max_cols=max_cols)
    if not request.show_labels:
        return _adaptive_plan(groups, sizes, aspect, **options), ()
    for value in (request.label_height_mm, request.label_gap_mm):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("名称字高和间距必须是非负有限数值。")
    # 同一张图共用字高，长名称扩展所在列，不缩放产品。
    short = min(min(sizes[r.name]) for r in reps)
    height = request.label_height_mm or max(0.01, short * 0.065)
    gap = request.label_gap_mm or height
    with _simsun_measurement() as measure:
        metrics = [measure(u.title) for u in units]
    box = height * max(h for w, h in metrics) * 1.1
    slots = {}
    for rep, (width_ratio, _) in zip(reps, metrics):
        w, h = sizes[rep.name]
        slots[rep.name] = max(w, height * width_ratio * 1.08), h + gap + box
    plan, labels = [], []
    for (rep, x, y), unit in zip(_adaptive_plan(groups, slots, aspect, **options), units):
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
    aspect = clear_box_aspect(variant, bom) if variant == "smt" and target_aspect == CLEAR_BOX_ASPECT else target_aspect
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
        plan, labels = drawing_plan(units, {l.name: l for l in layers}, sizes, request, aspect, **options)
        labels = tuple(replace(label, y=-label.y) for label in labels)
    else:
        plan = _adaptive_plan(groups, sizes, aspect, **options)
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
    if add_frame and (frame_config is None or frame_config.enabled):
        # 预览、参考框和 DXF 共用净空区宽高计算，预览再换算到向下坐标系。
        ratio = frame_config.max_fill_ratio if frame_config is not None else DEFAULT_FILL_RATIO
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
            ox, oy, s = placement.origin_x, max_bottom - placement.origin_y, placement.scale
            frame["bom_text"] = tuple((ox + a*s, oy - d*s, (c-a)*s, (d-b)*s, text)
                                      for a, b, c, d, text in placement.table.text)
    return MakeDwgLayoutPreview(
        ok=True, cells=tuple(cells), width=round(max_right, 4), height=round(max_bottom, 4),
        outline_width=outline_w, outline_height=outline_h, rotation_deg=rotation_deg,
        columns=max(row_counts.values()) if row_counts else 0, rows=len(row_counts), units=units, labels=labels, **frame,
    )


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
