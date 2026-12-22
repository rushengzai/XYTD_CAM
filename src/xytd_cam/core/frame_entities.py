"""Frame entities."""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterator, Optional, Sequence, Tuple
from xytd_cam.core.smt_bom import TablePlan
from xytd_cam.ui.contracts import MakeDwgFrameConfig

from .frame_geometry import (
    _BADGES, _BOM_LINE, _BOM_TEXT, _BORDER, _BOTTOM, Bounds, _CHANGE_BOX, _CHANGE_X, _CHANGE_Y,
    clear_box, _corners, _DWG_COVER_NOTE, _DWG_GROUND_NOTE, _DWG_PROCESS_NOTE,
    _DWG_SPEC_LEFT, _DWG_SPEC_RIGHT, _DWG_SPEC_ROW, _DWG_SPEC_BOX_LEFT, _DWG_SPEC_BOX_RIGHT,
    _DWG_NOTE_BOTTOM, _DWG_NOTE_ROW, _DWG_NOTE_TOP, _DWG_TOLERANCE_RIGHT, FramePlacement, _GREEN, _INNER,
    _LEFT, _NAMES_X, _NOTE, _OUTER, _placed_point, Point, _PRODUCT_X, _RED, _RIGHT, Segment,
    _SMT_ASSEMBLY_NOTE, _SMT_CAUTION_BOX, _SMT_CAUTION_NOTE, _SMT_NOTE_X, _SMT_SOURCE_NOTE, _STYLE,
    _TABLE, Tags, _TEXT, _ticks, _TITLE_BOX, _TITLE_Y, _TOL, _TOLERANCE_BOX, _TOLERANCE_ROW,
    _TOLERANCE_TEXT, _TOP, _UNITS_X, _zones,
)


def encode_dxf_unicode(text: str) -> str:
    """将文字转换为 DXF 的 ASCII UTF-16 转义，保持单组单行。"""
    utf16 = text.encode("utf-16-le", errors="surrogatepass")
    units = (int.from_bytes(utf16[index:index + 2], "little") for index in range(0, len(utf16), 2))
    return "".join(chr(unit) if 32 <= unit < 127 else f"\\U+{unit:04X}" for unit in units)


class _Fixed(ctypes.Structure):
    _fields_ = [("fraction", wintypes.WORD), ("value", wintypes.SHORT)]


class _Mat2(ctypes.Structure):
    _fields_ = [(name, _Fixed) for name in ("eM11", "eM12", "eM21", "eM22")]


class _GlyphMetrics(ctypes.Structure):
    _fields_ = [
        ("width", wintypes.UINT), ("height", wintypes.UINT), ("origin", wintypes.POINT),
        ("advance_x", wintypes.SHORT), ("advance_y", wintypes.SHORT),
    ]


@contextmanager
def _simsun_measurement():
    if not hasattr(ctypes, "WinDLL"):
        raise RuntimeError("原生图框文字测量需要 Windows GDI。")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    hdc, hfont, obj = wintypes.HDC, wintypes.HFONT, wintypes.HGDIOBJ
    signatures = (
        ("CreateCompatibleDC", (hdc,), hdc),
        ("DeleteDC", (hdc,), wintypes.BOOL),
        ("CreateFontW", (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8 + (wintypes.LPCWSTR,), hfont),
        ("SelectObject", (hdc, obj), obj),
        ("DeleteObject", (obj,), wintypes.BOOL),
        ("GetTextExtentPoint32W", (hdc, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.SIZE)), wintypes.BOOL),
        ("GetGlyphOutlineW", (hdc, wintypes.UINT, wintypes.UINT, ctypes.POINTER(_GlyphMetrics),
                              wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(_Mat2)), wintypes.DWORD),
    )
    for name, argtypes, restype in signatures:
        function = getattr(gdi, name)
        function.argtypes = argtypes
        function.restype = restype
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        raise RuntimeError("无法创建原生图框字体测量设备。")
    font = None
    previous = None
    try:
        font = gdi.CreateFontW(-1024, 0, 0, 0, 400, 0, 0, 0, 134, 7, 0, 0, 0, "SimSun")
        previous = gdi.SelectObject(dc, font) if font else None
        if not previous or previous == ctypes.c_void_p(-1).value:
            raise RuntimeError("无法选用宋体进行 DXF 字宽测量。")
        metrics = _GlyphMetrics()
        identity = _Mat2(_Fixed(0, 1), _Fixed(), _Fixed(), _Fixed(0, 1))
        # DXF 字高以大写字母高度为基准。GGO_METRICS 只读尺寸，不取轮廓。
        if gdi.GetGlyphOutlineW(dc, ord("H"), 0, ctypes.byref(metrics), 0, None,
                                ctypes.byref(identity)) == 0xFFFFFFFF or not metrics.height:
            raise RuntimeError("无法取得宋体大写字高。")

        def measure(value: str) -> Tuple[float, float]:
            size = wintypes.SIZE()
            length = len(value.encode("utf-16-le", errors="surrogatepass")) // 2
            if not gdi.GetTextExtentPoint32W(dc, value, length, ctypes.byref(size)):
                raise RuntimeError("无法测量原生图框文字。")
            return size.cx / metrics.height, size.cy / metrics.height

        yield measure
    finally:
        if previous and previous != ctypes.c_void_p(-1).value:
            gdi.SelectObject(dc, previous)
        if font:
            gdi.DeleteObject(font)
        gdi.DeleteDC(dc)


@dataclass(frozen=True)
class _TextCell:
    value: str
    box: Bounds
    height: float
    layer: str = _TEXT
    left_align: bool = False


def _text_row(values: Sequence[str], xs: Sequence[float], top: float, bottom: float,
              height: float) -> Iterator[_TextCell]:
    for value, left, right in zip(values, xs, xs[1:]):
        if value:
            yield _TextCell(value, (left, bottom, right, top), height)


def _tolerance_rows() -> Iterator[Tuple[bool, str, float, float]]:
    for index, (bullet, value) in enumerate(_TOLERANCE_TEXT):
        top = _TOLERANCE_BOX[3] - index * _TOLERANCE_ROW
        yield bullet, value, top - _TOLERANCE_ROW, top


def _stacked_rows(values: Sequence[str], box: Bounds, height: float,
                  *, gap: float = 2.0, layer: str = _NOTE) -> Iterator[_TextCell]:
    """在 box 内自上而下逐行排放左对齐文字。"""
    x0, _y0, x1, y1 = box
    step = height + gap
    for index, value in enumerate(values):
        top = y1 - index * step
        yield _TextCell(value, (x0, top - height, x1, top), height, layer, left_align=True)


def _smt_right_notes(table: Optional[TablePlan]) -> Iterator[_TextCell]:
    """与产品区垂直居中。行高按最长说明的宋体字宽限定，表格变高时只收紧行距。"""
    _, bottom, _, top = clear_box("smt", table)
    row_height = 25.0
    rows = len(_SMT_ASSEMBLY_NOTE) + len(_SMT_SOURCE_NOTE)
    # 两组说明之间留三倍行距。
    spaces = rows - 2 + 3
    gap = min(12.0, (top - bottom - rows * row_height) / spaces)
    y = (top + bottom + rows * row_height + spaces * gap) / 2
    left, right = _SMT_NOTE_X
    for values in (_SMT_ASSEMBLY_NOTE, _SMT_SOURCE_NOTE):
        yield from _stacked_rows(values, (left, bottom, right, y), row_height, gap=gap)
        y -= len(values) * (row_height + gap) + 2 * gap


def _labels(job: str, config: MakeDwgFrameConfig, date_text: str, *, variant: str = "dwg",
            table: Optional[TablePlan] = None) -> Iterator[_TextCell]:
    for index, (x0, _, x1, _), (_, y0, _, y1) in _zones():
        for box in ((x0, _TOP, x1, _OUTER[3]), (x0, 0, x1, _BOTTOM)):
            yield _TextCell(str(index + 1), box, 15)
        for box in ((0, y0, _LEFT, y1), (_RIGHT, y0, _OUTER[2], y1)):
            yield _TextCell("ABCD"[index], box, 15)
    for (value, box, height), layer in zip(_BADGES, (_GREEN, _GREEN, _RED)):
        yield _TextCell(value, box, height, layer)
    yield from _text_row(("更改标记", "更改说明", "日期", "审批"), _CHANGE_X, *_CHANGE_Y[:2], 12)
    yield from _text_row((config.revision, config.change_note, date_text, config.reviewer),
                         _CHANGE_X, *_CHANGE_Y[1:3], 10)
    if variant == "smt":
        yield _TextCell(_SMT_CAUTION_NOTE[0], (_SMT_CAUTION_BOX[0], 128.0, _SMT_CAUTION_BOX[2], 162.0),
                        22, _NOTE, left_align=True)
        yield from _stacked_rows(_SMT_CAUTION_NOTE[1:], (_LEFT, _BOTTOM, 500.0, 126.0), 13, gap=5)
    else:
        yield from _stacked_rows(_DWG_PROCESS_NOTE, (258, _DWG_NOTE_BOTTOM, 580, _DWG_NOTE_TOP),
                                 _DWG_NOTE_ROW, gap=0, layer=_TEXT)
        yield from _stacked_rows(_DWG_SPEC_LEFT, _DWG_SPEC_BOX_LEFT, _DWG_SPEC_ROW, gap=0, layer=_TEXT)
        yield from _stacked_rows(_DWG_SPEC_RIGHT, _DWG_SPEC_BOX_RIGHT, _DWG_SPEC_ROW, gap=0, layer=_TEXT)
        yield from _stacked_rows(_DWG_GROUND_NOTE, (320, 114, _TITLE_BOX[0], 150), 18, gap=0, layer=_GREEN)
        yield from _stacked_rows(_DWG_COVER_NOTE, (_DWG_TOLERANCE_RIGHT, 34, _TITLE_BOX[0], 78),
                                 _DWG_NOTE_ROW, gap=0, layer=_RED)
        for bullet, value, bottom, top in _tolerance_rows():
            left = _LEFT + 13 if bullet else _LEFT
            yield _TextCell(value, (left, bottom, _DWG_TOLERANCE_RIGHT, top), 11, _TOL, left_align=True)
    for row, values in enumerate((
        ("", "姓 名"), ("绘图", config.drawer), ("审核", config.reviewer),
        ("QAE", config.qae), ("批准", config.approver),
    )):
        yield from _text_row(values, _NAMES_X, *_TITLE_Y[row:row + 2], 14)
    for row, values in enumerate((
        ("版本", config.revision), ("版次", ""), ("单位", "mm"), ("未注公差", "±0.1"), ("页次", "第1页 共1页"),
    )):
        yield from _text_row(values, _UNITS_X, *_TITLE_Y[row:row + 2], 13)
    a, b, c = _PRODUCT_X
    title = "贴片图" if variant == "smt" else "单体图"
    yield _TextCell("鑫盈通达电子科技有限公司", (a, _TITLE_Y[2], c, _TITLE_Y[0]), 18)
    yield from _text_row(("产品号", f"{job.upper()}-{title}"), _PRODUCT_X, *_TITLE_Y[2:4], 15)
    yield _TextCell("零件名称", (a, _BOTTOM, b, _TITLE_Y[3]), 14)
    yield _TextCell(title, (b, _BOTTOM, c, _TITLE_Y[3]), 30)
    if variant == "smt":
        yield from _smt_right_notes(table)
        if table:
            for x0, y0, x1, y1, text in table.text:
                yield _TextCell(text, (x0, y0, x1, y1), table.height, _BOM_TEXT)


def _table_segments() -> Iterator[Segment]:
    for x in _CHANGE_X[1:-1]:
        yield x, _CHANGE_Y[-1], x, _TOP
    for y in _CHANGE_Y[1:-1]:
        yield _CHANGE_X[0], y, _RIGHT, y
    for x in (_NAMES_X[1], _PRODUCT_X[0], _PRODUCT_X[-1], _UNITS_X[1]):
        yield x, _BOTTOM, x, _TITLE_Y[0]
    yield _PRODUCT_X[1], _BOTTOM, _PRODUCT_X[1], _TITLE_Y[2]
    for y in _TITLE_Y[1:-1]:
        if y in _TITLE_Y[2:4]:
            yield _NAMES_X[0], y, _RIGHT, y
        else:
            yield _NAMES_X[0], y, _NAMES_X[-1], y
            yield _UNITS_X[0], y, _RIGHT, y
    yield _NAMES_X[0], _TITLE_Y[0], _NAMES_X[1], _TITLE_Y[1]
    yield _UNITS_X[1], _TITLE_Y[1], _RIGHT, _TITLE_Y[2]


def _entity_prefix(kind: str, handle: str, owner: str, layer: str, lineweight: int) -> Tags:
    return ((0, kind), (5, handle), (330, owner), (100, "AcDbEntity"), (8, layer), (370, lineweight))


def _polyline(handle: str, owner: str, layer: str, lineweight: int, width: float,
              points: Sequence[Point], placement: FramePlacement, *, closed: bool = False,
              bulge: float = 0.0) -> Tags:
    tags = list(_entity_prefix("LWPOLYLINE", handle, owner, layer, lineweight))
    tags.extend(((100, "AcDbPolyline"), (90, len(points)), (70, int(closed)),
                 (43, round(width * placement.detail_scale, 4))))
    for point in points:
        x, y = _placed_point(point, placement)
        tags.extend(((10, round(x, 9)), (20, round(y, 9))))
        if bulge:
            tags.append((42, bulge))
    return tuple(tags)


def _native_entities(job: str, config: MakeDwgFrameConfig, placement: FramePlacement,
                     stamp: str, handles: Iterator[str], owner: str, *, variant: str = "dwg") -> Iterator[Tags]:
    for box, layer, lineweight, width in (
        (_OUTER, _BORDER, 50, 1.8), (_INNER, _BORDER, 35, 1.2),
        *((box, _RED, 35, 1.0) for _, box, _ in _BADGES),
        (_CHANGE_BOX, _TABLE, 35, 1.1), (_TITLE_BOX, _TABLE, 35, 1.1),
    ):
        yield _polyline(next(handles), owner, layer, lineweight, width, _corners(box), placement, closed=True)
    for x0, y0, x1, y1 in _ticks():
        yield _polyline(next(handles), owner, _BORDER, 35, 1.2, ((x0, y0), (x1, y1)), placement)
    for x0, y0, x1, y1 in _table_segments():
        yield _polyline(next(handles), owner, _TABLE, 25, 0.75, ((x0, y0), (x1, y1)), placement)
    for bullet, _, bottom, top in () if variant == "smt" else _tolerance_rows():
        if bullet:
            cx, cy = _LEFT + 7, (bottom + top) / 2
            diameter = 6.5
            radius = diameter / 4 * placement.detail_scale / placement.scale_x
            # 圆环中心线直径和笔宽各为外径的一半，内径为零。
            yield _polyline(next(handles), owner, _TOL, 25, diameter / 2,
                            ((cx + radius, cy), (cx - radius, cy)), placement, closed=True, bulge=1.0)
    table = placement.table if variant == "smt" else None
    if table:
        for x0, y0, x1, y1 in table.lines:
            yield _polyline(next(handles), owner, _BOM_LINE, 25, .75, ((x0, y0), (x1, y1)), placement)
    with _simsun_measurement() as measure:
        for cell in _labels(job, config, stamp, variant=variant, table=table):
            x0, y0, x1, y1 = cell.box
            value = "".join(ch if ord(ch) >= 32 else " " for ch in cell.value)
            w_ratio, h_ratio = measure(value)
            height = min(cell.height, (y1 - y0 - 4) / h_ratio)
            width_factor = min(1.0, (x1 - x0 - 6) / (w_ratio * height * 1.03)) if w_ratio else 1.0
            x, y = _placed_point((x0 + 3 if cell.left_align else (x0 + x1) / 2, (y0 + y1) / 2), placement)
            x, y = round(x, 9), round(y, 9)
            yield _entity_prefix("TEXT", next(handles), owner, cell.layer, 25) + (
                (100, "AcDbText"), (10, x), (20, y), (30, 0.0), (40, round(height * placement.detail_scale, 9)),
                (1, encode_dxf_unicode(value)), (41, round(width_factor, 9)), (7, _STYLE),
                (72, 0 if cell.left_align else 1), (11, x), (21, y), (31, 0.0), (100, "AcDbText"), (73, 2),
            )
