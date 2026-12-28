"""封边参数与逐层工艺选择。所有模式先检查完整层对，再缩小操作范围。"""

from xytd_cam.core.step_naming import ROLE_PNL, ROLE_SET
from xytd_cam.modules.copper_common import CONTOURIZE
from xytd_cam.modules.origin_snapshots import _groups, _raw_polarity, _records
from xytd_cam.ui.contracts import FENGBIAN_TITLES, FengbianRequest

PNL_LAYER_PAIRS = (
    ("t", "t++", "gtl"),
    *((str(i), f"{i}++", f"l{i}") for i in range(2, 10)),
    ("b", "b++", "gbl"),
)
_SR_FILL = dict(
    polarity="positive", step_margin_x=1, step_margin_y=1.5,
    step_max_dist_x=2540, step_max_dist_y=2540, sr_margin_x=0.3, sr_margin_y=0.3,
    sr_max_dist_x=0, sr_max_dist_y=0, nest_sr="yes", stop_at_steps="", consider_feat="no",
    consider_drill="no", consider_rout="no", dest="affected_layers", attributes="no",
    use_profile="use_profile",
)
_MESH_SR_FILL = dict(_SR_FILL, step_margin_x=1.5)
_MESH_MESH_FILL = dict(
    type="standard", origin_type="datum", solid_type="surface", std_type="cross",
    min_brush="25.4", use_arcs="yes", symbol="", dx="2.54", dy="2.54", std_angle="45",
    std_line_width="200", std_step_dist="500", std_indent="odd", break_partial="yes",
    cut_prims="yes", outline_draw="yes", outline_width="200", outline_invert="no",
)
_MESH_SOLID_FILL = dict(
    type="solid", origin_type="datum", solid_type="surface", std_type="line",
    min_brush="25.4", use_arcs="yes", symbol="", dx="2.54", dy="2.54", std_angle="45",
    std_line_width="254", std_step_dist="1270", std_indent="odd", break_partial="yes",
    cut_prims="no", outline_draw="no", outline_width="0", outline_invert="no",
)
# 四周实心铜单独在空层上铺设，参数独立于交叉网格。
_MESH_SOLID_SR_FILL = dict(
    polarity="positive", step_margin_x=1.5, step_margin_y=1.5,
    step_max_dist_x=2540, step_max_dist_y=2540, sr_margin_x=0, sr_margin_y=0,
    sr_max_dist_x=0, sr_max_dist_y=0, nest_sr="no", stop_at_steps="", consider_feat="no",
    consider_drill="no", consider_rout="no", dest="affected_layers", attributes="no",
    use_profile="use_profile", fill_overlap_areas="no",
)
_MESH_PROFILE_FILL = dict(_SR_FILL, step_margin_x=0, step_margin_y=0, sr_margin_x=0, sr_margin_y=0)
_MESH_OTHER_TYPES = "line;arc;surface"
_PAD_CONTOURIZE = dict(CONTOURIZE, clean_hole_size="8000", clean_hole_mode="x_and_y")
# sel_resize 的 size 是图元总尺寸增量（µm）：外径/线宽/空隙总增量 +500 µm = 单边外扩 0.25 mm。
_MESH_PAD_RESIZE = "500"  # PAD 先转实心外轮廓（内孔=0），再对外径做 +500 µm
# PROFILE 轮廓面总尺寸 +600 µm = 单边 0.3 mm，形成沿 PROFILE 两侧各 0.3 mm 的修剪带。
_MESH_TRIM_RESIZE = "600"
_VENT_FILL = dict(
    _MESH_MESH_FILL, std_type="line", std_line_width="8000", std_step_dist="10000",
    outline_draw="no", outline_width="0",
)
VENT_ANGLES = ("45", "135")
# 未指定角度时，底层和第 6 至 9 层用 135°，其余层用 45°。
_VENT_135_LAYERS = frozenset(("l6", "l7", "l8", "l9", "gbl"))

COMPLEX_STYLES = ("none", "solid", "mesh", "vent:45", "vent:135")


def _mode_config(mode: str):
    if mode not in FENGBIAN_TITLES:
        raise ValueError(f"不支持的封边模式：{mode}")
    return FENGBIAN_TITLES[mode], PNL_LAYER_PAIRS, ROLE_SET if mode == "set" else ROLE_PNL


def _sr_fill_params(mode: str) -> dict:
    margin = 0.2 if mode == "set" else 0.3
    return dict(_SR_FILL, sr_margin_x=margin, sr_margin_y=margin)


def _vent_fill_params(angle: str) -> dict:
    """表格式斜线填充参数（fill_params），angle 为 45 或 135。"""
    if angle not in VENT_ANGLES:
        raise ValueError(f"不支持的填铜角度：{angle}")
    return dict(_VENT_FILL, std_angle=angle)


def vent_default_angles(targets) -> dict[str, str]:
    """各目标层的默认填铜角度（供界面初值与无界面自动运行使用）。"""
    return {target: ("135" if target in _VENT_135_LAYERS else "45") for target in targets}


def resolve_styles(request: FengbianRequest, targets: tuple[str, ...]) -> dict[str, str]:
    """仅勾选模式下按角度清单筛层，复杂模式跳过 none 和未列出的层。"""
    mode = request.mode
    if mode not in ("vent_pnl", "complex"):
        return dict.fromkeys(targets, "mesh" if mode == "mesh_pnl" else "solid")
    vent = mode == "vent_pnl"
    raw = request.fill_angles if vent else request.layer_styles
    label = "填铜角度" if vent else "填铜样式"
    if not isinstance(raw, tuple) or (vent and not isinstance(request.only_selected, bool)):
        raise ValueError(f"{label}参数格式无效。")
    if vent and not raw and not request.only_selected:
        raw = tuple(vent_default_angles(targets).items())
    choices = {}
    for item in raw:
        if not (isinstance(item, tuple) and len(item) == 2 and all(isinstance(v, str) for v in item)):
            raise ValueError(f"{label}参数格式无效。")
        layer, value = item
        if layer in choices:
            raise ValueError(f"{label}重复设置：{layer}")
        if layer not in targets:
            raise ValueError(f"{label}含非生效目标层：{layer}")
        if vent and value not in VENT_ANGLES:
            raise ValueError(f"{layer} 的填铜角度仅支持 45° / 135°。")
        if not vent and value not in COMPLEX_STYLES:
            raise ValueError(f"{layer} 的填铜样式不支持：{value}")
        choices[layer] = f"vent:{value}" if vent else value
    if vent and not request.only_selected and (missing := set(targets) - choices.keys()):
        raise ValueError("缺少填铜角度的目标层：" + "、".join(sorted(missing)))
    active = {name: style for name, style in choices.items() if style != "none"}
    if not active:
        raise ValueError("请至少勾选一层填铜。" if vent else "请至少为一层选择填铜样式。")
    return active


def _has_negative_polarity(text: str) -> bool:
    return any(_raw_polarity(group) == "N" for group in _groups(_records(text)))
