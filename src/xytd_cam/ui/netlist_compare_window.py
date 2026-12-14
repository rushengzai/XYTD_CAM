"""网络对比前端窗体：按录制命令链打开 Genesis Netlist Compare 窗口。"""

from __future__ import annotations

import os
import sys
from typing import Optional

from PyQt5.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.ui.contracts import (
    NetlistCompareContext,
    NetlistCompareRequest,
    NetlistCompareResult,
    NetlistCompareServiceProtocol,
)
from xytd_cam.ui.tokens import COLORS, FONTS, SPACING, module_version
from xytd_cam.ui.window_utils import bring_to_front, ensure_qt_app

from .base_dialog import BaseToolDialog

__all__ = [
    "NetlistCompareContext",
    "NetlistCompareRequest",
    "NetlistCompareResult",
    "NetlistCompareServiceProtocol",
    "NetlistCompareWindow",
    "_PreviewNetlistCompareService",
]

_RULE_TEXT = (
    "使用原生 Genesis 网络对比命令对比 orig（原稿）与 edit（编辑后）两个 Step："
    "打开 Genesis 自带的 Netlist Compare 窗口显示结果，不依赖外部旧脚本、不在本窗体复刻结果表。"
)


class _NetlistCompareDialog(BaseToolDialog):
    """网络对比对话框：检测 orig/edit 就绪态并一键打开 Genesis 对比窗口。"""

    def __init__(
        self,
        service: NetlistCompareServiceProtocol,
        context: NetlistCompareContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("网络对比", parent, version=module_version("netlist_compare"))
        self._service = service
        self._context = context

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            "网络对比",
            "Netlist Compare · orig ↔ edit · 结果由 Genesis 窗口显示",
            context.job,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_layout.setSpacing(SPACING.sm)

        intro = QLabel(_RULE_TEXT, card)
        intro.setWordWrap(True)
        intro.setProperty("role", "secondary")
        card_layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(SPACING.sm)
        self.job_label = QLabel(context.job or "—", card)
        self.job_label.setProperty("role", "muted")
        form.addRow("JOB", self.job_label)
        step_label = QLabel("orig ↔ edit", card)
        step_label.setProperty("role", "muted")
        form.addRow("对比 Step", step_label)
        card_layout.addLayout(form)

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
        self.finalize_window(520, 320, min_w=460, min_h=280)

    def _refresh_state(self) -> None:
        self.job_label.setText(self._context.job or "—")
        if self._context.error_message:
            text, color = self._context.error_message, COLORS.status_danger_fg
        elif self._context.missing_steps:
            missing = "、".join(self._context.missing_steps)
            text = f"缺少对比所需 Step：{missing}（需要 orig 与 edit），请补齐后点击「刷新」。"
            color = COLORS.status_danger_fg
        elif not self._context.job:
            text, color = "未取到有效料号，请先在 Genesis 中打开工单后点击「刷新」。", COLORS.status_danger_fg
        else:
            text, color = "orig 与 edit 已就绪，点击「开始对比」将在 Genesis 中打开对比窗口。", COLORS.text_secondary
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


class NetlistCompareWindow:
    """网络对比窗体封装。"""

    def __init__(
        self,
        service: NetlistCompareServiceProtocol,
        context: Optional[NetlistCompareContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _NetlistCompareDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _NetlistCompareDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewNetlistCompareService:
    """无 Genesis 环境下的网络对比预览服务。"""

    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext:
        return NetlistCompareContext("2P43217A0", step or "edit", ("orig", "edit"))

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        return NetlistCompareResult(True, request.job, message="已打开 Genesis 网络对比窗口（orig ↔ edit）。")


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        NetlistCompareWindow(_PreviewNetlistCompareService()).show()
