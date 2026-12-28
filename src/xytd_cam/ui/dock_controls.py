"""Dock controls."""

from __future__ import annotations

import re
from typing import Any, Optional
from PyQt5.QtCore import QEasingCurve, QElapsedTimer, QPoint, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from .contracts import DockToolItem
from .tokens import COLORS, FONTS, MOTION, RADII, SPACING
from .window_effects import is_reduced_motion_enabled, motion_duration, repolish

_BG_COLOR_RE = re.compile(r"background-color\s*:\s*([^;]+)", re.IGNORECASE)


class _ChevronIcon(QWidget):
    """抗锯齿平滑旋转分组箭头：跟随抽屉进度 t (0=折叠 -90°, 1=展开 0°) 同步旋转。"""

    def __init__(self, expanded: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._progress = 1.0 if expanded else 0.0
        self._hovered = False
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_progress(self, progress: float) -> None:
        clamped = max(0.0, min(1.0, float(progress)))
        if clamped != self._progress and (clamped in (0.0, 1.0) or abs(clamped - self._progress) > 1e-4):
            self._progress = clamped
            self.update()

    def set_hovered(self, hovered: bool) -> None:
        hovered = bool(hovered)
        if self._hovered != hovered:
            self._hovered = hovered
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(-90.0 * (1.0 - self._progress))
        painter.setPen(QPen(QColor(COLORS.brand_fg if self._hovered else COLORS.text_secondary), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(-3.6, -1.7))
        path.lineTo(QPointF(0.0, 2.0))
        path.lineTo(QPointF(3.6, -1.7))
        painter.drawPath(path)
        painter.end()


class _GroupHeaderButton(QPushButton):
    """分组标题栏按钮：把悬停状态同步给内部平滑旋转箭头，避免整块跳变。"""

    def __init__(self, chevron: _ChevronIcon, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._chevron = chevron

    def enterEvent(self, event) -> None:
        self._chevron.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._chevron.set_hovered(False)
        super().leaveEvent(event)


class _LoadingSpinnerLabel(QLabel):
    """工具加载态自绘双层弧线 Spinner：兼容 QLabel('…') 文本与属性契约，隐藏或减动效时零后台 CPU。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("…", parent)
        self.setProperty("role", "monoSmall")
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedSize(16, 16)
        self._angle = 0.0
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

    def _sync_timer(self) -> None:
        if self.isVisible() and not is_reduced_motion_enabled():
            if not self._timer.isActive():
                self._elapsed.start()
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        if not self.isVisible() or is_reduced_motion_enabled():
            self._timer.stop()
            self.update()
            return
        dt = max(4.0, min(64.0, float(self._elapsed.restart()) if self._elapsed.isValid() else 16.0))
        # 每 750ms 旋转一圈，顺滑且不焦躁
        self._angle = (self._angle + dt * (360.0 / 750.0)) % 360.0
        self.update()

    def setVisible(self, visible: bool) -> None:
        super().setVisible(visible)
        self._sync_timer()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(2.0, 2.0, 12.0, 12.0)
        track = QColor(COLORS.brand_fg)
        track.setAlpha(46)
        painter.setPen(QPen(track, 1.8, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(rect)
        painter.setPen(QPen(QColor(COLORS.brand_fg), 1.8, Qt.SolidLine, Qt.RoundCap))
        angle = 0.0 if is_reduced_motion_enabled() else self._angle
        painter.drawArc(rect, int(round((90.0 - angle) * 16.0)), -115 * 16)
        painter.end()


class _StatusDot(QLabel):
    """Genesis 连接状态圆点：中心绘制 8px 实心点，仅在离线→在线瞬间触发一次 520ms 扩散松绿光环。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        super().setStyleSheet("background: transparent; border: none;")
        self._dot_color = QColor(COLORS.text_muted)
        self._pulsing = False
        self._pulse_progress = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setDuration(520)
        self._pulse_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._pulse_anim.valueChanged.connect(self._on_pulse_step)
        self._pulse_anim.finished.connect(self._on_pulse_finished)

    @property
    def is_pulsing(self) -> bool:
        return self._pulsing and self._pulse_anim.state() == QVariantAnimation.Running

    def set_color(self, color: str) -> None:
        parsed = QColor(color)
        if parsed.isValid():
            self._dot_color = parsed
            self.update()

    def setStyleSheet(self, style: str) -> None:
        match = _BG_COLOR_RE.search(style or "")
        if match:
            self.set_color(match.group(1).strip())
        super().setStyleSheet("background: transparent; border: none;")

    def trigger_pulse(self) -> bool:
        """在可见且非减动效时播放单次 520ms OutCubic 扩散光环，结束后完全静止。"""
        self._pulse_anim.stop()
        self._pulse_progress = 0.0
        if not self.isVisible() or is_reduced_motion_enabled():
            self._pulsing = False
            self.update()
            return False
        self._pulsing = True
        self._pulse_anim.setDuration(520)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.start()
        self.update()
        return True

    def stop_pulse(self) -> None:
        self._pulse_anim.stop()
        if self._pulsing or self._pulse_progress != 0.0:
            self._on_pulse_finished()

    def _on_pulse_step(self, value: object) -> None:
        self._pulse_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_pulse_finished(self) -> None:
        self._pulsing, self._pulse_progress = False, 0.0
        self.update()

    def hideEvent(self, event) -> None:
        self.stop_pulse()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        if self._pulsing:
            t = self._pulse_progress
            ring_alpha = max(0, min(255, int(round(160.0 * (1.0 - t)))))
            if ring_alpha > 0:
                ring_color = QColor(self._dot_color)
                ring_color.setAlpha(ring_alpha)
                painter.setPen(QPen(ring_color, 1.6 - 0.8 * t))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(center, 4.0 + 3.4 * t, 4.0 + 3.4 * t)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._dot_color)
        painter.drawEllipse(center, 4.0, 4.0)
        painter.end()


class _CollapsibleSection(QWidget):
    """零闪烁、零字体挤压的双层原生裁剪抽屉：内层真控件锁死完整高度，外层平滑裁切可见高度。"""

    def __init__(self, parent: Optional[QWidget] = None, on_progress: Optional[Any] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._on_progress = on_progress
        self._expanded = True
        self._progress = 1.0
        self._full_h = 0
        self._content = QWidget(self)
        self._content.setStyleSheet("background: transparent;")
        self.content_layout = QVBoxLayout(self._content)
        # 顶部的 4px 间距收进抽屉内部，折叠到 0px 隐藏时消除外层布局最后一帧 4px 跳变
        self.content_layout.setContentsMargins(0, 4, 0, 0)
        self.content_layout.setSpacing(2)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_step)
        self._anim.finished.connect(self._on_anim_finished)

    @property
    def content_widget(self) -> QWidget:
        return self._content

    def _calc_content_height(self) -> int:
        self.content_layout.activate()
        return max(0, int(self._content.sizeHint().height()))

    def _resolve_target_width(self) -> int:
        if self.width() > 20:
            return self.width()
        parent = self.parentWidget()
        if parent is not None and parent.width() > 20:
            return max(20, parent.width() - SPACING.sm * 2)
        return max(180, self._content.sizeHint().width())

    def _lock_inner_geometry(self, full_h: int) -> None:
        w = self._resolve_target_width()
        if self._content.width() != w or self._content.height() != full_h or self._content.pos() != QPoint(0, 0):
            self._content.setGeometry(0, 0, w, full_h)

    def sync_static_state(self, *, expanded: bool) -> None:
        """立即同步静态展开/折叠高度（用于初始化、搜索过滤与取消动画）。"""
        self._anim.stop()
        self._expanded = bool(expanded)
        self._progress = 1.0 if self._expanded else 0.0
        full_h = self._calc_content_height()
        self._full_h = full_h
        if self._expanded and full_h > 0:
            self._lock_inner_geometry(full_h)
            self._content.setVisible(True)
            self.setFixedHeight(full_h)
            self.setVisible(True)
        else:
            self._content.setVisible(False)
            self.setFixedHeight(0)
            self.setVisible(False)
        if self._on_progress is not None:
            self._on_progress(self._progress)

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        full_h = self._calc_content_height() if (animate and not is_reduced_motion_enabled()) else 0
        if full_h <= 0:
            self.sync_static_state(expanded=expanded)
            return
        self._expanded, self._full_h = expanded, full_h
        self._anim.stop()
        start_t, end_t = self._progress, (1.0 if expanded else 0.0)
        if abs(end_t - start_t) < 1e-3:
            self.sync_static_state(expanded=expanded)
            return
        if expanded:
            base_dur = max(MOTION.panel, min(MOTION.panel + 36, int(MOTION.panel - 12 + full_h * 0.12)))
            self._anim.setEasingCurve(QEasingCurve.OutQuint)
        else:
            base_dur = max(MOTION.fast, min(MOTION.fast + 45, int(MOTION.fast + full_h * 0.10)))
            self._anim.setEasingCurve(QEasingCurve.OutQuart)
        dur = motion_duration(base_dur, ratio=abs(end_t - start_t), min_ms=60)
        if dur <= 0:
            self.sync_static_state(expanded=expanded)
            return
        # 全程保持真实 ClearType 子控件可见且几何锁死在 (0, 0, w, full_h)，由父容器原生裁切，零快照切换零闪烁
        self._lock_inner_geometry(full_h)
        self._content.setVisible(True)
        self.setVisible(True)
        self._anim.setDuration(dur)
        self._anim.setStartValue(start_t)
        self._anim.setEndValue(end_t)
        self._on_anim_step(start_t)
        self._anim.start()

    def _on_anim_step(self, value: object) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        self.setFixedHeight(max(0, int(round(self._full_h * self._progress))))
        if self._on_progress is not None:
            self._on_progress(self._progress)

    def _on_anim_finished(self) -> None:
        self.sync_static_state(expanded=self._expanded)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.width() > 0 and self._full_h > 0:
            self._lock_inner_geometry(self._full_h)


class _AccentBarMetrics:
    """兼容既有单测对 `_accent_bar.height()` 的只读查询，避免每帧触发子控件布局重排。"""

    def __init__(self, owner: "_ToolCardButton") -> None:
        self._owner = owner

    def height(self) -> int:
        return int(round(self._owner._bar_height))

    def width(self) -> int:
        return 3


class _ToolCardButton(QPushButton):
    """侧栏单项功能项：无外框套娃、悬停稳不抖动（仅松绿竖条平滑伸展与柔底点亮）。"""

    def __init__(self, tool: DockToolItem, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tool = tool
        self._hovered = self._keyboard_active = self._opened = self._loading = False
        self._bar_height = 14.0
        self.setProperty("variant", "toolItem")
        for prop in ("hovered", "active", "keyboardActive", "loading"):
            self.setProperty(prop, "false")
        self.setEnabled(tool.enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if tool.enabled else Qt.ArrowCursor))
        self.setMinimumHeight(34)
        self.setToolTip("\n".join(p for p in (f"{tool.name} {tool.badge}".strip(), tool.description) if p))

        layout = QHBoxLayout(self)
        # 左侧预留 8px 边距 + 3px 自绘品牌竖条 + SPACING.sm(8px) 间距，与原布局文字对齐完全一致
        layout.setContentsMargins(8 + 3 + SPACING.sm, 3, 8, 3)
        layout.setSpacing(SPACING.sm)

        self._accent_bar = _AccentBarMetrics(self)
        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setDuration(MOTION.fast)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_height)

        self._name_lbl = QLabel(tool.name, self)
        self._name_lbl.setProperty("toolItemName", "true")
        self._name_lbl.setWordWrap(True)
        layout.addWidget(self._name_lbl, 1)

        self._loading_lbl = _LoadingSpinnerLabel(self)
        self._loading_lbl.setVisible(False)
        layout.addWidget(self._loading_lbl, 0, Qt.AlignVCenter)

        self._open_dot = QLabel(self)
        self._open_dot.setFixedSize(6, 6)
        self._open_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._open_dot.setVisible(False)
        layout.addWidget(self._open_dot, 0, Qt.AlignVCenter)

        self._planned_badge: Optional[QLabel] = None
        if not tool.enabled and tool.badge:
            badge = QLabel(tool.badge, self)
            badge.setProperty("badge", "planned")
            layout.addWidget(badge, 0, Qt.AlignVCenter)
            self._planned_badge = badge
        self._refresh_visuals()

    def _target_bar_height(self) -> int:
        return 20 if (self._hovered or self._keyboard_active or self._opened) else 14

    def set_keyboard_active(self, active: bool) -> None:
        target = bool(active) if self.tool.enabled else False
        if self._keyboard_active == target:
            return
        self._keyboard_active = target
        self._sync_state_props()
        self._sync_keyboard_stylesheet()
        if self.tool.enabled:
            self._animate_bar(self._target_bar_height())

    def set_runtime_state(self, *, opened: bool = False, loading: bool = False) -> None:
        self._opened = bool(opened) if self.tool.enabled else False
        self._loading = bool(loading) if self.tool.enabled else False
        self._loading_lbl.setVisible(self._loading)
        self._open_dot.setVisible(self._opened and not self._loading)
        if self.tool.enabled:
            self._animate_bar(self._target_bar_height())
        self._sync_state_props()
        self._loading_lbl.update()

    def _on_bar_height(self, value: object) -> None:
        h = max(8.0, min(22.0, float(value)))
        if abs(h - self._bar_height) > 1e-3:
            self._bar_height = h
            self.update(7, 0, 5, self.height())

    def _animate_bar(self, target_h: int) -> None:
        self._bar_anim.stop()
        dur = motion_duration(MOTION.fast) if self.isVisible() else 0
        if dur > 0:
            self._bar_anim.setDuration(dur)
            self._bar_anim.setStartValue(float(self._bar_height))
            self._bar_anim.setEndValue(float(target_h))
            self._bar_anim.start()
        else:
            self._bar_height = float(target_h)
            self.update(7, 0, 5, self.height())

    def _accent_bar_color(self) -> str:
        if not self.tool.enabled:
            return COLORS.border
        return COLORS.brand_fg if (self._hovered or self._keyboard_active or self._opened) else COLORS.border_brand

    def _sync_state_props(self) -> None:
        en = self.tool.enabled
        is_active_visual = en and (self._hovered or self._keyboard_active or self._opened)
        props = {
            "hovered": "true" if (en and self._hovered) else "false",
            "active": "true" if (en and (self._keyboard_active or self._opened)) else "false",
            "keyboardActive": "true" if self._keyboard_active else "false",
            "loading": "true" if self._loading else "false",
        }
        if any(self.property(k) != v for k, v in props.items()):
            repolish(self, **props)
        name_state = "disabled" if not en else ("active" if is_active_visual else "normal")
        if self._name_lbl.property("toolState") != name_state:
            repolish(self._name_lbl, toolState=name_state)
        self.update()

    def _sync_keyboard_stylesheet(self) -> None:
        css = (
            f'QPushButton[variant="toolItem"] {{ background-color: {COLORS.bg_selected};'
            f' border: none; border-radius: {RADII.control}px; text-align: left; padding: 5px 10px; }}'
            f'QPushButton[variant="toolItem"]:hover {{ background-color: {COLORS.bg_selected}; }}'
        ) if self._keyboard_active else ""
        if self.styleSheet() != css:
            self.setStyleSheet(css)

    def _refresh_visuals(self) -> None:
        self._sync_state_props()
        self._sync_keyboard_stylesheet()
        radius = min(RADII.pill, self._open_dot.width() // 2, self._open_dot.height() // 2)
        dot_css = f"background-color: {COLORS.brand_accent}; border-radius: {radius}px; border: none;"
        if self._open_dot.styleSheet() != dot_css:
            self._open_dot.setStyleSheet(dot_css)
        self._loading_lbl.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._accent_bar_color()))
        bar_h = max(8.0, min(22.0, float(self._bar_height)))
        painter.drawRoundedRect(QRectF(8.0, (self.height() - bar_h) / 2.0, 3.0, bar_h), 1.0, 1.0)
        painter.end()

    def _set_hovered(self, hovered: bool) -> None:
        self._hovered = hovered
        self._sync_state_props()
        if self.tool.enabled:
            self._animate_bar(self._target_bar_height())

    def enterEvent(self, event) -> None:
        self._set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hovered(False)
        super().leaveEvent(event)
