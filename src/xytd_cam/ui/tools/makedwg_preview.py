"""单体图排版参数、预览弹窗及等比画布。"""

from __future__ import annotations

from typing import Callable, Optional

from PyQt5.QtCore import QLineF, QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from xytd_cam.modules.makedwg.layout import load_makedwg_frame_config
from ..widgets.base_dialog import BaseToolDialog
from .makedwg_rules_dialog import table_theme
from xytd_cam.contracts import MakeDwgLayoutPreview, MakeDwgRequest
from ..theme.tokens import COLORS, FONTS, RADII, SPACING, module_version
from ..widgets.window_utils import ensure_qt_app

from .makedwg_controls import _UnitEditor
from .makedwg_preview_params import (
    _layout_summary_details, _layout_summary_title, _LayoutOptions, _MakedwgPreviewParams,
)

__all__ = [
    "MakeDwgLayoutPreviewDialog", "_LayoutOptions",
]


def _outline_point(preview, cell, x, y):
    if cell.mirrored:
        if preview.mirror_mode == "y_mirror":
            y = 1 - y
        else:
            x = 1 - x
    for _ in range(preview.rotation_deg // 90):
        x, y = 1 - y, x
    return QPointF(x, y)


class _LayoutPreviewCanvas(QWidget):
    """排板预览画布：按毫米坐标等比绘制每个单体图单元与外形参考框，支持滚轮缩放与拖拽平移。"""

    _ZOOM_MIN = 1.0
    _ZOOM_MAX = 8.0
    _ZOOM_STEP = 1.15

    def __init__(
        self,
        preview: Optional[MakeDwgLayoutPreview] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._preview = preview
        self._message = "" if preview is not None else "正在计算排板预览…"
        self._outline_size = None
        self._outline_lines = {}
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._drag_pos: Optional[QPointF] = None
        self.setMinimumSize(360, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setToolTip("滚轮缩放预览，放大后可拖拽平移，双击恢复适应视图")

    @property
    def zoom_factor(self) -> float:
        return self._zoom

    def reset_zoom(self) -> None:
        if self._zoom == 1.0 and self._pan.isNull():
            return
        self._zoom = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._drag_pos = None
        self.unsetCursor()
        self.update()

    def set_preview(self, preview: MakeDwgLayoutPreview) -> None:
        self._preview = preview
        self._message = ""
        self._outline_lines.clear()
        self.update()

    def _base_transform(self, preview: MakeDwgLayoutPreview, w: float, h: float):
        pad = SPACING.lg
        avail_w = max(1.0, w - pad * 2.0)
        avail_h = max(1.0, h - pad * 2.0)
        xs = [cell.x for cell in preview.cells] + [cell.x + cell.width for cell in preview.cells]
        ys = [cell.y for cell in preview.cells] + [cell.y + cell.height for cell in preview.cells]
        if preview.labels:
            xs.extend((0, preview.width))
            ys.append(0)
        if preview.frame_applied:
            for x1, y1, x2, y2 in preview.frame_segments:
                xs.extend((x1, x2))
                ys.extend((y1, y2))
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_w = max(1e-6, max_x - min_x)
        span_h = max(1e-6, max_y - min_y)
        base_scale = min(avail_w / span_w, avail_h / span_h)
        base_x = (w - span_w * base_scale) / 2.0 - min_x * base_scale
        base_y = (h - span_h * base_scale) / 2.0 - min_y * base_scale
        return base_scale, base_x, base_y

    def wheelEvent(self, event) -> None:
        preview = self._preview
        delta = event.angleDelta().y()
        if not delta or preview is None or not preview.cells or preview.width <= 0 or preview.height <= 0:
            super().wheelEvent(event)
            return
        factor = self._ZOOM_STEP if delta > 0 else (1.0 / self._ZOOM_STEP)
        new_zoom = max(self._ZOOM_MIN, min(self._ZOOM_MAX, self._zoom * factor))
        if new_zoom <= 1.02:
            self.reset_zoom()
            event.accept()
            return
        w, h = float(self.width()), float(self.height())
        base_scale, base_x, base_y = self._base_transform(preview, w, h)
        old_scale = base_scale * self._zoom
        new_scale = base_scale * new_zoom
        pos = event.posF()
        model_x = (pos.x() - (base_x + self._pan.x())) / old_scale
        model_y = (pos.y() - (base_y + self._pan.y())) / old_scale
        self._zoom = new_zoom
        self._pan = QPointF(pos.x() - model_x * new_scale - base_x, pos.y() - model_y * new_scale - base_y)
        if self._drag_pos is None:
            self.setCursor(Qt.OpenHandCursor)
        self.update()
        event.accept()

    def mousePressEvent(self, event) -> None:
        if self._zoom > 1.0 and event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._drag_pos = event.localPos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None:
            pos = event.localPos()
            self._pan += pos - self._drag_pos
            self._drag_pos = pos
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_pos is not None:
            self._drag_pos = None
            if self._zoom > 1.0:
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._zoom > 1.0:
            self.reset_zoom()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _draw_zoom_badge(self, painter: QPainter, card: QRectF) -> None:
        text = f"{int(round(self._zoom * 100))}% · 双击复位"
        font = QFont(FONTS.ui)
        font.setPixelSize(FONTS.small_size)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        bw = metrics.horizontalAdvance(text) + SPACING.md
        bh = metrics.height() + SPACING.xs * 2
        rect = QRectF(card.right() - bw - SPACING.sm, card.top() + SPACING.sm, bw, bh)
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.0))
        painter.setBrush(QColor(COLORS.bg_subtle))
        painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(rect, Qt.AlignCenter, text)

    def _draw_outline(self, painter, cell, inner):
        # 同一预览内只有正反两种方向。缓存局部坐标，平移由画笔完成，
        # 避免每个单元各存一份轮廓。只保留当前尺寸，主题颜色每次重绘时读取。
        size = inner.size()
        if size != self._outline_size:
            self._outline_lines.clear()
            self._outline_size = size
        if cell.mirrored not in self._outline_lines:
            def point(x, y):
                p = _outline_point(self._preview, cell, x, y)
                return QPointF(p.x() * size.width(), p.y() * size.height())

            self._outline_lines[cell.mirrored] = [
                QLineF(point(x1, y1), point(x2, y2))
                for x1, y1, x2, y2 in self._preview.outline_segments
            ]
        painter.save()
        painter.translate(inner.topLeft())
        painter.drawLines(self._outline_lines[cell.mirrored])
        painter.restore()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        card = QRectF(0.75, 0.75, max(1.0, w - 1.5), max(1.0, h - 1.5))
        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawRoundedRect(card, float(RADII.card), float(RADII.card))
        preview = self._preview
        if preview is None or not preview.cells or preview.width <= 0 or preview.height <= 0:
            painter.setPen(QColor(COLORS.text_muted))
            painter.drawText(
                card.adjusted(SPACING.lg, SPACING.lg, -SPACING.lg, -SPACING.lg),
                Qt.AlignCenter | Qt.TextWordWrap,
                self._message or "没有可预览的图层",
            )
            painter.end()
            return
        pad = SPACING.lg
        base_scale, base_x, base_y = self._base_transform(preview, w, h)
        scale = base_scale * self._zoom
        origin_x = base_x + self._pan.x()
        origin_y = base_y + self._pan.y()
        zoomed = self._zoom > 1.0 or not self._pan.isNull()
        if zoomed:
            painter.save()
            clip = QPainterPath()
            clip.addRoundedRect(card.adjusted(0.75, 0.75, -0.75, -0.75), float(RADII.card), float(RADII.card))
            painter.setClipPath(clip)
        if preview.frame_applied and preview.frame_segments:
            painter.setPen(QPen(QColor(COLORS.text_secondary), 1.0))
            painter.setBrush(Qt.NoBrush)
            for x1, y1, x2, y2 in preview.frame_segments:
                painter.drawLine(
                    QPointF(origin_x + x1 * scale, origin_y + y1 * scale),
                    QPointF(origin_x + x2 * scale, origin_y + y2 * scale),
                )
        font = QFont(FONTS.ui)
        if preview.bom_text:
            painter.setPen(QColor(COLORS.text_primary))
            font.setPixelSize(FONTS.body_size)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            for x, y, width, height, text in preview.bom_text:
                rect = QRectF(origin_x + x * scale, origin_y + y * scale, width * scale, height * scale)
                factor = min(rect.width() * .94 / max(1, metrics.horizontalAdvance(text)),
                             rect.height() * .85 / max(1, metrics.height()))
                painter.save()
                painter.translate(rect.center())
                painter.scale(factor, factor)
                painter.drawText(QPointF(-metrics.horizontalAdvance(text) / 2,
                                         (metrics.ascent() - metrics.descent()) / 2), text)
                painter.restore()
        font.setPixelSize(FONTS.small_size)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        # 小比例预览放大标注，但约束在本列与上一行之间。实际 DXF 仍按毫米字高。
        previous_bottom = 0.0
        row_top = None
        row_bottom = 0.0
        for label, cell in zip(preview.labels, preview.cells):
            if row_top != cell.y:
                previous_bottom, row_top = row_bottom, cell.y
            row_bottom = max(row_bottom, cell.y + cell.height)
            available = (cell.y - previous_bottom) * scale if previous_bottom else cell.y * scale + pad
            natural = label.box_height * scale
            target = min(available, max(natural, metrics.height()))
            factor = min(label.width * scale / max(1, metrics.horizontalAdvance(label.text)),
                         target / metrics.height())
            center_y = min(origin_y + label.y * scale, origin_y + cell.y * scale - target / 2)
            painter.save()
            painter.setPen(QColor(COLORS.text_primary))
            painter.translate(origin_x + label.x * scale, center_y)
            painter.scale(factor, factor)
            painter.drawText(QPointF(-metrics.horizontalAdvance(label.text) / 2,
                                     (metrics.ascent() - metrics.descent()) / 2), label.text)
            painter.restore()
        for cell in preview.cells:
            rect = QRectF(
                origin_x + cell.x * scale,
                origin_y + cell.y * scale,
                max(2.0, cell.width * scale),
                max(2.0, cell.height * scale),
            )
            painter.setPen(QPen(QColor(COLORS.border_brand), 1.2))
            painter.setBrush(QColor(COLORS.bg_selected if cell.mirrored else COLORS.bg_hover))
            painter.drawRoundedRect(rect, RADII.badge, RADII.badge)
            if preview.outline_width and preview.outline_height:
                painter.setPen(QPen(QColor(COLORS.brand_fg), 1.0, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                inner = QRectF(rect.x() + cell.outline_x * scale, rect.y() + cell.outline_y * scale,
                               preview.outline_width * scale, preview.outline_height * scale)
                if preview.outline_segments:
                    self._draw_outline(painter, cell, inner)
                else:
                    painter.drawRect(inner)
            if rect.width() >= 26.0 and rect.height() >= 16.0:
                label_rect = rect.adjusted(SPACING.xs, 0, -SPACING.xs, 0)
                label = metrics.elidedText(cell.name, Qt.ElideRight, max(1, int(label_rect.width())))
                painter.setPen(QColor(COLORS.text_primary))
                painter.drawText(label_rect, Qt.AlignCenter, label)
        if zoomed:
            painter.restore()
            self._draw_zoom_badge(painter, card)
        painter.end()


class MakeDwgLayoutPreviewDialog(_MakedwgPreviewParams, BaseToolDialog):
    """排版预览弹窗，回车更新示意，确认后才回填参数。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        preview: MakeDwgLayoutPreview,
        request: MakeDwgRequest,
        preview_fn: Callable[[MakeDwgRequest], MakeDwgLayoutPreview],
    ) -> None:
        self._app = ensure_qt_app()
        self._variant = getattr(request, "frame_variant", "dwg")
        tool_id = "makedwg_smt" if self._variant == "smt" else "makedwg"
        super().__init__("排版预览", parent, version=module_version(tool_id))
        self._base_request = request
        self.preview_request = request
        self._preview_fn = preview_fn
        self._preview_busy = False
        self._frame_ratio_enabled = bool(
            request.add_frame
            and (request.frame_config or load_makedwg_frame_config()).enabled
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        self.summary_label = QLabel(
            _layout_summary_title(preview, request.job, request.step, variant=self._variant), self,
        )
        self.summary_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.summary_label.setToolTip(self.summary_label.text())
        root.addWidget(self.summary_label)
        self.canvas = _LayoutPreviewCanvas(preview, self)
        self.editor = None
        if request.rules is not None and self._variant == "dwg":
            body = QHBoxLayout()
            body.addWidget(self.canvas, 3)
            self.editor = _UnitEditor(self, preview, request)
            body.addWidget(self.editor, 2)
            root.addLayout(body, 1)
        else:
            root.addWidget(self.canvas, 1)

        self.details_label = QLabel(_layout_summary_details(preview, request), self)
        self.details_label.setProperty("role", "secondary")
        self.details_label.setWordWrap(True)
        root.addWidget(self.details_label)

        root.addWidget(self._build_params_card(request))

        footer = self._build_footer(
            "应用并关闭", cancel_text="取消", on_ok=self._on_apply, on_cancel=self.reject,
        )
        root.addLayout(footer)

        self.btn_ok.setDefault(False)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._refresh_preview)
        self._spins = (self.col_gap_spin, self.row_gap_spin, self.max_cols_spin, self.fill_ratio_spin)
        if self.editor:
            self._spins += (self.editor.height_spin, self.editor.gap_spin)
            self.restore_rules = restore = QPushButton("恢复图层规则", self)
            restore.setAutoDefault(False)
            restore.clicked.connect(self._reset_units)
            footer.insertWidget(0, restore)
        for widget in self._spins:
            widget.setKeyboardTracking(False)
            widget.lineEdit().textEdited.connect(self._preview_timer.stop)
            widget.valueChanged.connect(self._on_param_changed)
            widget.editingFinished.connect(self._on_param_changed)
        self.rotation_combo.currentIndexChanged.connect(self._on_param_changed)
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self.reject)
        if self.editor:
            self.canvas.setMinimumSize(SPACING.lg * 12, SPACING.lg * 9)
            self.finalize_window(1120, 720, min_w=680, min_h=560)
        else:
            self.finalize_window(860, 700, min_w=680, min_h=560)

    def on_theme_changed(self, theme):
        if self.editor:
            table_theme(self.editor.tree)
            for i in range(self.editor.tree.topLevelItemCount()):
                item = self.editor.tree.topLevelItem(i)
                if item.toolTip(0).startswith("未配置规则"):
                    item.setForeground(0, QColor(COLORS.status_warn_fg))
        self.canvas.update()

    def _reset_units(self):
        self.editor.edits.clear()
        self._on_param_changed()

    def _set_preview_busy(self, busy: bool) -> None:
        self._preview_busy = busy
        self.set_busy_controls(
            busy,
            self.col_gap_spin, self.row_gap_spin, self.max_cols_spin, self.rotation_combo,
            self.clip_toggle, self.mirror, self.bom_placement, self.reset_btn, self.btn_ok, self.btn_cancel,
        )
        self.fill_ratio_spin.setEnabled(not busy and self._frame_ratio_enabled)
        if self.editor:
            self.editor.setEnabled(not busy)
            self.restore_rules.setEnabled(not busy)
        if busy:
            self.status_label.setText("正在重新计算排板预览…")

    def _on_param_changed(self, *_args) -> None:
        if self._preview_busy or self._pending_tasks > 0 or self._closed:
            return
        # 合并连续微调和「恢复自动排版」触发的多次变更。
        if self._build_request() != self.preview_request:
            self._preview_timer.start()
        else:
            self._preview_timer.stop()
            self.status_label.clear()

    def keyPressEvent(self, event) -> None:
        # 微调框已提交输入，普通回车只更新预览，不交给 QDialog 触发默认按钮。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            event.accept()
            self._refresh_preview()
            return
        super().keyPressEvent(event)

    def _refresh_preview(self, *, close_after: bool = False) -> None:
        if self._preview_busy or self._pending_tasks > 0 or self._closed:
            return
        focus = self.focusWidget()
        if focus in self._spins:
            focus.interpretText()
        self._preview_timer.stop()
        if self.editor and isinstance(focus, QLineEdit) and self.editor.tree.isAncestorOf(focus):
            focus.clearFocus()
            focus = None
        request = self._build_request()
        if request == self.preview_request:
            if close_after:
                self.accept()
            return
        self._set_preview_busy(True)

        def _restore_controls() -> None:
            self._set_preview_busy(False)
            if focus in self._spins:
                focus.setFocus()

        def _on_ok(result: MakeDwgLayoutPreview) -> None:
            _restore_controls()
            if not result.ok:
                self.status_label.setText(result.message or "排版预览失败")
                return
            self.preview_request = request
            self.canvas.set_preview(result)
            if self.editor:
                self.editor.load(result)
            self.summary_label.setText(
                _layout_summary_title(result, request.job, request.step, variant=self._variant)
            )
            self.summary_label.setToolTip(self.summary_label.text())
            self.details_label.setText(_layout_summary_details(result, request))
            self.status_label.setText("预览已更新")
            if close_after:
                self.accept()

        def _on_err(exc: Exception) -> None:
            _restore_controls()
            self.status_label.setText(f"排版预览失败：{exc}")

        self.run_async(
            lambda: self._preview_fn(request), on_success=_on_ok, on_error=_on_err,
        )

    def _on_apply(self) -> None:
        self._refresh_preview(close_after=True)
