"""可复用 PyQt5 液体主题揭示模块（Win7 零 WA_TranslucentBackground、双层快照裁剪）。"""
from __future__ import annotations

import ctypes
import json
import math
import os
import sys
from collections import namedtuple
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from .tokens import THEME_DARK, THEME_LIGHT, get_active_theme, get_theme_colors, normalize_theme, set_active_theme

ThemeMode = str
_SPI_GETCLIENTAREAANIMATION = 0x1042
_SPLASH_SPECS = ((-0.92, 0.94, 0.0, 1.18), (0.96, 0.98, 0.0, 1.15))
_DETACHED_SPECS = ((0.10, 0.36, -1.0, 1.18, 1.12), (0.18, 0.41, 1.0, 1.24, 0.96))
_clamp = lambda v, lo, hi: lo if v < lo else (hi if v > hi else v)
_unite = lambda base, sub: sub if base.isEmpty() else base.united(sub)
_smoothstep = lambda e0, e1, x: (1.0 if x >= e1 else 0.0) if e1 <= e0 else (lambda t: t * t * (3.0 - 2.0 * t))(_clamp((x - e0) / (e1 - e0), 0.0, 1.0))

LiquidDroplet = namedtuple("LiquidDroplet", "x y rx ry kind", defaults=("detached",))
LiquidFrameState = namedtuple(
    "LiquidFrameState",
    "width height origin_x origin_y progress stream_left stream_right stream_tip_y droplets splash_lobes wave_points wave_mean_y fully_covered",
)
LiquidRevealConfig = namedtuple("LiquidRevealConfig", "duration_ms fps reduced_motion edge_highlight", defaults=(1150, 60, None, True))


def is_reduced_motion_enabled() -> bool:
    if sys.platform == "win32":
        try:
            en = ctypes.c_int(1)
            if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(en), 0):
                return en.value == 0
        except Exception:
            pass
    return False


def _quad_chain(path: QPainterPath, pts: Tuple[Tuple[float, float], ...], *, move: bool = False) -> None:
    move and path.moveTo(*pts[0])
    for (px, py), (cx, cy) in zip(pts, pts[1:]):
        path.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
    path.lineTo(*pts[-1])


class LiquidGeometryEngine:
    @staticmethod
    def compute_state(width: float, height: float, origin_x: float, origin_y: float, progress: float) -> LiquidFrameState:
        w, h = max(1.0, float(width)), max(1.0, float(height))
        ox, oy, p = _clamp(float(origin_x), 14.0, max(14.0, w - 14.0)), _clamp(float(origin_y), 0.0, h * 0.65), _clamp(float(progress), 0.0, 1.0)
        if p >= 0.985:
            return LiquidFrameState(w, h, ox, oy, p, (), (), h, (), (), ((0.0, 0.0), (w, 0.0)), 0.0, True)
        wave_points: List[Tuple[float, float]] = []
        wave_mean_y, pool_start = h + 24.0, 0.285
        if p >= pool_start:
            ru = _clamp((p - 0.44) / 0.53, 0.0, 1.0)
            fill = 0.085 * _smoothstep(pool_start, 0.44, p) if p < 0.44 else 0.085 + 0.995 * (0.78 * (0.5 - 0.5 * math.cos(math.pi * ru)) + 0.22 * (ru ** 1.35))
            amp = max(7.0, min(18.0, h * 0.024 + w * 0.012)) * _smoothstep(pool_start, 0.40, p) * (1.0 - _smoothstep(0.87, 0.98, p))
            wave_mean_y, spread_u = h - fill * (h + 26.0), _smoothstep(pool_start, 0.42, p)
            half_span, rt = max(24.0, max(ox, w - ox) * (0.14 + 0.96 * spread_u)), _clamp((p - 0.295) / 0.36, 0.0, 1.0)
            r_amp = max(6.0, min(16.0, h * 0.022)) * math.sin(rt * math.pi) * (1.0 - 0.55 * rt)
            r_span, r_wl = max(36.0, w * (0.18 + 0.55 * rt)), max(14.0, min(32.0, w * 0.085))
            for i in range(29):
                x = w * (i / 28.0)
                xn, dist = x / w, abs(x - ox)
                wy = amp * (0.65 * math.sin(xn * 2.35 * math.pi + p * 15.0) + 0.35 * math.sin(xn * 4.6 * math.pi - p * 22.5 + 1.1))
                rip = r_amp * math.exp(-dist / r_span) * math.cos((dist / r_wl) - rt * 10.5) if r_amp > 0.1 else 0.0
                drop = _smoothstep(half_span * 0.55, half_span, dist) * (h + 18.0 - wave_mean_y) if spread_u < 0.99 else 0.0
                wave_points.append((x, _clamp(wave_mean_y + wy - rip + drop, -32.0, h + 32.0)))
        surf_y = wave_points[max(0, min(len(wave_points) - 1, int(round((ox / w) * (len(wave_points) - 1)))))][1] if wave_points else h
        fall_t, tail_t = _clamp(p / 0.31, 0.0, 1.0), _smoothstep(0.45, 0.68, p)
        tip_y = oy + (h - oy + 6.0) * (0.22 * fall_t + 0.78 * (fall_t ** 1.8))
        top_y, bot_y, base_r = oy + max(0.0, surf_y - oy) * (tail_t ** 1.55), min(tip_y, surf_y + 16.0) if p >= pool_start else tip_y, _clamp(w * 0.022, 4.2, 7.6)
        s_left, s_right = [], []
        if p > 0.004 and bot_y > top_y + 4.0 and tail_t < 0.99:
            slen = bot_y - top_y
            sway, taper = min(13.0, w * 0.044) * min(1.0, slen / 120.0) * (1.0 - 0.55 * tail_t), 1.0 - 0.62 * tail_t
            for i in range(15):
                s = i / 14.0
                cx = ox + sway * math.sin(s * 2.65 * math.pi - p * 17.5) * math.sin(s * math.pi * 0.92)
                nozzle = 0.78 * math.exp(-s * 10.0) * (1.0 - tail_t)
                pulse = (1.0 + 0.24 * math.sin(s * 7.2 - p * 26.0)) * (0.76 + 0.24 * math.cos(s * math.pi))
                bulge = (1.0 + 0.95 * math.sin(((s - 0.74) / 0.26) * math.pi * 0.88) if fall_t < 0.98 and s > 0.74 else
                         1.0 + 1.35 * (((s - 0.78) / 0.22) ** 1.65) * (1.0 - tail_t) if p >= pool_start and s > 0.78 else 1.0)
                rad = max(1.6, base_r * taper * (nozzle + pulse * bulge)) * (0.72 if i == 0 else (0.42 if i == 14 and fall_t < 0.98 else 1.0))
                s_left.append((cx - rad, top_y + slen * s))
                s_right.append((cx + rad, top_y + slen * s))
        droplets: List[LiquidDroplet] = []
        for t0, t1, sdir, smul, sz in _DETACHED_SPECS:
            if t0 <= p <= t1:
                u, sy0 = (p - t0) / (t1 - t0), oy + (h - oy) * 0.16
                dy = sy0 + (min(h, surf_y + 10.0) - sy0) * (0.28 * u + 0.72 * (u ** 1.65))
                if dy <= surf_y + 4.0:
                    rx = max(1.8, base_r * 0.72 * sz * math.sin(min(1.0, u / 0.18) * math.pi * 0.5) * (1.0 - _smoothstep(0.82, 1.0, u)))
                    droplets.append(LiquidDroplet(_clamp(ox + sdir * (base_r * 1.9 + 11.0 * math.sin(u * math.pi)), 6.0, w - 6.0), dy, rx, rx * (1.35 + 0.35 * smul * u), "detached"))
        lobes: List[Tuple[Tuple[float, float], ...]] = []
        if 0.295 <= p <= 0.64:
            cu = _clamp((p - 0.295) / 0.20, 0.0, 1.0)
            if cu < 1.0:
                ch, cw, by = max(14.0, min(32.0, h * 0.048)) * math.sin(cu * math.pi), max(18.0, min(42.0, w * 0.11)) * (0.42 + 0.78 * cu), min(h + 8.0, surf_y + 14.0)
                for sgn in (-1.0, 1.0):
                    lobes.append(((ox + sgn * base_r * 0.4, by + 4.0), (ox + sgn * cw * 0.45, by - ch * 0.68), (ox + sgn * cw * 0.88, by - ch), (ox + sgn * cw * 1.05, by - ch * 0.24), (ox + sgn * cw * 0.90, by + 8.0)))
            svx, jvy = max(46.0, min(132.0, w * 0.32)), max(72.0, min(158.0, h * 0.215))
            for vx_m, vy_m, delay, r_m in _SPLASH_SPECS:
                tl = (p - 0.295 - delay) / 0.30
                if 0.0 < tl < 1.0:
                    sx, sy = ox + vx_m * svx * tl, (h - 8.0) - vy_m * jvy * tl + 1.175 * jvy * (tl ** 2)
                    if 4.0 <= sx <= w - 4.0 and sy <= surf_y + 2.0:
                        rx = max(2.6, base_r * 0.80 * r_m * math.sin(min(1.0, tl / 0.14) * math.pi * 0.5) * (1.0 - _smoothstep(0.68, 1.0, tl)))
                        droplets.append(LiquidDroplet(sx, sy, rx * 1.22, rx * 0.88, "splash"))
        return LiquidFrameState(w, h, ox, oy, p, tuple(s_left), tuple(s_right), tip_y, tuple(droplets), tuple(lobes), tuple(wave_points), wave_mean_y, False)

    @staticmethod
    def build_clip_path(state: LiquidFrameState) -> QPainterPath:
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        if state.fully_covered:
            path.addRect(QRectF(0.0, 0.0, state.width, state.height))
            return path
        if len(state.wave_points) >= 2:
            path.moveTo(0.0, state.height + 6.0)
            path.lineTo(*state.wave_points[0])
            _quad_chain(path, state.wave_points)
            path.lineTo(state.width, state.height + 6.0)
            path.closeSubpath()
        if len(state.stream_left) >= 2 and len(state.stream_left) == len(state.stream_right):
            st, left, right = QPainterPath(), state.stream_left, state.stream_right
            _quad_chain(st, left, move=True)
            st.quadTo((left[-1][0] + right[-1][0]) * 0.5, left[-1][1] + max(1.5, abs(right[-1][0] - left[-1][0]) * 0.5) * 1.45, *right[-1])
            _quad_chain(st, tuple(reversed(right)))
            st.quadTo((left[0][0] + right[0][0]) * 0.5, right[0][1] - max(1.5, abs(right[0][0] - left[0][0]) * 0.5) * 0.75, *left[0])
            st.closeSubpath()
            path = _unite(path, st)
        for lobe in state.splash_lobes:
            if len(lobe) >= 5:
                lp = QPainterPath()
                lp.moveTo(*lobe[0])
                lp.quadTo(*lobe[1], *lobe[2])
                lp.quadTo(*lobe[3], *lobe[4])
                lp.closeSubpath()
                path = _unite(path, lp)
        for d in state.droplets:
            if d.rx >= 0.6 and d.ry >= 0.6:
                dp = QPainterPath()
                dp.addEllipse(QPointF(d.x, d.y), d.rx, d.ry)
                path = _unite(path, dp)
        return path

    @staticmethod
    def build_wave_crest_path(state: LiquidFrameState) -> Optional[QPainterPath]:
        if state.fully_covered or len(state.wave_points) < 2:
            return None
        crest = QPainterPath()
        _quad_chain(crest, state.wave_points, move=True)
        return crest


class _LiquidRevealOverlay(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("_xytdLiquidRevealOverlay")
        self.setFocusPolicy(Qt.NoFocus)
        for attr in (Qt.WA_TransparentForMouseEvents, Qt.WA_NoSystemBackground, Qt.WA_OpaquePaintEvent):
            self.setAttribute(attr, True)
        self._before = self._after = self._clip_path = self._crest_path = None
        self._edge_color, self._edge_highlight = QColor("#2E8B57"), True

    def configure(self, before: QPixmap, after: QPixmap, edge_color: str, edge_highlight: bool = True) -> None:
        self._before, self._after, self._edge_highlight = before, after, edge_highlight
        self._edge_color = QColor(edge_color)
        self._edge_color.setAlpha(96)
        self._clip_path = self._crest_path = None

    def set_frame_state(self, state: LiquidFrameState) -> None:
        self._clip_path = LiquidGeometryEngine.build_clip_path(state)
        self._crest_path = LiquidGeometryEngine.build_wave_crest_path(state) if self._edge_highlight else None
        self.update()

    def paintEvent(self, _event) -> None:
        if self._before is None or self._after is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.drawPixmap(0, 0, self._before)
        if self._clip_path is not None and not self._clip_path.isEmpty():
            p.save()
            p.setClipPath(self._clip_path)
            p.drawPixmap(0, 0, self._after)
            p.restore()
            if self._crest_path is not None:
                p.setPen(QPen(self._edge_color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(self._crest_path)
        p.end()


class LiquidThemeController(QObject):
    theme_changed, animation_started, animation_finished = pyqtSignal(str), pyqtSignal(str, str), pyqtSignal(str)

    def __init__(self, host: QWidget, *, initial_theme: ThemeMode = THEME_LIGHT, config: Optional[LiquidRevealConfig] = None,
                 apply_theme_fn: Optional[Callable[[ThemeMode], None]] = None, on_theme_change: Optional[Callable[[ThemeMode], None]] = None) -> None:
        super().__init__(host)
        self._host, self._theme, self._config = host, normalize_theme(initial_theme), config or LiquidRevealConfig()
        self._apply_theme_fn, self._on_theme_change = apply_theme_fn, on_theme_change
        self._overlay: Optional[_LiquidRevealOverlay] = None
        self._animating, self._progress, self._origin = False, 0.0, QPointF(0.0, 0.0)
        self._elapsed, self._timer = QElapsedTimer(), QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)
        self.set_config(self._config)
        self._host.installEventFilter(self)
        self._host.destroyed.connect(self._on_host_destroyed)

    theme, is_animating, progress, config = (
        property(lambda self: self._theme), property(lambda self: self._animating),
        property(lambda self: self._progress), property(lambda self: self._config),
    )

    def set_config(self, config: LiquidRevealConfig) -> None:
        self._config = config
        self._timer.setInterval(max(8, int(round(1000.0 / max(24, config.fps)))))

    sync_theme_state = lambda self, theme: setattr(self, "_theme", normalize_theme(theme))
    toggle = lambda self, *, origin_widget=None, origin_pos=None, animate=True: self.set_theme(
        THEME_DARK if self._theme == THEME_LIGHT else THEME_LIGHT, origin_widget=origin_widget, origin_pos=origin_pos, animate=animate
    )

    def _resolve_origin(self, widget: Optional[QWidget], pos: Optional[QPointF]) -> QPointF:
        if pos is not None:
            return QPointF(pos.x(), pos.y())
        if widget is not None:
            pt = widget.mapTo(self._host, QPoint(widget.width() // 2, widget.height()))
            return QPointF(float(pt.x()), float(pt.y()))
        return QPointF(self._host.width() * 0.5, 28.0)

    def _should_animate(self, animate: bool) -> bool:
        if not animate or self._config.duration_ms <= 0:
            return False
        reduced = self._config.reduced_motion if self._config.reduced_motion is not None else is_reduced_motion_enabled()
        return not reduced and self._host.isVisible() and not self._host.isMinimized() and self._host.width() >= 60 and self._host.height() >= 60

    def _commit(self, target: ThemeMode) -> None:
        self._theme = target
        self._apply_theme_fn and self._apply_theme_fn(target)
        self._on_theme_change and self._on_theme_change(target)
        self.theme_changed.emit(target)

    def set_theme(self, target_theme: ThemeMode, *, origin_widget: Optional[QWidget] = None,
                  origin_pos: Optional[QPointF] = None, animate: bool = True) -> ThemeMode:
        target = normalize_theme(target_theme)
        if target == self._theme and not self._animating:
            return self._theme
        prev = self._theme
        if not self._should_animate(animate):
            self.cancel_and_commit()
            self._commit(target)
            return target
        self._timer.stop()
        if self._animating and self._overlay is not None and self._overlay.isVisible():
            before_pix = self._overlay.grab()
            self._overlay.hide()
        else:
            before_pix = self._host.grab()
        self._commit(target)
        if self._host.layout() is not None:
            self._host.layout().activate()
        after_pix = self._host.grab()
        self._overlay = self._overlay or _LiquidRevealOverlay(self._host)
        self._overlay.setGeometry(self._host.rect())
        self._overlay.configure(before_pix, after_pix, get_theme_colors(target).brand_accent, self._config.edge_highlight)
        self._origin, self._progress, self._animating = self._resolve_origin(origin_widget, origin_pos), 0.0, True
        self._overlay.set_frame_state(LiquidGeometryEngine.compute_state(self._host.width(), self._host.height(), self._origin.x(), self._origin.y(), 0.0))
        self._overlay.raise_()
        self._overlay.show()
        self._host.update()
        self.animation_started.emit(prev, target)
        self._elapsed.start()
        self._timer.start()
        return target

    def set_progress_for_preview(self, progress: float) -> Optional[LiquidFrameState]:
        if not self._animating or self._overlay is None:
            return None
        self._progress = _clamp(float(progress), 0.0, 1.0)
        st = LiquidGeometryEngine.compute_state(self._host.width(), self._host.height(), self._origin.x(), self._origin.y(), self._progress)
        self._overlay.set_frame_state(st)
        return st

    def _on_tick(self) -> None:
        if not self._animating or self._overlay is None:
            self._timer.stop()
            return
        self._progress = _clamp(self._elapsed.elapsed() / float(max(1, int(self._config.duration_ms))), 0.0, 1.0)
        st = LiquidGeometryEngine.compute_state(self._host.width(), self._host.height(), self._origin.x(), self._origin.y(), self._progress)
        self._overlay.set_frame_state(st)
        if self._progress >= 1.0 or st.fully_covered:
            self._stop(1.0)

    def _stop(self, final_progress: float) -> None:
        self._timer.stop()
        was, self._animating, self._progress = self._animating, False, final_progress
        if self._overlay is not None:
            ov, self._overlay = self._overlay, None
            ov.hide()
            ov.setParent(None)
            ov.deleteLater()
        if was:
            self.animation_finished.emit(self._theme)

    cancel_and_commit = lambda self: self._stop(0.0)

    def cleanup(self) -> None:
        self.cancel_and_commit()
        try:
            self._host.removeEventFilter(self)
        except RuntimeError:
            pass

    def _on_host_destroyed(self, _obj=None) -> None:
        self._timer.stop()
        self._animating, self._overlay = False, None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._host and self._animating:
            et = event.type()
            if et in (QEvent.Resize, QEvent.Hide, QEvent.Close, QEvent.Wheel) or (et == QEvent.WindowStateChange and self._host.isMinimized()):
                self.cancel_and_commit()
        return super().eventFilter(obj, event)


def _theme_prefs_path() -> Path:
    ov, appdata = os.environ.get("XYTD_THEME_PREFS_PATH", "").strip(), os.environ.get("APPDATA", "").strip()
    return Path(ov) if ov else (Path(appdata) / "XYTD_CAM" / "dock_prefs.json" if appdata else Path.home() / ".xytd_cam_dock.json")


def load_dock_prefs() -> Dict[str, object]:
    try:
        raw = json.loads(_theme_prefs_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_dock_prefs(data: Dict[str, object]) -> None:
    try:
        p = _theme_prefs_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


load_persisted_theme = lambda: normalize_theme(str(load_dock_prefs().get("theme", THEME_LIGHT)))
save_persisted_theme = lambda theme: save_dock_prefs({**load_dock_prefs(), "theme": normalize_theme(theme)})


class ThemeManager(QObject):
    theme_changed = pyqtSignal(str)
    current_theme = property(lambda self: get_active_theme())

    def __init__(self) -> None:
        super().__init__()
        self._initialized = False

    def init_app_theme(self, app: QApplication, *, force_reload: bool = False) -> ThemeMode:
        if not self._initialized or force_reload:
            set_active_theme(load_persisted_theme())
            self._initialized = True
        from .window_utils import apply_app_theme_stylesheet
        return apply_app_theme_stylesheet(app, get_active_theme())

    def apply_theme(self, theme: ThemeMode, *, persist: bool = True, app: Optional[QApplication] = None) -> ThemeMode:
        resolved, self._initialized = set_active_theme(theme), True
        persist and save_persisted_theme(resolved)
        qt_app = app if app is not None else QApplication.instance()
        if isinstance(qt_app, QApplication):
            from .window_utils import apply_app_theme_stylesheet
            apply_app_theme_stylesheet(qt_app, resolved)
            for w in qt_app.topLevelWidgets():
                w is not None and w.isVisible() and w.update()
        self.theme_changed.emit(resolved)
        return resolved


_THEME_MANAGER: Optional[ThemeManager] = None


def get_theme_manager() -> ThemeManager:
    global _THEME_MANAGER
    _THEME_MANAGER = _THEME_MANAGER or ThemeManager()
    return _THEME_MANAGER
