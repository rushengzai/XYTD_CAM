"""工具窗顶栏、状态条、结果横幅与底栏。"""

from __future__ import annotations

from typing import Callable, Optional, Sequence, Tuple
import weakref

from PyQt5.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .export_widgets import open_in_explorer
from ..theme.liquid_theme import is_reduced_motion_enabled
from ..theme.tokens import COLORS, MOTION, RADII, SPACING
from ..theme.vector_icons import make_vector_icon
from ..theme.window_effects import CollapsibleReveal, install_refresh_spin
from ..theme.window_presentation import load_logo_pixmap


class _HeaderCard(QFrame):
    """自绘圆角裁切顶栏卡片：消除单边粗边框顶角毛刺，并内嵌 2px 忙碌态松绿流光进度条。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("headerCard", True)
        self.setProperty("headerPainted", True)
        self._busy = False
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(1150)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_step)

    def _on_step(self, value: object) -> None:
        self._phase = float(value)
        self.update(0, max(0, self.height() - 3), self.width(), 3)

    def set_busy(self, busy: bool) -> None:
        busy = bool(busy)
        if self._busy == busy:
            return
        self._busy = busy
        if busy and self.isVisible() and not is_reduced_motion_enabled():
            self._phase = 0.0
            self._anim.start()
        else:
            self._anim.stop()
            self._phase = 0.0
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._busy and not is_reduced_motion_enabled() and self._anim.state() != QVariantAnimation.Running:
            self._anim.start()

    def hideEvent(self, event) -> None:
        self._anim.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        w, h = float(self.width()), float(self.height())
        if w <= 1.0 or h <= 1.0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.card), float(RADII.card))
        painter.setClipPath(clip)

        grad = QLinearGradient(0.0, 0.0, 0.0, h)
        grad.setColorAt(0.0, QColor(COLORS.bg_header_tint))
        grad.setColorAt(1.0, QColor(COLORS.bg_surface))
        painter.fillRect(QRectF(0.0, 0.0, w, h), grad)

        # 顶部 2px 品牌识别边（严格随精密圆角裁切，无尖角毛刺）
        painter.fillRect(QRectF(0.0, 0.0, w, 2.0), QColor(COLORS.brand_primary))

        # 方案 B 1px 精密结构包边
        painter.setClipping(False)
        painter.setPen(QPen(QColor(COLORS.card_border), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), float(RADII.card), float(RADII.card))
        painter.setClipPath(clip)

        # 忙碌态 2px 松绿流光进度条（零布局占位跳动）
        if self._busy:
            bar_y = h - 2.0
            track = QColor(COLORS.brand_accent)
            track.setAlpha(48)
            painter.fillRect(QRectF(0.0, bar_y, w, 2.0), track)
            if is_reduced_motion_enabled():
                solid = QColor(COLORS.brand_accent)
                solid.setAlpha(180)
                painter.fillRect(QRectF(0.0, bar_y, w, 2.0), solid)
            else:
                seg_w = max(56.0, w * 0.28)
                x = -seg_w + (w + seg_w) * self._phase
                beam = QLinearGradient(x, 0.0, x + seg_w, 0.0)
                edge = QColor(COLORS.brand_accent)
                edge.setAlpha(0)
                core = QColor(COLORS.brand_accent)
                core.setAlpha(235)
                beam.setColorAt(0.0, edge)
                beam.setColorAt(0.5, core)
                beam.setColorAt(1.0, edge)
                painter.fillRect(QRectF(x, bar_y, seg_w, 2.0), beam)
        painter.end()


class _ElidedStatusLabel(QLabel):
    """省略显示时保留完整 text() 并自动挂接全文 Tooltip。"""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None, *, elide_mode=Qt.ElideRight) -> None:
        super().__init__(text, parent)
        self._elide_mode = elide_mode
        self._custom_tooltip: Optional[str] = None
        self._auto_tooltip = ""

    def setText(self, text: str) -> None:  # type: ignore[override]
        super().setText(text)
        self._sync_auto_tooltip()
        self.update()

    def setToolTip(self, tip: str) -> None:  # type: ignore[override]
        self._custom_tooltip = tip if tip else None
        super().setToolTip(tip)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_auto_tooltip()

    def _sync_auto_tooltip(self) -> None:
        if self._custom_tooltip is not None:
            return
        raw = self.text()
        if not raw:
            if self._auto_tooltip:
                self._auto_tooltip = ""
                super().setToolTip("")
            return
        avail = max(0, self.contentsRect().width())
        elided = QFontMetrics(self.font()).elidedText(raw, self._elide_mode, avail) if avail > 0 else raw
        target = raw if (avail > 0 and elided != raw) else ""
        if target != self._auto_tooltip:
            self._auto_tooltip = target
            super().setToolTip(target)

    def paintEvent(self, _event) -> None:
        raw = self.text()
        if not raw:
            return
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = QFontMetrics(self.font()).elidedText(raw, self._elide_mode, max(0, rect.width()))
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, int(self.alignment()) | Qt.AlignVCenter | Qt.TextSingleLine, elided)
        painter.end()


class _ContentHeight(QObject):
    """随内容显隐及换行调整窗体高度下限，不覆盖用户拉大的尺寸。"""

    def __init__(self, window: QWidget, *, minimum_only: bool = False) -> None:
        super().__init__(window)
        self._floor = window.minimumHeight()
        self._minimum_only = minimum_only
        self._watched_reveals: "weakref.WeakSet[CollapsibleReveal]" = weakref.WeakSet()
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.timeout.connect(self._run_scheduled_sync)
        window.installEventFilter(self)

    def _watch_running(self, window: QWidget) -> bool:
        running = CollapsibleReveal.running_in(window)
        if not running:
            return False
        for reveal in running:
            if reveal not in self._watched_reveals:
                self._watched_reveals.add(reveal)
                reveal._anim.finished.connect(self._on_reveal_finished)
        return True

    def _on_reveal_finished(self) -> None:
        window = self.parent()
        if not isinstance(window, QWidget):
            return
        try:
            if not CollapsibleReveal.running_in(window) and not self._sync_timer.isActive():
                self._sync_timer.start(0)
        except RuntimeError:
            pass

    def _run_scheduled_sync(self) -> None:
        window = self.parent()
        if not isinstance(window, QWidget):
            return
        try:
            if not self._watch_running(window):
                self.sync(window)
        except RuntimeError:
            pass

    def sync(self, window: QWidget) -> None:
        layout = window.layout()
        if layout is None:
            return
        if getattr(window, "_compact_body", None) is not None:
            # 矮屏正文已有独立滚动区，展开结果和提示时只需减少正文可用高度。
            return
        self._watch_running(window)
        required = max(self._floor, layout.minimumSize().height())
        if not self._minimum_only:
            height = layout.totalHeightForWidth(window.width())
            required = max(required, height if height >= 0 else layout.sizeHint().height())
        for reveal in window.findChildren(CollapsibleReveal):
            if not reveal.isVisible():
                continue
            cur_h = reveal.height()
            if reveal.is_revealed():
                target_h = max(cur_h, reveal._full_h)
                required += max(0, target_h - cur_h)
            else:
                parent_layout = reveal.parentWidget().layout() if reveal.parentWidget() is not None else None
                spacing = max(0, parent_layout.spacing()) if parent_layout is not None else 0
                required = max(self._floor, required - cur_h - spacing)
        if required != window.minimumHeight():
            window.setMinimumHeight(required)

    def eventFilter(self, window, event) -> bool:
        if event.type() == QEvent.LayoutRequest or (
            event.type() == QEvent.Resize and event.size().width() != event.oldSize().width()
        ):
            if self._watch_running(window):
                return False
            if not self._sync_timer.isActive():
                self._sync_timer.start(0)
        return False


class _DialogLayout:
    def _fit_dynamic_content(self, *sections: QWidget) -> None:
        # 有独立滚动区时仅为指定区块保留换行高度，其余空间交给滚动区。
        self._content_height = _ContentHeight(self, minimum_only=bool(sections))
        self._section_heights = [_ContentHeight(section) for section in sections]

    def _sync_content_height(self) -> None:
        for helper in getattr(self, "_section_heights", ()):
            if isinstance(helper, _ContentHeight) and isinstance(helper.parent(), QWidget):
                helper.sync(helper.parent())
        content_height = getattr(self, "_content_height", None)
        if isinstance(content_height, _ContentHeight):
            content_height.sync(self)

    def _build_header_card(
        self,
        title: str,
        subtitle: str,
        job: str,
        *,
        step: str = "",
        steps: Sequence[str] = (),
        on_step_changed: Optional[Callable[[str], None]] = None,
        on_refresh: Optional[Callable[[], None]] = None,
        stacked_context: bool = False,
    ) -> Tuple[QFrame, Optional[QComboBox]]:
        card = _HeaderCard(self)
        self._header_card = card
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if stacked_context:
            rows = QVBoxLayout(card)
            rows.setContentsMargins(SPACING.md, 6, SPACING.md, 6)
            rows.setSpacing(SPACING.xs)
            heading = QHBoxLayout()
            layout = QHBoxLayout()
            rows.addLayout(heading)
            rows.addLayout(layout)
        else:
            heading = layout = QHBoxLayout(card)
            layout.setContentsMargins(SPACING.md, 7, SPACING.md, 7)
        heading.setSpacing(SPACING.sm)
        layout.setSpacing(SPACING.sm)

        self._add_header_title(card, heading, title, subtitle, stacked_context)

        job_text = f"JOB: {job.upper()}"
        if stacked_context:
            job_badge = _ElidedStatusLabel(job_text, card, elide_mode=Qt.ElideMiddle)
            job_badge.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            job_badge.setAlignment(Qt.AlignCenter)
        else:
            job_badge = QLabel(job_text, card)
        job_badge.setProperty("badge", "brand")
        self._header_job_badge = job_badge
        layout.addWidget(job_badge, 3 if stacked_context else 0, Qt.AlignVCenter)

        step_combo: Optional[QComboBox] = None
        if steps or on_step_changed is not None:
            step_lbl = QLabel("STEP:", card)
            step_lbl.setProperty("role", "secondary")
            layout.addWidget(step_lbl, 0, Qt.AlignVCenter)

            step_combo = QComboBox(card)
            items = list(steps) or ([step] if step else [])
            if step and step not in items:
                items.insert(0, step)
            step_combo.addItems(items)
            if step in items:
                step_combo.setCurrentText(step)
            step_combo.setMinimumWidth(92)
            if stacked_context:
                step_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            if on_step_changed is not None:
                step_combo.currentTextChanged.connect(on_step_changed)
            layout.addWidget(step_combo, 2 if stacked_context else 0, Qt.AlignVCenter)
        elif step:
            step_badge = QLabel(f"STEP: {step.upper()}", card)
            step_badge.setProperty("badge", "brand")
            layout.addWidget(step_badge, 0, Qt.AlignVCenter)

        if on_refresh is not None:
            self.btn_refresh = QPushButton("刷新", card)
            self.btn_refresh.setProperty("variant", "pin")
            self.btn_refresh.setIcon(
                make_vector_icon("refresh", size=13, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
            )
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setAutoDefault(False)
            self.btn_refresh.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_refresh.setToolTip("从 Genesis 重新读取最新工单、图层与选区状态")
            self.btn_refresh.clicked.connect(on_refresh)
            install_refresh_spin(self.btn_refresh, icon_name="refresh", size=13)
            heading.addWidget(self.btn_refresh, 0, Qt.AlignVCenter)

        return card, step_combo

    def _add_header_title(
        self, card: QFrame, heading: QHBoxLayout, title: str, subtitle: str, stacked_context: bool,
    ) -> None:
        pix = load_logo_pixmap(24)
        if pix is not None:
            logo = QLabel(card)
            logo.setPixmap(pix)
            heading.addWidget(logo)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title_lbl = QLabel(title, card)
        title_lbl.setProperty("role", "pageTitle")
        if stacked_context:
            sub_lbl = _ElidedStatusLabel(subtitle, card, elide_mode=Qt.ElideMiddle)
            sub_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        else:
            sub_lbl = QLabel(subtitle, card)
        sub_lbl.setProperty("role", "muted")
        sub_lbl.setVisible(bool(subtitle.strip()))
        self._header_subtitle_label = sub_lbl
        col.addWidget(title_lbl)
        col.addWidget(sub_lbl)
        if stacked_context:
            heading.addLayout(col, 1)
        else:
            heading.addLayout(col)
            heading.addStretch(1)

    def update_header_job(self, job: str) -> None:
        if self._header_job_badge is not None and job:
            self._header_job_badge.setText(f"JOB: {job.upper()}")

    @staticmethod
    def sync_step_combo(
        step_combo: Optional[QComboBox],
        steps: Sequence[str],
        target_step: str,
    ) -> None:
        """静默刷新顶栏 STEP 下拉列表并定位目标 Step，不触发切换回调。"""
        if step_combo is None:
            return
        items = [name for name in steps if name] or ([target_step] if target_step else [])
        if target_step and target_step not in items:
            items.insert(0, target_step)
        step_combo.blockSignals(True)
        try:
            step_combo.clear()
            step_combo.addItems(items)
            if target_step in items:
                step_combo.setCurrentText(target_step)
        finally:
            step_combo.blockSignals(False)

    def _build_result_banner(self) -> CollapsibleReveal:
        self.result_card = QFrame(self)
        self.result_card.setProperty("resultBanner", True)
        self.result_card.setVisible(False)
        self.result_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        row = QHBoxLayout(self.result_card)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.result_text = QLabel("", self.result_card)
        self.result_text.setWordWrap(True)
        row.addWidget(self.result_text, 1)

        self.btn_open_result = QPushButton("打开目录", self.result_card)
        self.btn_open_result.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_open_result.clicked.connect(lambda: open_in_explorer(self._last_result_path))
        row.addWidget(self.btn_open_result)

        self._result_reveal = CollapsibleReveal(
            self.result_card,
            self,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        # 避免父容器无选择器内联样式级联覆盖 result_card 的应用级 QSS 成功底色
        return self._result_reveal

    def show_result_banner(self, text: str, open_path: str) -> None:
        self._last_result_path = open_path
        if hasattr(self, "result_card"):
            # 若调用方此前锁定过 result_card 固定高度（如定高紧凑窗），重显前先释放以重新量算换行高度
            if self.result_card.minimumHeight() > 0 and self.result_card.minimumHeight() == self.result_card.maximumHeight():
                self.result_card.setMinimumHeight(0)
                self.result_card.setMaximumHeight(16777215)
        self.result_text.setText(text)
        reveal = getattr(self, "_result_reveal", None)
        if isinstance(reveal, CollapsibleReveal):
            if reveal.is_revealed():
                reveal.sync_height()
            else:
                reveal.set_revealed(True)
        elif hasattr(self, "result_card"):
            self.result_card.setVisible(True)
        self._sync_content_height()

    def hide_result_banner(self) -> None:
        reveal = getattr(self, "_result_reveal", None)
        if isinstance(reveal, CollapsibleReveal):
            externally_pinned = (
                hasattr(self, "result_card")
                and self.result_card.minimumHeight() > 0
                and self.result_card.minimumHeight() == self.result_card.maximumHeight()
            )
            if externally_pinned:
                self.result_card.setMinimumHeight(0)
                self.result_card.setMaximumHeight(16777215)
                reveal.set_revealed(False, animate=False)
            else:
                reveal.set_revealed(False)
        elif hasattr(self, "result_card"):
            self.result_card.setVisible(False)
        self._sync_content_height()


    def _build_footer(
        self,
        ok_text: str,
        *,
        cancel_text: str = "关闭",
        on_ok: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        show_ok: bool = True,
    ) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_cancel = QPushButton(cancel_text, self)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(on_cancel if on_cancel is not None else self._on_cancel)
        footer.addWidget(self.btn_cancel)

        self.btn_ok: Optional[QPushButton] = None
        if show_ok:
            self.btn_ok = QPushButton(ok_text, self)
            self.btn_ok.setProperty("variant", "primary")
            self.btn_ok.setAutoDefault(False)
            self.btn_ok.setDefault(False)
            self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
            if on_ok is not None:
                self.btn_ok.clicked.connect(on_ok)
            footer.addWidget(self.btn_ok)
        return footer
