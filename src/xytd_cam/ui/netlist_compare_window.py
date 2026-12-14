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
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.ui.contracts import (
    NetlistCompareContext,
    NetlistCompareRequest,
    NetlistCompareResult,
    NetlistCompareServiceProtocol,
)
from xytd_cam.ui.tokens import SPACING, module_version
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
    "按录制命令链对比 orig（原稿）与 edit（编辑后）两个 Step 的网络："
    "打开 Genesis 自带的 Netlist Compare 窗口显示结果，不在本窗体复刻结果表。"
    "ver 为脚本版本参数，录制中为空；一般留空即可。"
)


class _NetlistCompareDialog(BaseToolDialog):
    """网络对比对话框：JOB + ver 输入 + 一键运行，结果由 Genesis 弹窗显示。"""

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
        self.ver_edit = QLineEdit(card)
        self.ver_edit.setPlaceholderText("脚本版本 ver（录制为空，可留空）")
        form.addRow("版本 ver", self.ver_edit)
        step_label = QLabel("orig ↔ edit", card)
        step_label.setProperty("role", "muted")
        form.addRow("对比 Step", step_label)
        card_layout.addLayout(form)

        hint = QLabel("对比 Step 与所有命令参数均按现场录制固定，不可改。", card)
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        card_layout.addWidget(hint)
        card_layout.addStretch(1)
        root.addWidget(card, 1)

        root.addLayout(self._build_footer(
            "开始对比", cancel_text="关闭", on_ok=self._on_run, on_cancel=self._on_cancel,
        ))

        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(520, 340, min_w=460, min_h=300)

    def _on_run(self) -> None:
        if self._busy:
            return
        job = self._context.job
        if not job:
            self.status_label.setText("未取到有效料号")
            return
        self._set_busy(True, "正在执行网络对比命令链…")
        request = NetlistCompareRequest(job=job, ver=self.ver_edit.text())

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
        for widget in (self.ver_edit, self.btn_cancel, self.btn_refresh):
            if widget is not None:
                widget.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy)
            self.btn_ok.setText("执行中…" if busy else "开始对比")
        self.status_label.setText(text or ("执行中…" if busy else ""))
        QApplication.processEvents()

    def on_theme_changed(self, _theme: str) -> None:
        pass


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
