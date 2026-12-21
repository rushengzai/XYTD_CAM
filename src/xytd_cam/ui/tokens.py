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


COLORS = _ActiveColorsProxy()
RADII = Radii()
SPACING = Spacing()
FONTS = Fonts()

BRAND_NAME = "鑫盈通达工程自动化"
BRAND_SHORT = "鑫盈通达 CAM"
APP_TITLE_DOCK = "鑫盈通达 CAM 工作台"
APP_TITLE_MAKEDWG = "跑单体图"
APP_TITLE_MAKEDWG_SMT = "跑贴片图"
APP_VERSION = "V3.01"
RECORDER_VERSION = "V1.7"
MODULE_VERSIONS = {
    "prepare_origin": "V1.0",
    "zero_point": "V1.0",
    "tidy_outline": "V1.0",
    "build_profile": "V1.0",
    "construct_pads": "V1.0",
    "select_pad": "V1.0",
    "analyze_width_spacing": "V1.0",
    "delete_plus_layers": "V1.0",
    "copy_edit": "V1.0",
    "makedwg": "V1.27",
    "makedwg_smt": "V1.0",
    "output_tgz": "V1.7",
    "output_dxf": "V1.14",
    "output_gerber": "V2.4",
    "output_drl": "V1.13",
    "fengbian_pnl": "V1.0",
    "fengbian_set": "V1.0",
    "align_frame": "V1.13",
    "add_mark_smt": "V1.10",
    "stretch_edge": "V1.7",
    "endhole": "V1.10",
    "gold_area": "V1.14",
    "slot_add_one": "V1.52",
    "delete_dup_hole": "V1.7",
    "drill_big_small": "V1.0",
    "drill_resize": "V1.0",
    "drill_analysis": "V1.0",
    "line_check": "V1.17",
    "netlist_compare": "V1.5",
    "linear_separate": "V1.0",
    "surface_separate": "V1.0",
    "copper_to_mesh": "V1.0",
    "mesh_to_copper": "V1.0",
    "fill_gap": "V1.0",
    "teardrop": "V1.0",
    "chamfer": "V1.0",
    "smooth_copper": "V1.0",
    "char_edit": "V1.0",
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

    return f"""
    QWidget {{
        font-family: "{f.ui}", "Segoe UI", sans-serif;
        font-size: {body_px}px;
        color: {c.text_primary};
    }}
    QDialog, QMainWindow, QWidget[canvas="true"] {{
        background-color: {c.bg_canvas};
    }}
    QFrame[card="true"] {{
        background-color: {c.bg_surface};
        border: none;
        border-radius: {r.card}px;
    }}
    QFrame[headerCard="true"] {{
        background-color: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 {c.bg_header_tint}, stop: 1 {c.bg_surface}
        );
        border: none;
        border-top: 3px solid {c.brand_primary};
        border-bottom: 1px solid {c.hairline};
        border-radius: {r.card}px;
    }}
    QFrame[headerCard="true"][headerPainted="true"] {{
        background-color: transparent;
        border: none;
    }}
    QFrame[dockShell="true"] {{
        background-color: {c.bg_canvas};
        border: 1px solid {c.border};
        border-radius: 0px;
    }}
    QFrame[dockGroup="true"] {{
        background-color: {c.bg_surface};
        border: none;
        border-radius: {r.card}px;
    }}
    QFrame[ruleBox="true"] {{
        background-color: {c.bg_canvas};
        border: none;
        border-radius: {r.control}px;
    }}
    QFrame[resultBanner="true"] {{
        background-color: {c.status_success_bg};
        border: none;
        border-radius: {r.control}px;
    }}
    QFrame[resultBanner="true"] > QLabel {{
        color: {c.status_success_fg};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QFrame[segmentedShell="true"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: {r.control}px;
    }}
    QLabel[role="brandTitle"] {{
        font-size: {brand_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="pageTitle"] {{
        font-size: {title_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="sectionTitle"] {{
        font-size: {section_px}px;
        font-weight: 700;
        color: {c.text_primary};
    }}
    QLabel[role="muted"] {{
        font-size: {small_px}px;
        color: {c.text_muted};
    }}
    QLabel[role="secondary"] {{
        font-size: {small_px}px;
        color: {c.text_secondary};
    }}
    QLabel[role="mono"] {{
        font-family: "{f.mono}", monospace;
        font-size: {body_px}px;
        color: {c.text_primary};
    }}
    QLabel[role="monoSmall"] {{
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        color: {c.text_muted};
    }}
    QLabel[badge="brand"] {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="count"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="countActive"] {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="board"] {{
        background-color: {c.status_success_bg};
        color: {c.status_success_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="signal"] {{
        background-color: {c.status_info_bg};
        color: {c.status_info_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mask"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="mirror"] {{
        background-color: {c.status_purple_bg};
        color: {c.status_purple_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLabel[badge="warn"] {{
        background-color: {c.status_warn_bg};
        color: {c.status_warn_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="danger"] {{
        background-color: {c.status_danger_bg};
        color: {c.status_danger_fg};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QLabel[badge="help"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border: none;
        border-radius: 9px;
        font-size: 11px;
        font-weight: 700;
    }}
    QLabel[badge="help"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QLabel[badge="neutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-size: {small_px}px;
    }}
    QLabel[badge="monoNeutral"] {{
        background-color: {c.bg_subtle};
        color: {c.text_secondary};
        border: none;
        border-radius: {r.badge}px;
        padding: 3px 9px;
        font-family: "{f.mono}", "{f.ui}", monospace;
        font-size: {small_px}px;
    }}
    QLabel[badge="planned"] {{
        background-color: {c.bg_subtle};
        color: {c.text_muted};
        border: none;
        border-radius: {r.badge}px;
        padding: 2px 7px;
        font-size: {small_px}px;
    }}
    QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 6px 10px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
        selection-color: #FFFFFF;
    }}
    QDoubleSpinBox, QSpinBox {{
        font-family: "{f.mono}", monospace;
        padding-right: 24px;
    }}
    QPlainTextEdit {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border};
        border-radius: {r.control}px;
        padding: 6px 8px;
        color: {c.text_primary};
        selection-background-color: {c.brand_primary};
        selection-color: #FFFFFF;
    }}
    QLineEdit:hover, QComboBox:hover, QDoubleSpinBox:hover, QSpinBox:hover, QPlainTextEdit:hover {{
        border-color: {c.border_strong};
    }}
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{
        border: 2px solid {c.brand_primary};
        padding: 5px 9px;
        background-color: {c.bg_surface};
    }}
    QDoubleSpinBox:focus, QSpinBox:focus {{
        padding-right: 23px;
    }}
    QPlainTextEdit:focus {{
        border: 2px solid {c.brand_primary};
        padding: 5px 7px;
        background-color: {c.bg_surface};
    }}
    QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled, QSpinBox:disabled, QPlainTextEdit:disabled {{
        background-color: {c.bg_canvas};
        color: {c.text_muted};
        border-color: {c.border};
    }}
    QComboBox {{
        padding-right: 26px;
    }}
    QComboBox:focus {{
        padding-right: 25px;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        border: none;
        width: 26px;
        background: transparent;
    }}
    {combo_arrow_css}
    {spin_arrow_css}
    QComboBox QAbstractItemView {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.badge}px;
        selection-background-color: {c.bg_selected};
        selection-color: {c.brand_fg};
        outline: none;
        padding: 3px;
    }}
    QPushButton {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 3px solid {c.key_ledge};
        border-radius: {r.control}px;
        padding: 7px 14px 6px 14px;
        color: {c.text_primary};
        font-weight: 600;
        outline: none;
    }}
    QPushButton:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 3px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton:focus {{
        border-color: {c.brand_primary};
    }}
    QPushButton:pressed {{
        background-color: {c.bg_selected};
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 9px;
        padding-bottom: 6px;
    }}
    QPushButton:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 8px 14px 7px 14px;
        color: {c.text_muted};
    }}
    QPushButton[copied="true"] {{
        background-color: {c.status_success_bg};
        border: 1px solid {c.status_success_border};
        border-bottom: 3px solid {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border-color: {c.status_success_border};
        border-bottom: 3px solid {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[variant="pill"][copied="true"],
    QPushButton[variant="pill"][copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border: none;
        color: {c.status_success_fg};
    }}
    QPushButton[variant="primary"] {{
        background-color: {c.brand_primary};
        border: 1px solid {c.brand_primary};
        border-bottom: 3px solid {c.brand_ledge};
        color: #FFFFFF;
        font-weight: 700;
        padding: 8px 20px 7px 20px;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {c.brand_hover};
        border-color: {c.brand_hover};
        border-bottom: 3px solid {c.brand_ledge};
        color: #FFFFFF;
    }}
    QPushButton[variant="primary"]:focus {{
        border-color: {c.text_primary};
    }}
    QPushButton[variant="primary"]:pressed {{
        background-color: {c.brand_pressed};
        border-color: {c.brand_pressed};
        border-bottom: 1px solid {c.brand_ledge};
        padding-top: 10px;
        padding-bottom: 7px;
    }}
    QPushButton[variant="primary"]:disabled {{
        background-color: {c.brand_disabled};
        border: 1px solid {c.brand_disabled};
        border-bottom: 1px solid {c.brand_disabled};
        padding: 9px 20px 8px 20px;
        color: #FFFFFF;
    }}
    QPushButton[variant="pill"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: 13px;
        padding: 5px 12px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pill"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pill"]:pressed {{
        background-color: {c.status_success_bg};
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="inlineChip"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 2px solid {c.key_ledge};
        border-radius: 10px;
        padding: 3px 10px 2px 10px;
        min-height: 18px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="inlineChip"]:pressed {{
        background-color: {c.bg_selected};
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 4px;
        padding-bottom: 2px;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"] {{
        background-color: {c.status_purple_bg};
        border: 1px solid {c.status_purple_border};
        border-bottom: 2px solid {c.status_purple_border};
        color: {c.status_purple_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"]:hover {{
        border-color: {c.status_purple_fg};
        border-bottom: 2px solid {c.status_purple_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"] {{
        background-color: {c.status_warn_bg};
        border: 1px solid {c.status_warn_border};
        border-bottom: 2px solid {c.status_warn_border};
        color: {c.status_warn_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"]:hover {{
        border-color: {c.status_warn_fg};
        border-bottom: 2px solid {c.status_warn_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        border-bottom: 2px solid {c.border_brand};
        color: {c.brand_fg};
        font-family: "{f.mono}", "{f.ui}", sans-serif;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
    }}
    QPushButton[variant="inlineChip"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 3px 10px 3px 10px;
        color: {c.text_muted};
    }}
    QPushButton[variant="choice"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-bottom: 2px solid {c.key_ledge};
        border-radius: {r.control}px;
        padding: 6px 12px 5px 12px;
        color: {c.text_primary};
        font-weight: 500;
    }}
    QPushButton[variant="choice"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="choice"][active="true"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        border-bottom: 2px solid {c.brand_primary};
        color: {c.brand_fg};
        font-weight: 600;
    }}
    QPushButton[variant="choice"][active="true"]:hover {{
        border-color: {c.brand_primary};
    }}
    QPushButton[variant="choice"]:pressed {{
        border-bottom: 1px solid {c.brand_primary};
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton[variant="choice"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        border-bottom: 1px solid {c.border};
        padding: 6px 12px 6px 12px;
        color: {c.text_muted};
    }}
    QPushButton[variant="segment"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 5px 10px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="segment"]:hover {{
        color: {c.text_primary};
        background-color: {c.segment_hover_bg};
    }}
    QPushButton[variant="segment"][active="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.brand_fg};
    }}
    QPushButton[variant="segment"][active="true"]:hover {{
        background-color: transparent;
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.text_secondary};
        padding: 5px 10px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_fg};
    }}
    QPushButton[variant="ghost"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="icon"], QPushButton[variant="iconDanger"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        color: {c.text_secondary};
        padding: 0px;
        font-size: {icon_px}px;
    }}
    QPushButton[variant="icon"]:hover {{
        background-color: {c.bg_subtle};
        border-color: {c.border};
        color: {c.brand_fg};
    }}
    QPushButton[variant="icon"]:pressed {{
        background-color: {c.bg_selected};
        padding: 0px;
    }}
    QPushButton[variant="iconDanger"]:hover {{
        background-color: {c.status_danger_bg};
        border-color: {c.status_danger_border};
        color: {c.status_danger_fg};
    }}
    QPushButton[variant="iconDanger"]:pressed {{
        background-color: {c.status_danger_border};
        padding: 0px;
    }}
    QPushButton[variant="icon"][checked="true"],
    QPushButton[variant="pin"]:checked {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: 13px;
        color: {c.text_secondary};
        padding: 5px 12px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pin"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="groupHeader"] {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 700;
        text-align: left;
        padding: 5px 6px;
    }}
    QPushButton[variant="groupHeader"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_fg};
    }}
    QPushButton[variant="groupHeader"]:pressed {{
        padding: 5px 6px;
    }}
    QPushButton[variant="toolItem"] {{
        background-color: transparent;
        border: none;
        border-radius: {r.control}px;
        color: {c.text_primary};
        text-align: left;
        padding: 8px 12px;
        font-weight: 600;
    }}
    QPushButton[variant="toolItem"]:hover {{
        background-color: {c.bg_hover};
        color: {c.brand_fg};
    }}
    QPushButton[variant="toolItem"]:pressed {{
        background-color: {c.bg_selected};
        padding-top: 9px;
        padding-bottom: 7px;
    }}
    QPushButton[variant="toolItem"]:disabled {{
        background-color: transparent;
        border: none;
        color: {c.text_muted};
    }}
    QListWidget {{
        background-color: transparent;
        border: none;
        border-top: 1px solid {c.hairline};
        border-radius: 0px;
        outline: none;
        padding: 6px 0px 2px 0px;
    }}
    QListWidget::item {{
        border-radius: {r.badge}px;
        margin: 1px 0px;
        padding: 0px;
    }}
    QListWidget::item:hover {{
        background-color: {c.bg_hover};
    }}
    QListWidget::item:selected {{
        background-color: {c.bg_selected};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 7px;
        margin: 3px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 7px;
        margin: 0px 3px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}
    QToolTip {{
        background-color: {c.tooltip_bg};
        color: {c.tooltip_fg};
        border: 1px solid {c.tooltip_border};
        border-radius: {r.badge}px;
        padding: 6px 10px;
        font-size: {small_px}px;
    }}
    """
