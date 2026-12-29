"""全局 UI Design Token 与 PyQt5 护眼松绿精密工作台 QSS 规范（单一真源）。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Optional, Tuple

from .theme_palette import (
    DEFAULT_ACCENT,
    PRESET_AMETHYST,
    PRESET_COPPER,
    PRESET_CUSTOM,
    PRESET_GRAPHITE,
    PRESET_PINE,
    PRESET_TITANIUM,
    SURFACE_NEUTRAL,
    SURFACE_OLED,
    SURFACE_TINTED,
    SURFACE_TONE_LABELS,
    SURFACE_WARM,
    THEME_DARK,
    THEME_LIGHT,
    THEME_PRESETS,
    ThemePresetInfo,
    ThemeSpec,
    contrast_ratio,
    derive_palette_fields,
    normalize_hex,
    normalize_mode,
    normalize_preset,
    normalize_surface,
    normalize_theme_spec,
    parse_theme_spec_from_prefs,
)


@dataclass(frozen=True)
class Colors:
    bg_canvas: str = "#F2F5F0"
    bg_surface: str = "#FFFFFF"
    bg_header_tint: str = "#F6FAF4"
    bg_subtle: str = "#E9EFE6"
    bg_hover: str = "#ECF4EA"
    bg_selected: str = "#E1EFE5"
    border: str = "#D6DFD3"
    border_strong: str = "#BAC8B6"
    border_brand: str = "#8EC0A3"
    card_border: str = "#D6DFD3"
    rule_border: str = "#DCE4D9"
    brand_primary: str = "#1F6E43"
    brand_on_primary: str = "#FFFFFF"
    brand_fg: str = "#1A633B"
    brand_hover: str = "#175835"
    brand_pressed: str = "#114227"
    brand_disabled: str = "#9BBFA9"
    brand_accent: str = "#2E8B57"
    accent_copper: str = "#B4692E"
    text_primary: str = "#18241D"
    text_secondary: str = "#3E4E45"
    text_muted: str = "#586B60"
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
    card_shadow_border: str = "#BAC8B6"
    hairline: str = "rgba(20, 30, 24, 0.09)"
    key_ledge: str = "#BAC8B6"
    brand_ledge: str = "#114227"
    scrollbar_handle: str = "#BAC8B6"
    scrollbar_handle_hover: str = "#93A68E"
    switch_off_hover: str = "#A8B8A4"
    switch_knob: str = "#FFFFFF"
    segment_hover_bg: str = "rgba(26, 99, 59, 0.08)"
    tooltip_bg: str = "#18241D"
    tooltip_fg: str = "#FFFFFF"
    tooltip_border: str = "#18241D"


@lru_cache(maxsize=64)
def build_colors_for_spec(spec: ThemeSpec) -> Colors:
    """按 ThemeSpec 生成并缓存完整色板（带 WCAG 对比度护栏与语义色锁定）。"""
    return Colors(**derive_palette_fields(spec))


LIGHT_COLORS = build_colors_for_spec(ThemeSpec(mode=THEME_LIGHT))
DARK_COLORS = build_colors_for_spec(ThemeSpec(mode=THEME_DARK))
THEME_PALETTES: Dict[str, Colors] = {
    THEME_LIGHT: LIGHT_COLORS,
    THEME_DARK: DARK_COLORS,
}
_ACTIVE_SPEC: ThemeSpec = ThemeSpec()
_ACTIVE_THEME: str = THEME_LIGHT


def normalize_theme(theme: Optional[str]) -> str:
    """规范化主题名称，非法值安全回退为浅色主题。"""
    return normalize_mode(theme)


def get_active_theme() -> str:
    return _ACTIVE_SPEC.mode


def get_active_theme_spec() -> ThemeSpec:
    return _ACTIVE_SPEC


def set_active_theme(theme: str) -> str:
    global _ACTIVE_SPEC, _ACTIVE_THEME
    mode = normalize_theme(theme)
    _ACTIVE_SPEC = ThemeSpec(
        mode=mode,
        preset=_ACTIVE_SPEC.preset,
        accent=_ACTIVE_SPEC.accent,
        surface=_ACTIVE_SPEC.surface,
    )
    _ACTIVE_THEME = mode
    return _ACTIVE_THEME


def set_active_theme_spec(spec: ThemeSpec) -> ThemeSpec:
    global _ACTIVE_SPEC, _ACTIVE_THEME
    normalized = normalize_theme_spec(
        spec.mode,
        preset=spec.preset,
        accent=spec.accent,
        surface=spec.surface,
    )
    _ACTIVE_SPEC = normalized
    _ACTIVE_THEME = normalized.mode
    return _ACTIVE_SPEC


def get_theme_colors(theme: Optional[str] = None, *, spec: Optional[ThemeSpec] = None) -> Colors:
    if spec is not None:
        return build_colors_for_spec(spec)
    if theme is None:
        return build_colors_for_spec(_ACTIVE_SPEC)
    mode = normalize_theme(theme)
    resolved = ThemeSpec(
        mode=mode,
        preset=_ACTIVE_SPEC.preset,
        accent=_ACTIVE_SPEC.accent,
        surface=_ACTIVE_SPEC.surface,
    )
    return build_colors_for_spec(resolved)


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
    card: int = 10
    control: int = 6
    badge: int = 4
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
APP_VERSION = "V3.68"
RECORDER_VERSION = "V1.10"
MODULE_VERSIONS = {
    "prepare_origin": "V1.1",
    "zero_point": "V1.1",
    "tidy_outline": "V1.1",
    "build_profile": "V1.1",
    "construct_pads": "V1.1",
    "select_pad": "V1.11",
    "analyze_width_spacing": "V1.6",
    "delete_plus_layers": "V1.21",
    "copy_edit": "V1.1",
    "makedwg": "V1.37",
    "makedwg_smt": "V1.63",
    "output_tgz": "V1.10",
    "output_dxf": "V1.18",
    "output_gerber": "V2.43",
    "output_drl": "V1.36",
    "fengbian_pnl": "V1.5",
    "fengbian_mesh_pnl": "V1.1",
    "fengbian_vent_pnl": "V1.1",
    "fengbian_complex": "V1.1",
    "fengbian_set": "V1.4",
    "align_frame": "V1.20",
    "add_mark_smt": "V1.13",
    "stretch_edge": "V1.8",
    "endhole": "V1.11",
    "gold_area": "V1.16",
    "slot_add_one": "V1.54",
    "delete_dup_hole": "V1.8",
    "drill_resize": "V1.6",
    "line_check": "V1.24",
    "linear_separate": "V1.11",
    "surface_separate": "V1.1",
    "copper_to_mesh": "V1.43",
    "mesh_to_copper": "V1.43",
    "fill_gap": "V1.1",
    "teardrop": "V1.1",
    "chamfer": "V1.1",
    "smooth_copper": "V1.1",
    "char_edit": "V1.22",
}


def module_version(tool_id: str) -> str:
    """返回指定业务模块的独立版本号，未登记时回退到套件总版本。"""
    return MODULE_VERSIONS.get(tool_id, APP_VERSION)


def build_app_stylesheet(
    scale: float = 1.0,
    arrows: Optional[Dict[str, str]] = None,
    theme: Optional[str] = None,
    *,
    spec: Optional[ThemeSpec] = None,
) -> str:
    """生成全局精密仪控工作台 QSS（支持明暗与档位 2 自定义换肤），所有色彩、圆角、字号均源自 Token。"""
    palette = get_theme_colors(theme, spec=spec)
    arrow_items = tuple(sorted((arrows or {}).items()))
    return _build_app_stylesheet_cached(float(scale), palette, arrow_items)


@lru_cache(maxsize=32)
def _build_app_stylesheet_cached(
    scale: float,
    c: Colors,
    arrow_items: Tuple[Tuple[str, str], ...],
) -> str:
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
