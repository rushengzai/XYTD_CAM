"""档位 2 自定义换肤色板派生引擎：预设主题 + 任意主色 + 4 种画布氛围 + WCAG 对比度护栏。"""

from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

THEME_LIGHT = "light"
THEME_DARK = "dark"

PRESET_PINE = "pine"
PRESET_TITANIUM = "titanium"
PRESET_COPPER = "copper"
PRESET_AMETHYST = "amethyst"
PRESET_GRAPHITE = "graphite"
PRESET_CUSTOM = "custom"

SURFACE_TINTED = "tinted"
SURFACE_NEUTRAL = "neutral"
SURFACE_WARM = "warm"
SURFACE_OLED = "oled"

DEFAULT_ACCENT = "#1F6E43"

_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{6})$")


@dataclass(frozen=True)
class ThemePresetInfo:
    key: str
    label: str
    accent: str
    subtitle: str


THEME_PRESETS: Tuple[ThemePresetInfo, ...] = (
    ThemePresetInfo(PRESET_PINE, "松林绿", "#1F6E43", "品牌默认 · PCB 阻焊护眼"),
    ThemePresetInfo(PRESET_TITANIUM, "精密钛蓝", "#2563EB", "冷峻清晰 · 航电仪控"),
    ThemePresetInfo(PRESET_COPPER, "铜箔琥珀", "#B45309", "温润铜棕 · 沉稳耐看"),
    ThemePresetInfo(PRESET_AMETHYST, "石墨紫晶", "#6D4AFF", "现代锐利 · 高效研发"),
    ThemePresetInfo(PRESET_GRAPHITE, "工业极灰", "#475569", "极简零扰 · 专注图形"),
)

SURFACE_TONE_LABELS: Tuple[Tuple[str, str], ...] = (
    (SURFACE_TINTED, "主色微染"),
    (SURFACE_NEUTRAL, "中性纯灰"),
    (SURFACE_WARM, "暖纸护眼"),
    (SURFACE_OLED, "极暗深黑"),
)

_PRESET_ACCENTS: Dict[str, str] = {item.key: item.accent for item in THEME_PRESETS}
_VALID_SURFACES = frozenset(key for key, _label in SURFACE_TONE_LABELS)


@dataclass(frozen=True)
class ThemeSpec:
    """持久化与运行时共享的主题规格（不可变、可哈希）。"""

    mode: str = THEME_LIGHT
    preset: str = PRESET_PINE
    accent: str = DEFAULT_ACCENT
    surface: str = SURFACE_TINTED

    def cache_key(self) -> Tuple[str, str, str, str]:
        return (self.mode, self.preset, self.accent, self.surface)

    def to_prefs_dict(self) -> Dict[str, str]:
        return {
            "theme": self.mode,
            "theme_preset": self.preset,
            "theme_accent": self.accent,
            "theme_surface": self.surface,
        }


def normalize_mode(mode: Optional[str]) -> str:
    key = (mode or "").strip().lower()
    return THEME_DARK if key == THEME_DARK else THEME_LIGHT


def normalize_hex(color: Optional[str], fallback: str = DEFAULT_ACCENT) -> str:
    match = _HEX_RE.match((color or "").strip())
    if not match:
        return fallback.upper()
    return f"#{match.group(1).upper()}"


def normalize_surface(surface: Optional[str]) -> str:
    key = (surface or "").strip().lower()
    return key if key in _VALID_SURFACES else SURFACE_TINTED


def normalize_preset(preset: Optional[str], accent: Optional[str] = None) -> Tuple[str, str]:
    key = (preset or "").strip().lower()
    if key in _PRESET_ACCENTS:
        return key, _PRESET_ACCENTS[key]
    if key == PRESET_CUSTOM:
        resolved = normalize_hex(accent, DEFAULT_ACCENT)
        for p_key, p_hex in _PRESET_ACCENTS.items():
            if resolved == p_hex:
                return p_key, p_hex
        return PRESET_CUSTOM, resolved
    if accent:
        resolved = normalize_hex(accent, DEFAULT_ACCENT)
        for p_key, p_hex in _PRESET_ACCENTS.items():
            if resolved == p_hex:
                return p_key, p_hex
        return PRESET_CUSTOM, resolved
    return PRESET_PINE, DEFAULT_ACCENT


def normalize_theme_spec(
    mode: Optional[str] = None,
    *,
    preset: Optional[str] = None,
    accent: Optional[str] = None,
    surface: Optional[str] = None,
) -> ThemeSpec:
    resolved_mode = normalize_mode(mode)
    resolved_preset, resolved_accent = normalize_preset(preset, accent)
    resolved_surface = normalize_surface(surface)
    return ThemeSpec(
        mode=resolved_mode,
        preset=resolved_preset,
        accent=resolved_accent,
        surface=resolved_surface,
    )


def parse_theme_spec_from_prefs(raw: Optional[Dict[str, object]]) -> ThemeSpec:
    if not isinstance(raw, dict):
        return ThemeSpec()
    mode = str(raw.get("theme") or THEME_LIGHT)
    preset = str(raw.get("theme_preset") or "") or None
    accent = str(raw.get("theme_accent") or "") or None
    surface = str(raw.get("theme_surface") or "") or None
    return normalize_theme_spec(mode, preset=preset, accent=accent, surface=surface)


# ---------- 色彩数学与 WCAG 2.1 对比度护栏 ----------

def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    cleaned = normalize_hex(hex_color).lstrip("#")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def _rgb_to_hex(r: float, g: float, b: float) -> str:
    ri = max(0, min(255, int(round(r))))
    gi = max(0, min(255, int(round(g))))
    bi = max(0, min(255, int(round(b))))
    return f"#{ri:02X}{gi:02X}{bi:02X}"


def _hex_to_hsl(hex_color: str) -> Tuple[float, float, float]:
    r, g, b = _hex_to_rgb(hex_color)
    h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    return h, s, l


def _hsl_to_hex(h: float, s: float, l: float) -> str:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return _rgb_to_hex(r * 255.0, g * 255.0, b * 255.0)


def _mix_hex(hex_a: str, hex_b: str, weight_b: float) -> str:
    t = max(0.0, min(1.0, float(weight_b)))
    ra, ga, ba = _hex_to_rgb(hex_a)
    rb, gb, bb = _hex_to_rgb(hex_b)
    return _rgb_to_hex(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def _relative_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)
    channels = []
    for ch in (r / 255.0, g / 255.0, b / 255.0):
        channels.append(ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    la = _relative_luminance(hex_a)
    lb = _relative_luminance(hex_b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


def _ensure_fg_contrast(
    seed_hex: str, bg_hex: str, *, dark_bg: bool, min_ratio: float = 4.6, preserve_saturation: bool = False,
) -> str:
    """沿原色相调整明度，确保文字/高亮前景色满足 WCAG AA 对比度护栏。"""
    if contrast_ratio(seed_hex, bg_hex) >= min_ratio:
        return normalize_hex(seed_hex)
    h, s, l = _hex_to_hsl(seed_hex)
    # 低饱和极灰保持中性，不强拉饱和度
    target_s = s if preserve_saturation or s < 0.14 else max(0.38, min(0.85, s))
    lo, hi = (l, 0.94) if dark_bg else (0.06, l)
    best = _hsl_to_hex(h, target_s, hi if dark_bg else lo)
    for _ in range(18):
        mid = (lo + hi) / 2.0
        cand = _hsl_to_hex(h, target_s, mid)
        if contrast_ratio(cand, bg_hex) >= min_ratio:
            best = cand
            if dark_bg:
                hi = mid
            else:
                lo = mid
        else:
            if dark_bg:
                lo = mid
            else:
                hi = mid
    return best


def _ensure_text_hierarchy_contrast(bases: Dict[str, str], *, is_dark: bool) -> None:
    """按最终底色校正中性文字，只调整明度，不放大主色微染。"""
    backgrounds = (bases["bg_surface"], bases["bg_canvas"], bases["bg_subtle"])
    # 三档文字都在背景亮度的同一侧。最不利底色上达标后，其余底色的对比度和档间差只会更大。
    worst_bg = (max if is_dark else min)(backgrounds, key=_relative_luminance)
    previous = 0.0
    for key, floor in (("text_muted", 4.65), ("text_secondary", 7.5), ("text_primary", 7.5)):
        bases[key] = _ensure_fg_contrast(
            bases[key], worst_bg, dark_bg=is_dark, min_ratio=max(floor, previous + 1.5),
            preserve_saturation=True,
        )
        previous = contrast_ratio(bases[key], worst_bg)


def _resolve_button_pair(seed_hex: str, *, is_dark: bool) -> Tuple[str, str]:
    """根据种子色推导主按钮底色与高对比按钮文字色（白字优先，天然极亮色切换深墨字）。"""
    h, s, l = _hex_to_hsl(seed_hex)
    # 轻微规整极端明度，保证按钮质感饱满
    if is_dark:
        base_l = max(0.32, min(0.56, l if l >= 0.30 else 0.38))
        base_s = s if s < 0.14 else max(0.40, min(0.82, s))
    else:
        base_l = max(0.24, min(0.50, l if l <= 0.56 else 0.44))
        base_s = s if s < 0.14 else max(0.38, min(0.85, s))
    primary = _hsl_to_hex(h, base_s, base_l)

    white_cr = contrast_ratio(primary, "#FFFFFF")
    dark_text = "#0F1713"
    dark_cr = contrast_ratio(primary, dark_text)
    if white_cr >= 4.5:
        return primary, "#FFFFFF"
    if dark_cr >= 4.8 and l > 0.58:
        # 用户明确选了明亮黄/亮青等浅色主色时，保留明亮视觉并用深字保可读
        bright = _hsl_to_hex(h, base_s, max(0.56, min(0.72, l)))
        if contrast_ratio(bright, dark_text) >= 4.6:
            return bright, dark_text
    # 其余情形微压暗主按钮以确保白字达到 4.5:1
    adjusted = _ensure_fg_contrast(primary, "#FFFFFF", dark_bg=False, min_ratio=4.55)
    return adjusted, "#FFFFFF"


_LIGHT_SURFACES: Dict[str, Tuple[str, ...]] = {
    SURFACE_NEUTRAL: ("#F2F4F6", "#FFFFFF", "#E7EBEF", "#D5DCE3", "#BAC4CE", "#D5DCE3", "#171D23", "#3D4854", "#586675"),
    SURFACE_WARM: ("#F6F3EC", "#FCFBF7", "#ECE6DA", "#DFD7C8", "#C5BAAB", "#DDD5C6", "#26211A", "#4C453A", "#6A6154"),
    SURFACE_OLED: ("#EEF1F3", "#FFFFFF", "#E3E8EC", "#C9D2DA", "#A7B4C0", "#C5CFD8", "#10151A", "#384350", "#54616E"),
}
_DARK_SURFACES: Dict[str, Tuple[str, ...]] = {
    SURFACE_NEUTRAL: ("#111316", "#181B20", "#20252C", "#2A303A", "#3D4654", "#282E38", "#EAEEF2", "#B7C1CE", "#8A99AC"),
    SURFACE_WARM: ("#151310", "#1D1A16", "#26221D", "#332D26", "#494137", "#312B24", "#EFEBE4", "#C7BEB1", "#A49888"),
    SURFACE_OLED: ("#090B0A", "#111513", "#191F1C", "#242D28", "#36443D", "#232C27", "#ECF3EE", "#B5C9BE", "#82988B"),
}


def _surface_bases(mode: str, surface: str, accent_hex: str) -> Dict[str, str]:
    """生成 4 种画布氛围在浅/深模式下的表面层级与中性文字色。"""
    is_dark = mode == THEME_DARK
    h, s, _l = _hex_to_hsl(accent_hex)
    tint_s = 0.0 if s < 0.08 else min(0.22, max(0.10, s * 0.28))
    preset = (_DARK_SURFACES if is_dark else _LIGHT_SURFACES).get(surface)
    if preset is not None:
        bg_canvas, bg_surface, bg_subtle, border, border_strong, card_border, text_primary, text_secondary, text_muted = preset
    elif not is_dark:
        bg_canvas = _hsl_to_hex(h, tint_s, 0.953)
        bg_surface = "#FFFFFF"
        bg_subtle = _hsl_to_hex(h, tint_s * 1.1, 0.916)
        border = _hsl_to_hex(h, tint_s * 0.95, 0.855)
        border_strong = _hsl_to_hex(h, tint_s * 0.9, 0.765)
        card_border = _hsl_to_hex(h, tint_s * 0.95, 0.845)
        text_primary = _hsl_to_hex(h, min(0.24, tint_s * 1.2), 0.135)
        text_secondary = _hsl_to_hex(h, min(0.12, tint_s * 0.75), 0.275)
        text_muted = _hsl_to_hex(h, min(0.10, tint_s * 0.6), 0.39)
    else:
        bg_canvas = _hsl_to_hex(h, min(0.20, tint_s * 1.15), 0.075)
        bg_surface = _hsl_to_hex(h, min(0.20, tint_s * 1.10), 0.112)
        bg_subtle = _hsl_to_hex(h, min(0.18, tint_s * 1.05), 0.155)
        border = _hsl_to_hex(h, min(0.18, tint_s * 1.00), 0.205)
        border_strong = _hsl_to_hex(h, min(0.16, tint_s * 0.95), 0.285)
        card_border = _hsl_to_hex(h, min(0.18, tint_s * 1.00), 0.195)
        text_primary = _hsl_to_hex(h, min(0.18, tint_s * 0.8), 0.925)
        text_secondary = _hsl_to_hex(h, min(0.16, tint_s * 0.75), 0.74)
        text_muted = _hsl_to_hex(h, min(0.14, tint_s * 0.65), 0.57)

    return {
        "bg_canvas": bg_canvas,
        "bg_surface": bg_surface,
        "bg_header_tint": _mix_hex(bg_surface, accent_hex, 0.09 if is_dark else 0.045),
        "bg_subtle": bg_subtle,
        "bg_hover": _mix_hex(bg_surface, accent_hex, 0.14 if is_dark else 0.08),
        "bg_selected": _mix_hex(bg_surface, accent_hex, 0.22 if is_dark else 0.14),
        "border": border,
        "border_strong": border_strong,
        "border_brand": _mix_hex(border_strong, accent_hex, 0.52 if is_dark else 0.45),
        "card_border": card_border,
        "rule_border": border,
        "text_primary": text_primary,
        "text_secondary": text_secondary,
        "text_muted": text_muted,
        "card_shadow_border": "#080B09" if is_dark else border_strong,
        "hairline": "rgba(230, 239, 233, 0.09)" if is_dark else "rgba(20, 30, 24, 0.09)",
        "key_ledge": "#0A0F0C" if is_dark else border_strong,
        "scrollbar_handle": border_strong,
        "scrollbar_handle_hover": _mix_hex(border_strong, text_secondary, 0.35),
        "switch_off_hover": _mix_hex(border_strong, text_secondary, 0.25),
        "switch_knob": "#F4FAF6" if is_dark else "#FFFFFF",
        "tooltip_bg": bg_subtle if is_dark else text_primary,
        "tooltip_fg": text_primary if is_dark else "#FFFFFF",
        "tooltip_border": border_strong if is_dark else text_primary,
    }


def derive_palette_fields(spec: ThemeSpec) -> Dict[str, str]:
    """由 ThemeSpec 派生完整 Colors 字段字典（保持语义告警色与层徽章色稳定锁定）。"""
    is_dark = spec.mode == THEME_DARK
    accent_hex = normalize_hex(spec.accent, DEFAULT_ACCENT)
    bases = _surface_bases(spec.mode, spec.surface, accent_hex)

    # 默认松林绿 + 微染模式沿用经过实机检验的经典精密松绿主色阶
    if spec.preset == PRESET_PINE and spec.surface == SURFACE_TINTED and accent_hex == DEFAULT_ACCENT:
        if not is_dark:
            bases.update({
                "bg_canvas": "#F2F5F0",
                "bg_surface": "#FFFFFF",
                "bg_header_tint": "#F6FAF4",
                "bg_subtle": "#E9EFE6",
                "bg_hover": "#ECF4EA",
                "bg_selected": "#E1EFE5",
                "border": "#D6DFD3",
                "border_strong": "#BAC8B6",
                "border_brand": "#8EC0A3",
                "card_border": "#D6DFD3",
                "rule_border": "#DCE4D9",
                "text_primary": "#18241D",
                "text_secondary": "#3E4E45",
                "text_muted": "#586B60",
            })
            brand_primary, brand_on_primary = "#1F6E43", "#FFFFFF"
            brand_fg = "#1A633B"
            brand_hover = "#175835"
            brand_pressed = "#114227"
            brand_disabled = "#9BBFA9"
            brand_accent = "#2E8B57"
            brand_ledge = "#114227"
        else:
            bases.update({
                "bg_canvas": "#0E1411",
                "bg_surface": "#161F1A",
                "bg_header_tint": "#1B2821",
                "bg_subtle": "#1E2B24",
                "bg_hover": "#24352C",
                "bg_selected": "#1A3829",
                "border": "#27372E",
                "border_strong": "#3B5245",
                "border_brand": "#3A8259",
                "card_border": "#26362D",
                "rule_border": "#27372E",
                "text_primary": "#E8F0EB",
                "text_secondary": "#B0C6BA",
                "text_muted": "#849C8F",
            })
            brand_primary, brand_on_primary = "#258550", "#FFFFFF"
            brand_fg = "#58DA93"
            brand_hover = "#2FA062"
            brand_pressed = "#1D6C40"
            brand_disabled = "#2A543E"
            brand_accent = "#45C982"
            brand_ledge = "#134D2C"
    else:
        brand_primary, brand_on_primary = _resolve_button_pair(accent_hex, is_dark=is_dark)
        brand_fg = _ensure_fg_contrast(
            accent_hex,
            bases["bg_surface"],
            dark_bg=is_dark,
            min_ratio=4.8 if is_dark else 4.6,
        )
        brand_hover = _mix_hex(brand_primary, "#FFFFFF" if is_dark else "#000000", 0.14)
        brand_pressed = _mix_hex(brand_primary, "#000000", 0.22)
        brand_disabled = _mix_hex(bases["bg_subtle"], brand_primary, 0.35)
        brand_accent = brand_fg if is_dark else _mix_hex(brand_primary, "#FFFFFF", 0.15)
        brand_ledge = _mix_hex(brand_primary, "#000000", 0.32)

    _ensure_text_hierarchy_contrast(bases, is_dark=is_dark)
    fg_r, fg_g, fg_b = _hex_to_rgb(brand_fg)
    segment_hover_bg = f"rgba({fg_r}, {fg_g}, {fg_b}, {0.13 if is_dark else 0.08})"

    # 锁定语义色（短路红、告警琥珀、阻焊、线路天青、镜像紫与板层成功绿）
    if not is_dark:
        semantics = {
            "accent_copper": "#B4692E",
            "status_success_bg": "#E3F4E8",
            "status_success_fg": "#166534",
            "status_success_border": "#A7D7B7",
            "status_info_bg": "#E4F2F6",
            "status_info_fg": "#1E607A",
            "status_info_border": "#AAD3E1",
            "status_warn_bg": "#FBF0DE",
            "status_warn_fg": "#9A5518",
            "status_warn_border": "#E7C493",
            "status_purple_bg": "#F1EAF8",
            "status_purple_fg": "#6B3FA0",
            "status_purple_border": "#D2BBE8",
            "status_danger_bg": "#FDECEC",
            "status_danger_fg": "#B42318",
            "status_danger_border": "#F2B8B5",
        }
    else:
        semantics = {
            "accent_copper": "#D99252",
            "status_success_bg": "#183424",
            "status_success_fg": "#7CE3A8",
            "status_success_border": "#2E6D49",
            "status_info_bg": "#17303C",
            "status_info_fg": "#7BD0ED",
            "status_info_border": "#2C5E73",
            "status_warn_bg": "#362816",
            "status_warn_fg": "#F4BE74",
            "status_warn_border": "#6B4D24",
            "status_purple_bg": "#2B2038",
            "status_purple_fg": "#CBA8F5",
            "status_purple_border": "#543B73",
            "status_danger_bg": "#391D1F",
            "status_danger_fg": "#F89B95",
            "status_danger_border": "#763338",
        }

    return {
        **bases,
        **semantics,
        "brand_primary": brand_primary,
        "brand_on_primary": brand_on_primary,
        "brand_fg": brand_fg,
        "brand_hover": brand_hover,
        "brand_pressed": brand_pressed,
        "brand_disabled": brand_disabled,
        "brand_accent": brand_accent,
        "brand_ledge": brand_ledge,
        "segment_hover_bg": segment_hover_bg,
    }
