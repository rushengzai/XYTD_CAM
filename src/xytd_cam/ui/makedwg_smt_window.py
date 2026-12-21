"""跑贴片图前端窗体：继承 MakeDwgWindow，仅展示四个固定 GW 源层，采用内联横幅与状态栏反馈。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtWidgets import QWidget

from xytd_cam.core.makedwg_layout import SMT_FIXED_LAYERS, filter_smt_layers

from .base_dialog import StatusBanner
from .contracts import LayerMeta, MakeDwgContext
from .makedwg_window import MakeDwgWindow, _DwgProgress, _LayerRowWidget
from .tokens import APP_TITLE_MAKEDWG_SMT

__all__ = ["MakeDwgSmtWindow", "SMT_VISIBLE_LAYERS"]

SMT_VISIBLE_LAYERS = SMT_FIXED_LAYERS
_SMT_BOTTOM_NAMES = frozenset(("gw-gbp", "gw-gbo"))


class MakeDwgSmtWindow(MakeDwgWindow):
    """跑贴片图对话框：仅展示 GW-GTP/GW-GTO/GW-GBP/GW-GBO，输出 {step}-smt 并导出 <JOB>-贴片图.dxf。"""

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
            # 位于输出面板与结果条之前，仅在缺层或未选目录时展开。
            insert_index = max(0, root.indexOf(self.result_card))
            root.insertWidget(insert_index, self.warning_banner)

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
