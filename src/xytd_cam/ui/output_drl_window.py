"""钻带输出前端窗体（默认 0 选中、仅显示钻孔属性图层、涨缩预设与文件名实时预览）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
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
    SegmentedControl,
    ToggleOptionRow,
    make_checkbox_badge,
    make_layer_type_badge,
    make_scale_spin,
    style_checkbox_badge,
)
from .contracts import (
    LayerMeta,
    OutputDrlContext,
    OutputDrlRequest,
    OutputDrlResult,
    OutputDrlServiceProtocol,
)
from .export_widgets import OutputDirCard
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "OutputDrlContext",
    "OutputDrlRequest",
    "OutputDrlResult",
    "OutputDrlServiceProtocol",
    "OutputDrlWindow",
    "_PreviewOutputDrlService",
    "format_drill_filename",
]


def format_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    """按料号、层名与万分比涨缩标识生成钻带文件名。"""
    x_ppm = round((x_scale - 1.0) * 10000.0, 1)
    y_ppm = round((y_scale - 1.0) * 10000.0, 1)
    base = f"{job.strip().upper()} {layer.strip().upper()}_"
    if abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6:
        return f"{base}.DRL"
    return f"{base}X{x_ppm:+.1f}Y{y_ppm:+.1f}.DRL"


class _DrlLayerRow(QFrame):
    """钻带输出图层勾选行（含左侧松绿选中/悬停指示条）。"""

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
        self.setObjectName("drlRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(SPACING.sm)

        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 20)
        row.addWidget(self._indicator)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_lbl = QLabel(layer.name, self)
        name_lbl.setProperty("role", "mono")
        name_lbl.setStyleSheet("background: transparent; border: none;")
        row.addWidget(name_lbl, 1)

        if layer.layer_type.lower() == "drill":
            badge = QLabel("钻孔", self)
            badge.setProperty("badge", "board")
            row.addWidget(badge)
        else:
            badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
            if badge is not None:
                row.addWidget(badge)

        self._refresh()

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh()

    def _refresh(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        if self._checked:
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#drlRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
        )
        self._indicator.setStyleSheet(
            f"background-color: {bar}; border-radius: 2px; border: none;"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_toggle(self.layer.name)
            event.accept()
            return
        super().mousePressEvent(event)


class _OutputDrlDialog(BaseToolDialog):
    """钻带输出对话框：默认 0 选中、仅显示钻孔属性图层，支持快捷全选与涨缩预设。"""

    def __init__(
        self,
        service: OutputDrlServiceProtocol,
        context: OutputDrlContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("钻带输出", parent, version=module_version("output_drl"))
        self._service = service
        self._context = context
        self._layers: List[LayerMeta] = [
            item for item in context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected: Set[str] = set()
        self._rows: Dict[str, _DrlLayerRow] = {}
        self._quick_btns: List[QPushButton] = []

        self._build_layout()
        self._rebuild_layer_list()
        self._update_filename_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(820, 600, min_w=680, min_h=500)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻带输出",
            "Excellon NC · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_panel(), 5)
        root.addLayout(body, 1)

        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "导出钻带",
                cancel_text="关闭",
                on_ok=self._on_export,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("钻孔图层", card)
        title.setProperty("role", "sectionTitle")
        self.count_label = QLabel("", card)
        self.count_label.setProperty("badge", "count")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.count_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_input = QLineEdit(card)
        self.search_input.setPlaceholderText("筛选层名…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._rebuild_layer_list)
        filter_row.addWidget(self.search_input, 1)

        for label, handler in (
            ("全选", self._select_drill_layers),
            ("清空", self._clear_selection),
        ):
            btn = QPushButton(label, card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            filter_row.addWidget(btn)
            self._quick_btns.append(btn)
        layout.addLayout(filter_row)

        self.dedup_hint = QLabel("导出前只对已勾选的钻孔层，在 edit、pnl 各执行一次删除重孔（不可撤销）", card)
        self.dedup_hint.setProperty("role", "muted")
        self.dedup_hint.setWordWrap(True)
        layout.addWidget(self.dedup_hint)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)

        self.empty_label = QLabel("未匹配到符合条件的钻孔图层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)
        return card

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.md)

        self.dir_card = OutputDirCard(
            self._context.default_output_dir,
            title="钻带输出目录",
            parent=panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        layout.addWidget(self.dir_card)

        opt_card = QFrame(panel)
        opt_card.setProperty("card", True)
        opt_layout = QVBoxLayout(opt_card)
        opt_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        opt_layout.setSpacing(SPACING.sm)

        title = QLabel("机台与涨缩参数", opt_card)
        title.setProperty("role", "sectionTitle")
        opt_layout.addWidget(title)

        m_row = QHBoxLayout()
        m_lbl = QLabel("钻孔机台", opt_card)
        m_lbl.setProperty("role", "secondary")
        self.machine_input = QLineEdit(self._context.default_machine or "lt_excellon", opt_card)
        self.machine_input.textChanged.connect(lambda _t: self.hide_result_banner())
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.machine_input, 1)
        opt_layout.addLayout(m_row)

        s_row = QHBoxLayout()
        s_row.setSpacing(6)
        sx_lbl = QLabel("X 涨缩", opt_card)
        sx_lbl.setProperty("role", "secondary")
        self.x_scale_spin = make_scale_spin(opt_card)
        self.x_scale_spin.valueChanged.connect(self._on_param_changed)
        sy_lbl = QLabel("Y 涨缩", opt_card)
        sy_lbl.setProperty("role", "secondary")
        self.y_scale_spin = make_scale_spin(opt_card)
        self.y_scale_spin.valueChanged.connect(self._on_param_changed)
        s_row.addWidget(sx_lbl)
        s_row.addWidget(self.x_scale_spin, 1)
        s_row.addWidget(sy_lbl)
        s_row.addWidget(self.y_scale_spin, 1)
        opt_layout.addLayout(s_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        btn_orig = QPushButton("原大 1.0000", opt_card)
        btn_orig.setProperty("variant", "pill")
        btn_orig.setCursor(QCursor(Qt.PointingHandCursor))
        btn_orig.clicked.connect(lambda: self._apply_preset(1.0, 1.0))
        btn_common = QPushButton("常用 X+1.0 / Y+3.0", opt_card)
        btn_common.setProperty("variant", "pill")
        btn_common.setCursor(QCursor(Qt.PointingHandCursor))
        btn_common.clicked.connect(lambda: self._apply_preset(1.0001, 1.0003))
        self._quick_btns.extend((btn_orig, btn_common))
        preset_row.addWidget(btn_orig)
        preset_row.addWidget(btn_common, 1)
        opt_layout.addLayout(preset_row)

        ang_row = QHBoxLayout()
        ang_lbl = QLabel("旋转角度", opt_card)
        ang_lbl.setProperty("role", "secondary")
        self.angle_combo = SegmentedControl(
            (("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)),
            opt_card,
        )
        self.angle_combo.changed.connect(lambda _v: self.hide_result_banner())
        ang_row.addWidget(ang_lbl)
        ang_row.addWidget(self.angle_combo, 1)
        opt_layout.addLayout(ang_row)

        self.opt_mirror = ToggleOptionRow(
            "镜像输出钻带",
            checked=False,
            on_change=lambda _c: self.hide_result_banner(),
            parent=opt_card,
        )
        opt_layout.addWidget(self.opt_mirror)

        prev_box = QFrame(opt_card)
        prev_box.setProperty("ruleBox", True)
        p_layout = QVBoxLayout(prev_box)
        p_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        p_layout.setSpacing(4)
        p_head = QLabel("输出文件名预览", prev_box)
        p_head.setProperty("role", "secondary")
        self.preview_label = QLabel("", prev_box)
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet(
            f"font-family: '{FONTS.mono}'; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.brand_fg}; font-weight: 600;"
        )
        p_layout.addWidget(p_head)
        p_layout.addWidget(self.preview_label)
        opt_layout.addWidget(prev_box)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel

    def _on_param_changed(self, *_args) -> None:
        self.hide_result_banner()
        self._update_filename_preview()

    def _apply_preset(self, sx: float, sy: float) -> None:
        self.hide_result_banner()
        self.x_scale_spin.setValue(sx)
        self.y_scale_spin.setValue(sy)
        self._update_filename_preview()

    def _update_filename_preview(self) -> None:
        selected = self.get_selected_layers()
        sx = float(self.x_scale_spin.value())
        sy = float(self.y_scale_spin.value())
        if not selected:
            self.preview_label.setText("请在左侧勾选钻孔图层")
            return
        names = [format_drill_filename(self._context.job, layer, sx, sy) for layer in selected[:3]]
        if len(selected) > 3:
            names.append(f"… 共 {len(selected)} 个文件")
        self.preview_label.setText("\n".join(names))

    def _rebuild_layer_list(self) -> None:
        kw = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self.layer_list.clear()
        self._rows.clear()
        if not self._layers:
            self.layer_list.setVisible(False)
            self.empty_label.setText("当前工单未检测到钻孔属性图层")
            self.empty_label.setVisible(True)
            self._update_count()
            return
        for layer in self._layers:
            if kw and kw not in layer.name.lower():
                continue
            row = _DrlLayerRow(layer, layer.name in self._selected, self._toggle_select, self.layer_list)
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(row.sizeHint())
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row)
            self._rows[layer.name] = row
        has_rows = self.layer_list.count() > 0
        self.layer_list.setVisible(has_rows)
        self.empty_label.setText("未匹配到符合条件的钻孔图层")
        self.empty_label.setVisible(not has_rows)
        self._update_count()

    def _toggle_select(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()

    def _select_drill_layers(self) -> None:
        self._apply_selection(lambda l: l.layer_type.lower() == "drill")

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self.preview_label.setStyleSheet(
            f"font-family: '{FONTS.mono}'; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.brand_fg}; font-weight: 600;"
        )

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        self.count_label.setProperty("badge", "countActive" if count > 0 else "count")
        self.count_label.style().unpolish(self.count_label)
        self.count_label.style().polish(self.count_label)
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
        if not self._busy:
            self.status_label.setText("")

    def get_selected_layers(self) -> Tuple[str, ...]:
        return tuple(layer.name for layer in self._layers if layer.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self.dir_card.set_enabled(not busy)
        self.opt_mirror.set_enabled(not busy)
        controls = [
            self.search_input,
            self.layer_list,
            *self._quick_btns,
            self.machine_input,
            self.x_scale_spin,
            self.y_scale_spin,
            self.angle_combo,
            self.btn_cancel,
        ]
        if self.step_combo is not None:
            controls.append(self.step_combo)
        for w in controls:
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("导出中…" if busy else "导出钻带")
        self.status_label.setText(text or ("正在导出…" if busy else ""))
        QApplication.processEvents()

    def _on_export(self) -> None:
        if self._busy:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或钻带输出目录。")
            return
        self.dir_card.remember_current_dir()
        machine = self.machine_input.text().strip()
        if not machine:
            QMessageBox.warning(self, "提示", "请填写钻孔机台名称（如 lt_excellon）。")
            return
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        req = OutputDrlRequest(
            job=self._context.job,
            step=step,
            output_dir=output_dir,
            layers=selected,
            machine=machine,
            x_scale=round(float(self.x_scale_spin.value()), 4),
            y_scale=round(float(self.y_scale_spin.value()), 4),
            mirror=self.opt_mirror.is_checked(),
            angle=int(self.angle_combo.currentData() or 0),
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.result_card.setVisible(False)
        self._set_busy(True, f"正在导出 {len(selected)} 个钻孔层…")

        def _on_ok(result: OutputDrlResult) -> None:
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "钻带导出失败。")
                return
            count = len(result.exported_files) or len(selected)
            self.show_result_banner(
                f"成功导出 {count} 个钻带文件 → {result.output_dir or output_dir}",
                result.output_dir or output_dir,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


class OutputDrlWindow:
    """钻带输出窗体封装。"""

    def __init__(
        self,
        service: OutputDrlServiceProtocol,
        context: Optional[OutputDrlContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _OutputDrlDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _OutputDrlDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewOutputDrlService:
    """无 Genesis 环境下的钻带输出预览服务。"""

    def load_context(self) -> OutputDrlContext:
        layers = (
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("pth", "board", "drill", "none"),
            LayerMeta("npth", "board", "drill", "none"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
        )
        return OutputDrlContext(
            job="4s43456a0",
            step="pnl",
            steps=("edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/4S43456A0/4S43456A0_DRILL/",
            default_machine="lt_excellon",
        )

    def run(self, request: OutputDrlRequest) -> OutputDrlResult:
        files = tuple(
            format_drill_filename(request.job, layer, request.x_scale, request.y_scale)
            for layer in request.layers
        )
        return OutputDrlResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        OutputDrlWindow(_PreviewOutputDrlService()).show()
