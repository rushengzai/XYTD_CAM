"""跑单体图前端窗体（默认 0 选中、单栏极简选层、平滑滚轮）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.makedwg import group_layers_for_makedwg, sort_layers_for_makedwg

from .base_dialog import (
    BaseToolDialog,
    make_checkbox_badge,
    make_layer_type_badge,
    style_checkbox_badge,
)
from .contracts import (
    LayerMeta,
    MakeDwgContext,
    MakeDwgRequest,
    MakeDwgResult,
    MakeDwgServiceProtocol,
)
from .tokens import APP_TITLE_MAKEDWG, BRAND_NAME, COLORS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "LayerMeta",
    "MakeDwgContext",
    "MakeDwgRequest",
    "MakeDwgResult",
    "MakeDwgServiceProtocol",
    "MakeDwgWindow",
    "_PreviewMockService",
]


class _GroupHeaderWidget(QFrame):
    """图层列表分组小标题（不可勾选，与单体图画布按组分行一一对应）。"""

    def __init__(self, title: str, count: int, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("layerGroupHeader")
        self.setStyleSheet(
            f"QFrame#layerGroupHeader {{ background-color: {COLORS.bg_subtle};"
            f"border-radius: {RADII.badge}px; }}"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        row.setSpacing(SPACING.sm)

        title_lbl = QLabel(title, self)
        title_lbl.setProperty("role", "sectionTitle")
        row.addWidget(title_lbl)
        row.addStretch(1)

        count_lbl = QLabel(f"{count} 层", self)
        count_lbl.setProperty("role", "muted")
        row.addWidget(count_lbl)


class _LayerRowWidget(QFrame):
    """单行图层勾选控件。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.layer = layer
        self._checked = checked
        self._on_toggle = on_toggle
        self.setObjectName("layerRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(SPACING.sm)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_label = QLabel(layer.name, self)
        name_label.setProperty("role", "mono")
        row.addWidget(name_label, 1)

        if layer.context.lower() == "board":
            b = QLabel("板层", self)
            b.setProperty("badge", "board")
            row.addWidget(b)
        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)
        if layer.side.lower() == "bottom":
            m = QLabel("镜像", self)
            m.setProperty("badge", "mirror")
            row.addWidget(m)

        self._refresh_visual()

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh_visual()

    def _refresh_visual(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        if self._checked:
            self.setStyleSheet(
                f"QFrame#layerRow {{ background-color: {COLORS.bg_selected};"
                f"border-radius: {RADII.control}px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#layerRow {{ background-color: transparent;"
                f"border-radius: {RADII.control}px; }}"
            )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_toggle(self.layer.name)
            event.accept()
            return
        super().mousePressEvent(event)


class _MakeDwgDialog(BaseToolDialog):
    """跑单体图对话框：清爽单栏、默认 0 选中、快捷一键勾层。"""

    def __init__(
        self,
        service: MakeDwgServiceProtocol,
        context: MakeDwgContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(APP_TITLE_MAKEDWG, parent, version=module_version("makedwg"))
        self._service = service
        self._context = context
        self._layers: List[LayerMeta] = list(sort_layers_for_makedwg(context.layers))
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._group_headers: List[str] = []

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(580, 560, min_w=500, min_h=460)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        output_name = f"{self._context.step.lower()}-dwg"
        header, self.step_combo = self._build_header_card(
            APP_TITLE_MAKEDWG,
            f"{BRAND_NAME} · 输出 {output_name}",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
        )
        root.addWidget(header)
        root.addWidget(self._build_layers_card(), 1)
        root.addLayout(
            self._build_footer(
                "生成单体图",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_layers_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top_row = QHBoxLayout()
        title = QLabel("选择输出图层", card)
        title.setProperty("role", "sectionTitle")
        self.count_label = QLabel("", card)
        self.count_label.setProperty("badge", "neutral")
        top_row.addWidget(title)
        top_row.addStretch(1)
        top_row.addWidget(self.count_label, 0, Qt.AlignVCenter)
        layout.addLayout(top_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_input = QLineEdit(card)
        self.search_input.setPlaceholderText("筛选层名…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._rebuild_layer_list)
        filter_row.addWidget(self.search_input, 1)

        for text, handler in (
            ("线路", self._select_signal_layers),
            ("板层", self._select_board_layers),
            ("清空", self._clear_selection),
        ):
            btn = QPushButton(text, card)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            filter_row.addWidget(btn)
        layout.addLayout(filter_row)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)
        return card

    def _rebuild_layer_list(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self.layer_list.clear()
        self._row_widgets.clear()
        self._group_headers.clear()

        filtered = [
            layer for layer in self._layers
            if not keyword or keyword in layer.name.lower()
        ]
        for _group_id, group_title, group_layers in group_layers_for_makedwg(filtered):
            header_widget = _GroupHeaderWidget(group_title, len(group_layers), self.layer_list)
            header_item = QListWidgetItem(self.layer_list)
            header_item.setFlags(Qt.NoItemFlags)
            header_item.setSizeHint(header_widget.sizeHint())
            self.layer_list.addItem(header_item)
            self.layer_list.setItemWidget(header_item, header_widget)
            self._group_headers.append(group_title)

            for layer in group_layers:
                row_widget = _LayerRowWidget(
                    layer, layer.name in self._selected, self._toggle_layer, self.layer_list
                )
                item = QListWidgetItem(self.layer_list)
                item.setSizeHint(row_widget.sizeHint())
                self.layer_list.addItem(item)
                self.layer_list.setItemWidget(item, row_widget)
                self._row_widgets[layer.name] = row_widget

        self._update_count_state()

    def _toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        widget = self._row_widgets.get(name)
        if widget is not None:
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        for name, widget in self._row_widgets.items():
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda layer: layer.context.lower() == "board")

    def _select_signal_layers(self) -> None:
        self._apply_selection(
            lambda layer: layer.context.lower() == "board"
            and layer.layer_type.lower() in {"signal", "power_ground", "mixed"}
        )

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _layer: False)

    def _update_count_state(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
        if not self._busy:
            self.status_label.setText("请选择要排版的图层" if count == 0 else f"已选 {count} 个图层")

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        sub = getattr(self, "_header_subtitle_label", None)
        if clean and sub is not None:
            sub.setText(f"{BRAND_NAME} · 输出 {clean.lower()}-dwg")

    def get_selected_layers(self) -> List[str]:
        return [layer.name for layer in self._layers if layer.name in self._selected]

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        self.search_input.setEnabled(not busy)
        self.layer_list.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("生成中…" if busy else "生成单体图")
        self.status_label.setText(status_text or ("处理中…" if busy else "就绪"))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if self._busy:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        target_step = self._current_step()
        self._set_busy(True, f"正在生成 {target_step} 单体图（{len(selected)} 层）…")
        try:
            result = self._service.run(
                MakeDwgRequest(
                    job=self._context.job,
                    step=target_step,
                    selected_layers=tuple(selected),
                )
            )
        except Exception as exc:
            self._set_busy(False, "执行失败")
            QMessageBox.critical(self, "执行失败", str(exc))
            return

        self._set_busy(False, result.message or "完成")
        if not result.ok:
            QMessageBox.critical(self, "执行失败", result.message or "生成单体图失败。")
            return
        self.accept()


class MakeDwgWindow:
    """跑单体图窗体封装。"""

    def __init__(
        self,
        service: MakeDwgServiceProtocol,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _MakeDwgDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewMockService:
    """无 Genesis 环境下的本地预览模拟服务。"""

    def load_context(self) -> MakeDwgContext:
        return MakeDwgContext(
            job="XYTD-2026-0088",
            step="edit",
            layers=(
                LayerMeta("gbl", "board", "signal", "bottom"),
                LayerMeta("steel", "misc", "document", "none"),
                LayerMeta("gto", "board", "silk_screen", "top"),
                LayerMeta("cb", "board", "solder_mask", "bottom"),
                LayerMeta("gtl", "board", "signal", "top"),
                LayerMeta("ym-2", "board", "solder_mask", "bottom"),
                LayerMeta("gbs", "board", "solder_mask", "bottom"),
                LayerMeta("tape", "misc", "document", "none"),
                LayerMeta("ly2", "board", "solder_mask", "bottom"),
                LayerMeta("drl", "board", "drill", "none"),
                LayerMeta("gko", "board", "rout", "none"),
                LayerMeta("ct", "board", "solder_mask", "top"),
                LayerMeta("gts", "board", "solder_mask", "top"),
                LayerMeta("gbo", "board", "silk_screen", "bottom"),
                LayerMeta("l2", "board", "signal", "inner"),
                LayerMeta("ly1", "board", "solder_mask", "top"),
                LayerMeta("ym-1", "board", "solder_mask", "top"),
            ),
            steps=("orig", "edit", "set", "pnl"),
        )

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        QMessageBox.information(
            None,
            "预览模式",
            f"预览提交成功！\nJOB: {request.job}\nSTEP: {request.step}\n"
            f"已选 {len(request.selected_layers)} 层：\n" + ", ".join(request.selected_layers),
        )
        return MakeDwgResult(
            ok=True,
            output_layer=f"{request.step}-dwg",
            processed_layers=request.selected_layers,
            message="预览完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        MakeDwgWindow(_PreviewMockService()).show()
