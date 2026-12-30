"""单体图和贴片图的图框几何与 DXF 实体。"""

from __future__ import annotations

import ctypes
import math
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterator, Optional, Sequence, Tuple

from xytd_cam.contracts import MakeDwgFrameConfig, SmtBom

from .smt_bom import plan_table, TableLayoutError, TablePlan


_LABEL_LAYER = "XYTD_DWG_LABEL"

Bounds = Tuple[float, float, float, float]
Segment = Tuple[float, float, float, float]
Point = Tuple[float, float]
Tags = Tuple[Tuple[int, object], ...]
DEFAULT_FRAME_CONFIG = MakeDwgFrameConfig()
_PREFS_KEY = "makedwg_frame"
DEFAULT_FILL_RATIO = DEFAULT_FRAME_CONFIG.max_fill_ratio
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
_DIM_STYLE = "XYTD_DIM"
DIM_PAPER_TEXT_HEIGHT = 2.5
DIM_PAPER_ARROW_SIZE = 2.5
_LAYERS = ((_BORDER, 7, 50), (_TABLE, 7, 35), (_TEXT, 7, 25), (_RED, 1, 35), (_GREEN, 3, 25), (_TOL, 6, 25))
_SMT_LAYERS = _LAYERS + ((_NOTE, 7, 25),)
_BOM_LINE, _BOM_TEXT = "XYTD_BOM_LINE", "XYTD_BOM_TEXT"
_VALID_VARIANTS = ("dwg", "smt")

# 单体图固定模板，导出后按料号在 CAD 中编辑。顶部仍预留五行净空。
_DWG_PROCESS_NOTE = (
    "最小线宽：0.000±0.02    最小线距：0.000±0.02",
    "补偿后：最小线宽：0.000    最小线距：0.000",
    "细手指：菲林线宽：0.00MM    蚀刻线宽：0.00±0.15MM",
)
_DWG_GROUND_NOTE = ("钢片地阻值小于3欧姆", "钢片地阻值小于10欧姆")
_DWG_COVER_NOTE = ("覆盖膜颜色：黄色、黑色、白色", "有周期")
_DWG_NOTE_ROW = 22.0
_DWG_NOTE_TOP = _TOP - 5.0
_DWG_NOTE_BOTTOM = _DWG_NOTE_TOP - 5 * _DWG_NOTE_ROW
_DWG_TOLERANCE_RIGHT = 248.0
_DWG_SPEC_LEFT = (
    "高亮线差分阻抗：100±10Ω",
    "高亮线单端阻抗：50±5Ω",
)
_DWG_SPEC_RIGHT = (
    "FPC+PI补强=0.2±0.03MM",
    "FPC+PI补强=0.3±0.03MM",
    "0.1FPC+0.025纯胶+0.2钢片 补强=0.325±0.05MM",
    "0.1FPC+0.05导电胶+0.2钢片 补强（接地）=0.35±0.05MM",
    "0.1FPC+0.025纯胶+0.2FR4补强 =0.325±0.05MM",
)
_DWG_SPEC_ROW = 24.0
_DWG_SPEC_TOP = _BOTTOM - 26.0
_DWG_SPEC_BOX_LEFT = (_LEFT, _DWG_SPEC_TOP - len(_DWG_SPEC_LEFT) * _DWG_SPEC_ROW, 312.0, _DWG_SPEC_TOP)
_DWG_SPEC_BOX_RIGHT = (320.0, _DWG_SPEC_TOP - len(_DWG_SPEC_RIGHT) * _DWG_SPEC_ROW, _RIGHT, _DWG_SPEC_TOP)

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
_SMT_NOTE_X = (853.0, 1148.0)
_SMT_CAUTION_BOX = (_LEFT, _BOTTOM, 500.0, 162.0)

_CLEAR_INSET = 8.0
CLEAR_BOX_BASE: Bounds = (
    _INNER[0] + _CLEAR_INSET,
    _INNER[1] + max(_TITLE_HEIGHT, _TOLERANCE_ROW * len(_TOLERANCE_TEXT)) + _CLEAR_INSET,
    _INNER[2] - _CLEAR_INSET,
    _INNER[3] - max(_BADGE_HEIGHT, _CONTROL_HEIGHT, _CHANGE_HEIGHT) - _CLEAR_INSET,
)
# 无框排版沿用原始长宽比。
CLEAR_BOX_ASPECT = (CLEAR_BOX_BASE[2] - CLEAR_BOX_BASE[0]) / (CLEAR_BOX_BASE[3] - CLEAR_BOX_BASE[1])


def validate_frame_variant(variant: str) -> str:
    if variant not in _VALID_VARIANTS:
        raise ValueError(f"不支持的图框类型：{variant}")
    return variant


def clear_box(variant: str = "dwg", table: Optional[TablePlan] = None) -> Bounds:
    """单体图避开顶端工艺文字，贴片图避开表格和工艺说明。"""
    validate_frame_variant(variant)
    left, bottom, right, top = CLEAR_BOX_BASE
    if variant == "smt":
        if table and table.placement == "right":
            return (left, bottom, table.left - 16, top)
        return (left, bottom, _SMT_NOTE_X[0] - 16, table.bottom - 12 if table else top)
    return (left, bottom, right, min(top, _DWG_NOTE_BOTTOM - _CLEAR_INSET))


def clear_box_aspect(variant: str = "dwg", bom: Optional[SmtBom] = None,
                     bom_placement: str = "top") -> float:
    box = clear_box(variant, plan_table(bom, CLEAR_BOX_BASE, bom_placement) if bom and variant == "smt" else None)
    return (box[2] - box[0]) / (box[3] - box[1])


# A4 横向每边留 5 mm，另留 0.25 mm 给外框半线宽。保留原模板坐标和分区。
A4_FRAME_WIDTH = 297.0 - 2 * 5.25
A4_FRAME_HEIGHT = 210.0 - 2 * 5.25
_A4_AXIS_RATIO = (A4_FRAME_WIDTH / _OUTER[2]) / (A4_FRAME_HEIGHT / _OUTER[3])
DWG_PRINT_CLEAR_WIDTH = (clear_box()[2] - clear_box()[0]) * A4_FRAME_WIDTH / _OUTER[2]


def layout_aspect(variant: str, bom: Optional[SmtBom], framed: bool, bom_placement: str = "top") -> float:
    """带框按纸面净空试排，贴片图先扣除 BOM 和右栏说明。无框保留原比例。"""
    if framed:
        return clear_box_aspect(variant, bom, bom_placement) * _A4_AXIS_RATIO
    return clear_box_aspect(variant, bom, bom_placement) if variant == "smt" else CLEAR_BOX_ASPECT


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


def choose_smt_placement(bom, bom_placement, evaluate) -> FramePlacement:
    """按实际纸面图形大小选择，同等缩放时优先保留更大的表格字高。"""
    if bom_placement not in ("top", "right", "auto"):
        raise ValueError("不支持的 BOM 位置。")
    if not bom or bom.reserve_pct:
        return evaluate("top")
    if bom_placement != "auto":
        return evaluate(bom_placement)
    candidates = []
    for side in ("top", "right"):
        try:
            candidates.append(evaluate(side))
        except TableLayoutError:
            continue
    if not candidates:
        raise ValueError("BOM 排版过高，无法在一页内清晰显示，请缩小选区或分表。")
    candidates.sort(key=lambda item: item.scale)
    if len(candidates) == 2 and candidates[1].scale < 1.02 * candidates[0].scale:
        return max(candidates, key=lambda item: item.table.height)
    return candidates[0]


def compute_frame_placement(
    content_bounds: Bounds, *, max_fill_ratio: float = DEFAULT_FILL_RATIO, min_scale: float = 0.01,
    variant: str = "dwg", bom: Optional[SmtBom] = None, bom_placement: str = "top",
) -> FramePlacement:
    x0, y0, x1, y1 = content_bounds
    if not all(map(math.isfinite, content_bounds)) or x1 < x0 or y1 < y0:
        raise ValueError("单体图内容边界无效。")
    if not 0 < max_fill_ratio <= 1 or not math.isfinite(min_scale) or min_scale <= 0:
        raise ValueError("图框填充率或最小缩放系数无效。")
    table = plan_table(bom, CLEAR_BOX_BASE, bom_placement) if variant == "smt" and bom else None
    left, bottom, right, top = clear_box(variant, table)
    sx = max(min_scale, (x1 - x0) / ((right - left) * max_fill_ratio))
    sy = max(min_scale, (y1 - y0) / ((top - bottom) * max_fill_ratio))
    # 以需要更多空间的一轴定整张纸的比例，仅放大图框，产品在模型空间保持 1:1。
    sy = max(sy, sx / _A4_AXIS_RATIO)
    sx = sy * _A4_AXIS_RATIO
    ox = (x0 + x1 - (left + right) * sx) / 2
    oy = (y0 + y1 - (bottom + top) * sy) / 2
    return FramePlacement(
        max(sx, sy), ox, oy,
        (ox, oy, ox + _OUTER[2] * sx, oy + _OUTER[3] * sy),
        (ox + left * sx, oy + bottom * sy, ox + right * sx, oy + top * sy),
        sx, sy, table,
    )


def compute_dim_scale(
    content_bounds: Bounds, placement: Optional[FramePlacement] = None, *, min_scale: float = 0.01,
) -> float:
    """按 A4 横向有效幅面换算全局标注比例（DIMSCALE），保证打印纸面字高与箭头恒定清晰。"""
    if not math.isfinite(min_scale) or min_scale <= 0:
        raise ValueError("标注最小缩放系数必须为有限正数。")
    if placement is not None:
        outer_w = placement.outer_bounds[2] - placement.outer_bounds[0]
        outer_h = placement.outer_bounds[3] - placement.outer_bounds[1]
        scale = max(outer_w / A4_FRAME_WIDTH, outer_h / A4_FRAME_HEIGHT)
    else:
        x0, y0, x1, y1 = content_bounds
        if not all(map(math.isfinite, content_bounds)) or x1 < x0 or y1 < y0:
            raise ValueError("单体图内容边界无效。")
        scale = max((x1 - x0) / A4_FRAME_WIDTH, (y1 - y0) / A4_FRAME_HEIGHT)
    if not math.isfinite(scale):
        raise ValueError("单体图标注比例无效。")
    return round(max(min_scale, scale), 4)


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
    vertical_inset: float = 4.0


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
    left, right = _SMT_NOTE_X
    if table and table.placement == "right":
        top = table.bottom - 12
        left = table.left
    # 宋体 GDI 全字高约为 DXF 大写字高的 1.5 倍。
    row_height = 15.0
    line_box = 1.5 * row_height
    rows = len(_SMT_ASSEMBLY_NOTE) + len(_SMT_SOURCE_NOTE)
    # 两组说明之间留三倍行距。
    spaces = rows - 2 + 3
    gap = min(12.0, (top - bottom - rows * line_box) / spaces)
    y = (top + bottom + rows * line_box + spaces * gap) / 2
    for values in (_SMT_ASSEMBLY_NOTE, _SMT_SOURCE_NOTE):
        for value in values:
            yield _TextCell(value, (left, y - line_box, right, y), row_height, _NOTE, left_align=True, vertical_inset=0)
            y -= line_box + gap
        y -= 2 * gap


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
            inset = cell.vertical_inset
            if cell.layer == _BOM_TEXT:
                inset = min(2., max(.1, y1 - y0 - 1.35 * cell.height))
            height = min(cell.height, (y1 - y0 - inset) / h_ratio)
            width_factor = min(1.0, (x1 - x0 - 6) / (w_ratio * height * 1.03)) if w_ratio else 1.0
            x, y = _placed_point((x0 + 3 if cell.left_align else (x0 + x1) / 2, (y0 + y1) / 2), placement)
            x, y = round(x, 9), round(y, 9)
            yield _entity_prefix("TEXT", next(handles), owner, cell.layer, 25) + (
                (100, "AcDbText"), (10, x), (20, y), (30, 0.0), (40, round(height * placement.detail_scale, 9)),
                (1, encode_dxf_unicode(value)), (41, round(width_factor, 9)), (7, _STYLE),
                (72, 0 if cell.left_align else 1), (11, x), (21, y), (31, 0.0), (100, "AcDbText"), (73, 2),
            )
