"""单体图和贴片图参考框、原生 DXF 图框与偏好。"""

from __future__ import annotations

import ctypes
import io
import json
import math
import tempfile
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from itertools import chain, count
from pathlib import Path
from typing import Dict, Iterable, Iterator, NamedTuple, Optional, Sequence, Tuple

from xytd_cam.core.step_naming import _read_dock_prefs, dock_prefs_path, load_dock_prefs, update_dock_prefs
from xytd_cam.core.smt_bom import TablePlan, plan_table
from xytd_cam.ui.contracts import MakeDwgFrameConfig, MakeDwgLabel, MakeDwgRequest, SmtBom

from .frame_geometry import (
    _BADGE_HEIGHT, _BADGES, _BOM_LINE, _BOM_TEXT, _BORDER, _BOTTOM, Bounds,
    build_reference_frame_segments, _CHANGE_BOX, _CHANGE_HEIGHT, _CHANGE_X, _CHANGE_Y, clear_box,
    CLEAR_BOX_ASPECT, clear_box_aspect, CLEAR_BOX_BASE, _CLEAR_INSET, compute_dim_scale,
    compute_frame_placement,
    _CONTROL_HEIGHT, _corners, DEFAULT_FILL_RATIO, DEFAULT_FRAME_CONFIG, _DIM_STYLE,
    DIM_PAPER_ARROW_SIZE, DIM_PAPER_TEXT_HEIGHT, _DWG_COVER_NOTE,
    layout_aspect, DWG_PRINT_CLEAR_WIDTH,
    _DWG_GROUND_NOTE, _DWG_NOTE_BOTTOM, _DWG_NOTE_ROW, _DWG_NOTE_TOP,
    _DWG_TOLERANCE_RIGHT, FILL_RATIO_MAX, FILL_RATIO_MIN, FramePlacement, _GREEN, _INNER, _LABEL_LAYER,
    _LAYERS, LAYOUT_COLS_MAX, LAYOUT_GAP_MAX_MM, _LEFT, _NAMES_X, _NOTE, _OUTER, _placed_point, Point,
    _PREFS_KEY, _PRODUCT_X, _RED, _RIGHT, Segment, _SMT_ASSEMBLY_NOTE, _SMT_CAUTION_BOX,
    _SMT_CAUTION_NOTE, _SMT_LAYERS, _SMT_NOTE_X, _SMT_SOURCE_NOTE, _STYLE, _TABLE, Tags, _TEXT, _ticks,
    _TITLE_BOX, _TITLE_HEIGHT, _TITLE_Y, _TOL, _TOLERANCE_BOX, _TOLERANCE_ROW, _TOLERANCE_TEXT, _TOP,
    _UNITS_X, _VALID_VARIANTS, validate_frame_variant, _zones,
)
from .frame_entities import (
    encode_dxf_unicode, _entity_prefix, _Fixed, _GlyphMetrics, _labels, _Mat2, _native_entities,
    _polyline, _simsun_measurement, _smt_right_notes, _stacked_rows, _table_segments, _text_row,
    _TextCell, _tolerance_rows,
)
from .frame_inspection import (
    _check_entity, _dxf_records, _DxfIndex, _ENTITY_FIELDS, _HATCH_EDGE_FIELDS, inspect_makedwg_dxf,
    _TableIndex, _Tag, _tag_value, _valid_hatch, _valid_points,
)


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
    cols = raw.get("max_cols")
    if type(cols) is int and 0 <= cols <= LAYOUT_COLS_MAX:
        values["max_cols"] = cols
    return values


def save_makedwg_layout_defaults(request: MakeDwgRequest, *, save_ratio: bool) -> None:
    variant = validate_frame_variant(request.frame_variant)
    changes = {f"makedwg_layout_{variant}": {
        "col_gap_mm": request.col_gap_mm, "row_gap_mm": request.row_gap_mm, "max_cols": request.max_cols,
    }}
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
