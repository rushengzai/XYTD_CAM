"""单体图排版参数、预览弹窗及等比画布。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Callable, Optional

from PyQt5.QtCore import QLineF, QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QSpinBox, QVBoxLayout, QWidget,
)

from xytd_cam.core.makedwg_frame import (
    FILL_RATIO_MAX, FILL_RATIO_MIN, LAYOUT_COLS_MAX, LAYOUT_GAP_MAX_MM, load_makedwg_frame_config,
)

from .base_dialog import BaseToolDialog, SegmentedControl, ToggleOptionRow
from .contracts import MakeDwgLayoutPreview, MakeDwgRequest
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app


@dataclass(frozen=True)
class _LayoutOptions:
    col_gap_mm: float = 0.0
    row_gap_mm: float = 0.0
    max_cols: int = 0
    rotation_deg: int = -1
    clip_outside: bool = True
    mirror_mode: str = "mirror"


def _layout_field_box(parent: QWidget, label_text: str, field: QWidget, tooltip: str) -> QWidget:
    box = QWidget(parent)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACING.xs)
    label = QLabel(label_text, box)
    label.setProperty("role", "secondary")
    label.setToolTip(tooltip)
    field.setToolTip(tooltip)
    layout.addWidget(label)
    layout.addWidget(field)
    return box


_ROTATION_CHOICES = (
    ("自动", -1),
    ("0°", 0),
    ("90°", 90),
    ("180°", 180),
    ("270°", 270),
)


def _layout_summary_title(preview: MakeDwgLayoutPreview, job: str, step: str, *, variant: str = "dwg") -> str:
    unit = "组" if variant == "smt" else "层"
    return (
        f"共 {len(preview.cells)} {unit} · {preview.columns} 列 × {preview.rows} 行"
        f" · 旋转 {preview.rotation_deg}° · {job.upper()} / {step}"
    )


def _layout_summary_details(preview):
    text = f"预计排版 {preview.width:g} × {preview.height:g} mm"
    if preview.frame_applied:
        text += f"  ·  图框 {preview.frame_outer_width:.1f} × {preview.frame_outer_height:.1f} mm"
    return text + "\n" + preview.message


def _outline_point(preview, cell, x, y):
    if cell.mirrored:
        if preview.mirror_mode == "y_mirror":
            x = 1 - x
        else:
            y = 1 - y
    for _ in range(preview.rotation_deg // 90):
        x, y = y, 1 - x
    return QPointF(x, y)


class _LayoutPreviewCanvas(QWidget):
    """排板预览画布：按毫米坐标等比绘制每个单体图单元与外形参考框。"""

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
        self.setMinimumSize(360, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_preview(self, preview: MakeDwgLayoutPreview) -> None:
        self._preview = preview
        self._message = ""
        self._outline_lines.clear()
        self.update()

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
        avail_w = max(1.0, w - pad * 2.0)
        avail_h = max(1.0, h - pad * 2.0)
        xs = [cell.x for cell in preview.cells] + [cell.x + cell.width for cell in preview.cells]
        ys = [cell.y for cell in preview.cells] + [cell.y + cell.height for cell in preview.cells]
        if preview.frame_applied:
            for x1, y1, x2, y2 in preview.frame_segments:
                xs.extend((x1, x2))
                ys.extend((y1, y2))
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_w = max(1e-6, max_x - min_x)
        span_h = max(1e-6, max_y - min_y)
        scale = min(avail_w / span_w, avail_h / span_h)
        origin_x = (w - span_w * scale) / 2.0 - min_x * scale
        origin_y = (h - span_h * scale) / 2.0 - min_y * scale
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
        painter.end()


class MakeDwgLayoutPreviewDialog(BaseToolDialog):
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
        root.addWidget(self.canvas, 1)

        self.details_label = QLabel(_layout_summary_details(preview), self)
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
        for widget in self._spins:
            widget.setKeyboardTracking(False)
            widget.lineEdit().textEdited.connect(self._preview_timer.stop)
            widget.valueChanged.connect(self._on_param_changed)
            widget.editingFinished.connect(self._on_param_changed)
        self.rotation_combo.currentIndexChanged.connect(self._on_param_changed)
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self.reject)
        self.finalize_window(860, 700, min_w=680, min_h=560)

    def _build_params_card(self, request: MakeDwgRequest) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(SPACING.xs)

        head = QHBoxLayout()
        self.clip_toggle = ToggleOptionRow(
            "裁剪外形以外图元", checked=request.clip_outside, parent=card,
            tooltip="仅裁剪临时副本。如需保留板外补强或定位标记，请关闭。",
            on_change=self._on_param_changed,
        )
        self.mirror = SegmentedControl((("原方向", "mirror"), ("左右翻转", "y_mirror")), card)
        self.mirror.setToolTip("底层先镜像再旋转。原方向使用 mirror，左右翻转使用 y_mirror。")
        self.mirror.setCurrentIndex(int(request.mirror_mode == "y_mirror"), animate=False)
        self.mirror.changed.connect(self._on_param_changed)
        head.addWidget(self.clip_toggle, 1)
        head.addWidget(QLabel("底层镜像", card))
        head.addWidget(self.mirror)
        outer.addLayout(head)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.sm)

        self.col_gap_spin = QDoubleSpinBox(card)
        self.col_gap_spin.setDecimals(1)
        self.col_gap_spin.setRange(0.0, LAYOUT_GAP_MAX_MM)
        self.col_gap_spin.setSingleStep(1.0)
        self.col_gap_spin.setSuffix(" mm")
        self.col_gap_spin.setSpecialValueText("自动")
        self.col_gap_spin.setValue(max(0.0, float(request.col_gap_mm)))

        self.row_gap_spin = QDoubleSpinBox(card)
        self.row_gap_spin.setDecimals(1)
        self.row_gap_spin.setRange(0.0, LAYOUT_GAP_MAX_MM)
        self.row_gap_spin.setSingleStep(1.0)
        self.row_gap_spin.setSuffix(" mm")
        self.row_gap_spin.setSpecialValueText("自动")
        self.row_gap_spin.setValue(max(0.0, float(request.row_gap_mm)))

        self.max_cols_spin = QSpinBox(card)
        self.max_cols_spin.setRange(0, LAYOUT_COLS_MAX)
        self.max_cols_spin.setSpecialValueText("自动")
        self.max_cols_spin.setValue(max(0, int(request.max_cols)))

        self.rotation_combo = QComboBox(card)
        for label, angle in _ROTATION_CHOICES:
            self.rotation_combo.addItem(label, angle)
        rotation_index = self.rotation_combo.findData(int(request.rotation_deg))
        self.rotation_combo.setCurrentIndex(rotation_index if rotation_index >= 0 else 0)

        row.addWidget(_layout_field_box(
            card, "列间距", self.col_gap_spin, "相邻两列之间的水平间距（mm）；自动 = 按板宽与列数自适应",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "行间距", self.row_gap_spin, "相邻两行之间的垂直间距（mm）；自动 = 按板高与行数自适应",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "列数", self.max_cols_spin, "每行最多排列的列数；自动 = 从 1 到总层数中择优",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "旋转角度", self.rotation_combo, "单体图整体旋转角度；自动 = 外形高大于宽时旋转 90°，否则不旋转",
        ), 1)
        self.fill_ratio_spin = QDoubleSpinBox(card)
        self.fill_ratio_spin.setDecimals(2)
        self.fill_ratio_spin.setRange(FILL_RATIO_MIN, FILL_RATIO_MAX)
        self.fill_ratio_spin.setSingleStep(0.01)
        base_config = request.frame_config or load_makedwg_frame_config()
        self.fill_ratio_spin.setValue(float(base_config.max_fill_ratio))
        ratio_tip = "标准图框填充率，默认 0.86；数值越大图框越贴近图形、留白越少，可调范围 0.30~1.00"
        if not self._frame_ratio_enabled:
            ratio_tip += "；未勾选「添加标准图框」或图框已关闭，暂不生效"
        self.fill_ratio_spin.setEnabled(self._frame_ratio_enabled)
        row.addWidget(_layout_field_box(card, "图框填充率", self.fill_ratio_spin, ratio_tip), 1)
        outer.addLayout(row)
        tools = QHBoxLayout()
        legend = QLabel("加深底色表示底层，虚线表示外形参考", card)
        legend.setProperty("role", "muted")
        tools.addWidget(legend, 1)
        self.reset_btn = QPushButton("恢复自动排版", card)
        self.reset_btn.setToolTip("仅重置行列间距、列数和旋转角度")
        self.reset_btn.clicked.connect(self._reset_layout)
        self.reset_btn.setProperty("variant", "ghost")
        self.reset_btn.setAutoDefault(False)
        self.reset_btn.setCursor(QCursor(Qt.PointingHandCursor))
        tools.addWidget(self.reset_btn)
        outer.addLayout(tools)
        return card

    def _reset_layout(self):
        for spin in (self.col_gap_spin, self.row_gap_spin, self.max_cols_spin):
            spin.setValue(0)
        self.rotation_combo.setCurrentIndex(0)

    def layout_options(self):
        return _LayoutOptions(self.col_gap_spin.value(), self.row_gap_spin.value(), self.max_cols_spin.value(),
                              self.rotation_combo.currentData(), self.clip_toggle.is_checked(), self.mirror.currentData())

    def _build_request(self):
        request = replace(self._base_request, **asdict(self.layout_options()))
        if self._frame_ratio_enabled:
            config = request.frame_config or load_makedwg_frame_config()
            request = replace(request, frame_config=replace(config, max_fill_ratio=self.fill_ratio_spin.value()))
        return request

    def _set_preview_busy(self, busy: bool) -> None:
        self._preview_busy = busy
        self.set_busy_controls(
            busy,
            self.col_gap_spin, self.row_gap_spin, self.max_cols_spin, self.rotation_combo,
            self.clip_toggle, self.mirror, self.reset_btn, self.btn_ok, self.btn_cancel,
        )
        self.fill_ratio_spin.setEnabled(not busy and self._frame_ratio_enabled)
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
            self.summary_label.setText(
                _layout_summary_title(result, request.job, request.step, variant=self._variant)
            )
            self.summary_label.setToolTip(self.summary_label.text())
            self.details_label.setText(_layout_summary_details(result))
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
