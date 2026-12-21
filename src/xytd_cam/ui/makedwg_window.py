"""跑单体图前端窗体（默认 0 选中、单栏极简选层、平滑滚轮）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import os
import sys
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QSizePolicy,
    QSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.export_sorter import load_remembered_job_dir
from xytd_cam.core.makedwg_frame import (
    DEFAULT_FRAME_CONFIG, FILL_RATIO_MAX, FILL_RATIO_MIN,
    load_makedwg_frame_config,
    save_makedwg_frame_config,
)

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    ToggleOptionRow,
    make_layer_type_badge,
    progress_key,
    repolish,
    tool_progress,
)
from .contracts import (
    LayerMeta,
    MakeDwgContext,
    MakeDwgExportRequest,
    MakeDwgExportResult,
    MakeDwgFrameConfig,
    MakeDwgLayoutPreview,
    MakeDwgRequest,
    MakeDwgResult,
)
from .export_widgets import OutputDirCard
from .tokens import APP_TITLE_MAKEDWG, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, make_vector_icon

__all__ = [
    "LayerMeta",
    "MakeDwgContext",
    "MakeDwgFrameConfig",
    "MakeDwgFrameDialog",
    "MakeDwgLayoutPreviewDialog",
    "MakeDwgRequest",
    "MakeDwgResult",
    "MakeDwgWindow",
]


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


def _layout_summary_title(preview: MakeDwgLayoutPreview, job: str, step: str) -> str:
    return (
        f"共 {len(preview.cells)} 层 · {preview.columns} 列 × {preview.rows} 行"
        f" · 旋转 {preview.rotation_deg}° · {job.upper()} / {step}"
    )


def _layout_summary_details(preview):
    text = f"预计排版 {preview.width:g} × {preview.height:g} mm"
    if preview.frame_applied:
        text += (f"  ·  图框 {preview.frame_outer_width:.1f} × {preview.frame_outer_height:.1f} mm"
                 f"  ·  缩放 {preview.frame_scale:.3f}")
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
        self.setMinimumSize(360, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_preview(self, preview: MakeDwgLayoutPreview) -> None:
        self._preview = preview
        self._message = ""
        self.update()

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
                    def point(x, y):
                        p = _outline_point(preview, cell, x, y)
                        return QPointF(inner.x() + p.x() * inner.width(), inner.y() + p.y() * inner.height())

                    for x1, y1, x2, y2 in preview.outline_segments:
                        painter.drawLine(point(x1, y1), point(x2, y2))
                else:
                    painter.drawRect(inner)
            if rect.width() >= 26.0 and rect.height() >= 16.0:
                label_rect = rect.adjusted(SPACING.xs, 0, -SPACING.xs, 0)
                label = metrics.elidedText(cell.name, Qt.ElideRight, max(1, int(label_rect.width())))
                painter.setPen(QColor(COLORS.text_primary))
                painter.drawText(label_rect, Qt.AlignCenter, label)
        painter.end()


class MakeDwgLayoutPreviewDialog(BaseToolDialog):
    """排板预览弹窗：生成前核对排布，可直接调整间距/列数/角度并重新预览。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        preview: MakeDwgLayoutPreview,
        request: MakeDwgRequest,
        preview_fn: Callable[[MakeDwgRequest], MakeDwgLayoutPreview],
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__("排版预览", parent, version=module_version("makedwg"))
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

        self.summary_label = QLabel(_layout_summary_title(preview, request.job, request.step), self)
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

        for widget in (self.col_gap_spin, self.row_gap_spin, self.max_cols_spin, self.fill_ratio_spin):
            widget.valueChanged.connect(self._on_param_changed)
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
        self.col_gap_spin.setRange(0.0, 500.0)
        self.col_gap_spin.setSingleStep(1.0)
        self.col_gap_spin.setSuffix(" mm")
        self.col_gap_spin.setSpecialValueText("自动")
        self.col_gap_spin.setValue(max(0.0, float(request.col_gap_mm)))

        self.row_gap_spin = QDoubleSpinBox(card)
        self.row_gap_spin.setDecimals(1)
        self.row_gap_spin.setRange(0.0, 500.0)
        self.row_gap_spin.setSingleStep(1.0)
        self.row_gap_spin.setSuffix(" mm")
        self.row_gap_spin.setSpecialValueText("自动")
        self.row_gap_spin.setValue(max(0.0, float(request.row_gap_mm)))

        self.max_cols_spin = QSpinBox(card)
        self.max_cols_spin.setRange(0, 50)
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
        self.btn_refresh_preview = QPushButton("重新预览", card)
        self.btn_refresh_preview.clicked.connect(self._on_refresh_preview)
        for btn in (self.reset_btn, self.btn_refresh_preview):
            btn.setProperty("variant", "ghost")
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            tools.addWidget(btn)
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
            self.clip_toggle, self.mirror, self.reset_btn, self.btn_refresh_preview, self.btn_ok, self.btn_cancel,
        )
        self.fill_ratio_spin.setEnabled(not busy and self._frame_ratio_enabled)
        self.btn_refresh_preview.setText("更新中…" if busy else "重新预览")
        if busy:
            self.status_label.setText("正在重新计算排板预览…")

    def _on_param_changed(self, *_args) -> None:
        if self._preview_busy or self._pending_tasks > 0:
            return
        if self._build_request() != self.preview_request:
            self.status_label.setText("参数已修改，应用前会重新预览")
        else:
            self.status_label.clear()

    def _on_refresh_preview(self) -> None:
        self._refresh_preview(close_after=False)

    def _refresh_preview(self, *, close_after: bool = False) -> None:
        if self._preview_busy or self._pending_tasks > 0 or self._closed:
            return
        request = self._build_request()
        self._set_preview_busy(True)

        def _on_ok(result: MakeDwgLayoutPreview) -> None:
            self._set_preview_busy(False)
            if not result.ok:
                self.status_label.setText(result.message or "排版预览失败")
                return
            self.preview_request = request
            self.canvas.set_preview(result)
            self.summary_label.setText(_layout_summary_title(result, request.job, request.step))
            self.summary_label.setToolTip(self.summary_label.text())
            self.details_label.setText(_layout_summary_details(result))
            self.status_label.setText("预览已更新")
            if close_after:
                self.accept()

        def _on_err(exc: Exception) -> None:
            self._set_preview_busy(False)
            self.status_label.setText(f"排版预览失败：{exc}")

        self.run_async(
            lambda: self._preview_fn(request), on_success=_on_ok, on_error=_on_err,
        )

    def _on_apply(self) -> None:
        if self._preview_busy or self._pending_tasks > 0 or self._closed:
            return
        if self._build_request() != self.preview_request:
            self._refresh_preview(close_after=True)
            return
        self.accept()



class MakeDwgFrameDialog(BaseToolDialog):
    """单体图标准图框字段设置弹窗：修改签核姓名与版本并持久保存。"""

    _FIELDS = (
        ("drawer", "绘图", "默认：冯威"),
        ("reviewer", "审核", "默认：刘红军（联动右上角审批）"),
        ("qae", "QAE", "默认：易娟娟"),
        ("approver", "批准", "默认：郭辰升"),
        ("revision", "版本", "默认：A0（联动更改标记）"),
        ("change_note", "更改说明", "默认：首次打样"),
    )

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        job: str = "",
        config: Optional[MakeDwgFrameConfig] = None,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__("图框信息设置", parent)
        self._initial = config if config is not None else load_makedwg_frame_config()
        self.saved_config: Optional[MakeDwgFrameConfig] = None
        self._inputs: Dict[str, QLineEdit] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header = QFrame(self)
        header.setProperty("headerCard", True)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        h_layout.setSpacing(SPACING.sm)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("图框信息设置", header)
        title.setProperty("role", "pageTitle")
        sub = QLabel("保存后永久沿用 · 产品号与日期自动生成", header)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        h_layout.addLayout(col, 1)
        root.addWidget(header)

        card = QFrame(self)
        card.setProperty("card", True)
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        c_layout.setSpacing(SPACING.sm)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SPACING.md)
        form.setVerticalSpacing(SPACING.sm)
        for key, label_text, placeholder in self._FIELDS:
            lbl = QLabel(label_text, card)
            lbl.setProperty("role", "secondary")
            edit = QLineEdit(card)
            edit.setPlaceholderText(placeholder)
            self._inputs[key] = edit
            form.addRow(lbl, edit)
        c_layout.addLayout(form)

        product_preview = f"{job.strip().upper()}-单体图" if job.strip() else "<当前料号>-单体图"
        hint = QLabel(f"产品号自动填入「{product_preview}」，日期自动填入生成当天。", card)
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        c_layout.addWidget(hint)
        root.addWidget(card)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._on_reset)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("保存", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_save)
        footer.addWidget(self.btn_ok)
        root.addLayout(footer)

        self._load_values(self._initial)
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self.reject)
        self.finalize_window(460, min_w=420, auto_height=True)

    def _load_values(self, config: MakeDwgFrameConfig) -> None:
        for key, _label, _placeholder in self._FIELDS:
            self._inputs[key].setText(str(getattr(config, key, "")))

    def _on_reset(self) -> None:
        self._load_values(DEFAULT_FRAME_CONFIG)

    def _on_save(self) -> None:
        draft = replace(
            self._initial,
            drawer=self._inputs["drawer"].text(),
            reviewer=self._inputs["reviewer"].text(),
            qae=self._inputs["qae"].text(),
            approver=self._inputs["approver"].text(),
            revision=self._inputs["revision"].text(),
            change_note=self._inputs["change_note"].text(),
        )
        try:
            self.saved_config = save_makedwg_frame_config(draft)
        except OSError as exc:
            self.show_error("保存失败", f"无法保存图框配置：{exc}")
            return
        self.accept()


class _LayerRowWidget(LayerSelectRow):
    """单行图层勾选控件（含左侧松绿选中/悬停激活竖条）。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "layerRow")
        self.layer = layer
        row = self.layout()

        if layer.context.lower() == "board":
            b = QLabel("板层", self)
            b.setProperty("badge", "board")
            row.addWidget(b)
        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)
        if layer.side.lower() == "bottom":
            m = QLabel("镜像", self)
            m.setProperty("badge", "mirror")
            row.addWidget(m)

    def _refresh_visual(self) -> None:
        self._refresh()


@dataclass(frozen=True)
class _DwgProgress:
    selected: FrozenSet[str]
    output_layer: str
    generated_from: FrozenSet[str]
    output_dir: str
    auto_sort: bool
    frame_config: MakeDwgFrameConfig
    options: _LayoutOptions
    generated_options: _LayoutOptions
    canvas_digest: str
    frame_digest: str


class MakeDwgWindow(BaseToolDialog):
    """跑单体图对话框：清爽单栏、默认 0 选中、快捷一键勾层。"""

    def __init__(
        self,
        service: Any,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
        *,
        progress: Optional[Dict[Tuple[str, str], _DwgProgress]] = None,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__(APP_TITLE_MAKEDWG, parent, version=module_version("makedwg"))
        self._service = service
        self._progress = tool_progress(service, progress)
        self._context = context if context is not None else self._load_context()
        self._layers: List[LayerMeta] = list(self._context.layers)
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._filter_btns: List[QPushButton] = []
        self._generated_layer = ""
        self._generated_from: FrozenSet[str] = frozenset()
        self._exported = False
        self._blocked = False
        self._options = self._generated_options = _LayoutOptions()
        self._canvas_digest = self._frame_digest = ""
        self._frame_config = DEFAULT_FRAME_CONFIG

        self._build_layout()
        self._set_status(self._restore_progress())
        self.window_closed.connect(self._save_progress)
        self.bind_standard_shortcuts(on_confirm=self._on_primary_action, on_cancel=self._on_cancel)
        self.finalize_window(640, 710, min_w=540, min_h=620)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        output_name = f"{self._context.step.lower()}-dwg"
        header, self.step_combo = self._build_header_card(
            APP_TITLE_MAKEDWG,
            f"输出 {output_name}",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        if self.btn_refresh is not None:
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        root.addWidget(header)
        root.addWidget(self._build_layers_card(), 1)
        layout_row = QHBoxLayout()
        self.layout_summary = QLabel(self)
        self.layout_summary.setProperty("role", "secondary")
        self.layout_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout_row.addWidget(self.layout_summary, 1)
        self.btn_preview = QPushButton("排版与预览", self)
        self.btn_preview.setProperty("variant", "ghost")
        self.btn_preview.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_preview.setAutoDefault(False)
        self.btn_preview.clicked.connect(self._on_preview_layout)
        layout_row.addWidget(self.btn_preview)
        root.addLayout(layout_row)
        root.addWidget(self._build_frame_card())
        root.addWidget(self._build_export_panel())
        root.addWidget(self._build_result_banner())
        footer = self._build_footer(
            "生成单体图",
            cancel_text="关闭",
            on_ok=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.btn_restart = QPushButton("重新开始", self)
        self.btn_restart.setProperty("variant", "pill")
        self.btn_restart.setAutoDefault(False)
        self.btn_restart.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_restart.setToolTip("放弃此料号和 STEP 的进度，保留 Genesis 中的图层")
        self.btn_restart.clicked.connect(self._restart)
        footer.insertWidget(1, self.btn_restart)
        self.btn_export_dwg = QPushButton("导出为 DWG", self)
        self.btn_export_dwg.setProperty("variant", "primary")
        self.btn_export_dwg.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_export_dwg.setVisible(False)
        self.btn_export_dwg.setEnabled(False)
        self.btn_export_dwg.clicked.connect(self._on_export_dwg)
        footer.addWidget(self.btn_export_dwg)
        root.addLayout(footer)

    def _frame_summary_text(self) -> str:
        if not self._frame_config.enabled:
            return "已关闭 · 仅按紧凑网格输出 1:1 单体图"
        return f"绘图：{self._frame_config.drawer} · 版本：{self._frame_config.revision}"

    def _build_frame_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.frame_toggle = ToggleOptionRow(
            "添加标准图框",
            subtitle=self._frame_summary_text(),
            checked=self._frame_config.enabled,
            tooltip="生成时在 Genesis 中显示独立参考框，导出 DXF 时合成原生粗线图框与实心宋体文字（打印清晰、可编辑）；产品号与日期自动填充。",
            on_change=self._on_frame_toggled,
            parent=card,
        )
        row.addWidget(self.frame_toggle, 1)

        self.btn_frame_settings = QPushButton("图框设置", card)
        self.btn_frame_settings.setProperty("variant", "ghost")
        self.btn_frame_settings.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_frame_settings.setToolTip("修改绘图/审核/QAE/批准姓名、版本与更改说明")
        self.btn_frame_settings.setIconSize(QSize(14, 14))
        self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        self.btn_frame_settings.clicked.connect(self._on_open_frame_settings)
        row.addWidget(self.btn_frame_settings, 0, Qt.AlignVCenter)
        return card

    def _refresh_frame_summary(self) -> None:
        if getattr(self.frame_toggle, "_sub", None) is not None:
            self.frame_toggle._sub.setText(self._frame_summary_text())

    def _on_frame_toggled(self, checked: bool) -> None:
        self._frame_config = replace(self._frame_config, enabled=bool(checked))
        self._refresh_frame_summary()
        try:
            self._frame_config = save_makedwg_frame_config(self._frame_config)
        except OSError:
            pass

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _on_open_frame_settings(self) -> None:
        if self._busy:
            return
        dlg = MakeDwgFrameDialog(self, job=self._context.job, config=self._frame_config)
        if dlg.show_modal() and dlg.saved_config is not None:
            self._frame_config = dlg.saved_config
            self.frame_toggle.set_checked(self._frame_config.enabled)
            self._refresh_frame_summary()
            self._set_status(
                f"已保存图框设置：绘图 {self._frame_config.drawer} · 版本 {self._frame_config.revision}"
            )

    def _build_export_panel(self) -> QWidget:
        """生成单体图后紧凑展开的导出区：仅承载目标层徽章与导出路径卡，主按钮统一收敛至底栏。"""
        self.export_panel = QWidget(self)
        self.export_panel.setVisible(False)
        layout = QVBoxLayout(self.export_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(2, 0, 2, 0)
        meta_row.setSpacing(SPACING.sm)
        meta_lbl = QLabel("已生成目标层", self.export_panel)
        meta_lbl.setProperty("role", "secondary")
        self.export_layer_badge = QLabel("", self.export_panel)
        self.export_layer_badge.setProperty("badge", "brand")
        self.export_hint = QLabel(self.export_panel)
        self.export_hint.setProperty("role", "muted")
        meta_row.addWidget(meta_lbl, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_layer_badge, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_hint, 1, Qt.AlignVCenter)
        self.export_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.cleanup_toggle = ToggleOptionRow(
            "导出后清理", parent=self.export_panel,
            tooltip="仅清空当前 Step 本次生成且未微调的画布和参考框图元，保留矩阵层。每次生成默认关闭。",
        )
        meta_row.addWidget(self.cleanup_toggle)
        layout.addLayout(meta_row)

        self.dir_card = OutputDirCard(
            "",
            title="导出单体图 DXF（→ DWG）",
            parent=self.export_panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        layout.addWidget(self.dir_card)
        return self.export_panel

    def _build_layers_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "选择输出图层",
            (
                ("线路", self._select_signal_layers),
                ("板层", self._select_board_layers),
                ("清空", self._clear_selection),
            ),
            enable_search=True,
            empty="未匹配到符合条件的图层",
        )
        self.count_label = card.count
        self.search_input = card.search
        self._filter_btns = card.buttons
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _rebuild_layer_list(self) -> None:
        self._row_widgets = self._layer_card.populate(
            self._layers,
            lambda layer: _LayerRowWidget(layer, layer.name in self._selected, self._toggle_layer, self.layer_list),
        )
        self._update_count_state()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._row_widgets.values():
            row._refresh_visual()
        if hasattr(self, "btn_frame_settings"):
            self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        if hasattr(self, "count_label"):
            repolish(self.count_label)
        if hasattr(self, "export_layer_badge"):
            repolish(self.export_layer_badge)
        if self.btn_ok is not None:
            repolish(self.btn_ok)
        if hasattr(self, "btn_export_dwg"):
            repolish(self.btn_export_dwg)
        if hasattr(self, "dir_card") and self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        widget = self._row_widgets.get(name)
        if widget is not None:
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        for name, widget in self._row_widgets.items():
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda layer: layer.context.lower() == "board")

    def _select_signal_layers(self) -> None:
        self._apply_selection(
            lambda layer: layer.context.lower() == "board"
            and layer.layer_type.lower() in {"signal", "power_ground", "mixed"}
        )

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _layer: False)

    def _update_count_state(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        self._update_export_hint()
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0 and not self._blocked)
        if not self._busy:
            self._set_status("")

    def _update_export_hint(self) -> None:
        changed = self._generated_layer and self._generated_from != self._selected
        hint = "选层已变，导出仍使用现有图" if changed else "可在 Genesis 中检查微调后导出"
        if self._generated_layer and self._generated_options != self._options:
            hint = "排版已变，导出仍使用现有图"
        self.export_hint.setText(hint)
        self.export_hint.setToolTip(hint + ("，生成时的图层：" + "、".join(sorted(self._generated_from)) if changed else ""))

    def _sync_stage_ui(self) -> None:
        """同步两阶段唯一主操作重心：生成前主按钮为「生成单体图」，生成后切换为「导出为 DWG」。"""
        has_generated = bool(self._generated_layer)
        self._update_export_hint()
        self.export_panel.setVisible(has_generated)
        if has_generated:
            self.export_layer_badge.setText(self._generated_layer)
        self.btn_export_dwg.setVisible(has_generated)
        self.btn_export_dwg.setDefault(has_generated)
        self.btn_export_dwg.setEnabled((not self._busy) and has_generated)
        repolish(self.btn_export_dwg, variant="primary")
        if self.btn_ok is not None:
            self.btn_ok.setText("重新生成" if has_generated else "生成单体图")
            self.btn_ok.setDefault(not has_generated)
            self.btn_ok.setEnabled((not self._busy) and bool(self._selected))
            repolish(self.btn_ok, variant="" if has_generated else "primary")

    def _on_primary_action(self) -> None:
        if self._generated_layer:
            self._on_export_dwg()
        else:
            self._on_confirm()

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _load_context(self) -> MakeDwgContext:
        if self._progress:
            return self._service.load_context(resume_keys=tuple(self._progress))
        return self._service.load_context()

    def _save_progress(self) -> None:
        # 切换 STEP 的信号触发时下拉框已经改变，旧进度始终使用页面原先的上下文。
        key = progress_key(self._context.job, self._context.step)
        if not all(key) or self._exported:
            return
        if not self._selected and not self._generated_layer:
            self._progress.pop(key, None)
            return
        self._progress[key] = _DwgProgress(
            frozenset(self._selected), self._generated_layer, self._generated_from,
            self.dir_card.output_dir(), self.dir_card.auto_sort_enabled(), self._frame_config,
            self._options, self._generated_options, self._canvas_digest, self._frame_digest,
        )

    def _restore_progress(self) -> str:
        ctx = self._context
        saved = self._progress.get(progress_key(ctx.job, ctx.step))
        self._exported = False
        self._generated_layer = ""
        self._generated_from = frozenset()
        self._selected.clear()
        self.hide_result_banner()
        self._header_subtitle_label.setText(f"输出 {ctx.step.lower()}-dwg")
        # 其它料号可能改过全局图框偏好。恢复当前任务时只更新本窗体，不覆盖全局设置。
        self._options = saved.options if saved else _LayoutOptions()
        self._generated_options = saved.generated_options if saved else _LayoutOptions()
        self._canvas_digest = saved.canvas_digest if saved else ""
        self._frame_digest = saved.frame_digest if saved else ""
        self.cleanup_toggle.set_checked(False)
        self._frame_config = saved.frame_config if saved else load_makedwg_frame_config()
        self._update_layout_summary()
        self.frame_toggle.set_checked(self._frame_config.enabled)
        self._refresh_frame_summary()
        self.dir_card.set_job(ctx.job)
        self.dir_card.set_auto_sort(saved.auto_sort if saved else True)
        self.dir_card.path_input.setText(saved.output_dir if saved else load_remembered_job_dir(ctx.job))
        self.dir_card.path_input.setCursorPosition(0)
        message = ""
        if saved:
            names = {layer.name.casefold(): layer.name for layer in self._layers}
            self._selected = {names[name.casefold()] for name in saved.selected if name.casefold() in names}
            message = "已恢复选层，待生成" if self._selected else "原选层已失效，请重新选择"
            if self._selected and len(self._selected) != len(saved.selected):
                message = "部分原选层已失效，请核对"
            if saved.output_layer:
                # 仅认可本次工作台已生成且本次读取仍存在的目标层，避免误导出历史图层。
                target = f"{ctx.step}-dwg".casefold()
                if saved.output_layer.casefold() == target and target in names:
                    self._generated_layer = names[target]
                    self._generated_from = saved.generated_from
                    message = "已恢复，待导出"
                else:
                    message = "目标层已失效，请重新生成"
            self._save_progress()
        self._rebuild_layer_list()
        self._sync_stage_ui()
        self.btn_restart.setVisible(bool(self._selected or self._generated_layer))
        return message

    def _restart(self) -> None:
        if self._busy or self._blocked:
            return
        self._progress.pop(progress_key(self._context.job, self._context.step), None)
        self.search_input.clear()
        self._restore_progress()
        self._set_status("请重新选择输出图层")

    def _on_step_changed(self, step: str) -> None:
        self._save_progress()
        step = step.strip()
        saved = self._progress.get(progress_key(self._context.job, step))
        if saved and saved.output_layer:
            # 在本窗口生成后，初始矩阵未包含新图层。切回时重新向 Genesis 核实。
            self._refresh_context(step)
            return
        self._context = replace(self._context, step=step)
        self._set_status(self._restore_progress())

    def get_selected_layers(self) -> List[str]:
        return [layer.name for layer in self._layers if layer.name in self._selected]

    def _set_busy(self, busy: bool, status_text: str = "", *, action: str = "") -> None:
        self._busy = busy
        ready = not busy and not self._blocked
        self.search_input.setEnabled(ready)
        self.layer_list.setEnabled(ready)
        for btn in self._filter_btns:
            btn.setEnabled(ready)
        if self.step_combo is not None:
            self.step_combo.setEnabled(ready)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.btn_restart.setEnabled(ready)
        self.frame_toggle.set_enabled(ready)
        self.btn_frame_settings.setEnabled(ready)
        self.btn_preview.setEnabled(ready)
        self.cleanup_toggle.set_enabled(ready)
        self.dir_card.set_enabled(ready)
        self.btn_export_dwg.setEnabled(ready and bool(self._generated_layer))
        if busy and action == "export":
            self.btn_export_dwg.setText("导出中…")
        elif not busy:
            self.btn_export_dwg.setText("导出为 DWG")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(ready and bool(self._selected))
            if busy and action == "generate":
                self.btn_ok.setText("生成中…")
            elif not busy:
                self.btn_ok.setText("重新生成" if self._generated_layer else "生成单体图")
        self._set_status(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._save_progress()
        self._refresh_context()

    def _refresh_context(self, preferred_step: str = "") -> None:
        self.hide_result_banner()
        self._set_busy(True, "正在从 Genesis 刷新工单与图层列表…")

        def _on_ok(new_ctx: MakeDwgContext) -> None:
            self._blocked = False
            if (preferred_step and new_ctx.job.casefold() == self._context.job.casefold()
                    and preferred_step in new_ctx.steps):
                new_ctx = replace(new_ctx, step=preferred_step)
            self._context = new_ctx
            self._layers = list(new_ctx.layers)
            self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            message = self._restore_progress()
            self._set_busy(False, message or f"已刷新：{new_ctx.job.upper()} / {new_ctx.step}（{len(self._layers)} 层）")

        def _on_err(exc: Exception) -> None:
            self._blocked = True
            self.sync_step_combo(self.step_combo, self._context.steps, self._context.step)
            self._set_busy(False, "请重新刷新料号")
            self.show_error("刷新失败", str(exc))

        self.run_async(self._load_context, on_success=_on_ok, on_error=_on_err)

    def _update_layout_summary(self):
        opt = self._options
        cols = f"最多 {opt.max_cols} 列" if opt.max_cols else "自动列数"
        rotation = f"{opt.rotation_deg}°" if opt.rotation_deg >= 0 else "自动旋转"
        clipping = "裁剪板外" if opt.clip_outside else "保留板外"
        mirror = "左右翻转" if opt.mirror_mode == "y_mirror" else "原方向"
        text = f"{cols} · {rotation} · {clipping} · 底层{mirror}"
        self.layout_summary.setText(text)
        self.layout_summary.setToolTip(
            f"{text}\n列间距 {opt.col_gap_mm or '自动'}，行间距 {opt.row_gap_mm or '自动'}（mm）"
            f"\n图框填充率 {self._frame_config.max_fill_ratio:.0%}"
        )

    def _build_request(self, selected):
        enabled = self.frame_toggle.is_checked()
        return MakeDwgRequest(self._context.job, self._context.step, tuple(selected), enabled,
                              replace(self._frame_config, enabled=True) if enabled else None,
                              **asdict(self._options))

    def _on_preview_layout(self):
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            self._set_status("请先勾选需要预览的图层")
            return
        request = self._build_request(selected)
        self._set_busy(True, "正在读取外形并计算排版…")

        def failed(exc):
            self._set_busy(False, "预览失败")
            self.show_error("排版预览失败", str(exc))

        def show(result):
            if not result.ok:
                failed(result.message)
                return
            self._set_busy(False)
            dialog = MakeDwgLayoutPreviewDialog(self, preview=result, request=request,
                                                preview_fn=self._service.preview_layout)
            try:
                if dialog.show_modal() != QDialog.Accepted:
                    return
                self._options = dialog.layout_options()
                config = dialog.preview_request.frame_config
                note = "已应用排版参数，请生成单体图"
                if config and config.max_fill_ratio != self._frame_config.max_fill_ratio:
                    self._frame_config = config
                    try:
                        # 恢复的旧任务不能覆盖其它任务已保存的签核字段。
                        save_makedwg_frame_config(replace(load_makedwg_frame_config(),
                                                         max_fill_ratio=config.max_fill_ratio))
                    except OSError:
                        note = "已应用参数，图框填充率未能保存至偏好"
                self._update_layout_summary()
                self._update_export_hint()
                self._save_progress()
                self._set_status(note)
            finally:
                dialog.deleteLater()

        self.run_async(lambda: self._service.preview_layout(request), on_success=show, on_error=failed)

    def _on_confirm(self) -> None:
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        target_step = self._current_step()
        req = self._build_request(selected)
        self.cleanup_toggle.set_checked(False)
        self._canvas_digest = self._frame_digest = ""
        self.hide_result_banner()
        # 旧图可能仍在，但不能把它当作本轮生成的结果导出。
        self._exported = False
        self._generated_layer = ""
        self._generated_from = frozenset()
        self._save_progress()
        self._sync_stage_ui()
        self.btn_restart.show()
        self._set_busy(True, f"正在生成 {target_step} 单体图（{len(selected)} 层）…", action="generate")

        def _on_ok(result: MakeDwgResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "生成单体图失败。")
                return
            self._generated_layer = result.output_layer or f"{target_step}-dwg"
            self._generated_from = frozenset(req.selected_layers)
            self._generated_options = self._options
            self._canvas_digest = result.canvas_digest
            self._frame_digest = result.frame_digest
            self._save_progress()
            self._sync_stage_ui()
            self._set_busy(False, "已生成画布和参考框" if result.frame_applied else "已生成画布，可微调")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_export_dwg(self) -> None:
        if self._busy or self._blocked or not self._generated_layer or self._current_step() != self._context.step:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或导出目录。")
            return
        self.dir_card.remember_current_dir()
        add_frame = self.frame_toggle.is_checked()
        frame_cfg = replace(self._frame_config, enabled=add_frame) if add_frame else None
        req = MakeDwgExportRequest(
            job=self._context.job,
            step=self._context.step,
            output_layer=self._generated_layer,
            output_dir=output_dir,
            auto_sort=self.dir_card.auto_sort_enabled(),
            add_frame=add_frame,
            frame_config=frame_cfg,
            cleanup_after_export=self.cleanup_toggle.is_checked(),
            canvas_digest=self._canvas_digest, frame_digest=self._frame_digest,
        )
        self.hide_result_banner()
        self._exported = False
        self._save_progress()
        self._set_busy(True, f"正在导出 {self._generated_layer}.dxf…", action="export")

        def _on_ok(result: MakeDwgExportResult) -> None:
            if result.ok:
                self._exported = True
                self.cleanup_toggle.set_checked(False)
                if result.cleaned:
                    self._generated_layer = ""
                    self._generated_from = frozenset()
                    self._canvas_digest = self._frame_digest = ""
                    self._sync_stage_ui()
                self._progress.pop(progress_key(req.job, req.step), None)
                self.btn_restart.hide()
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "单体图 DXF 导出失败。")
                return
            if req.cleanup_after_export and not result.cleaned:
                self.show_error("DXF 已导出，请核对画布清理情况", result.message)
            target_open = result.exported_file or result.output_dir or output_dir
            self.show_result_banner(
                f"单体图已导出 → {result.exported_file or result.output_dir or output_dir}",
                target_open,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.export_dwg(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewMockService

        MakeDwgWindow(_PreviewMockService()).show_modal()
