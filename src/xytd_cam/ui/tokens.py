"""全局 UI Design Token 与护眼松绿精密工作台色板规范（单一真源）。"""
from __future__ import annotations

from collections import namedtuple
from functools import lru_cache
from typing import Dict, Optional

THEME_LIGHT, THEME_DARK = "light", "dark"
_LIGHT_SPEC = (
    ("bg_canvas", "#F4F6F1"), ("bg_surface", "#FFFFFF"), ("bg_header_tint", "#F7FAF5"), ("bg_subtle", "#EAEFE6"),
    ("bg_hover", "#EDF4EA"), ("bg_selected", "#E2F0E6"), ("border", "#DCE3D8"), ("border_strong", "#C1CDBE"),
    ("border_brand", "#9AC8AD"), ("brand_primary", "#1F6E43"), ("brand_fg", "#1F6E43"), ("brand_hover", "#175835"),
    ("brand_pressed", "#114227"), ("brand_disabled", "#9BBFA9"), ("brand_accent", "#2E8B57"), ("accent_copper", "#B4692E"),
    ("text_primary", "#1C2A22"), ("text_secondary", "#4E5E54"), ("text_muted", "#7F8F85"), ("status_success_bg", "#E3F4E8"),
    ("status_success_fg", "#166534"), ("status_success_border", "#A7D7B7"), ("status_info_bg", "#E4F2F6"),
    ("status_info_fg", "#1E607A"), ("status_info_border", "#AAD3E1"), ("status_warn_bg", "#FBF0DE"),
    ("status_warn_fg", "#9A5518"), ("status_warn_border", "#E7C493"), ("status_purple_bg", "#F1EAF8"),
    ("status_purple_fg", "#6B3FA0"), ("status_purple_border", "#D2BBE8"), ("status_danger_bg", "#FDECEC"),
    ("status_danger_fg", "#B42318"), ("status_danger_border", "#F2B8B5"), ("card_shadow_border", "#CFD9CC"),
    ("scrollbar_handle", "#C4D0C0"), ("scrollbar_handle_hover", "#9DB298"), ("switch_off_hover", "#B3C2B0"),
    ("switch_knob", "#FFFFFF"), ("segment_hover_bg", "rgba(31, 110, 67, 0.06)"), ("tooltip_bg", "#1C2A22"),
    ("tooltip_fg", "#FFFFFF"), ("tooltip_border", "#1C2A22"),
)
Colors = namedtuple("Colors", [k for k, _ in _LIGHT_SPEC], defaults=[v for _, v in _LIGHT_SPEC])
LIGHT_COLORS = Colors()
DARK_COLORS = Colors(
    bg_canvas="#111814", bg_surface="#19231D", bg_header_tint="#1E2C24", bg_subtle="#222F28",
    bg_hover="#27392F", bg_selected="#1D3C2C", border="#2B3B32", border_strong="#3D5346",
    border_brand="#397E57", brand_primary="#258550", brand_fg="#58DA93", brand_hover="#2FA062",
    brand_pressed="#1D6C40", brand_disabled="#2A543E", brand_accent="#45C982", accent_copper="#D99252",
    text_primary="#E6EFE9", text_secondary="#A6BBB0", text_muted="#738A7E",
    status_success_bg="#183424", status_success_fg="#7CE3A8", status_success_border="#2E6D49",
    status_info_bg="#17303C", status_info_fg="#7BD0ED", status_info_border="#2C5E73",
    status_warn_bg="#362816", status_warn_fg="#F4BE74", status_warn_border="#6B4D24",
    status_purple_bg="#2B2038", status_purple_fg="#CBA8F5", status_purple_border="#543B73",
    status_danger_bg="#391D1F", status_danger_fg="#F89B95", status_danger_border="#763338",
    card_shadow_border="#0B110E", scrollbar_handle="#384C40", scrollbar_handle_hover="#4F6B5B",
    switch_off_hover="#4D6658", switch_knob="#F4FAF6", segment_hover_bg="rgba(88, 218, 147, 0.12)",
    tooltip_bg="#25342C", tooltip_fg="#EEF5F0", tooltip_border="#3E5548",
)
THEME_PALETTES: Dict[str, Colors] = {THEME_LIGHT: LIGHT_COLORS, THEME_DARK: DARK_COLORS}
_ACTIVE_THEME: str = THEME_LIGHT

normalize_theme = lambda theme: THEME_DARK if (theme or "").strip().lower() == THEME_DARK else THEME_LIGHT
get_active_theme = lambda: _ACTIVE_THEME
get_theme_colors = lambda theme=None: THEME_PALETTES[_ACTIVE_THEME if theme is None else normalize_theme(theme)]


def set_active_theme(theme: str) -> str:
    global _ACTIVE_THEME
    _ACTIVE_THEME = normalize_theme(theme)
    return _ACTIVE_THEME


class _ActiveColorsProxy:
    __getattr__ = lambda self, name: getattr(get_theme_colors(), name)
    __dir__ = lambda self: dir(get_theme_colors())
    __repr__ = lambda self: f"_ActiveColorsProxy(theme={_ACTIVE_THEME!r})"


Radii = namedtuple("Radii", "card control badge pill", defaults=(14, 10, 6, 999))
Spacing = namedtuple("Spacing", "xs sm md lg", defaults=(4, 8, 12, 16))
Fonts = namedtuple("Fonts", "ui mono brand_size title_size section_size body_size small_size", defaults=("Microsoft YaHei UI", "Consolas", 14, 16, 13, 13, 12))
COLORS, RADII, SPACING, FONTS = _ActiveColorsProxy(), Radii(), Spacing(), Fonts()

BRAND_NAME, BRAND_SHORT = "鑫盈通达工程自动化", "鑫盈通达 CAM"
APP_TITLE_DOCK, APP_TITLE_MAKEDWG = "鑫盈通达 CAM 工作台", "跑单体图"
APP_VERSION = "V2.0"
RECORDER_VERSION = "V1.5"
MODULE_VERSIONS = {
    "makedwg": "V1.11", "output_tgz": "V1.6", "output_dxf": "V1.11", "output_gerber": "V2.1",
    "output_drl": "V1.11", "fengbian_2l": "V1.5", "fengbian_4l": "V1.5", "align_frame": "V1.9",
    "add_mark_smt": "V1.8", "stretch_edge": "V1.6", "endhole": "V1.8", "gold_area": "V1.10",
    "slot_add_one": "V1.3", "delete_dup_hole": "V1.7", "line_check": "V1.14", "netlist_compare": "V1.4",
}
module_version = lambda tool_id: MODULE_VERSIONS.get(tool_id, APP_VERSION)


def build_app_stylesheet(scale: float = 1.0, arrows: Optional[Dict[str, str]] = None, theme: Optional[str] = None) -> str:
    return _stylesheet(scale, get_active_theme() if theme is None else normalize_theme(theme), tuple(sorted((arrows or {}).items())))


@lru_cache(maxsize=12)
def _stylesheet(scale: float, theme: str, arrows: tuple) -> str:
    c, r, f = get_theme_colors(theme), RADII, FONTS
    bpx, spx = max(1, int(round(f.body_size * scale))), max(1, int(round(f.small_size * scale)))
    return "\n".join((
        f'QWidget{{font-family:"{f.ui}","Segoe UI",sans-serif;font-size:{bpx}px;color:{c.text_primary};}}',
        f'QDialog,QMainWindow,QWidget[canvas="true"]{{background-color:{c.bg_canvas};}}',
        f'QFrame[card="true"]{{background-color:{c.bg_surface};border:1px solid {c.border};border-radius:{r.card}px;}}',
        f'QPushButton[variant="primary"]{{background-color:{c.brand_primary};border:1px solid {c.brand_primary};color:#FFFFFF;font-weight:600;}}',
        f'QToolTip{{background-color:{c.tooltip_bg};color:{c.tooltip_fg};border:1px solid {c.tooltip_border};border-radius:{r.badge}px;padding:6px 10px;font-size:{spx}px;}}',
    ))
