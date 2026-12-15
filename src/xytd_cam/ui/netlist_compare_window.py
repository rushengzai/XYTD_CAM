"""网络对比前端窗体：按录制命令链打开 Genesis Netlist Compare 窗口。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import (
    ROLE_EDIT,
    ROLE_ORIG,
    load_step_naming_config,
    primary_step_name,
    resolve_step_by_role,
)
from xytd_cam.ui.contracts import (
    NetlistCompareContext,
    NetlistCompareRequest,
    NetlistCompareResult,
)
from xytd_cam.ui.tokens import COLORS, FONTS, SPACING, module_version
from xytd_cam.ui.window_utils import ensure_qt_app

from .base_dialog import BaseToolDialog, make_help_badge, repolish

__all__ = [
    "NetlistCompareContext",
    "NetlistCompareRequest",
    "NetlistCompareResult",
    "NetlistCompareWindow",
]

_RULE_TOOLTIP = (
    "调用原生 Genesis 网络对比命令对比原稿与单片（如 orig ↔ edit 或 net ↔ pcs），\n"
    "结果直接打开 Genesis 自带 Netlist Compare 窗口显示。"
)


class NetlistCompareWindow(BaseToolDialog):
    """网络对比对话框：自动识别原稿与单片 Step 并一键打开 Genesis 对比窗口。"""

    def __init__(
        self,
        service: Any,
        context: Optional[NetlistCompareContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("网络对比", parent, version=module_version("netlist_compare"))
        self._service = service
        self._context = resolved_context

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            "网络对比",
            "原稿 ↔ 单片",
            resolved_context.job,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("对比基准", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        card_layout.addLayout(top)

        pair_row = QHBoxLayout()
        pair_row.setSpacing(SPACING.sm)
        self.orig_badge = QLabel("orig", card)
        arrow = QLabel("↔", card)
        arrow.setProperty("role", "muted")
        self.edit_badge = QLabel("edit", card)
        pair_row.addWidget(self.orig_badge, 0, Qt.AlignVCenter)
        pair_row.addWidget(arrow, 0, Qt.AlignVCenter)
        pair_row.addWidget(self.edit_badge, 0, Qt.AlignVCenter)
        pair_row.addStretch(1)
        card_layout.addLayout(pair_row)

        self.state_label = QLabel("", card)
        self.state_label.setWordWrap(True)
        card_layout.addWidget(self.state_label)
        card_layout.addStretch(1)
        root.addWidget(card, 1)

        root.addLayout(self._build_footer(
            "开始对比", cancel_text="关闭", on_ok=self._on_run, on_cancel=self._on_cancel,
        ))

        self._refresh_state()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(480, 240, min_w=440, min_h=220)

    def _set_step_badge(self, badge: QLabel, name: str, ok: bool) -> None:
        badge.setText(f"{name} · 就绪" if ok else f"{name} · 缺失")
        repolish(badge, badge="board" if ok else "danger")

    def _refresh_state(self) -> None:
        naming = load_step_naming_config()
        missing_set = {item.strip().lower() for item in self._context.missing_steps}
        has_job = bool(self._context.job) and not self._context.error_message
        resolved_orig = (
            self._context.orig_step.strip()
            or (resolve_step_by_role(self._context.steps, ROLE_ORIG, naming) if self._context.steps else None)
            or ""
        )
        resolved_edit = (
            self._context.edit_step.strip()
            or (resolve_step_by_role(self._context.steps, ROLE_EDIT, naming) if self._context.steps else None)
            or ""
        )
        orig_label = resolved_orig or primary_step_name(ROLE_ORIG, naming)
        edit_label = resolved_edit or primary_step_name(ROLE_EDIT, naming)
        orig_ok = has_job and bool(resolved_orig) and orig_label.lower() not in missing_set
        edit_ok = has_job and bool(resolved_edit) and edit_label.lower() not in missing_set
        self._set_step_badge(self.orig_badge, orig_label, orig_ok)
        self._set_step_badge(self.edit_badge, edit_label, edit_ok)
        if self._context.error_message:
            text, color = self._context.error_message, COLORS.status_danger_fg
        elif self._context.missing_steps:
            missing = "、".join(self._context.missing_steps)
            text = f"缺少对比 Step：{missing}，补齐后点「刷新」，或在工作台设置中调整 Step 命名"
            color = COLORS.status_danger_fg
        elif not self._context.job:
            text, color = "未检测到工单，请先在 Genesis 打开料号后点「刷新」", COLORS.status_danger_fg
        else:
            text, color = f"{orig_label} 与 {edit_label} 已就绪，结果将在 Genesis 对比窗口显示", COLORS.text_secondary
        self.state_label.setText(text)
        self.state_label.setStyleSheet(
            f"color: {color}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready)
        if not self._busy and not self._context.ready:
            self.status_label.setText(text.splitlines()[0])

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在刷新工单上下文…")

        def _on_ok(context: NetlistCompareContext) -> None:
            self._context = context
            self.update_header_job(context.job)
            self._set_busy(False, "")
            self._refresh_state()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        self.run_async(lambda: self._service.load_context(), on_success=_on_ok, on_error=_on_err)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        job = self._context.job
        if not job:
            self.status_label.setText("未取到有效料号")
            return
        self._set_busy(True, "正在执行原生网络对比命令…")
        request = NetlistCompareRequest(job=job)

        def _on_ok(result: NetlistCompareResult) -> None:
            self._set_busy(False, "")
            if not result.ok:
                self.show_error("网络对比失败", result.message or "执行失败。")
                return
            self.status_label.setText((result.message or "已完成").splitlines()[0])

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("网络对比失败", str(exc))

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for widget in (self.btn_cancel, self.btn_refresh):
            if widget is not None:
                widget.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and self._context.ready)
            self.btn_ok.setText("执行中…" if busy else "开始对比")
        self.status_label.setText(text or ("执行中…" if busy else ""))
        QApplication.processEvents()

    def on_theme_changed(self, _theme: str) -> None:
        self._refresh_state()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewNetlistCompareService

        NetlistCompareWindow(_PreviewNetlistCompareService()).show_modal()
