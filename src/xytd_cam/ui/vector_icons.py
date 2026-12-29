"""QSS 箭头缓存及矢量图标与刷新动效的兼容导出。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Dict, Optional, Tuple

from .icon_paint import _cached_vector_icon, _cached_vector_pixmap, _screen_dpr, make_vector_icon, render_vector_pixmap
from .tokens import ThemeSpec, get_active_theme, get_theme_colors, normalize_theme
from .window_effects import _RefreshSpinController, install_refresh_spin


_ARROW_CACHE: Dict[Tuple[Path, str, str, str], Dict[str, str]] = {}


def _resolve_icon_cache_root() -> Path:
    """优先使用指定目录，受限时依次尝试用户缓存和临时目录。"""
    candidates = []
    if override := os.environ.get("XYTD_ICON_CACHE_DIR"):
        candidates.append(Path(override))
    if os.name == "nt" and (local := os.environ.get("LOCALAPPDATA")):
        candidates.append(Path(local) / "XYTD_CAM" / "cache" / "icons_v3")
    for root in candidates:
        try:
            root.mkdir(parents=True, exist_ok=True)
            return root
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / "xytd_cam_icons_v3"


def ensure_qss_arrow_icons(
    theme: Optional[str] = None,
    *,
    spec: Optional[ThemeSpec] = None,
) -> Dict[str, str]:
    """按实际色板缓存 2x 抗锯齿下拉/微调箭头 PNG，供全局 QSS url() 稳定渲染。"""
    theme_key = spec.mode if spec is not None else (normalize_theme(theme) if theme is not None else get_active_theme())
    palette = get_theme_colors(theme_key, spec=spec)
    specs = {
        "down": ("chevron_down", 12, palette.text_secondary, 1.8),
        "down_disabled": ("chevron_down", 12, palette.border_strong, 1.8),
        "up_sm": ("chevron_up", 10, palette.text_secondary, 2.0),
        "down_sm": ("chevron_down", 10, palette.text_secondary, 2.0),
        "up_sm_disabled": ("chevron_up", 10, palette.border_strong, 2.0),
        "down_sm_disabled": ("chevron_down", 10, palette.border_strong, 2.0),
    }
    result: Dict[str, str] = {}
    try:
        root = _resolve_icon_cache_root()
        cache_key = (root, theme_key, palette.text_secondary, palette.border_strong)
        cached = _ARROW_CACHE.get(cache_key)
        if cached is not None and all(Path(p).is_file() for p in cached.values()):
            return cached
        tag = f"{theme_key}_{palette.text_secondary.lstrip('#')}_{palette.border_strong.lstrip('#')}"
        cache_dir = root / tag
        cache_dir.mkdir(parents=True, exist_ok=True)
        for key, (shape, size, color, stroke) in specs.items():
            out = cache_dir / f"{key}.png"
            if not out.is_file():
                pix = render_vector_pixmap(shape, size, color, stroke_width=stroke, dpr=2.0)
                pix.save(str(out), "PNG")
            if out.is_file():
                result[key] = out.as_posix()
    except Exception:
        return {}
    _ARROW_CACHE[cache_key] = result
    return result
