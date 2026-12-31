"""单片阻抗线调整。一次执行只消费一次明确的 Genesis 预选。"""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout

from xytd_cam.contracts import ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult

from ..theme.tokens import SPACING, module_version
from ..widgets.base_dialog import BaseToolDialog, StatusBanner, _ElidedStatusLabel, make_help_badge
from ..widgets.window_utils import ensure_qt_app


class ImpedanceWindow(BaseToolDialog):
    """用当前工作层的预选快照提交参数，刷新后才可处理下一批。"""

    def __init__(self, service, context: ImpedanceContext | None = None, parent=None):
        self._app = ensure_qt_app()
        super().__init__("阻抗线调整", parent, version=module_version("impedance_adjust"))
        self._service = service
        self._context = context if context is not None else service.load_context()
        self._ready = False
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)
        header, self.step_combo = self._build_header_card(
            "阻抗线调整", "单片 · 差分线成对居中调整", self._context.job,
            step=self._context.step, steps=(self._context.step,), on_refresh=self._on_refresh, stacked_context=True,
        )
        self.step_combo.setEnabled(False)
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        self.feedback_banner.label.setTextFormat(Qt.PlainText)
        root.addWidget(self.feedback_banner)
        root.addWidget(self._build_parameters())
        self._build_locations(root)
        root.addLayout(self._build_footer("执行调整", on_ok=self._on_run))
        self.bind_standard_shortcuts(on_confirm=self._on_run)
        self._apply_context(self._context)
        self.finalize_window(500, min_w=420, auto_height=True)
        self._fit_dynamic_content()
        self.width_edit.setFocus()
        self.width_edit.selectAll()

    def _build_parameters(self):
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)
        heading = QHBoxLayout()
        heading.setSpacing(SPACING.xs)
        self.layer_label = _ElidedStatusLabel(parent=card, elide_mode=Qt.ElideMiddle)
        self.layer_label.setProperty("role", "sectionTitle")
        self.layer_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self.layer_label, 1)
        self.count_label = QLabel(card)
        self.count_label.setProperty("role", "metaInline")
        heading.addWidget(self.count_label)
        heading.addWidget(make_help_badge(
            "在独立工作层选中完整差分线。只改当前层预选线，保留端点。"
            "线距指并行段的铜边净距。换一批线后点击刷新，合回原层后请检查间距。", card,
        ))
        layout.addLayout(heading)
        row = QHBoxLayout()
        row.setSpacing(SPACING.lg)
        self.width_edit = QLineEdit("0", card)
        self.gap_edit = QLineEdit("0", card)
        for title, edit in (("线宽", self.width_edit), ("线距（铜边净距）", self.gap_edit)):
            field = QVBoxLayout()
            field.setSpacing(SPACING.xs)
            label = QLabel(f"{title} / μm", card)
            label.setBuddy(edit)
            field.addWidget(label)
            edit.setAccessibleName(label.text())
            edit.setInputMethodHints(Qt.ImhDigitsOnly)
            edit.textChanged.connect(self._update_state)
            field.addWidget(edit)
            row.addLayout(field, 1)
        layout.addLayout(row)
        return card

    def _build_locations(self, root):
        self.locations = QFrame(self)
        self.locations.setProperty("card", True)
        body = QVBoxLayout(self.locations)
        body.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        body.setSpacing(SPACING.sm)
        self.reason_label = QLabel(self.locations)
        self.reason_label.setWordWrap(True)
        self.reason_label.setTextFormat(Qt.PlainText)
        self.reason_label.setProperty("role", "secondary")
        body.addWidget(self.reason_label)
        row = QHBoxLayout()
        row.setSpacing(SPACING.sm)
        self.place_combo = QComboBox(self.locations)
        self.place_combo.setAccessibleName("异常位置（mm）")
        self.place_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.place_combo.currentIndexChanged.connect(self._show_reason)
        row.addWidget(self.place_combo, 1)
        self.btn_locate = QPushButton("定位", self.locations)
        self.btn_locate.setAutoDefault(False)
        self.btn_locate.clicked.connect(self._locate)
        row.addWidget(self.btn_locate)
        body.addLayout(row)
        root.addWidget(self.locations)
        self.locations.hide()

    def _show_reason(self):
        place = self.place_combo.currentData()
        self.reason_label.setText(place.reason if place else "")
        self.place_combo.setToolTip(self.place_combo.currentText())

    def _apply_context(self, ctx: ImpedanceContext):
        self.layer_label.setText(f"工作层  {ctx.work_layer or '—'}")
        self.count_label.setText(f"已选 {ctx.selected_count} 个图元 · 识别 {ctx.pair_count} 对")
        self._ready = bool(ctx.work_layer and ctx.selection and ctx.selected_count > 0 and not ctx.error_message)
        warning = ctx.error_message or ("" if self._ready else "请在当前工作层选中完整阻抗线，然后刷新。")
        self.feedback_banner.set_banner("warn", warning)
        self._update_state()

    def _on_refresh(self):
        if self._busy:
            return
        self._ready = False
        self.locations.hide()
        self.place_combo.clear()
        self.layer_label.setText("工作层待确认")
        self.count_label.clear()
        self.feedback_banner.set_banner("info", "")
        self.reload_step_context(None, "正在读取当前选区…", self._apply_context)

    def _set_busy(self, busy, text=""):
        self.set_busy_controls(busy, self.btn_refresh, self.btn_cancel, self.width_edit, self.gap_edit, self.locations)
        self.status_label.setText(text)
        self._update_state()

    def _dimensions(self):
        # 按整串校验，避免逐键拦截小数点后将 60.5 悄悄变成 605。
        values = self.width_edit.text().strip(), self.gap_edit.text().strip()
        if all(s.isascii() and s.isdigit() and len(s) <= 10 for s in values):
            return int(values[0]), int(values[1])
        return 0, 0

    def _update_state(self):
        width, gap = self._dimensions()
        valid = width > 0 and gap > 0
        self.btn_ok.setEnabled(self._ready and valid and not self._busy)
        if self._ready and not self._busy:
            self.status_label.setText(f"目标中心距 {width + gap} μm" if valid else "线宽和线距均须为正整数")

    def _on_run(self):
        if self._busy or not self.btn_ok.isEnabled():
            return
        ctx = self._context
        request = ImpedanceRequest(ctx.job, ctx.step, ctx.work_layer, ctx.selection, *self._dimensions())
        self._ready = False
        self._set_busy(True, "正在复核选区并调整…")
        self.run_async(
            lambda: self._service.run(request), on_success=self._show_result,
            on_error=lambda exc: self._show_result(ImpedanceResult(False, str(exc))),
        )

    def _show_result(self, result: ImpedanceResult):
        self._set_busy(False, "选好下一批后请刷新" if result.ok else "请刷新并重新确认选区")
        level = "danger" if not result.ok else "warn" if result.places else "success"
        self.feedback_banner.set_banner(level, result.message)
        for i, place in enumerate(result.places, 1):
            self.place_combo.addItem(f"{i}/{len(result.places)}  X {place.x:.5f}   Y {place.y:.5f} mm", place)
        self.locations.setVisible(bool(result.places))
        self._sync_content_height()

    def _locate(self):
        place = self.place_combo.currentData()
        if self._busy or not isinstance(place, ImpedancePlace):
            return
        self.exec_service("正在定位…", lambda: self._service.locate(place),
                          lambda text: self._set_busy(False, text), err_title="定位失败", err_status="定位失败")
