"""Frame geometry."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterator, Optional, Tuple
from xytd_cam.core.smt_bom import plan_table, TablePlan
from xytd_cam.ui.contracts import MakeDwgFrameConfig, SmtBom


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
_SMT_NOTE_X = (625.0, 1150.0)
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


# A4 横向每边留 5 mm，另留 0.25 mm 给外框半线宽。保留原模板坐标和分区。
A4_FRAME_WIDTH = 297.0 - 2 * 5.25
A4_FRAME_HEIGHT = 210.0 - 2 * 5.25
_A4_AXIS_RATIO = (A4_FRAME_WIDTH / _OUTER[2]) / (A4_FRAME_HEIGHT / _OUTER[3])
DWG_PRINT_CLEAR_WIDTH = (clear_box()[2] - clear_box()[0]) * A4_FRAME_WIDTH / _OUTER[2]


def layout_aspect(variant: str, bom: Optional[SmtBom], framed: bool) -> float:
    """带框按纸面净空试排，贴片图先扣除 BOM 和右半区说明。无框保留原比例。"""
    if framed:
        return clear_box_aspect(variant, bom) * _A4_AXIS_RATIO
    return clear_box_aspect(variant, bom) if variant == "smt" else CLEAR_BOX_ASPECT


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
