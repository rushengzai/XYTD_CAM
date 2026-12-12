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

from .base_dialog import (
    BaseToolDialog,
    make_checkbox_badge,
    make_layer_type_badge,
    style_checkbox_badge,
)
from .contracts import (
    LayerMeta,
    MakeDwgContext,
    MakeDwgExportRequest,
    MakeDwgExportResult,
    MakeDwgRequest,
    MakeDwgResult,
    MakeDwgServiceProtocol,
)
from .export_widgets import OutputDirCard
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


class _LayerRowWidget(QFrame):
    """单行图层勾选控件（含左侧松绿选中/悬停激活竖条）。"""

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
        self._hovered = False
        self._on_toggle = on_toggle
        self.setObjectName("layerRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(SPACING.sm)

        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 20)
        row.addWidget(self._indicator)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_label = QLabel(layer.name, self)
        name_label.setProperty("role", "mono")
        name_label.setStyleSheet("background: transparent; border: none;")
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
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#layerRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
        )
        self._indicator.setStyleSheet(
            f"background-color: {bar}; border-radius: 2px; border: none;"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh_visual()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh_visual()
        super().leaveEvent(event)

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
        self._layers: List[LayerMeta] = list(context.layers)
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._filter_btns: List[QPushButton] = []
        self._generated_step = ""
        self._generated_layer = ""

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(620, 560, min_w=540, min_h=460)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        output_name = f"{self._context.step.lower()}-dwg"
        header, self.step_combo = self._build_header_card(
            APP_TITLE_MAKEDWG,
            f"输出 {output_name}",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        root.addWidget(self._build_layers_card(), 1)
        root.addWidget(self._build_export_panel())
        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "生成单体图",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_export_panel(self) -> QWidget:
        """生成单体图后按需展开的导出面板（方便先在 Genesis 检查/微调后再导出入 DWG）。"""
        self.export_panel = QWidget(self)
        self.export_panel.setVisible(False)
        layout = QVBoxLayout(self.export_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.sm)

        self.dir_card = OutputDirCard(
            "",
            title="导出单体图 DXF（→ DWG）",
            parent=self.export_panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        layout.addWidget(self.dir_card)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(2, 0, 2, 0)
        action_row.setSpacing(SPACING.sm)
        self.export_layer_badge = QLabel("", self.export_panel)
        self.export_layer_badge.setProperty("badge", "brand")
        export_hint = QLabel("可在 Genesis 中检查微调后导出", self.export_panel)
        export_hint.setProperty("role", "muted")
        self.btn_export_dwg = QPushButton("导出单体图", self.export_panel)
        self.btn_export_dwg.setProperty("variant", "primary")
        self.btn_export_dwg.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_export_dwg.clicked.connect(self._on_export_dwg)
        action_row.addWidget(self.export_layer_badge, 0, Qt.AlignVCenter)
        action_row.addWidget(export_hint, 1, Qt.AlignVCenter)
        action_row.addWidget(self.btn_export_dwg, 0, Qt.AlignVCenter)
        layout.addLayout(action_row)
        return self.export_panel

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
        self.count_label.setProperty("badge", "count")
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
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            filter_row.addWidget(btn)
            self._filter_btns.append(btn)
        layout.addLayout(filter_row)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)

        self.empty_label = QLabel("未匹配到符合条件的图层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)
        return card

    def _rebuild_layer_list(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self.layer_list.clear()
        self._row_widgets.clear()

        for layer in self._layers:
            if keyword and keyword not in layer.name.lower():
                continue
            row_widget = _LayerRowWidget(
                layer, layer.name in self._selected, self._toggle_layer, self.layer_list
            )
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(row_widget.sizeHint())
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row_widget)
            self._row_widgets[layer.name] = row_widget

        has_rows = self.layer_list.count() > 0
        self.layer_list.setVisible(has_rows)
        self.empty_label.setVisible(not has_rows)
        self._update_count_state()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._row_widgets.values():
            row._refresh_visual()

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
        self.count_label.setProperty("badge", "countActive" if count > 0 else "count")
        self.count_label.style().unpolish(self.count_label)
        self.count_label.style().polish(self.count_label)
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
        if not self._busy:
            self.status_label.setText("")

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        sub = getattr(self, "_header_subtitle_label", None)
        if clean and sub is not None:
            sub.setText(f"输出 {clean.lower()}-dwg")

    def get_selected_layers(self) -> List[str]:
        return [layer.name for layer in self._layers if layer.name in self._selected]

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        self.search_input.setEnabled(not busy)
        self.layer_list.setEnabled(not busy)
        for btn in self._filter_btns:
            btn.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.dir_card.set_enabled(not busy)
        self.btn_export_dwg.setEnabled((not busy) and bool(self._generated_layer))
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            if busy:
                self.btn_ok.setText("处理中…")
            else:
                self.btn_ok.setText("重新生成单体图" if self._generated_layer else "生成单体图")
        self.status_label.setText(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _fit_height_for_export_panel(self) -> None:
        cur_w = self.width()
        screen = QApplication.primaryScreen()
        max_h = int(screen.availableGeometry().height() * 0.88) if screen is not None else 760
        target_h = min(max(self.height(), 680), max_h)
        if target_h > self.height():
            self.resize(cur_w, target_h)

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        self._set_busy(True, "正在从 Genesis 刷新工单与图层列表…")

        def _on_ok(new_ctx: MakeDwgContext) -> None:
            old_job = self._context.job
            self._context = new_ctx
            self._layers = list(new_ctx.layers)
            valid_names = {layer.name for layer in self._layers}
            self._selected &= valid_names
            self.update_header_job(new_ctx.job)
            if self.step_combo is not None:
                self.step_combo.blockSignals(True)
                self.step_combo.clear()
                steps = list(new_ctx.steps) or ([new_ctx.step] if new_ctx.step else [])
                if new_ctx.step and new_ctx.step not in steps:
                    steps.insert(0, new_ctx.step)
                self.step_combo.addItems(steps)
                if new_ctx.step in steps:
                    self.step_combo.setCurrentText(new_ctx.step)
                self.step_combo.blockSignals(False)
                self._on_step_changed(self._current_step())
            if old_job.lower() != new_ctx.job.lower():
                self._generated_step = ""
                self._generated_layer = ""
                self.export_panel.setVisible(False)
                self.dir_card.set_job(new_ctx.job)
            self._rebuild_layer_list()
            self._set_busy(False, f"已刷新：{new_ctx.job.upper()} / {new_ctx.step}（{len(self._layers)} 层）")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "刷新失败")
            self.show_error("刷新失败", str(exc))

        self.run_async(self._service.load_context, on_success=_on_ok, on_error=_on_err)

    def _on_confirm(self) -> None:
        if self._busy:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        target_step = self._current_step()
        req = MakeDwgRequest(
            job=self._context.job,
            step=target_step,
            selected_layers=tuple(selected),
        )
        self.hide_result_banner()
        self._set_busy(True, f"正在生成 {target_step} 单体图（{len(selected)} 层）…")

        def _on_ok(result: MakeDwgResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "生成单体图失败。")
                return
            self._generated_step = target_step
            self._generated_layer = result.output_layer or f"{target_step}-dwg"
            self.export_layer_badge.setText(self._generated_layer)
            self.export_panel.setVisible(True)
            if self.btn_ok is not None:
                self.btn_ok.setProperty("variant", "")
                self.btn_ok.setDefault(False)
                self.btn_ok.style().unpolish(self.btn_ok)
                self.btn_ok.style().polish(self.btn_ok)
            self.btn_export_dwg.setDefault(True)
            self._fit_height_for_export_panel()
            self._set_busy(False, f"已生成 {self._generated_layer}，可在 Genesis 自由调整后再点击下方导出")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_export_dwg(self) -> None:
        if self._busy or not self._generated_layer:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或导出目录。")
            return
        self.dir_card.remember_current_dir()
        req = MakeDwgExportRequest(
            job=self._context.job,
            step=self._generated_step or self._current_step(),
            output_layer=self._generated_layer,
            output_dir=output_dir,
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.hide_result_banner()
        self._set_busy(True, f"正在导出 {self._generated_layer}.dxf…")

        def _on_ok(result: MakeDwgExportResult) -> None:
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "单体图 DXF 导出失败。")
                return
            target_open = result.exported_file or result.output_dir or output_dir
            self.show_result_banner(
                f"单体图已导出 → {result.exported_file or result.output_dir or output_dir}",
                target_open,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.export_dwg(req), on_success=_on_ok, on_error=_on_err)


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

    def open_modeless(self) -> _MakeDwgDialog:
        self.dialog.open_modeless()
        return self.dialog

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
                LayerMeta("fr4-b", "misc", "signal", "bottom"),
            ),
            steps=("orig", "edit", "set", "pnl"),
        )

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        return MakeDwgResult(
            ok=True,
            output_layer=f"{request.step}-dwg",
            processed_layers=request.selected_layers,
            message="预览生成完成",
        )

    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        base = request.output_dir.rstrip("/\\")
        dst_dir = f"{base}/A0/DWG" if request.auto_sort else base
        dst_file = f"{dst_dir}/{request.step}-dwg.dxf"
        return MakeDwgExportResult(
            ok=True,
            output_dir=dst_dir,
            exported_file=dst_file,
            sorted_paths=(dst_file,),
            message="预览导出完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        MakeDwgWindow(_PreviewMockService()).show()
