"""网络对比窗体，展示参考与目标 Step 间的短路、开路映射。"""

from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import QSignalBlocker
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget,
)

from xytd_cam.contracts import NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_ORIG, load_step_naming_config, resolve_step_by_role
from xytd_cam.modules.export_format import format_netlist_mismatch_lines
from ..theme.tokens import SPACING, module_version
from ..theme.window_effects import install_smooth_scroll
from ..widgets.base_dialog import BaseToolDialog, CopyButton, StatusBanner, make_help_badge
from ..widgets.window_utils import ensure_qt_app, shake_widget


class NetlistCompareWindow(BaseToolDialog):
    """在同一工单中选择两个 Step，更新参考网络表并对比。"""

    def __init__(
        self, service: Any, context: Optional[NetlistCompareContext] = None, parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved = context if context is not None else service.load_context()
        super().__init__("网络对比", parent, version=module_version("netlist_compare"))
        self._service = service
        self._context = resolved
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)
        header, self.step_combo = self._build_header_card(
            "网络对比", "Netlist Compare · 参考网络表（ref）", resolved.job,
            step=resolved.step, steps=resolved.steps, on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh, stacked_context=True,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        self.validation_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)
        root.addWidget(self.validation_banner)
        self._build_range(root)
        self._build_results(root)
        root.addLayout(self._build_footer("开始对比", on_ok=self._on_compare, on_cancel=self._on_cancel))
        self.bind_standard_shortcuts(on_confirm=self._on_compare, on_cancel=self._on_cancel)
        self._populate_steps(resolved)
        self.finalize_window(720, 540, min_w=620, min_h=440)

    def _card(self, root: QVBoxLayout, title: str, stretch: int = 0) -> tuple[QVBoxLayout, QHBoxLayout]:
        card = QFrame(self)
        card.setProperty("card", True)
        root.addWidget(card, stretch)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.sm)
        heading = QHBoxLayout()
        heading.setSpacing(SPACING.sm)
        label = QLabel(title, card)
        label.setProperty("role", "sectionTitle")
        heading.addWidget(label)
        layout.addLayout(heading)
        return layout, heading

    def _build_range(self, root: QVBoxLayout) -> None:
        layout, heading = self._card(root, "对比范围")
        heading.addWidget(make_help_badge("默认选择原稿与单片。检出短路或开路时，自动打开 Genesis 高亮视图。", self))
        heading.addStretch()
        note = QLabel("将用当前网络表更新两侧的参考网络表", self)
        note.setProperty("role", "secondary")
        heading.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(SPACING.xs)
        self.ref_combo = QComboBox(self)
        self.target_combo = QComboBox(self)
        for label, combo in (("参考 Step", self.ref_combo), ("目标 Step", self.target_combo)):
            if combo is self.target_combo:
                row.addSpacing(SPACING.sm)
                row.addWidget(QLabel("↔", self))
                row.addSpacing(SPACING.sm)
            row.addWidget(QLabel(label, self))
            combo.setMinimumWidth(120)
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            combo.currentTextChanged.connect(self._on_param_changed)
            row.addWidget(combo, 1)
        layout.addLayout(row)
        self.hint_label = QLabel(self)
        self.hint_label.setProperty("role", "secondary")
        layout.addWidget(self.hint_label)

    def _build_results(self, root: QVBoxLayout) -> None:
        layout, heading = self._card(root, "对比结果", 1)
        self.summary_label = QLabel(self)
        self.summary_label.setProperty("role", "secondary")
        self.summary_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self.summary_label, 1)
        self.btn_copy = CopyButton("复制结果", self)
        self.btn_copy.clicked.connect(lambda: self.btn_copy.copy(self.detail.toPlainText()))
        heading.addWidget(self.btn_copy)
        self.detail = QPlainTextEdit(self)
        self.detail.setReadOnly(True)
        install_smooth_scroll(self.detail)
        layout.addWidget(self.detail, 1)

    def _populate_steps(self, context: NetlistCompareContext) -> None:
        config = load_step_naming_config()
        for combo, role in ((self.ref_combo, ROLE_ORIG), (self.target_combo, ROLE_EDIT)):
            selected = resolve_step_by_role(context.steps, role, config)
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItems(list(context.steps))
                combo.setCurrentIndex(combo.findText(selected) if selected else -1)
        self._on_param_changed()

    def _on_param_changed(self, _text: str = "") -> None:
        self.feedback_banner.set_banner("info", "")
        self.validation_banner.set_banner("info", "")
        self.summary_label.setText("尚未对比")
        self.summary_label.setToolTip("")
        self.detail.clear()
        self.btn_copy.setEnabled(False)
        ref, target = self.ref_combo.currentText().strip(), self.target_combo.currentText().strip()
        hint = ""
        if not ref or not target:
            hint = "未匹配到默认原稿或单片，请手动选择参考和目标 Step。"
        elif ref.casefold() == target.casefold():
            hint = "参考与目标 Step 不能相同。"
        self.hint_label.setText(hint)
        self.hint_label.setVisible(bool(hint))

    def _on_step_changed(self, step: str) -> None:
        if not self._busy:
            self._on_param_changed()
            self.reload_step_context(step, "正在读取 Step…", self._populate_steps)

    def _on_refresh(self) -> None:
        if not self._busy:
            self._on_param_changed()
            self.reload_step_context(None, "正在刷新工单…", self._populate_steps)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy, self.step_combo, self.ref_combo, self.target_combo, self.btn_refresh, self.btn_cancel, self.btn_ok,
        )
        self.status_label.setText(text)

    def _on_compare(self) -> None:
        if self._busy:
            return
        self._on_param_changed()
        ref, target = self.ref_combo.currentText().strip(), self.target_combo.currentText().strip()
        if not ref or not target or ref.casefold() == target.casefold():
            self.validation_banner.set_banner("warn", self.hint_label.text())
            control = self.ref_combo if not ref else self.target_combo
            control.setFocus()
            shake_widget(control)
            return
        request = NetlistCompareRequest(self._context.job, ref, target)
        self._set_busy(True, "正在更新参考网络表并对比…")
        self.run_async(
            lambda: self._service.run(request), on_success=self._show_result,
            on_error=lambda exc: self._show_result(NetlistCompareResult(False, message=f"网络对比失败：{exc}")),
        )

    def _show_result(self, result: NetlistCompareResult) -> None:
        self._set_busy(False)
        report = result.report
        if not result.ok or report is None:
            self.feedback_banner.set_banner("danger", result.message or "未取得网络对比报告。")
            return
        if report.has_defects:
            summary = f"短路 {report.short_count} 处 · 开路 {report.broken_count} 处"
            lines = [f"{self._context.job} · {report.ref_step} ↔ {report.target_step}（{summary}）"]
            lines.extend(format_netlist_mismatch_lines(report))
            lines.append("已在 Genesis 打开 Netlist Compare 高亮视图。" if report.genesis_page_opened
                         else "未能自动打开 Genesis 高亮视图，请手动核对。")
            self.feedback_banner.set_banner("danger", "检出网络差异，请核对下方映射和 Genesis 中的实际位置。")
        else:
            summary = "0 短路 · 0 开路"
            lines = [f"{self._context.job} · {report.ref_step} ↔ {report.target_step}", "未检出短路与开路。"]
            self.feedback_banner.set_banner("success", "网络对比通过，未检出短路与开路。")
        self.summary_label.setText(summary)
        self.summary_label.setToolTip(summary)
        self.detail.setPlainText("\n".join(lines))
        self.btn_copy.setEnabled(True)
