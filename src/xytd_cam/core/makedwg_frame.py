"""A0 单体图参考框、原生 DXF 图框与偏好。"""

from __future__ import annotations

import ctypes
import io
import json
import math
import tempfile
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from datetime import date
from itertools import chain, count
from pathlib import Path
from typing import Dict, Iterable, Iterator, NamedTuple, Optional, Sequence, Tuple

from xytd_cam.core.step_naming import _read_dock_prefs, dock_prefs_path, load_dock_prefs, update_dock_prefs
from xytd_cam.core.smt_bom import TablePlan, plan_table
from xytd_cam.ui.contracts import MakeDwgFrameConfig, MakeDwgLabel, MakeDwgRequest, SmtBom

_LABEL_LAYER = "XYTD_DWG_LABEL"

Bounds = Tuple[float, float, float, float]
Segment = Tuple[float, float, float, float]
Point = Tuple[float, float]
Tags = Tuple[Tuple[int, object], ...]
DEFAULT_FRAME_CONFIG = MakeDwgFrameConfig()
_PREFS_KEY = "makedwg_frame"
DEFAULT_FILL_RATIO = 0.86
FILL_RATIO_MIN = 0.30
FILL_RATIO_MAX = 1.00
LAYOUT_GAP_MAX_MM = 500.0
LAYOUT_COLS_MAX = 50

_OUTER = (0.0, 0.0, 1189.0, 841.0)
_INNER = (28.0, 26.0, 1161.0, 815.0)
_BADGE_HEIGHT = 40.0
_CONTROL_HEIGHT = 43.0
_CHANGE_HEIGHT = 55.0
_TITLE_HEIGHT = 122.0
_TOLERANCE_ROW = 17.0
_TOLERANCE_TEXT = (
    (True, "一般公差:"),
    (False, "0--30:+/-0.10mm"),
    (False, "30—120:+/-0.15mm"),
    (False, "120以上:+/-0.3mm"),
    (True, "覆盖膜贴合偏位公差: ±0.2mm"),
    (True, "丝印位置公差: +/-0.3mm"),
    (True, "补强板、胶纸位置公差: +/-0.3mm"),
    (True, "钢片补强毛刺≤0.03mm"),
)
_LEFT, _BOTTOM, _RIGHT, _TOP = _INNER
_CHANGE_X = (716.0, 788.0, 1032.0, 1096.0, _RIGHT)
_CHANGE_Y = tuple(_TOP - row * _CHANGE_HEIGHT / 3 for row in range(4))
_TITLE_Y = tuple(_BOTTOM + (5 - row) * _TITLE_HEIGHT / 5 for row in range(6))
_NAMES_X = (508.0, 550.0, 701.0)
_PRODUCT_X = (701.0, 777.0, 1007.0)
_UNITS_X = (1007.0, 1086.0, _RIGHT)
_BADGES = (
    ("RoHS2.0", (_LEFT, _TOP - _BADGE_HEIGHT, _LEFT + 114, _TOP), 23),
    ("HF无卤", (_LEFT + 114, _TOP - _BADGE_HEIGHT, _LEFT + 230, _TOP), 27),
    ("受控文件", (_CHANGE_X[0] - 133, _TOP - _CONTROL_HEIGHT, _CHANGE_X[0], _TOP), 28),
)
_CHANGE_BOX = (_CHANGE_X[0], _CHANGE_Y[-1], _RIGHT, _TOP)
_TITLE_BOX = (_NAMES_X[0], _BOTTOM, _RIGHT, _TITLE_Y[0])
_TOLERANCE_BOX = (_LEFT, _BOTTOM, 500.0, _BOTTOM + len(_TOLERANCE_TEXT) * _TOLERANCE_ROW)

_BORDER = "XYTD_FRAME_BORDER"
_TABLE = "XYTD_FRAME_TABLE"
_TEXT = "XYTD_FRAME_TEXT"
_RED = "XYTD_FRAME_RED"
_GREEN = "XYTD_FRAME_GREEN"
_TOL = "XYTD_FRAME_TOL"
_NOTE = "XYTD_FRAME_NOTE"
_STYLE = "XYTD_CN"
_LAYERS = ((_BORDER, 7, 50), (_TABLE, 7, 35), (_TEXT, 7, 25), (_RED, 1, 35), (_GREEN, 3, 25), (_TOL, 6, 25))
_SMT_LAYERS = _LAYERS + ((_NOTE, 7, 25),)
_BOM_LINE, _BOM_TEXT = "XYTD_BOM_LINE", "XYTD_BOM_TEXT"
_VALID_VARIANTS = ("dwg", "smt")

# 单体图固定模板，导出后按料号在 CAD 中编辑。两组白字底部对齐。
_DWG_FINGER_NOTE = ("细手指：", "菲林线宽：0.07MM", "蚀刻线宽：0.07±0.02MM")
_DWG_LINE_NOTE = (
    "最小线宽：0.050±0.02",
    "最小线距：0.050±0.02",
    "补偿后：",
    "最小线宽：0.054",
    "最小线距：0.045",
)
_DWG_GROUND_NOTE = ("钢片地阻值小于3欧姆", "钢片地阻值小于10欧姆")
_DWG_COVER_NOTE = ("覆盖膜颜色：黄色、黑色、白色", "有周期")
_DWG_NOTE_ROW = 22.0
_DWG_NOTE_TOP = _TOP - 5.0
_DWG_NOTE_BOTTOM = _DWG_NOTE_TOP - len(_DWG_LINE_NOTE) * _DWG_NOTE_ROW
_DWG_TOLERANCE_RIGHT = 248.0

# 贴片图专属工艺说明与注意事项（原生可编辑 AC1015 TEXT，落于 XYTD_FRAME_NOTE 层）。
_SMT_ASSEMBLY_NOTE = (
    "209 华佳彩项目锡膏用千住",
    "元件客供 036客户 不接收锡珠/助焊剂/气泡小于25%",
    "焊盘上锡",
)
_SMT_SOURCE_NOTE = (
    "连接器、IC客供",
    "本厂贴件小料自购",
)
_SMT_CAUTION_NOTE = (
    "注意事项：测试点不上锡",
    "注意事项：",
    "1.电容客户如果无制定要求请使用村田或三星，如果有制定需要按制定品牌",
    "2.电容替代关系是以25V替代10V，高V可以代替低V，但低不能代替高",
    "3.电阻替代关系是以精度高的可替换精度低的，如：以±1%替代±5%的电阻",
)
_SMT_NOTE_X = (625.0, 1150.0)
_SMT_CAUTION_BOX = (_LEFT, _BOTTOM, 500.0, 162.0)

_CLEAR_INSET = 8.0
CLEAR_BOX_BASE: Bounds = (
    _INNER[0] + _CLEAR_INSET,
    _INNER[1] + max(_TITLE_HEIGHT, _TOLERANCE_ROW * len(_TOLERANCE_TEXT)) + _CLEAR_INSET,
    _INNER[2] - _CLEAR_INSET,
    _INNER[3] - max(_BADGE_HEIGHT, _CONTROL_HEIGHT, _CHANGE_HEIGHT) - _CLEAR_INSET,
)
# 单元排版沿用原始长宽比。单体图仅在套框时为顶部工艺文字增加留白。
CLEAR_BOX_ASPECT = (CLEAR_BOX_BASE[2] - CLEAR_BOX_BASE[0]) / (CLEAR_BOX_BASE[3] - CLEAR_BOX_BASE[1])


def validate_frame_variant(variant: str) -> str:
    if variant not in _VALID_VARIANTS:
        raise ValueError(f"不支持的图框类型：{variant}")
    return variant


def clear_box(variant: str = "dwg", table: Optional[TablePlan] = None) -> Bounds:
    """单体图避开顶端工艺文字，贴片图在表格下方左半区排版。"""
    validate_frame_variant(variant)
    left, bottom, right, top = CLEAR_BOX_BASE
    if variant == "smt":
        if table:
            top = table.bottom - 12
        return (left, bottom, (left + right) / 2.0, top)
    return (left, bottom, right, min(top, _DWG_NOTE_BOTTOM - _CLEAR_INSET))


def clear_box_aspect(variant: str = "dwg", bom: Optional[SmtBom] = None) -> float:
    box = clear_box(variant, plan_table(bom, CLEAR_BOX_BASE) if bom and variant == "smt" else None)
    return (box[2] - box[0]) / (box[3] - box[1])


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


def load_makedwg_frame_config() -> MakeDwgFrameConfig:
    try:
        return _clean_config(_read_dock_prefs(dock_prefs_path()).get(_PREFS_KEY))
    except (OSError, ValueError):
        return DEFAULT_FRAME_CONFIG


def save_makedwg_frame_config(config: MakeDwgFrameConfig) -> MakeDwgFrameConfig:
    config = _clean_config(asdict(config))
    path = dock_prefs_path()
    try:
        prefs = _read_dock_prefs(path)
    except (FileNotFoundError, ValueError):
        prefs = {}
    prefs[_PREFS_KEY] = asdict(config)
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
                                   max_fill_ratio=request.frame_config.max_fill_ratio)
    update_dock_prefs(changes)


@dataclass(frozen=True)
class FramePlacement:
    # scale 保留既有回执的较大轴缩放值。边框按各轴定位，字高和线宽采用较小轴。
    scale: float
    origin_x: float
    origin_y: float
    outer_bounds: Bounds
    clear_bounds: Bounds
    scale_x: float
    scale_y: float
    table: Optional[TablePlan] = None

    @property
    def detail_scale(self) -> float:
        return min(self.scale_x, self.scale_y)


def compute_frame_placement(
    content_bounds: Bounds, *, max_fill_ratio: float = DEFAULT_FILL_RATIO, min_scale: float = 0.01,
    variant: str = "dwg", bom: Optional[SmtBom] = None,
) -> FramePlacement:
    x0, y0, x1, y1 = content_bounds
    if not all(map(math.isfinite, content_bounds)) or x1 < x0 or y1 < y0:
        raise ValueError("单体图内容边界无效。")
    if not 0 < max_fill_ratio <= 1 or not math.isfinite(min_scale) or min_scale <= 0:
        raise ValueError("图框填充率或最小缩放系数无效。")
    table = plan_table(bom, CLEAR_BOX_BASE) if variant == "smt" and bom else None
    left, bottom, right, top = clear_box(variant, table)
    sx = max(min_scale, (x1 - x0) / ((right - left) * max_fill_ratio))
    sy = max(min_scale, (y1 - y0) / ((top - bottom) * max_fill_ratio))
    if variant == "smt":
        sx = sy = max(sx, sy)
    ox = (x0 + x1 - (left + right) * sx) / 2
    oy = (y0 + y1 - (bottom + top) * sy) / 2
    return FramePlacement(
        max(sx, sy), ox, oy,
        (ox, oy, ox + _OUTER[2] * sx, oy + _OUTER[3] * sy),
        (ox + left * sx, oy + bottom * sy, ox + right * sx, oy + top * sy),
        sx, sy, table,
    )


def _corners(box: Bounds) -> Tuple[Point, ...]:
    x0, y0, x1, y1 = box
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def _placed_point(point: Point, placement: FramePlacement) -> Point:
    x, y = point
    return (placement.origin_x + x * placement.scale_x, placement.origin_y + y * placement.scale_y)


def _zones() -> Iterator[Tuple[int, Bounds, Bounds]]:
    for index in range(4):
        left = _LEFT + index * (_RIGHT - _LEFT) / 4
        right = _LEFT + (index + 1) * (_RIGHT - _LEFT) / 4
        top = _TOP - index * (_TOP - _BOTTOM) / 4
        bottom = _TOP - (index + 1) * (_TOP - _BOTTOM) / 4
        yield index, (left, _TOP, right, _OUTER[3]), (0, bottom, _LEFT, top)


def _ticks() -> Iterator[Segment]:
    for index, (_, _, x, _), (_, y, _, _) in _zones():
        if index < 3:
            yield from ((x, _TOP, x, _OUTER[3]), (x, 0, x, _BOTTOM),
                        (0, y, _LEFT, y), (_RIGHT, y, _OUTER[2], y))


def build_reference_frame_segments(placement: FramePlacement) -> Tuple[Segment, ...]:
    boxes = (_OUTER, _INNER, *(box for _, box, _ in _BADGES), _CHANGE_BOX, _TOLERANCE_BOX, _TITLE_BOX)
    lines = list(_ticks())
    if placement.table:
        lines.extend(placement.table.lines)
    for box in boxes:
        points = _corners(box)
        lines.extend((*a, *b) for a, b in zip(points, points[1:] + points[:1]))
    return tuple((*_placed_point((x0, y0), placement), *_placed_point((x1, y1), placement))
                 for x0, y0, x1, y1 in lines)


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
        finger_top = _DWG_NOTE_BOTTOM + len(_DWG_FINGER_NOTE) * _DWG_NOTE_ROW
        yield from _stacked_rows(_DWG_FINGER_NOTE, (56, _DWG_NOTE_BOTTOM, 268, finger_top),
                                 _DWG_NOTE_ROW, gap=0, layer=_TEXT)
        yield from _stacked_rows(_DWG_LINE_NOTE, (282, _DWG_NOTE_BOTTOM, 560, _DWG_NOTE_TOP),
                                 _DWG_NOTE_ROW, gap=0, layer=_TEXT)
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


class _Tag(NamedTuple):
    code: int
    value: bytes
    start: int
    end: int


def _dxf_records(data: bytes) -> Iterator[Tuple[_Tag, Sequence[_Tag]]]:
    """按组码 0 读取记录，保留原始字节位置供定点修改。"""
    source = io.BytesIO(data)
    marker = None
    fields = []
    while True:
        start = source.tell()
        code = source.readline()
        if not code.strip():
            break
        value = source.readline()
        if not value:
            raise ValueError("DXF 组码缺少对应值。")
        tag = _Tag(int(code), value.strip(), start, source.tell())
        if tag.code == 0:
            if marker is not None:
                yield marker, fields
            marker, fields = tag, []
        elif marker is None:
            if tag.code != 999:
                raise ValueError("DXF 首个记录缺少组码 0。")
        else:
            fields.append(tag)
    if marker is not None:
        yield marker, fields


def _tag_value(fields: Sequence[_Tag], code: int) -> bytes:
    return next((item.value for item in fields if item.code == code), b"")


@dataclass
class _TableIndex:
    handle: bytes
    size_tag: Optional[_Tag]
    names: set[bytes] = field(default_factory=set)
    records: int = 0
    end: Optional[int] = None


@dataclass
class _DxfIndex:
    header: dict[bytes, _Tag] = field(default_factory=dict)
    tables: dict[bytes, _TableIndex] = field(default_factory=dict)
    max_handle: int = 0
    header_end: Optional[int] = None
    entities_end: Optional[int] = None
    model_space: bytes = b""
    first_entity_owner: Optional[bytes] = None
    eof: bool = False


# 检查 Genesis 输出及原生图框使用的实体。组码 0 本身不能证明存在图形。
_ENTITY_FIELDS = {
    b"LINE": (10, 20, 11, 21), b"POINT": (10, 20),
    b"ARC": (10, 20, 40, 50, 51), b"CIRCLE": (10, 20, 40),
    b"ELLIPSE": (10, 20, 11, 21, 40), b"VERTEX": (10, 20),
    b"LWPOLYLINE": (10, 20, 90), b"INSERT": (10, 20),
    b"TEXT": (10, 20, 40), b"MTEXT": (10, 20, 40),
    b"ATTRIB": (10, 20, 40), b"ATTDEF": (10, 20, 40),
    b"HATCH": (91, 92), b"SPLINE": (71, 72, 73, 74),
    b"SOLID": (10, 20, 11, 21, 12, 22, 13, 23),
    b"TRACE": (10, 20, 11, 21, 12, 22, 13, 23),
    b"3DFACE": (10, 20, 11, 21, 12, 22, 13, 23),
}
_HATCH_EDGE_FIELDS = {
    1: _ENTITY_FIELDS[b"LINE"],
    2: _ENTITY_FIELDS[b"ARC"],
    3: (10, 20, 11, 21, 40, 50, 51),
    4: (10, 20, 94, 95, 96),
}


def _valid_points(fields: Sequence[_Tag], count: int, x_code: int = 10) -> bool:
    # 多段线、样条等重复使用同一组码，不能只看最后一个顶点。
    index = 0
    for tag in fields:
        if tag.code in (x_code, x_code + 10):
            if tag.code != x_code + 10 * (index % 2) or not math.isfinite(float(tag.value)):
                return False
            index += 1
    return index == 2 * count


def _valid_hatch(fields: Sequence[_Tag], count: int) -> bool:
    starts = [i for i, tag in enumerate(fields) if tag.code == 92]
    if not starts or len(starts) != count:
        return False
    for start, end in zip(starts, starts[1:] + [len(fields)]):
        # 填充环之后的种子点不计入轮廓。样条边内部也有 97，不能据此截断整环。
        stop = next((i for i in range(start, end) if fields[i].code in (75, 98)), end)
        boundary = fields[start:stop]
        size = int(_tag_value(boundary, 93))
        if int(fields[start].value) & 2:
            if size < 2 or not _valid_points(boundary, size):
                return False
        else:
            edges = [i for i, tag in enumerate(boundary) if tag.code == 72]
            if size < 1 or len(edges) != size:
                return False
            for first, last in zip(edges, edges[1:] + [len(boundary)]):
                edge = boundary[first:last]
                required = _HATCH_EDGE_FIELDS[int(edge[0].value)]
                if not all(math.isfinite(float(_tag_value(edge, key))) for key in required):
                    return False
    return True


def _check_entity(kind: bytes, fields: Sequence[_Tag]) -> None:
    required = _ENTITY_FIELDS.get(kind)
    if required is None:
        raise ValueError(f"无法核实单体图 DXF 图元类型 {kind!r}。")
    values = {tag.code: tag.value for tag in fields}
    try:
        valid = all(math.isfinite(float(values[code])) for code in required)
        if kind in (b"CIRCLE", b"ARC", b"TEXT", b"MTEXT", b"ELLIPSE"):
            valid = valid and float(values[40]) > 0
        if kind in (b"TEXT", b"MTEXT"):
            valid = valid and bool(values.get(1) or values.get(3))
        elif kind == b"INSERT":
            valid = valid and bool(values.get(2)) and values.get(66, b"0") in (b"0", b"1")
        elif kind == b"LWPOLYLINE":
            count = int(values[90])
            valid = valid and count >= 2 and _valid_points(fields, count)
        elif kind == b"HATCH":
            valid = valid and _valid_hatch(fields, int(values[91]))
        elif kind == b"SPLINE":
            degree, knots, controls, fits = (int(values[code]) for code in required)
            valid = (valid and degree > 0 and max(controls, fits) >= 2
                     and knots == sum(tag.code == 40 for tag in fields)
                     and _valid_points(fields, controls) and _valid_points(fields, fits, 11))
    except (ValueError, KeyError, OverflowError):
        valid = False
    if not valid:
        raise ValueError(f"单体图 DXF 的 {kind.decode('ascii')} 图元字段缺失或无效。")


def inspect_makedwg_dxf(data: bytes) -> _DxfIndex:
    """核对 Genesis 单体图结构，供原样交付和图框合成共用。"""
    index = _DxfIndex()
    section = b""
    table = None
    sequence = None
    sequence_size = 0
    for marker, fields in _dxf_records(data):
        kind = marker.value.upper()
        if index.eof or not kind:
            raise ValueError("DXF 存在多余或空白记录。")
        if section == b"ENTITIES":
            if sequence is not None:
                if kind == b"SEQEND":
                    if sequence == b"VERTEX" and sequence_size < 2:
                        raise ValueError("DXF POLYLINE 顶点不足。")
                    if sequence == b"ATTRIB" and not sequence_size:
                        raise ValueError("DXF INSERT 缺少声明的属性。")
                    sequence = None
                elif kind == sequence:
                    _check_entity(kind, fields)
                    sequence_size += 1
                else:
                    raise ValueError("DXF 图元序列未闭合。")
            elif kind == b"POLYLINE":
                sequence, sequence_size = b"VERTEX", 0
            elif kind in (b"SEQEND", b"VERTEX", b"ATTRIB"):
                raise ValueError("DXF 图元序列缺少起点。")
            elif kind != b"ENDSEC":
                _check_entity(kind, fields)
                if kind == b"INSERT" and _tag_value(fields, 66) == b"1":
                    sequence, sequence_size = b"ATTRIB", 0
        if kind == b"SECTION":
            if section:
                raise ValueError("DXF 分段未闭合。")
            section = _tag_value(fields, 2).upper()
            if not section:
                raise ValueError("DXF 分段缺少名称。")
            if section == b"ENTITIES" and index.entities_end is not None:
                raise ValueError("DXF 存在重复的 ENTITIES 分段。")
            if section == b"HEADER":
                index.header = {name.value: value for name, value in zip(fields, fields[1:]) if name.code == 9}
        elif kind == b"ENDSEC":
            if not section:
                raise ValueError("DXF 分段结束标记无对应起点。")
            if section == b"HEADER":
                index.header_end = marker.start
            elif section == b"ENTITIES":
                index.entities_end = marker.start
            section = b""
        elif kind == b"EOF":
            if section or data[marker.end:].strip():
                raise ValueError("DXF 分段未闭合或 EOF 后存在多余数据。")
            index.eof = True
        elif not section:
            raise ValueError("DXF 分段以外存在记录。")
        elif section == b"TABLES":
            if kind == b"TABLE":
                name = _tag_value(fields, 2).upper()
                if name in (b"LTYPE", b"STYLE", b"LAYER", b"BLOCK_RECORD"):
                    table = _TableIndex(_tag_value(fields, 5), next((tag for tag in fields if tag.code == 70), None))
                    index.tables[name] = table
            elif kind == b"ENDTAB":
                if table is not None:
                    table.end = marker.start
                table = None
            elif table is not None:
                name = _tag_value(fields, 2).upper()
                table.names.add(name)
                table.records += 1
                if kind == b"BLOCK_RECORD" and name == b"*MODEL_SPACE":
                    index.model_space = _tag_value(fields, 5)
        elif section == b"ENTITIES" and index.first_entity_owner is None:
            depth = 0
            index.first_entity_owner = b""
            for tag in fields:
                if tag.code == 102 and tag.value.startswith(b"{"):
                    depth += 1
                elif tag.code == 102 and tag.value == b"}":
                    depth = max(0, depth - 1)
                elif tag.code == 330 and depth == 0:
                    index.first_entity_owner = tag.value
                    break
        seed = index.header.get(b"$HANDSEED")
        for tag in fields:
            if tag.code in (5, 105) and tag is not seed:
                index.max_handle = max(index.max_handle, int(tag.value, 16))
    version = index.header.get(b"$ACADVER")
    if version is None or version.value != b"AC1015":
        raise ValueError("单体图需要 Genesis 导出的 AC1015 DXF。")
    if index.header_end is None or index.entities_end is None or not index.eof:
        raise ValueError("DXF 缺少完整的 HEADER、ENTITIES 或 EOF。")
    if index.first_entity_owner is None:
        raise ValueError("单体图 DXF 不含图元。")
    return index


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


def _native_table_records(table: _TableIndex, name: bytes, handles: Iterator[str],
                          *, variant: str = "dwg", has_bom: bool = False,
                          frame=True, labels=False) -> Iterator[Tags]:
    owner = format(int(table.handle, 16), "X")
    prefix = ((330, owner), (100, "AcDbSymbolTableRecord"))
    if name == b"LTYPE" and b"CONTINUOUS" not in table.names:
        yield ((0, "LTYPE"), (5, next(handles))) + prefix + (
            (100, "AcDbLinetypeTableRecord"), (2, "CONTINUOUS"), (70, 0), (3, "Solid line"),
            (72, 65), (73, 0), (40, 0.0),
        )
    elif name == b"STYLE" and _STYLE.encode("ascii") not in table.names:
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


def _dxf_bytes(tags: Iterable[Tuple[int, object]], newline: bytes) -> bytes:
    return b"".join(f"{code:>3}".encode("ascii") + newline + str(value).encode("ascii") + newline
                    for code, value in tags)


def inject_native_dxf_frame(dxf_path: Path, *, job: str, config: Optional[MakeDwgFrameConfig],
                            placement: Optional[FramePlacement], date_text: Optional[str] = None,
                            variant: str = "dwg", labels: Sequence[MakeDwgLabel] = ()) -> Path:
    validate_frame_variant(variant)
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
    for name in (b"LTYPE", b"STYLE", b"LAYER"):
        table = index.tables.get(name)
        if table is None or not table.handle or table.size_tag is None or table.end is None:
            raise ValueError(f"DXF 缺少完整的 {name.decode('ascii')} 表。")
        records = tuple(_native_table_records(table, name, handles, variant=variant,
                                              frame=placement is not None, labels=bool(labels),
                                              has_bom=bool(placement and placement.table and placement.table.lines)))
        if records:
            tag = table.size_tag
            edits.append((tag.start, tag.end, _dxf_bytes(((70, table.records + len(records)),), newline)))
            edits.append((table.end, table.end, _dxf_bytes(chain.from_iterable(records), newline)))

    stamp = date.today().strftime("%Y.%m.%d") if date_text is None else date_text
    owner = format(int(model_space, 16), "X")
    frame = _native_entities(job, config, placement, stamp, handles, owner, variant=variant) if placement else ()
    entities = chain(frame, _drawing_text(labels, handles, owner))
    edits.append((index.entities_end, index.entities_end, _dxf_bytes(chain.from_iterable(entities), newline)))
    for name, code, value in (("$HANDSEED", 5, next(handles)), ("$FILLMODE", 70, 1)):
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
