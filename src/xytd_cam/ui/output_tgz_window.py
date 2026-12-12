"""输出 TGZ 前端窗体（紧凑自适应、去除冗余静态盒）。"""

from __future__ import annotations

import os
import sys
from typing import Optional

from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, ToggleOptionRow
from .contracts import (
    OutputTgzContext,
    OutputTgzRequest,
    OutputTgzResult,
    OutputTgzServiceProtocol,
)
from .export_widgets import OutputDirCard, format_file_size
from .tokens import BRAND_NAME, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "OutputTgzContext",
    "OutputTgzRequest",
    "OutputTgzResult",
    "OutputTgzServiceProtocol",
    "OutputTgzWindow",
    "_PreviewOutputTgzService",
    "_ToggleOptionRow",
]

# 兼容旧引用别名
_ToggleOptionRow = ToggleOptionRow


class _OutputTgzDialog(BaseToolDialog):
    """输出 TGZ 对话框：确认输出目录与选项后一键导出完整归档。"""

    def __init__(
        self,
        service: OutputTgzServiceProtocol,
        context: OutputTgzContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("输出 TGZ", parent, version=module_version("output_tgz"))
        self._service = service
        self._context = context

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(540, min_w=460, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            "输出 TGZ",
            f"归档 {self._context.archive_filename}",
            self._context.job,
        )
        root.addWidget(header)

        self.dir_card = OutputDirCard(
            self._context.default_output_dir,
            title="TGZ 输出目录",
            parent=self,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        root.addWidget(self.dir_card)
        root.addWidget(self._build_options_card())
        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "导出 TGZ",
                cancel_text="关闭",
                on_ok=self._on_export,
                on_cancel=self._on_cancel,
            )
        )

    def _build_options_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        title = QLabel("导出选项", card)
        title.setProperty("role", "sectionTitle")
        layout.addWidget(title)

        self.opt_overwrite = ToggleOptionRow(
            "覆盖同名 TGZ 文件",
            checked=True,
            tooltip="目标文件已存在时自动覆盖",
            on_change=lambda _c: self.hide_result_banner(),
            parent=card,
        )
        self.opt_save_first = ToggleOptionRow(
            "导出前保存当前工单",
            checked=False,
            tooltip="防止未保存修改遗漏",
            on_change=lambda _c: self.hide_result_banner(),
            parent=card,
        )
        layout.addWidget(self.opt_overwrite)
        layout.addWidget(self.opt_save_first)
        return card

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self.dir_card.set_enabled(not busy)
        self.opt_overwrite.set_enabled(not busy)
        self.opt_save_first.set_enabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy)
            self.btn_ok.setText("导出中…" if busy else "导出 TGZ")
        self.status_label.setText(text or ("正在导出…" if busy else ""))
        QApplication.processEvents()

    def _on_export(self) -> None:
        if self._busy:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或 TGZ 输出目录。")
            return
        self.dir_card.remember_current_dir()
        req = OutputTgzRequest(
            job=self._context.job,
            output_dir=output_dir,
            overwrite=self.opt_overwrite.is_checked(),
            save_before_export=self.opt_save_first.is_checked(),
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.result_card.setVisible(False)
        self._set_busy(True, "正在导出 TGZ 归档…")

        def _on_ok(result: OutputTgzResult) -> None:
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "TGZ 导出失败。")
                return
            size_text = f"（{format_file_size(result.file_size_bytes)}）" if result.file_size_bytes > 0 else ""
            self.show_result_banner(
                f"导出成功：{result.output_file or result.output_dir}{size_text}",
                result.output_file or result.output_dir,
            )
            self.adjustSize()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


class OutputTgzWindow:
    """输出 TGZ 窗体封装。"""

    def __init__(
        self,
        service: OutputTgzServiceProtocol,
        context: Optional[OutputTgzContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _OutputTgzDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _OutputTgzDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewOutputTgzService:
    """无 Genesis 环境下的输出 TGZ 预览服务。"""

    def load_context(self) -> OutputTgzContext:
        return OutputTgzContext(
            job="1s43463a0",
            step="pnl",
            default_output_dir="D:/job/1S43463A0/1S43463A0_CAM/",
            archive_filename="1s43463a0.tgz",
        )

    def run(self, request: OutputTgzRequest) -> OutputTgzResult:
        out_dir = request.output_dir.rstrip("/") + "/"
        return OutputTgzResult(
            ok=True,
            output_dir=out_dir,
            output_file=f"{out_dir}{request.job}.tgz",
            file_size_bytes=2_684_354,
            message="预览导出完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        OutputTgzWindow(_PreviewOutputTgzService()).show()
