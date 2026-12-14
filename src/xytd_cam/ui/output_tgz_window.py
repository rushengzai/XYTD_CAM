"""输出 TGZ 前端窗体（紧凑自适应、去除冗余静态盒）。"""
from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtWidgets import QSizePolicy, QWidget

from .base_dialog import BaseToolDialog, ToggleOptionRow, make_card, make_label, vbox
from .contracts import OutputTgzContext, OutputTgzRequest
from .export_widgets import OutputDirCard, format_file_size
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_ToggleOptionRow = ToggleOptionRow


class OutputTgzWindow(BaseToolDialog):
    """输出 TGZ 对话框：确认输出目录与选项后一键导出完整归档。"""

    def __init__(self, service: Any, context: Optional[OutputTgzContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("输出 TGZ", parent, version=module_version("output_tgz"))
        self._service, self._context = service, context

        header, _ = self._build_header_card("输出 TGZ", f"归档 {context.archive_filename}", context.job)
        self.dir_card = OutputDirCard(context.default_output_dir, title="TGZ 输出目录", parent=self,
                                      job=context.job, enable_auto_sort=True, on_changed=self.hide_result_banner)
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        lay.addWidget(make_label("导出选项", card, role="sectionTitle"))
        self.opt_overwrite = ToggleOptionRow("覆盖同名 TGZ 文件", checked=True, tooltip="目标文件已存在时自动覆盖",
                                             on_change=lambda _c: self.hide_result_banner(), parent=card)
        self.opt_save_first = ToggleOptionRow("导出前保存当前工单", checked=False, tooltip="防止未保存修改遗漏",
                                              on_change=lambda _c: self.hide_result_banner(), parent=card)
        lay.addWidget(self.opt_overwrite)
        lay.addWidget(self.opt_save_first)
        vbox(header, self.dir_card, card, self._build_result_banner(), self._build_footer("导出 TGZ", on_ok=self._on_export),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(540, min_w=460, auto_height=True)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(busy, "导出 TGZ", "导出中…", not busy, text,
                             self.dir_card, self.opt_overwrite, self.opt_save_first, self.btn_cancel, default_busy_status="正在导出…")

    def _on_export(self) -> None:
        if self._busy:
            return
        output_dir = self.require_output_dir("请先选择料号文件夹或 TGZ 输出目录。")
        if not output_dir:
            return
        req = OutputTgzRequest(
            job=self._context.job, output_dir=output_dir, overwrite=self.opt_overwrite.is_checked(),
            save_before_export=self.opt_save_first.is_checked(), auto_sort=self.dir_card.auto_sort_enabled(),
        )

        def _fmt(res):
            size_txt = f"（{format_file_size(res.file_size_bytes)}）" if res.file_size_bytes > 0 else ""
            target = res.output_file or res.output_dir
            self.adjustSize()
            return f"导出成功：{target}{size_txt}", target

        self.exec_export("正在导出 TGZ 归档…", lambda: self._service.run(req), _fmt, default_err="TGZ 导出失败。")
