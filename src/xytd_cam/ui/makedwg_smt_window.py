"""生成贴片图前端窗体：继承 MakeDwgWindow，仅展示四个固定 GW 源层，采用内联横幅与状态栏反馈。"""

from __future__ import annotations

import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QPushButton, QSizePolicy, QWidget

from xytd_cam.core.makedwg_layout import SMT_FIXED_LAYERS, filter_smt_layers
from xytd_cam.core.smt_excel import read_bom_file

from .base_dialog import StatusBanner, _ElidedStatusLabel
from .contracts import LayerMeta, MakeDwgContext, SmtBom
from .smt_bom_dialog import SmtBomDialog
from .makedwg_window import MakeDwgWindow, _DwgProgress, _LayerRowWidget
from .tokens import APP_TITLE_MAKEDWG_SMT, SPACING

__all__ = ["MakeDwgSmtWindow", "SMT_VISIBLE_LAYERS"]

SMT_VISIBLE_LAYERS = SMT_FIXED_LAYERS
_SMT_BOTTOM_NAMES = frozenset(("gw-gbp", "gw-gbo"))


class MakeDwgSmtWindow(MakeDwgWindow):
    """生成贴片图对话框：仅展示 GW-GTP/GW-GTO/GW-GBP/GW-GBO，输出 {step}-smt 并导出 <JOB>-贴片图.dxf。"""

    def __init__(
        self,
        service: Any,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
        *,
        progress: Optional[Dict[Tuple[str, str], _DwgProgress]] = None,
    ) -> None:
        super().__init__(service, context, parent, progress=progress)

    def _tool_id(self) -> str:
        return "makedwg_smt"

    def _title_text(self) -> str:
        return APP_TITLE_MAKEDWG_SMT

    def _drawing_label(self) -> str:
        return "贴片图"

    def _frame_variant(self) -> str:
        return "smt"

    def _output_suffix(self) -> str:
        return "-smt"

    def _export_dir_title(self) -> str:
        return "导出贴片图 DXF（→ DWG）"

    def _enable_layer_search(self) -> bool:
        return False

    def _layer_empty_text(self) -> str:
        return "当前料号未检测到贴片图固定源层（GW-GTP / GW-GTO / GW-GBP / GW-GBO）"

    def _layer_card_actions(self):
        return (
            ("全选", self._select_all_visible),
            ("清空", self._clear_selection),
        )

    def _visible_layers(self) -> List[LayerMeta]:
        return list(filter_smt_layers(self._layers))

    def _select_all_visible(self) -> None:
        self._apply_selection(lambda _layer: True)

    def _make_layer_row(self, layer: LayerMeta) -> _LayerRowWidget:
        return _LayerRowWidget(
            layer,
            layer.name in self._selected,
            self._toggle_layer,
            self.layer_list,
            force_mirror=layer.name.strip().lower() in _SMT_BOTTOM_NAMES,
        )

    def _build_layout(self) -> None:
        super()._build_layout()
        self.warning_banner = StatusBanner(self)
        root = self.layout()
        if root is not None:
            row = QHBoxLayout()
            row.setSpacing(SPACING.sm)
            self.bom_label = _ElidedStatusLabel(parent=self)
            self.bom_label.setTextFormat(Qt.PlainText)
            self.bom_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row.addWidget(self.bom_label, 1)
            self.btn_bom = QPushButton("导入 Excel BOM", self)
            self.btn_bom.setAutoDefault(False)
            self.btn_bom.setCursor(Qt.PointingHandCursor)
            self.btn_bom.clicked.connect(self._browse_bom)
            row.addWidget(self.btn_bom)
            self.reserve = QComboBox(self)
            self.reserve.addItem("手动预留", 0)
            for percent in range(30, 71, 10):
                self.reserve.addItem(f"预留 {percent}%", percent)
            self.reserve.setToolTip("在图框上方留空，供后续手动粘贴 BOM")
            self.reserve.activated.connect(self._reserve_bom)
            row.addWidget(self.reserve)
            self.btn_remove_bom = QPushButton("移除", self)
            self.btn_remove_bom.setCursor(Qt.PointingHandCursor)
            self.btn_remove_bom.setAutoDefault(False)
            self.btn_remove_bom.clicked.connect(lambda: self._apply_bom(None))
            row.addWidget(self.btn_remove_bom)
            root.insertLayout(root.indexOf(self._layer_card) + 1, row)
            # 位于输出面板与结果条之前，仅在缺层或未选目录时展开。
            insert_index = max(0, root.indexOf(self.result_card))
            root.insertWidget(insert_index, self.warning_banner)

    def _sync_action_buttons(self, action=""):
        super()._sync_action_buttons(action)
        if not hasattr(self, "btn_bom"):
            return
        ready = not self._busy and not self._blocked
        bom = self._bom
        self.btn_bom.setEnabled(ready)
        self.btn_remove_bom.setVisible(bom is not None)
        self.btn_remove_bom.setEnabled(ready)
        self.reserve.setVisible(not bom or bool(bom.reserve_pct))
        self.reserve.setCurrentIndex(self.reserve.findData(bom.reserve_pct if bom else 0))
        self.reserve.setEnabled(ready)
        self.frame_toggle.set_enabled(ready and not bom)
        self.bom_label.setText("BOM · 可选" if not bom else (
            f"BOM · 上方预留 {bom.reserve_pct}%" if bom.reserve_pct else
            f"BOM · {len(bom.rows)} 行 × {len(bom.rows[0])} 列 · {bom.source}"))
        self.bom_label.setToolTip((self.bom_label.text() + "\n移除 BOM 后可关闭图框") if bom else
                                  "自动识别或用鼠标框选导入范围，确认后启用图框")

    def _reserve_bom(self, index):
        pct = self.reserve.itemData(index)
        self._apply_bom(SmtBom(reserve_pct=pct) if pct else None)

    def _apply_bom(self, bom):
        if self._busy or self._blocked or self._bom == bom:
            return
        self._bom = bom
        if bom:
            self._frame_config = replace(self._frame_config, enabled=True)
            self.frame_toggle.set_checked(True)
            self._refresh_frame_summary()
        # 旧画布的分列与参考框可能已不适用。保留图层归属，重新生成后再允许导出。
        self._exported = False
        self._generated_layer = self._canvas_digest = self._frame_digest = ""
        self._generated_from = frozenset()
        self.hide_result_banner()
        self._save_progress()
        self._sync_stage_ui()
        self.btn_restart.setVisible(bool(self._selected or bom))
        self._set_status("BOM 已更新，请预览并生成贴片图" if bom else "已移除 BOM，请重新生成")

    def _browse_bom(self):
        if self._busy or self._blocked:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择 Excel BOM", self.dir_card.output_dir(),
                                              "Excel 工作簿 (*.xlsx *.xls *.xlsm)")
        if not path:
            return
        self._set_busy(True, "正在读取 Excel BOM…")

        def loaded(sheets):
            self._set_busy(False)
            dialog = SmtBomDialog(sheets, Path(path).name, self)
            try:
                if dialog.show_modal() == dialog.Accepted:
                    self._apply_bom(dialog.bom)
            finally:
                dialog.deleteLater()

        def failed(exc):
            self._set_busy(False, "BOM 未更改")
            self.validation_banner.set_banner("warn", f"读取 Excel 失败，{exc}")

        self._clear_validation()
        self.run_async(lambda: read_bom_file(path), on_success=loaded, on_error=failed)

    def _on_dir_changed(self) -> None:
        super()._on_dir_changed()
        if hasattr(self, "warning_banner"):
            self.warning_banner.set_banner("info", "")

    def _warn_missing_output_dir(self) -> None:
        text = "请先选择料号文件夹或导出目录。"
        self.warning_banner.set_banner("warn", text)
        self._set_status(text)
        self.dir_card.path_input.setFocus()

    def _rebuild_layer_list(self) -> None:
        super()._rebuild_layer_list()
        if not hasattr(self, "warning_banner"):
            return
        if not self._visible_layers():
            self.warning_banner.set_banner(
                "warn", "当前料号缺少贴片图固定源层（GW-GTP、GW-GTO、GW-GBP、GW-GBO），无法生成贴片图。",
            )
        elif self.warning_banner.isVisible() and "固定源层" in self.warning_banner.label.text():
            self.warning_banner.set_banner("info", "")

    def on_theme_changed(self, theme: str) -> None:
        super().on_theme_changed(theme)
        if hasattr(self, "warning_banner"):
            self.warning_banner.refresh()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewMockService

        MakeDwgSmtWindow(_PreviewMockService(frame_variant="smt")).show_modal()
