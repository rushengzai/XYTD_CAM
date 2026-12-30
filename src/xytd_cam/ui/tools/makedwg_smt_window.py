"""生成贴片图前端窗体：继承 MakeDwgWindow，仅展示四个固定 GW 源层，采用内联横幅与状态栏反馈。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from xytd_cam.modules.makedwg.layout import CLEAR_BOX_BASE, filter_smt_layers, smt_output_layers
from xytd_cam.modules.makedwg.smt_bom import TableLayoutError, plan_table, read_bom_file

from ..widgets.base_dialog import SegmentedControl, _ElidedStatusLabel
from xytd_cam.contracts import LayerMeta, MakeDwgContext, SmtBom
from .smt_bom_dialog import SmtBomDialog
from .makedwg_window import MakeDwgWindow, _DwgProgress, _LayerRowWidget
from ..theme.tokens import APP_TITLE_MAKEDWG_SMT, MOTION
from ..widgets.window_utils import CollapsibleReveal

__all__ = ["MakeDwgSmtWindow"]

_SMT_BOTTOM_NAMES = frozenset(("gw-gbp", "gw-gbo"))


class MakeDwgSmtWindow(MakeDwgWindow):
    """生成贴片图对话框：仅展示 GW-GTP/GW-GTO/GW-GBP/GW-GBO，按丝印/锡膏输出 <STEP>-smt-silk、<STEP>-smt-paste 并导出 <JOB>-贴片图.dxf。"""

    def __init__(
        self,
        service: Any,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
        *,
        progress: Optional[Dict[Tuple[str, str], _DwgProgress]] = None,
    ) -> None:
        self._last_reserve_pct = 40
        super().__init__(service, context, parent, progress=progress)

    def _window_size_spec(self) -> Tuple[int, int, int, int]:
        return (640, 640, 560, 560)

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

    def _output_names(self, step: str) -> Tuple[str, ...]:
        return smt_output_layers(step)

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

    def _build_config_card_extra(self, card: QFrame, layout: QVBoxLayout) -> None:
        bom_group = QVBoxLayout()
        bom_group.setSpacing(4)
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(6)
        mode_lbl = QLabel("BOM 方式", card)
        mode_lbl.setProperty("role", "secondary")
        self.bom_mode = SegmentedControl(
            (("无 BOM", "none"), ("导入 Excel", "excel"), ("上方留白", "reserve")),
            card,
        )
        self.bom_mode.setToolTip("选择无 BOM、从 Excel 框选导入，或在图框上方留白供后续手动粘贴")
        self.bom_mode.changed.connect(self._on_bom_mode_changed)
        mode_row.addWidget(mode_lbl, 0, Qt.AlignVCenter)
        mode_row.addWidget(self.bom_mode, 1, Qt.AlignVCenter)
        bom_group.addLayout(mode_row)

        self._bom_detail_box = QWidget(card)
        detail = QHBoxLayout(self._bom_detail_box)
        detail.setContentsMargins(0, 0, 0, 0)
        detail.setSpacing(6)
        self.bom_label = _ElidedStatusLabel(parent=self._bom_detail_box)
        self.bom_label.setTextFormat(Qt.PlainText)
        self.bom_label.setProperty("role", "secondary")
        self.bom_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        detail.addWidget(self.bom_label, 1, Qt.AlignVCenter)

        self.btn_bom = QPushButton("重选 Excel", self._bom_detail_box)
        self.btn_bom.setProperty("variant", "ghost")
        self.btn_bom.setAutoDefault(False)
        self.btn_bom.setCursor(Qt.PointingHandCursor)
        self.btn_bom.clicked.connect(self._browse_bom)
        detail.addWidget(self.btn_bom, 0, Qt.AlignVCenter)

        self.reserve = QComboBox(self._bom_detail_box)
        for percent in range(30, 71, 10):
            self.reserve.addItem(f"预留 {percent}%", percent)
        self.reserve.setToolTip("在图框上方留空，供后续手动粘贴 BOM")
        self.reserve.activated.connect(self._reserve_bom)
        detail.addWidget(self.reserve, 0, Qt.AlignVCenter)

        self.btn_remove_bom = QPushButton("移除", self._bom_detail_box)
        self.btn_remove_bom.setProperty("variant", "ghost")
        self.btn_remove_bom.setCursor(Qt.PointingHandCursor)
        self.btn_remove_bom.setAutoDefault(False)
        self.btn_remove_bom.clicked.connect(lambda: self._apply_bom(None))
        detail.addWidget(self.btn_remove_bom, 0, Qt.AlignVCenter)

        self._bom_detail_reveal = CollapsibleReveal(
            self._bom_detail_box,
            card,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        bom_group.addWidget(self._bom_detail_reveal)
        layout.addLayout(bom_group)

    def _bom_mode_value(self) -> str:
        if self._bom is None:
            return "none"
        return "reserve" if self._bom.reserve_pct else "excel"

    def _on_bom_mode_changed(self, mode: str) -> None:
        if self._busy or self._blocked:
            return
        if mode == "none":
            self._apply_bom(None)
        elif mode == "reserve":
            if not (self._bom and self._bom.reserve_pct):
                self._apply_bom(SmtBom(reserve_pct=self._last_reserve_pct))
        elif mode == "excel":
            if not (self._bom and not self._bom.reserve_pct):
                self._browse_bom()

    def _sync_action_buttons(self, action=""):
        super()._sync_action_buttons(action)
        if not hasattr(self, "bom_mode"):
            return
        ready = not self._busy and not self._blocked
        bom = self._bom
        mode = self._bom_mode_value()
        if self.bom_mode.currentData() != mode:
            self.bom_mode.setCurrentData(mode, animate=self.isVisible(), emit_signal=False)
        self.bom_mode.setEnabled(ready)
        is_excel = mode == "excel"
        is_reserve = mode == "reserve"
        self.btn_bom.setVisible(is_excel)
        self.btn_bom.setEnabled(ready)
        self.btn_remove_bom.setVisible(is_excel)
        self.btn_remove_bom.setEnabled(ready)
        self.reserve.setVisible(is_reserve)
        if is_reserve and bom is not None:
            self._last_reserve_pct = bom.reserve_pct
            idx = self.reserve.findData(bom.reserve_pct)
            if idx >= 0:
                self.reserve.setCurrentIndex(idx)
        self.reserve.setEnabled(ready)
        self.frame_toggle.set_enabled(ready and not bom)
        if is_reserve and bom is not None:
            self.bom_label.setText(f"图框上方预留 {bom.reserve_pct}% 区域")
            self.bom_label.setToolTip("图框上方留白，移除或切回「无 BOM」后可关闭图框")
        elif is_excel and bom is not None:
            text = f"{len(bom.rows)} 行 × {len(bom.rows[0])} 列 · {bom.source}"
            self.bom_label.setText(text)
            self.bom_label.setToolTip(f"BOM · {text}\n切回「无 BOM」后可关闭图框")
        else:
            self.bom_label.setText("BOM · 可选")
            self.bom_label.setToolTip("选择导入 Excel 或上方留白后将自动启用标准图框")
        has_detail = bom is not None
        if has_detail and self._bom_detail_reveal.is_revealed():
            self._bom_detail_reveal.sync_height()
        else:
            self._bom_detail_reveal.set_revealed(has_detail)
        self._sync_content_height()

    def _reserve_bom(self, index):
        pct = self.reserve.itemData(index)
        if pct:
            self._last_reserve_pct = int(pct)
            self._apply_bom(SmtBom(reserve_pct=int(pct)))
        else:
            self._apply_bom(None)

    def _apply_bom(self, bom):
        if self._busy or self._blocked or self._bom == bom:
            return
        message = "BOM 已更新，请预览并生成贴片图" if bom else "已移除 BOM，请重新生成"
        if bom and not bom.reserve_pct and self._options.bom_placement != "auto":
            # 上一张表的偏好可能使新表无法打开预览，导入时恢复为自动，便于重新选择。
            try:
                plan_table(bom, CLEAR_BOX_BASE, self._options.bom_placement)
            except TableLayoutError:
                self._options = replace(self._options, bom_placement="auto")
                message = "原 BOM 位置放不下新表，已切换为自动，请预览确认"
        self._bom = bom
        self._resolved_bom_placement = ""
        self._update_layout_summary()
        if bom:
            self._frame_config = replace(self._frame_config, enabled=True)
            self.frame_toggle.set_checked(True)
            self._refresh_frame_summary()
        # 旧画布的分列与参考框可能已不适用。保留图层归属，重新生成后再允许导出。
        self._exported = False
        self._generated_layer = self._canvas_digest = self._frame_digest = ""
        self._generated_layers = ()
        self._generated_from = frozenset()
        self.hide_result_banner()
        self._save_progress()
        self._sync_stage_ui()
        self.btn_restart.setVisible(bool(self._selected or bom))
        self._set_status(message)

    def _browse_bom(self):
        if self._busy or self._blocked:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择 Excel BOM", self.dir_card.output_dir(),
                                              "Excel 工作簿 (*.xlsx *.xls *.xlsm)")
        if not path:
            self._sync_action_buttons()
            return
        self._set_busy(True, "正在读取 Excel BOM…")

        def loaded(sheets):
            self._set_busy(False)
            dialog = SmtBomDialog(sheets, Path(path).name, self)
            try:
                if dialog.show_modal() == dialog.Accepted:
                    self._apply_bom(dialog.bom)
                else:
                    self._sync_action_buttons()
            finally:
                dialog.deleteLater()

        def failed(exc):
            self._set_busy(False, "BOM 未更改")
            self.validation_banner.set_banner("warn", f"读取 Excel 失败，{exc}")

        self._clear_validation()
        self.run_async(lambda: read_bom_file(path), on_success=loaded, on_error=failed)

    def _rebuild_layer_list(self) -> None:
        super()._rebuild_layer_list()
        if not hasattr(self, "validation_banner"):
            return
        if not self._visible_layers():
            self.validation_banner.set_banner(
                "warn", "当前料号缺少贴片图固定源层（GW-GTP、GW-GTO、GW-GBP、GW-GBO），无法生成贴片图。",
            )
        elif self.validation_banner.isVisible() and "固定源层" in self.validation_banner.label.text():
            self.validation_banner.set_banner("info", "")

    def on_theme_changed(self, theme: str) -> None:
        super().on_theme_changed(theme)
        if hasattr(self, "bom_mode"):
            self.bom_mode.update()
