"""单体图和贴片图排版、只读预览、原生 DXF 图框与偏好。"""

from __future__ import annotations

import json
import math
import tempfile
from dataclasses import asdict, replace
from datetime import date
from itertools import chain, count, zip_longest
from pathlib import Path
from typing import Dict, Iterable, Iterator, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.step_naming import _read_dock_prefs, dock_prefs_path, load_dock_prefs, update_dock_prefs
from xytd_cam.contracts import (
    LayerMeta, MakeDwgFrameConfig, MakeDwgLayoutPreview, MakeDwgPreviewCell, MakeDwgRequest, SmtBom,
    MakeDwgLabel,
)

from .frame_geometry import (
    _BOM_LINE, _BOM_TEXT, Bounds,
    build_reference_frame_segments, clear_box,
    CLEAR_BOX_ASPECT, clear_box_aspect, CLEAR_BOX_BASE, compute_dim_scale,
    choose_smt_placement, compute_frame_placement,
    DEFAULT_FILL_RATIO, DEFAULT_FRAME_CONFIG, _DIM_STYLE,
    DIM_PAPER_ARROW_SIZE, DIM_PAPER_TEXT_HEIGHT, layout_aspect, DWG_PRINT_CLEAR_WIDTH,
    FILL_RATIO_MAX, FILL_RATIO_MIN, FramePlacement, _LABEL_LAYER,
    _LAYERS, LAYOUT_COLS_MAX, LAYOUT_GAP_MAX_MM, Point,
    _PREFS_KEY, Segment, _SMT_LAYERS, _STYLE, Tags, _TOLERANCE_TEXT, validate_frame_variant, encode_dxf_unicode, _entity_prefix, _native_entities,
    _simsun_measurement, _smt_right_notes,
)
from .frame_inspection import (
    inspect_makedwg_dxf,
    _TableIndex,
)
from .rules import (
    classify_makedwg_layer, filter_smt_layers, GAP_MM, GROUP_GAP_MM, _Groups,
    is_smt_group_mirrored, MAKEDWG_LAYER_GROUPS, MAX_COLS_PER_GROUP_ROW, _Plan,
    smt_cell_groups, SMT_FIXED_LAYERS, smt_group_label, smt_group_title,
    SMT_MERGE_PAIRS, SMT_PROCESS_KEYS, SMT_PROCESS_LAYERS, protected_drawing_layers,
    smt_output_layers, smt_process_key, smt_process_members,
)
from .smt_bom import TablePlan, plan_table


__all__ = [
    "load_makedwg_frame_config", "save_makedwg_frame_config", "load_makedwg_layout_defaults",
    "save_makedwg_layout_defaults", "label_bounds", "inject_native_dxf_frame", "write_r12_dxf",
    "AUTO_LABEL_HEIGHT_SCALE", "OUTLINE_SOURCES", "resolve_outline_source", "group_layers_for_makedwg",
    "sort_layers_for_makedwg", "build_layout_plan", "build_adaptive_layout_plan", "drawing_plan",
    "relabel", "build_layout_preview", "clip_smt_outside", "Bounds", "Point", "FramePlacement", "Segment",
    "Tags", "build_reference_frame_segments", "clear_box", "CLEAR_BOX_ASPECT", "clear_box_aspect",
    "CLEAR_BOX_BASE", "compute_dim_scale", "compute_frame_placement", "DEFAULT_FILL_RATIO", "DEFAULT_FRAME_CONFIG",
    "DIM_PAPER_ARROW_SIZE", "DIM_PAPER_TEXT_HEIGHT", "layout_aspect", "DWG_PRINT_CLEAR_WIDTH",
    "FILL_RATIO_MAX", "FILL_RATIO_MIN", "LAYOUT_COLS_MAX", "LAYOUT_GAP_MAX_MM", "validate_frame_variant",
    "encode_dxf_unicode", "inspect_makedwg_dxf", "classify_makedwg_layer", "filter_smt_layers", "GAP_MM",
    "GROUP_GAP_MM", "is_smt_group_mirrored", "MAKEDWG_LAYER_GROUPS", "MAX_COLS_PER_GROUP_ROW",
    "smt_cell_groups", "SMT_FIXED_LAYERS", "smt_group_label", "smt_group_title", "SMT_MERGE_PAIRS",
    "SMT_PROCESS_KEYS", "SMT_PROCESS_LAYERS", "protected_drawing_layers", "smt_output_layers",
    "smt_process_key", "smt_process_members", "TablePlan", "plan_table", "_TOLERANCE_TEXT", "_smt_right_notes",
]


def _clean_config(raw: object) -> MakeDwgFrameConfig:
    if not isinstance(raw, dict):
        return DEFAULT_FRAME_CONFIG
    values = asdict(DEFAULT_FRAME_CONFIG)
    for name, default in values.items():
        value = raw.get(name)
        if name == "max_fill_ratio":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            value = float(value)
            if not math.isfinite(value) or not FILL_RATIO_MIN <= value <= FILL_RATIO_MAX:
                continue
            values[name] = value
            continue
        if type(value) is not type(default):
            continue
        if isinstance(value, str):
            value = " ".join(value.split())
            if not value or not value.isprintable():
                continue
        values[name] = value
    return MakeDwgFrameConfig(**values)


def load_makedwg_frame_config(variant: str = "") -> MakeDwgFrameConfig:
    if variant:
        validate_frame_variant(variant)
    try:
        raw = _read_dock_prefs(dock_prefs_path()).get(_PREFS_KEY)
    except (OSError, ValueError):
        raw = None
    config = _clean_config(raw)
    # 旧版连同签核信息一起保存默认 0.86。新版用户主动选回 0.86 时仍按原值使用。
    if (config.max_fill_ratio == 0.86
            and not (isinstance(raw, dict) and raw.get("fill_ratio_explicit") is True)):
        return replace(config, max_fill_ratio=DEFAULT_FILL_RATIO)
    return config


def save_makedwg_frame_config(config: MakeDwgFrameConfig, *, preserve_ratio: bool = False) -> MakeDwgFrameConfig:
    config = _clean_config(asdict(config))
    path = dock_prefs_path()
    try:
        prefs = _read_dock_prefs(path)
    except (FileNotFoundError, ValueError):
        prefs = {}
    fields = asdict(config)
    if preserve_ratio:
        # 修改签核或开关时，不用当前任务的数值覆盖共享填充率。
        previous = prefs.get(_PREFS_KEY)
        fields["max_fill_ratio"] = _clean_config(previous).max_fill_ratio
        if isinstance(previous, dict) and previous.get("fill_ratio_explicit") is True:
            fields["fill_ratio_explicit"] = True
    else:
        fields["fill_ratio_explicit"] = True
    prefs[_PREFS_KEY] = fields
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    temp_path = Path(stream.name)
    try:
        with stream:
            json.dump(prefs, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    return config


def load_makedwg_layout_defaults(variant: str) -> Dict[str, object]:
    raw = load_dock_prefs().get(f"makedwg_layout_{validate_frame_variant(variant)}")
    if not isinstance(raw, dict):
        return {}
    values = {}
    for key in ("col_gap_mm", "row_gap_mm"):
        value = raw.get(key)
        if type(value) in (int, float) and 0 <= value <= LAYOUT_GAP_MAX_MM:
            values[key] = round(float(value), 1)
    if variant == "dwg":
        for key in ("label_height_mm", "label_gap_mm"):
            value = raw.get(key)
            if type(value) in (int, float) and 0 <= value <= LAYOUT_GAP_MAX_MM:
                values[key] = value
        if type(raw.get("show_labels")) is bool:
            values["show_labels"] = raw["show_labels"]
    if variant == "smt" and raw.get("bom_placement") in ("auto", "top", "right"):
        values["bom_placement"] = raw["bom_placement"]
    cols = raw.get("max_cols")
    if type(cols) is int and 0 <= cols <= LAYOUT_COLS_MAX:
        values["max_cols"] = cols
    return values


def save_makedwg_layout_defaults(request: MakeDwgRequest, *, save_ratio: bool) -> None:
    variant = validate_frame_variant(request.frame_variant)
    changes = {f"makedwg_layout_{variant}": {
        "col_gap_mm": request.col_gap_mm, "row_gap_mm": request.row_gap_mm, "max_cols": request.max_cols,
    }}
    if variant == "smt":
        changes["makedwg_layout_smt"]["bom_placement"] = request.bom_placement
    if variant == "dwg" and request.rules is not None:
        changes["makedwg_layout_dwg"].update(show_labels=request.show_labels,
                                             label_height_mm=request.label_height_mm,
                                             label_gap_mm=request.label_gap_mm)
    if save_ratio and request.frame_config:
        # 恢复旧任务时只更新共享填充率，保留当前签核字段。
        changes[_PREFS_KEY] = dict(asdict(load_makedwg_frame_config()),
                                   max_fill_ratio=request.frame_config.max_fill_ratio, fill_ratio_explicit=True)
    update_dock_prefs(changes)


def label_bounds(bounds: Bounds, labels: Sequence[MakeDwgLabel]) -> Bounds:
    left, bottom, right, top = bounds
    for label in labels:
        left = min(left, label.x - label.width / 2)
        right = max(right, label.x + label.width / 2)
        top = max(top, label.y + label.box_height / 2)
    return left, bottom, right, top


def _drawing_text(labels, handles, owner):
    if not labels:
        return
    with _simsun_measurement() as measure:
        for label in labels:
            width, height = measure(label.text)
            if width * label.height > label.width or height * label.height > label.box_height:
                raise ValueError("名称超出预留位置，请重新生成单体图。")
            x, y = round(label.x, 9), round(label.y, 9)
            yield _entity_prefix("TEXT", next(handles), owner, _LABEL_LAYER, 25) + (
                (100, "AcDbText"), (10, x), (20, y), (30, 0.0), (40, round(label.height, 9)),
                (1, encode_dxf_unicode(label.text)), (7, _STYLE), (72, 1),
                (11, x), (21, y), (31, 0.0), (100, "AcDbText"), (73, 2),
            )


def _dim_style_tags(dim_scale: float) -> Tags:
    scale = round(float(dim_scale), 4)
    return (
        (40, scale),
        (41, DIM_PAPER_ARROW_SIZE),
        (42, 0.625),
        (44, 1.25),
        (73, 0),
        (74, 0),
        (77, 1),
        (78, 0),
        (140, DIM_PAPER_TEXT_HEIGHT),
        (147, 0.625),
        (179, 2),
        (271, 2),
        (278, 46),
        (280, 0),
    )


def _dim_header_vars(dim_scale: float) -> Tuple[Tuple[str, int, object], ...]:
    scale = round(float(dim_scale), 4)
    return (
        ("$DIMSTYLE", 2, _DIM_STYLE),
        ("$DIMSCALE", 40, scale),
        ("$DIMASZ", 40, DIM_PAPER_ARROW_SIZE),
        ("$DIMEXO", 40, 0.625),
        ("$DIMEXE", 40, 1.25),
        ("$DIMTIH", 70, 0),
        ("$DIMTOH", 70, 0),
        ("$DIMTAD", 70, 1),
        ("$DIMZIN", 70, 0),
        ("$DIMTXT", 40, DIM_PAPER_TEXT_HEIGHT),
        ("$DIMGAP", 40, 0.625),
        ("$DIMADEC", 70, 2),
        ("$DIMDEC", 70, 2),
        ("$DIMDSEP", 70, 46),
        ("$DIMJUST", 70, 0),
    )


def _native_table_records(table: _TableIndex, name: bytes, handles: Iterator[str],
                          *, variant: str = "dwg", has_bom: bool = False,
                          frame=True, labels=False, dim_scale: Optional[float] = None) -> Iterator[Tags]:
    owner = format(int(table.handle, 16), "X")
    prefix = ((330, owner), (100, "AcDbSymbolTableRecord"))
    if name == b"LTYPE" and (frame or labels) and b"CONTINUOUS" not in table.names:
        yield ((0, "LTYPE"), (5, next(handles))) + prefix + (
            (100, "AcDbLinetypeTableRecord"), (2, "CONTINUOUS"), (70, 0), (3, "Solid line"),
            (72, 65), (73, 0), (40, 0.0),
        )
    elif name == b"STYLE" and (frame or labels) and _STYLE.encode("ascii") not in table.names:
        yield ((0, "STYLE"), (5, next(handles))) + prefix + (
            (100, "AcDbTextStyleTableRecord"), (2, _STYLE), (70, 0), (40, 0.0), (41, 1.0),
            (50, 0.0), (71, 0), (42, 10.0), (3, "simsun.ttc"), (4, ""),
            (1001, "ACAD"), (1000, "SimSun"), (1071, 34),
        )
    elif name == b"LAYER":
        layers = (_SMT_LAYERS if variant == "smt" else _LAYERS) if frame else ()
        if labels:
            layers += ((_LABEL_LAYER, 7, 25),)
        if variant == "smt" and has_bom:
            layers += ((_BOM_LINE, 7, 25), (_BOM_TEXT, 7, 25))
        for layer, color, lineweight in layers:
            if layer.encode("ascii") not in table.names:
                yield ((0, "LAYER"), (5, next(handles))) + prefix + (
                    (100, "AcDbLayerTableRecord"), (390, "0"), (2, layer), (70, 0),
                    (62, color), (6, "CONTINUOUS"), (370, lineweight),
                )
    elif name == b"DIMSTYLE" and dim_scale is not None and _DIM_STYLE.encode("ascii") not in table.names:
        yield ((0, "DIMSTYLE"), (105, next(handles))) + prefix + (
            (100, "AcDbDimStyleTableRecord"), (2, _DIM_STYLE), (70, 0),
        ) + _dim_style_tags(dim_scale)


def _dxf_bytes(tags: Iterable[Tuple[int, object]], newline: bytes) -> bytes:
    return b"".join(f"{code:>3}".encode("ascii") + newline + str(value).encode("ascii") + newline
                    for code, value in tags)


def inject_native_dxf_frame(dxf_path: Path, *, job: str, config: Optional[MakeDwgFrameConfig],
                            placement: Optional[FramePlacement], date_text: Optional[str] = None,
                            variant: str = "dwg", labels: Sequence[MakeDwgLabel] = (),
                            dim_scale: Optional[float] = None) -> Path:
    validate_frame_variant(variant)
    if dim_scale is not None:
        if isinstance(dim_scale, bool) or not isinstance(dim_scale, (int, float)) or not math.isfinite(dim_scale) or dim_scale <= 0:
            raise ValueError("单体图标注比例必须为有限正数。")
    data = dxf_path.read_bytes()
    index = inspect_makedwg_dxf(data)
    model_space = index.model_space or index.first_entity_owner
    if not model_space or not int(model_space, 16):
        raise ValueError("DXF 缺少模型空间句柄。")

    newline = b"\r\n" if b"\r\n" in data[:data.index(b"\n") + 1] else b"\n"
    seed = index.header.get(b"$HANDSEED")
    first = max(int(seed.value, 16) if seed is not None else 0, index.max_handle + 1)
    handles = (format(value, "X") for value in count(first))
    edits = []
    table_names = (b"LTYPE", b"STYLE", b"LAYER") + ((b"DIMSTYLE",) if dim_scale is not None else ())
    for name in table_names:
        table = index.tables.get(name)
        if table is None or not table.handle or table.size_tag is None or table.end is None:
            raise ValueError(f"DXF 缺少完整的 {name.decode('ascii')} 表。")
        records = tuple(_native_table_records(table, name, handles, variant=variant,
                                              frame=placement is not None, labels=bool(labels),
                                              has_bom=bool(placement and placement.table and placement.table.lines),
                                              dim_scale=dim_scale))
        if records:
            tag = table.size_tag
            edits.append((tag.start, tag.end, _dxf_bytes(((70, table.records + len(records)),), newline)))
            edits.append((table.end, table.end, _dxf_bytes(chain.from_iterable(records), newline)))

    stamp = date.today().strftime("%Y.%m.%d") if date_text is None else date_text
    owner = format(int(model_space, 16), "X")
    frame = _native_entities(job, config, placement, stamp, handles, owner, variant=variant) if placement else ()
    entities = chain(frame, _drawing_text(labels, handles, owner))
    edits.append((index.entities_end, index.entities_end, _dxf_bytes(chain.from_iterable(entities), newline)))
    header_vars = [("$HANDSEED", 5, next(handles)), ("$FILLMODE", 70, 1)]
    if dim_scale is not None:
        header_vars.extend(_dim_header_vars(dim_scale))
    for name, code, value in header_vars:
        tag = index.header.get(name.encode("ascii"))
        if tag is None:
            edits.append((index.header_end, index.header_end, _dxf_bytes(((9, name), (code, value)), newline)))
        elif tag.value != str(value).encode("ascii"):
            edits.append((tag.start, tag.end, _dxf_bytes(((code, value),), newline)))

    stream = tempfile.NamedTemporaryFile("wb", prefix=".xytd_frame_", dir=dxf_path.parent, delete=False)
    pending = Path(stream.name)
    try:
        with stream, memoryview(data) as original:
            position = 0
            for start, end, replacement in sorted(edits, key=lambda edit: edit[0]):
                stream.write(original[position:start])
                stream.write(replacement)
                position = end
            stream.write(original[position:])
        pending.replace(dxf_path)
    finally:
        pending.unlink(missing_ok=True)
    return dxf_path


def write_r12_dxf(path: Path, segments: Sequence[Segment], layer_name: str) -> Path:
    if not layer_name or not layer_name.isascii() or not layer_name.isprintable():
        raise ValueError("DXF 层名须为可打印 ASCII 字符。")
    layers = ("0", layer_name) if layer_name != "0" else ("0",)
    with path.open("w", encoding="ascii", newline="\n") as stream:
        stream.write("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n")
        stream.write("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n70\n1\n"
                     "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0\n0\nENDTAB\n")
        stream.write(f"0\nTABLE\n2\nLAYER\n70\n{len(layers)}\n")
        for name in layers:
            stream.write(f"0\nLAYER\n2\n{name}\n70\n0\n62\n7\n6\nCONTINUOUS\n")
        stream.write("0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nBLOCKS\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n")
        for x1, y1, x2, y2 in segments:
            stream.write(f"0\nLINE\n8\n{layer_name}\n10\n{x1:.9f}\n20\n{y1:.9f}\n30\n0.0\n"
                         f"11\n{x2:.9f}\n21\n{y2:.9f}\n31\n0.0\n")
        stream.write("0\nENDSEC\n0\nEOF\n")
    return path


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


def smt_plan(groups, sizes, bom, preference, ratio, options, target=CLEAR_BOX_ASPECT):
    """每个候选位置都重新试排单元，按实际占用范围比较纸面比例。"""
    plans = {}

    def evaluate(side):
        aspect = layout_aspect("smt", bom, True, side) if target == CLEAR_BOX_ASPECT else target
        plan = plans[side] = _adaptive_plan(groups, sizes, aspect, a4=True, **options)
        width = max(x + sizes[layer.name][0] for layer, x, _ in plan)
        depth = max(-y + sizes[layer.name][1] for layer, _, y in plan)
        return compute_frame_placement((0, 0, width, depth), max_fill_ratio=ratio,
                                       variant="smt", bom=bom, bom_placement=side)

    placement = choose_smt_placement(bom, preference, evaluate)
    return plans[placement.table.placement], placement.table.placement


def build_layout_preview(
    layers: Sequence[LayerMeta], sizes: Mapping[str, Tuple[float, float]], *,
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
    rotation_deg: int = 0, outline_size: Tuple[float, float] = (0.0, 0.0),
    target_aspect: float = CLEAR_BOX_ASPECT,
    outline_offsets: Optional[Mapping[str, Tuple[float, float]]] = None,
    add_frame: bool = False, frame_config: Optional[MakeDwgFrameConfig] = None,
    variant: str = "dwg", bom: Optional[SmtBom] = None, units=(), request=None, bom_placement="auto",
) -> MakeDwgLayoutPreview:
    """按当前排板规则生成只读预览：单元左上角归一化到 (0, 0)，单位毫米。"""
    validate_frame_variant(variant)
    framed = add_frame and (frame_config is None or frame_config.enabled)
    ratio = frame_config.max_fill_ratio if frame_config else DEFAULT_FILL_RATIO
    aspect = layout_aspect(variant, None, framed) if target_aspect == CLEAR_BOX_ASPECT else target_aspect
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
    labels, resolved = (), ""
    if variant == "smt" and framed and bom and groups:
        plan, resolved = smt_plan(groups, sizes, bom, bom_placement, ratio, options, target_aspect)
    elif units:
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
                                            variant=variant, bom=bom, bom_placement=resolved or "top")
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
            frame["resolved_bom_placement"] = resolved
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
