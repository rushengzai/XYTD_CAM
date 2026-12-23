"""全局 UI Design Token 与 PyQt5 护眼松绿精密工作台 QSS 规范（单一真源）。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Optional, Tuple

THEME_LIGHT = "light"
THEME_DARK = "dark"


@dataclass(frozen=True)
class Colors:
    bg_canvas: str = "#F4F6F1"
    bg_surface: str = "#FFFFFF"
    bg_header_tint: str = "#F7FAF5"
    bg_subtle: str = "#EAEFE6"
    bg_hover: str = "#EDF4EA"
    bg_selected: str = "#E2F0E6"
    border: str = "#DCE3D8"
    border_strong: str = "#C1CDBE"
    border_brand: str = "#9AC8AD"
    brand_primary: str = "#1F6E43"
    brand_fg: str = "#1F6E43"
    brand_hover: str = "#175835"
    brand_pressed: str = "#114227"
    brand_disabled: str = "#9BBFA9"
    brand_accent: str = "#2E8B57"
    accent_copper: str = "#B4692E"
    text_primary: str = "#1C2A22"
    text_secondary: str = "#4E5E54"
    text_muted: str = "#7F8F85"
    status_success_bg: str = "#E3F4E8"
    status_success_fg: str = "#166534"
    status_success_border: str = "#A7D7B7"
    status_info_bg: str = "#E4F2F6"
    status_info_fg: str = "#1E607A"
    status_info_border: str = "#AAD3E1"
    status_warn_bg: str = "#FBF0DE"
    status_warn_fg: str = "#9A5518"
    status_warn_border: str = "#E7C493"
    status_purple_bg: str = "#F1EAF8"
    status_purple_fg: str = "#6B3FA0"
    status_purple_border: str = "#D2BBE8"
    status_danger_bg: str = "#FDECEC"
    status_danger_fg: str = "#B42318"
    status_danger_border: str = "#F2B8B5"
    card_shadow_border: str = "#CFD9CC"
    hairline: str = "rgba(28, 42, 34, 0.08)"
    key_ledge: str = "#B7C5B3"
    brand_ledge: str = "#114227"
    scrollbar_handle: str = "#C4D0C0"
    scrollbar_handle_hover: str = "#9DB298"
    switch_off_hover: str = "#B3C2B0"
    switch_knob: str = "#FFFFFF"
    segment_hover_bg: str = "rgba(31, 110, 67, 0.06)"
    tooltip_bg: str = "#1C2A22"
    tooltip_fg: str = "#FFFFFF"
    tooltip_border: str = "#1C2A22"


LIGHT_COLORS = Colors()
DARK_COLORS = Colors(
    bg_canvas="#111814",
    bg_surface="#19231D",
    bg_header_tint="#1E2C24",
    bg_subtle="#222F28",
    bg_hover="#27392F",
    bg_selected="#1D3C2C",
    border="#2B3B32",
    border_strong="#3D5346",
    border_brand="#397E57",
    brand_primary="#258550",
    brand_fg="#58DA93",
    brand_hover="#2FA062",
    brand_pressed="#1D6C40",
    brand_disabled="#2A543E",
    brand_accent="#45C982",
    accent_copper="#D99252",
    text_primary="#E6EFE9",
    text_secondary="#A6BBB0",
    text_muted="#738A7E",
    status_success_bg="#183424",
    status_success_fg="#7CE3A8",
    status_success_border="#2E6D49",
    status_info_bg="#17303C",
    status_info_fg="#7BD0ED",
    status_info_border="#2C5E73",
    status_warn_bg="#362816",
    status_warn_fg="#F4BE74",
    status_warn_border="#6B4D24",
    status_purple_bg="#2B2038",
    status_purple_fg="#CBA8F5",
    status_purple_border="#543B73",
    status_danger_bg="#391D1F",
    status_danger_fg="#F89B95",
    status_danger_border="#763338",
    card_shadow_border="#0B110E",
    hairline="rgba(230, 239, 233, 0.08)",
    key_ledge="#0C130F",
    brand_ledge="#134D2C",
    scrollbar_handle="#384C40",
    scrollbar_handle_hover="#4F6B5B",
    switch_off_hover="#4D6658",
    switch_knob="#F4FAF6",
    segment_hover_bg="rgba(88, 218, 147, 0.12)",
    tooltip_bg="#25342C",
    tooltip_fg="#EEF5F0",
    tooltip_border="#3E5548",
)
THEME_PALETTES: Dict[str, Colors] = {
    THEME_LIGHT: LIGHT_COLORS,
    THEME_DARK: DARK_COLORS,
}
_ACTIVE_THEME: str = THEME_LIGHT


def normalize_theme(theme: Optional[str]) -> str:
    """规范化主题名称，非法值安全回退为浅色主题。"""
    key = (theme or "").strip().lower()
    return THEME_DARK if key == THEME_DARK else THEME_LIGHT


def get_active_theme() -> str:
    return _ACTIVE_THEME


def set_active_theme(theme: str) -> str:
    global _ACTIVE_THEME
    _ACTIVE_THEME = normalize_theme(theme)
    return _ACTIVE_THEME


def get_theme_colors(theme: Optional[str] = None) -> Colors:
    key = _ACTIVE_THEME if theme is None else normalize_theme(theme)
    return THEME_PALETTES[key]


class _ActiveColorsProxy:
    """动态颜色令牌代理：保持 `from .tokens import COLORS` 零破坏兼容并随主题实时切换。"""

    def __getattr__(self, name: str) -> str:
        return getattr(get_theme_colors(), name)

    def __dir__(self):
        return dir(get_theme_colors())

    def __repr__(self) -> str:
        return f"_ActiveColorsProxy(theme={_ACTIVE_THEME!r})"


@dataclass(frozen=True)
class Radii:
    card: int = 14
    control: int = 10
    badge: int = 6
    pill: int = 999


@dataclass(frozen=True)
class Spacing:
    xs: int = 4
    sm: int = 8
    md: int = 12
    lg: int = 16


@dataclass(frozen=True)
class Fonts:
    ui: str = "Microsoft YaHei UI"
    mono: str = "Consolas"
    brand_size: int = 14
    title_size: int = 16
    section_size: int = 13
    body_size: int = 13
    small_size: int = 12


@dataclass(frozen=True)
class Motion:
    """全局动效时长与形变令牌（单一真源，毫秒）。"""

    micro: int = 100       # 自绘悬停色阶、按压缩放
    fast: int = 135        # 退出收起、侧栏竖条、滚轮阻尼
    normal: int = 180      # 开关、分段滑块、复选框渐绘、横幅展开
    panel: int = 220       # 分组抽屉展开、边缘磁吸、单次上线脉冲
    expressive: int = 820  # 液体主题揭示招牌动效
    press_scale: float = 0.96
    pop_scale: float = 1.06


COLORS = _ActiveColorsProxy()
RADII = Radii()
SPACING = Spacing()
FONTS = Fonts()
MOTION = Motion()

BRAND_NAME = "鑫盈通达工程自动化"
BRAND_SHORT = "鑫盈通达 CAM"
APP_TITLE_DOCK = "鑫盈通达 CAM 工作台"
APP_TITLE_MAKEDWG = "生成单体图"
APP_TITLE_MAKEDWG_SMT = "生成贴片图"
APP_VERSION = "V3.21"
RECORDER_VERSION = "V1.8"
MODULE_VERSIONS = {
    "prepare_origin": "V1.0",
    "zero_point": "V1.0",
    "tidy_outline": "V1.0",
    "build_profile": "V1.0",
    "construct_pads": "V1.0",
    "select_pad": "V1.0",
    "analyze_width_spacing": "V1.4",
    "delete_plus_layers": "V1.0",
    "copy_edit": "V1.0",
    "makedwg": "V1.29",
    "makedwg_smt": "V1.2",
    "output_tgz": "V1.8",
    "output_dxf": "V1.17",
    "output_gerber": "V2.42",
    "output_drl": "V1.17",
    "fengbian_pnl": "V1.1",
    "fengbian_set": "V1.1",
    "align_frame": "V1.15",
    "add_mark_smt": "V1.10",
    "stretch_edge": "V1.7",
    "endhole": "V1.10",
    "gold_area": "V1.14",
    "slot_add_one": "V1.53",
    "delete_dup_hole": "V1.7",
    "drill_resize": "V1.5",
    "line_check": "V1.22",
    "linear_separate": "V1.0",
    "surface_separate": "V1.0",
    "copper_to_mesh": "V1.4",
    "mesh_to_copper": "V1.4",
    "fill_gap": "V1.0",
    "teardrop": "V1.0",
    "chamfer": "V1.0",
    "smooth_copper": "V1.0",
    "char_edit": "V1.2",
}


def module_version(tool_id: str) -> str:
    """返回指定业务模块的独立版本号，未登记时回退到套件总版本。"""
    return MODULE_VERSIONS.get(tool_id, APP_VERSION)


def build_app_stylesheet(
    scale: float = 1.0,
    arrows: Optional[Dict[str, str]] = None,
    theme: Optional[str] = None,
) -> str:
    """生成全局精密工作台 QSS（支持护眼松绿浅色与暗夜松林深色双主题），所有色彩、圆角、字号均源自 Token。"""
    resolved_theme = get_active_theme() if theme is None else normalize_theme(theme)
    arrow_items = tuple(sorted((arrows or {}).items()))
    return _build_app_stylesheet_cached(float(scale), resolved_theme, arrow_items)


@lru_cache(maxsize=16)
def _build_app_stylesheet_cached(
    scale: float,
    theme: str,
    arrow_items: Tuple[Tuple[str, str], ...],
) -> str:
    c = get_theme_colors(theme)
    r = RADII
    f = FONTS
    arr = dict(arrow_items)

    def px(value: int) -> int:
        return max(1, int(round(value * scale)))

    brand_px = px(f.brand_size)
    title_px = px(f.title_size)
    section_px = px(f.section_size)
    body_px = px(f.body_size)
    small_px = px(f.small_size)
    icon_px = px(13)

    combo_arrow_css = ""
    if "down" in arr:
        combo_arrow_css = f"""
    QComboBox::down-arrow {{
        image: url("{arr['down']}");
        width: 11px;
        height: 11px;
    }}
    QComboBox::down-arrow:disabled {{
        image: url("{arr.get('down_disabled', arr['down'])}");
    }}
        """

    spin_arrow_css = ""
    if "up_sm" in arr and "down_sm" in arr:
        spin_btn_radius = max(2, r.control - 2)
        spin_arrow_css = f"""
    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 20px;
        border: none;
        border-left: 1px solid {c.border};
        border-top-right-radius: {spin_btn_radius}px;
        background: transparent;
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 20px;
        border: none;
        border-left: 1px solid {c.border};
        border-top: 1px solid {c.border};
        border-bottom-right-radius: {spin_btn_radius}px;
        background: transparent;
    }}
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
        background-color: {c.bg_hover};
    }}
    QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
    QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
        background-color: {c.bg_selected};
    }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
        image: url("{arr['up_sm']}");
        width: 9px;
        height: 9px;
    }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
        image: url("{arr['down_sm']}");
        width: 9px;
        height: 9px;
    }}
    QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{
        image: url("{arr.get('up_sm_disabled', arr['up_sm'])}");
    }}
    QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
        image: url("{arr.get('down_sm_disabled', arr['down_sm'])}");
    }}
        """
    from .stylesheet_actions import action_styles
    from .stylesheet_inputs import input_styles

    return input_styles(
        c, r, f, brand_px, title_px, section_px, body_px, small_px, combo_arrow_css, spin_arrow_css, px(26)
    ) + action_styles(c, r, f, icon_px, small_px)
