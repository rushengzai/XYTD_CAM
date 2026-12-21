"""输出 TGZ 前端窗体（紧凑自适应、去除冗余静态盒）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, StatusBanner, ToggleOptionRow
from .contracts import (
    OutputTgzContext,
    OutputTgzRequest,
    OutputTgzResult,
)
from .export_widgets import OutputDirCard, format_file_size
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget

__all__ = [
    "OutputTgzContext",
    "OutputTgzRequest",
    "OutputTgzResult",
    "OutputTgzWindow",
    "_ToggleOptionRow",
]

# 兼容旧引用别名
_ToggleOptionRow = ToggleOptionRow


class OutputTgzWindow(BaseToolDialog):
    """输出 TGZ 对话框：确认输出目录与选项后一键导出完整归档。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputTgzContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("输出 TGZ", parent, version=module_version("output_tgz"))
        self._service = service
        self._context = resolved_context

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(560, min_w=520, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            "输出 TGZ",
            f"归档 {self._context.archive_filename}",
            self._context.job,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)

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

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        prev_job = self._context.job
        self._set_busy(True, "正在刷新工单上下文…")

        def _on_loaded(new_ctx: OutputTgzContext) -> None:
            self._context = new_ctx
            self.update_header_job(new_ctx.job)
            subtitle_lbl = getattr(self, "_header_subtitle_label", None)
            if subtitle_lbl is not None:
                subtitle = f"归档 {new_ctx.archive_filename}" if new_ctx.archive_filename else ""
                subtitle_lbl.setText(subtitle)
                subtitle_lbl.setVisible(bool(subtitle))
            job_changed = (prev_job or "").strip().lower() != (new_ctx.job or "").strip().lower()
            prev_default_dir = self.dir_card._default_dir
            if new_ctx.default_output_dir:
                self.dir_card._default_dir = new_ctx.default_output_dir
            if job_changed:
                self.dir_card.set_job(new_ctx.job)
            if (
                not self.dir_card.auto_sort_enabled()
                and new_ctx.default_output_dir
                and (not self.dir_card.output_dir() or self.dir_card.output_dir() == prev_default_dir)
            ):
                self.dir_card.reset_default()
            self._set_busy(False, f"已刷新：{new_ctx.job.upper()} · {new_ctx.archive_filename}")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        self.run_async(self._service.load_context, on_success=_on_loaded, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        if self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy,
            self.dir_card,
            self.opt_overwrite,
            self.opt_save_first,
            self.btn_refresh,
            self.btn_cancel,
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy)
            self.btn_ok.setText("导出中…" if busy else "导出 TGZ")
        status_text = text or ("正在导出…" if busy else "")
        self.status_label.setText(status_text)
        self.status_label.setToolTip(status_text)
        QApplication.processEvents()

    def _clear_validation(self) -> None:
        if hasattr(self, "validation_banner"):
            was_visible = not self.validation_banner.isHidden()
            self.validation_banner.set_banner("info", "")
            if was_visible:
                self.adjustSize()

    def hide_result_banner(self) -> None:
        super().hide_result_banner()
        self._clear_validation()

    def _on_export(self) -> None:
        if self._busy:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            self.validation_banner.set_banner("warn", "请先选择料号文件夹或 TGZ 输出目录。")
            self.dir_card.path_input.setFocus()
            shake_widget(self.dir_card.path_input)
            self.adjustSize()
            return
        self._clear_validation()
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
            if not result.output_file or result.file_size_bytes <= 0:
                self._set_busy(False, "未确认导出文件")
                self.show_error("导出失败", "未收到本次非空 TGZ 归档信息，请先核对输出目录。")
                return
            size_text = f"（{format_file_size(result.file_size_bytes)}）"
            self.show_result_banner(
                f"导出成功：{result.output_file or result.output_dir}{size_text}",
                result.output_file or result.output_dir,
            )
            self.adjustSize()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputTgzService

        OutputTgzWindow(_PreviewOutputTgzService()).show_modal()
