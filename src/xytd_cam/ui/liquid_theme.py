"""可复用 PyQt5 液体主题揭示模块（Liquid Theme Reveal）。

特性：
- 四阶段物理感液体联合轮廓：细长摆动液柱与分离液滴 -> 触底飞溅与局部涟漪 -> 底部波浪积聚 -> 波浪液面平稳上涨覆盖全窗。
- 双层像素对齐：单帧捕获原/新主题高分屏快照，使用单一 QTimer + QElapsedTimer 与 QPainterPath 联合轮廓裁剪，
  不重建业务控件、不重复绑定业务事件、不进入键盘焦点与辅助阅读顺序，完全兼容 Windows 7（零 WA_TranslucentBackground、零 QtSvg）。
- 完整边界保护：重复点击无缝反向打断、窗口缩放/折叠/滚动/隐藏/销毁自动提交并清理、尊重系统减弱动态效果设置。
- 可独立复用：调用方只需传入任意 QWidget 与 apply_theme_fn 即可单独使用液体动画，不绑定 XYTD 业务。

静态快照说明：
- 揭示层在约 0.82s 动画期间使用前后两帧高分屏 QPixmap 快照，不逐帧重绘实时视频、OpenGL/WebGL 等动态画面；
  动画结束或发生缩放/滚动时立即提交最终主题并移除遮罩层，恢复实时交互。
"""

from __future__ import annotations

import math
import weakref
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

try:
    from PyQt5 import sip as _sip
except ImportError:
    import sip as _sip  # type: ignore[no-redef]

from PyQt5.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from xytd_cam.core.step_naming import load_dock_prefs, update_dock_prefs

from .tokens import (
    COLORS, THEME_DARK, THEME_LIGHT, ThemeSpec, get_active_theme, get_active_theme_spec,
    get_theme_colors, normalize_theme, parse_theme_spec_from_prefs, set_active_theme, set_active_theme_spec,
)

from .liquid_geometry import (
    _clamp, _DETACHED_SPECS, LiquidDroplet, LiquidFrameState, LiquidGeometryEngine, LiquidRevealConfig,
    _smoothstep, _SPLASH_SPECS, ThemeMode,
)
from .window_effects import is_reduced_motion_enabled


class _LiquidRevealOverlay(QWidget):
    """宿主的顶层绘制子控件：不抢焦点、透传鼠标事件、兼容 Win7（无 WA_TranslucentBackground）。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("_xytdLiquidRevealOverlay")
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._before: Optional[QPixmap] = None
        self._after: Optional[QPixmap] = None
        self._state: Optional[LiquidFrameState] = None
        self._clip_path: Optional[QPainterPath] = None
        self._crest_path: Optional[QPainterPath] = None
        self._edge_color = QColor(COLORS.brand_accent)
        self._edge_highlight = True

    def configure(
        self,
        before: QPixmap,
        after: QPixmap,
        edge_color: str,
        edge_highlight: bool = True,
    ) -> None:
        self._before = before
        self._after = after
        self._edge_color = QColor(edge_color)
        self._edge_color.setAlpha(96)
        self._edge_highlight = edge_highlight
        self._state = None
        self._clip_path = None
        self._crest_path = None

    def set_frame_state(self, state: LiquidFrameState) -> None:
        self._state = state
        self._clip_path = LiquidGeometryEngine.build_clip_path(state)
        self._crest_path = (
            LiquidGeometryEngine.build_wave_crest_path(state) if self._edge_highlight else None
        )
        self.update()

    def paintEvent(self, _event) -> None:
        if self._before is None or self._after is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)

        # 1. 原主题底层（1:1 像素对齐，自动遵循 pixmap 自身 DPR）
        painter.drawPixmap(0, 0, self._before)

        # 2. 新主题揭示层（仅在液体联合轮廓内部呈现）
        if self._clip_path is not None and not self._clip_path.isEmpty():
            painter.save()
            painter.setClipPath(self._clip_path)
            painter.drawPixmap(0, 0, self._after)
            painter.restore()

            # 3. 极克制液面张力微高光线（仅勾勒波峰边，非纯色遮罩）
            if self._crest_path is not None:
                pen = QPen(self._edge_color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(self._crest_path)

        painter.end()


class LiquidThemeController(QObject):
    """受控液体主题揭示控制器（可独立于 XYTD 业务复用到任意 PyQt5 窗口）。"""

    theme_changed = pyqtSignal(str)
    animation_started = pyqtSignal(str, str)
    animation_finished = pyqtSignal(str)

    def __init__(
        self,
        host: QWidget,
        *,
        initial_theme: ThemeMode = THEME_LIGHT,
        config: Optional[LiquidRevealConfig] = None,
        apply_theme_fn: Optional[Callable[[ThemeMode], None]] = None,
        on_theme_change: Optional[Callable[[ThemeMode], None]] = None,
    ) -> None:
        super().__init__(host)
        self._host = host
        self._theme = normalize_theme(initial_theme)
        self._config = config or LiquidRevealConfig()
        self._apply_theme_fn = apply_theme_fn
        self._on_theme_change = on_theme_change

        self._overlay: Optional[_LiquidRevealOverlay] = None
        self._animating = False
        self._origin = QPointF(0.0, 0.0)
        self._progress = 0.0
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(max(8, int(round(1000.0 / max(24, self._config.fps)))))
        self._timer.timeout.connect(self._on_tick)

        self._host.installEventFilter(self)
        self._host.destroyed.connect(self._on_host_destroyed)

    @property
    def theme(self) -> ThemeMode:
        return self._theme

    @property
    def is_animating(self) -> bool:
        return self._animating

    @property
    def progress(self) -> float:
        return self._progress

    @property
    def config(self) -> LiquidRevealConfig:
        return self._config

    def set_config(self, config: LiquidRevealConfig) -> None:
        self._config = config
        self._timer.setInterval(max(8, int(round(1000.0 / max(24, self._config.fps)))))

    def sync_theme_state(self, theme: ThemeMode) -> None:
        """外部同步受控主题状态（不触发动画）。"""
        self._theme = normalize_theme(theme)

    def toggle(
        self,
        *,
        origin_widget: Optional[QWidget] = None,
        origin_pos: Optional[QPointF] = None,
        animate: bool = True,
    ) -> ThemeMode:
        target = THEME_DARK if self._theme == THEME_LIGHT else THEME_LIGHT
        return self.set_theme(target, origin_widget=origin_widget, origin_pos=origin_pos, animate=animate)

    def _resolve_origin(
        self,
        origin_widget: Optional[QWidget],
        origin_pos: Optional[QPointF],
    ) -> QPointF:
        if origin_pos is not None:
            return QPointF(origin_pos.x(), origin_pos.y())
        if origin_widget is not None:
            bottom_center = origin_widget.mapTo(
                self._host,
                QPoint(origin_widget.width() // 2, origin_widget.height()),
            )
            return QPointF(float(bottom_center.x()), float(bottom_center.y()))
        return QPointF(self._host.width() * 0.5, 28.0)

    def _should_animate(self, animate: bool) -> bool:
        if not animate or self._config.duration_ms <= 0:
            return False
        reduced = (
            self._config.reduced_motion
            if self._config.reduced_motion is not None
            else is_reduced_motion_enabled()
        )
        if reduced:
            return False
        if not self._host.isVisible() or self._host.isMinimized():
            return False
        if self._host.width() < 60 or self._host.height() < 60:
            return False
        return True

    def _commit_theme_only(self, target: ThemeMode) -> None:
        self._theme = target
        if self._apply_theme_fn is not None:
            self._apply_theme_fn(target)
        if self._on_theme_change is not None:
            self._on_theme_change(target)
        self.theme_changed.emit(target)

    def set_theme(
        self,
        target_theme: ThemeMode,
        *,
        origin_widget: Optional[QWidget] = None,
        origin_pos: Optional[QPointF] = None,
        animate: bool = True,
    ) -> ThemeMode:
        target = normalize_theme(target_theme)
        if target == self._theme and not self._animating:
            return self._theme

        previous = self._theme
        if not self._should_animate(animate):
            self.cancel_and_commit()
            self._commit_theme_only(target)
            return target

        # 支持动画中途重复点击：捕获当前半程混合画面作为新的原主题底层，避免跳闪或状态错乱
        was_animating = self._animating and self._overlay is not None and self._overlay.isVisible()
        self._timer.stop()

        # 注意：必须在 updatesEnabled=True 下抓取快照，否则 Qt 会跳过子控件仅绘纯背景；
        # 整个切换与挂载遮罩在同一同步事件帧内完成（不返回事件循环），屏幕不会出现中间态闪烁。
        if was_animating and self._overlay is not None:
            before_pix = self._overlay.grab()
            self._overlay.hide()
        else:
            before_pix = self._host.grab()

        # 实际业务窗口直接切到新主题，保证所有状态/输入/滚动位置原样保留，无重复控件
        self._commit_theme_only(target)
        if self._host.layout() is not None:
            self._host.layout().activate()
        after_pix = self._host.grab()

        if self._overlay is None:
            self._overlay = _LiquidRevealOverlay(self._host)
        self._overlay.setGeometry(self._host.rect())
        palette = get_theme_colors(target)
        self._overlay.configure(
            before=before_pix,
            after=after_pix,
            edge_color=palette.brand_accent,
            edge_highlight=self._config.edge_highlight,
        )
        self._origin = self._resolve_origin(origin_widget, origin_pos)
        self._progress = 0.0
        first_state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            0.0,
        )
        self._overlay.set_frame_state(first_state)
        self._overlay.raise_()
        self._overlay.show()
        self._animating = True
        self._host.update()
        self.animation_started.emit(previous, target)

        self._elapsed.start()
        self._timer.start()
        return target

    def set_progress_for_preview(self, progress: float) -> Optional[LiquidFrameState]:
        """供自动化测试与实机帧审查精确采样指定进度（不破坏正常帧循环）。"""
        if not self._animating or self._overlay is None:
            return None
        self._progress = _clamp(float(progress), 0.0, 1.0)
        state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            self._progress,
        )
        self._overlay.set_frame_state(state)
        return state

    def _on_tick(self) -> None:
        if not self._animating or self._overlay is None:
            self._timer.stop()
            return
        duration = max(1, int(self._config.duration_ms))
        p = _clamp(self._elapsed.elapsed() / float(duration), 0.0, 1.0)
        self._progress = p
        state = LiquidGeometryEngine.compute_state(
            self._host.width(),
            self._host.height(),
            self._origin.x(),
            self._origin.y(),
            p,
        )
        self._overlay.set_frame_state(state)
        if p >= 1.0 or state.fully_covered:
            self._finish_animation()

    def _finish_animation(self) -> None:
        self._timer.stop()
        was_animating = self._animating
        self._animating = False
        self._progress = 1.0
        self._dispose_overlay()
        if was_animating:
            self.animation_finished.emit(self._theme)

    def cancel_and_commit(self) -> None:
        """立即安全中止动画并移除遮罩（真实窗体已处于最新目标主题，无状态不一致）。"""
        self._timer.stop()
        was_animating = self._animating
        self._animating = False
        self._progress = 0.0
        self._dispose_overlay()
        if was_animating:
            self.animation_finished.emit(self._theme)

    def _dispose_overlay(self) -> None:
        if self._overlay is not None:
            ov = self._overlay
            self._overlay = None
            ov.hide()
            ov.setParent(None)
            ov.deleteLater()

    def cleanup(self) -> None:
        self.cancel_and_commit()
        try:
            self._host.removeEventFilter(self)
        except RuntimeError:
            pass

    def _on_host_destroyed(self, _obj=None) -> None:
        self._timer.stop()
        self._animating = False
        self._overlay = None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._host and self._animating:
            etype = event.type()
            if etype in (QEvent.Resize, QEvent.Hide, QEvent.Close, QEvent.Wheel):
                self.cancel_and_commit()
            elif etype == QEvent.WindowStateChange and self._host.isMinimized():
                self.cancel_and_commit()
        return super().eventFilter(obj, event)


def save_dock_prefs(data: Dict[str, object], *, remove: Tuple[str, ...] = ()) -> None:
    """持久化写入侧栏与主题共享的本地偏好 JSON。"""
    try:
        update_dock_prefs(data, remove=remove)
    except (OSError, RuntimeError, ValueError):
        pass


def load_persisted_theme_spec() -> ThemeSpec:
    """从本地偏好文件恢复持久化主题规格（兼容旧版仅保存 theme 字段的文件）。"""
    return parse_theme_spec_from_prefs(load_dock_prefs())


def save_persisted_theme_spec(spec: ThemeSpec) -> None:
    """将当前主题规格合并写入本地偏好文件，保留 dock_side 等其他配置项。"""
    save_dock_prefs(dict(spec.to_prefs_dict()))


def load_persisted_theme() -> ThemeMode:
    """从本地偏好文件恢复持久化明暗模式（读取失败时回退浅色主题）。"""
    return load_persisted_theme_spec().mode


def save_persisted_theme(theme: ThemeMode) -> None:
    """将当前明暗模式合并写入本地偏好文件，保留自定义配色与 dock_side 等其他配置项。"""
    resolved = normalize_theme(theme)
    save_dock_prefs({"theme": resolved})


class ThemeManager(QObject):
    """XYTD_CAM 全局主题真源：首屏恢复、样式表切换、自定义换肤持久化与多窗体广播。"""

    theme_changed = pyqtSignal(str)
    theme_spec_changed = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._initialized = False
        self._subscribers: List[Tuple[weakref.ReferenceType, str]] = []

    def subscribe(self, widget: QObject, method_name: str) -> None:
        self._subscribers.append((weakref.ref(widget), method_name))

    def _notify_subscribers(self, mode: str) -> None:
        alive: List[Tuple[weakref.ReferenceType, str]] = []
        for ref, method_name in self._subscribers:
            obj = ref()
            if obj is None or _sip.isdeleted(obj):
                continue
            alive.append((ref, method_name))
            try:
                getattr(obj, method_name)(mode)
            except RuntimeError:
                pass
        self._subscribers = alive

    @property
    def current_theme(self) -> ThemeMode:
        return get_active_theme()

    @property
    def current_spec(self) -> ThemeSpec:
        return get_active_theme_spec()

    def init_app_theme(self, app: QApplication, *, force_reload: bool = False) -> ThemeMode:
        """首屏初始化即恢复持久化主题规格并一次性设置全局 QSS，避免启动闪现错误主题。"""
        if not self._initialized or force_reload:
            saved_spec = load_persisted_theme_spec()
            set_active_theme_spec(saved_spec)
            self._initialized = True
        from .window_utils import apply_app_theme_stylesheet

        theme = apply_app_theme_stylesheet(app, spec=get_active_theme_spec())
        return theme

    def apply_theme_spec(
        self,
        spec: ThemeSpec,
        *,
        persist: bool = True,
        app: Optional[QApplication] = None,
    ) -> ThemeSpec:
        resolved = set_active_theme_spec(spec)
        self._initialized = True
        if persist:
            save_persisted_theme_spec(resolved)
        qt_app = app if app is not None else QApplication.instance()
        if isinstance(qt_app, QApplication):
            from .window_utils import apply_app_theme_stylesheet

            apply_app_theme_stylesheet(qt_app, spec=resolved)
            for widget in qt_app.topLevelWidgets():
                if widget is not None:
                    widget.update()
        self._notify_subscribers(resolved.mode)
        self.theme_spec_changed.emit(resolved)
        self.theme_changed.emit(resolved.mode)
        return resolved

    def apply_theme(
        self,
        theme: ThemeMode,
        *,
        persist: bool = True,
        app: Optional[QApplication] = None,
    ) -> ThemeMode:
        cur = get_active_theme_spec()
        target_spec = ThemeSpec(
            mode=normalize_theme(theme),
            preset=cur.preset,
            accent=cur.accent,
            surface=cur.surface,
        )
        resolved = self.apply_theme_spec(target_spec, persist=persist, app=app)
        return resolved.mode


_THEME_MANAGER: Optional[ThemeManager] = None


def get_theme_manager() -> ThemeManager:
    global _THEME_MANAGER
    if _THEME_MANAGER is None:
        _THEME_MANAGER = ThemeManager()
    return _THEME_MANAGER
