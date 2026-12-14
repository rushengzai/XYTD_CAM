"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements

from .base_dialog import (
    BaseToolDialog,
    SegmentedControl,
    make_checkbox_badge,
    make_scale_spin,
    style_checkbox_badge,
)
from .contracts import (
    EndholeContext,
    EndholePlacement,
    EndholeRequest,
    EndholeResult,
    EndholeServiceProtocol,
    LayerMeta,
)
from .tokens import BRAND_NAME, COLORS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "EndholeContext",
    "EndholePlacement",
    "EndholeRequest",
    "EndholeResult",
    "EndholeServiceProtocol",
    "EndholeWindow",
    "_PreviewEndholeService",
    "compute_endhole_placements",
]


class _DrillLayerRow(QFrame):
    """DRILL 钻孔层单选行（制程指示条 + 勾选框 + 层名 + 选中态）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.name = name
        self._checked = checked
        self._hovered = False
        self._on_click = on_click
        self.setObjectName("endholeDrillRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(SPACING.sm)

        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 20)
        row.addWidget(self._indicator)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_lbl = QLabel(name, self)
        name_lbl.setProperty("role", "mono")
        name_lbl.setStyleSheet("background: transparent; border: none;")
        row.addWidget(name_lbl, 1)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh()

    def _refresh(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        self.state_label.setText("目标层" if self._checked else "")
        if self._checked:
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#endholeDrillRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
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
            self._on_click(self.name)
            event.accept()
            return
        super().mousePressEvent(event)


class _EndholeDialog(BaseToolDialog):
    """加尾孔对话框：默认不预选钻孔层，选层后直接展示坐标并一步写入。"""

    def __init__(
        self,
        service: EndholeServiceProtocol,
        context: EndholeContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("加尾孔", parent, version=module_version("endhole"))
        self._service = service
        self._context = context
        # 只保留 DRILL 钻孔层（层属性 layer_type == drill），非钻孔层一律不显示
        self._layers: List[LayerMeta] = [
            item for item in context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected_layer: str = ""
        self._layer_rows: Dict[str, _DrillLayerRow] = {}
        self._tool_sizes: Tuple[float, ...] = ()

        self._build_layout()
        self._refresh_preview_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(760, 560, min_w=640, min_h=480)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加尾孔",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._reload_tools,
            on_refresh=self._reload_tools,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_card(), 4)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "添加尾孔",
                cancel_text="关闭",
                on_ok=self._on_apply,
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
        lbl = QLabel("目标钻孔层", card)
        lbl.setProperty("role", "sectionTitle")
        self.layer_count_badge = QLabel("", card)
        self.layer_count_badge.setProperty("badge", "count")
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(self.layer_count_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.layer_hint = QLabel("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）", card)
        self.layer_hint.setProperty("role", "muted")
        layout.addWidget(self.layer_hint)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layer_list, step_px=38)
        self.layer_list.setMaximumHeight(132)
        layout.addWidget(self.layer_list)
        self._rebuild_layer_list()

        tool_top = QHBoxLayout()
        sub = QLabel("尾孔刀径与坐标列表", card)
        sub.setProperty("role", "sectionTitle")
        self.tool_count_badge = QLabel("未选层", card)
        self.tool_count_badge.setProperty("badge", "count")
        tool_top.addWidget(sub)
        tool_top.addStretch(1)
        tool_top.addWidget(self.tool_count_badge, 0, Qt.AlignVCenter)
        layout.addLayout(tool_top)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.empty_label = QLabel("请在上方选择目标钻孔层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        layout.addWidget(self.empty_label, 1)
        return card

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setToolTip("重置为起始 (20, -10) mm、净距 1.0 mm、水平向右")
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        self.x_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=20.0)
        self.y_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=-10.0)
        self.gap_spin = make_scale_spin(card, low=0.1, high=50.0, step=0.5, decimals=3, default=1.0)
        for spin in (self.x_spin, self.y_spin, self.gap_spin):
            spin.valueChanged.connect(lambda _v: self._refresh_preview_list())

        for label, spin in (
            ("起始 X (mm)", self.x_spin),
            ("起始 Y (mm)", self.y_spin),
            ("孔边净距 (mm)", self.gap_spin),
        ):
            row = QHBoxLayout()
            l = QLabel(label, card)
            l.setProperty("role", "secondary")
            row.addWidget(l)
            row.addWidget(spin, 1)
            layout.addLayout(row)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(SPACING.sm)
        dl = QLabel("排布方向", card)
        dl.setProperty("role", "secondary")
        self.dir_combo = SegmentedControl(
            (("水平向右", "horizontal"), ("垂直向上", "vertical")),
            card,
        )
        self.dir_combo.changed.connect(lambda _v: self._refresh_preview_list())
        dir_row.addWidget(dl)
        dir_row.addWidget(self.dir_combo, 1)
        layout.addLayout(dir_row)

        summary_box = QFrame(card)
        summary_box.setProperty("ruleBox", True)
        s_layout = QVBoxLayout(summary_box)
        s_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        self.span_label = QLabel("", summary_box)
        self.span_label.setWordWrap(True)
        self.span_label.setProperty("role", "secondary")
        s_layout.addWidget(self.span_label)
        layout.addWidget(summary_box)

        layout.addStretch(1)
        return card

    def _rebuild_layer_list(self) -> None:
        """按 DRILL 层属性重建单选列表（默认不选；换 Step/刷新后只保留仍存在的选中项）。"""
        self._selected_layer = self._selected_layer if self._selected_layer in {
            item.name for item in self._layers
        } else ""
        self.layer_list.clear()
        self._layer_rows.clear()
        for item in self._layers:
            row = _DrillLayerRow(
                item.name, item.name == self._selected_layer, self._on_select_layer, self.layer_list
            )
            qitem = QListWidgetItem(self.layer_list)
            qitem.setSizeHint(QSize(0, row.sizeHint().height()))
            self.layer_list.addItem(qitem)
            self.layer_list.setItemWidget(qitem, row)
            self._layer_rows[item.name] = row
        has_layers = bool(self._layers)
        self.layer_list.setVisible(has_layers)
        self.layer_count_badge.setText(f"DRILL {len(self._layers)} 层")
        self.layer_hint.setText(
            "点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）" if has_layers
            else "当前工单无 DRILL 钻孔层（层属性 drill）"
        )

    def _on_select_layer(self, name: str) -> None:
        """单选：点选某 DRILL 层，取消其它层的勾选并重新加载刀径。"""
        if self._busy:
            return
        if self._selected_layer == name:
            return
        self._selected_layer = name
        for layer_name, row in self._layer_rows.items():
            row.set_checked(layer_name == name)
        self._reload_tools()

    def _current_layer(self) -> str:
        return self._selected_layer.strip()

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _build_request(self) -> EndholeRequest:
        return EndholeRequest(
            job=self._context.job,
            step=self._current_step(),
            drill_layer=self._current_layer(),
            start_x=float(self.x_spin.value()),
            start_y=float(self.y_spin.value()),
            gap_mm=float(self.gap_spin.value()),
            direction=str(self.dir_combo.currentData() or "horizontal"),
        )

    def _reset_defaults(self) -> None:
        self.x_spin.setValue(20.0)
        self.y_spin.setValue(-10.0)
        self.gap_spin.setValue(1.0)
        self.dir_combo.setCurrentIndex(0)
        self._refresh_preview_list()

    def _reload_tools(self) -> None:
        if self._busy:
            return
        step = self._current_step()
        layer = self._current_layer()
        if not step or not layer:
            self._tool_sizes = ()
            self.status_label.setText("请先选择目标钻孔层")
            self._refresh_preview_list()
            return
        job = self._context.job
        self._set_busy(True, f"正在读取 {layer} 刀径…")

        def _on_ok(tools) -> None:
            self._tool_sizes = tuple(tools)
            self._set_busy(False, f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()

        def _on_err(exc: Exception) -> None:
            self._tool_sizes = ()
            self._set_busy(False, f"读取刀径失败：{exc}")
            self._refresh_preview_list()

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _refresh_preview_list(self) -> None:
        layer = self._current_layer()
        placements = compute_endhole_placements(
            self._tool_sizes,
            start_x=float(self.x_spin.value()),
            start_y=float(self.y_spin.value()),
            gap_mm=float(self.gap_spin.value()),
            direction=str(self.dir_combo.currentData() or "horizontal"),
        )
        self.preview_list.clear()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(bool(layer) and bool(placements) and not self._busy)

        if not layer:
            self.tool_count_badge.setText("未选层")
            self.tool_count_badge.setProperty("badge", "count")
            self.tool_count_badge.style().unpolish(self.tool_count_badge)
            self.tool_count_badge.style().polish(self.tool_count_badge)
            self.preview_list.setVisible(False)
            self.empty_label.setText("请在上方选择目标钻孔层")
            self.empty_label.setVisible(True)
            self.span_label.setText("选择钻孔层后自动计算每把刀的尾孔坐标。")
            return

        self.tool_count_badge.setText(f"共 {len(placements)} 把刀")
        self.tool_count_badge.setProperty("badge", "countActive" if placements else "count")
        self.tool_count_badge.style().unpolish(self.tool_count_badge)
        self.tool_count_badge.style().polish(self.tool_count_badge)
        if not placements:
            self.preview_list.setVisible(False)
            self.empty_label.setText(f"图层 {layer} 未检测到有效钻孔刀径")
            self.empty_label.setVisible(True)
            self.span_label.setText("当前钻孔层无有效刀径，无法添加尾孔。")
            return

        self.preview_list.setVisible(True)
        self.empty_label.setVisible(False)
        for idx, p in enumerate(placements, 1):
            row_w = QFrame(self.preview_list)
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
            rl.setSpacing(SPACING.sm)

            num = QLabel(f"#{idx}", row_w)
            num.setProperty("role", "monoSmall")
            num.setFixedWidth(28)
            sym = QLabel(f"{p.symbol} ({p.diameter_um / 1000.0:.3f}mm)", row_w)
            sym.setProperty("role", "mono")
            coord = QLabel(f"X={p.x:g}, Y={p.y:g}", row_w)
            coord.setProperty("badge", "monoNeutral")

            rl.addWidget(num)
            rl.addWidget(sym, 1)
            rl.addWidget(coord, 0, Qt.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(row_w.sizeHint())
            self.preview_list.addItem(item)
            self.preview_list.setItemWidget(item, row_w)

        first, last = placements[0], placements[-1]
        span = abs(last.x - first.x) if self.dir_combo.currentData() == "horizontal" else abs(last.y - first.y)
        self.span_label.setText(
            f"首孔 ({first.x:g}, {first.y:g}) → 末孔 ({last.x:g}, {last.y:g})，中心跨度 {span:.3f} mm。"
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        controls = [
            self.layer_list,
            self.x_spin,
            self.y_spin,
            self.gap_spin,
            self.dir_combo,
            self.btn_reset,
            self.btn_cancel,
        ]
        if self.step_combo is not None:
            controls.append(self.step_combo)
        if self.btn_refresh is not None:
            controls.append(self.btn_refresh)
        for w in controls:
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._current_layer()) and bool(self._tool_sizes))
            self.btn_ok.setText("写入中…" if busy else "添加尾孔")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_apply(self) -> None:
        if self._busy:
            return
        req = self._build_request()
        if not req.drill_layer or not self._tool_sizes:
            return
        self._set_busy(True, f"正在向 {req.drill_layer} 写入尾孔…")

        def _on_ok(result: EndholeResult) -> None:
            self._set_busy(False, result.message or "完成")
            if not result.ok:
                self.show_error("写入失败", result.message or "尾孔写入失败。")
                return
            QMessageBox.information(
                self,
                "添加尾孔完成",
                f"已向 {result.drill_layer} 写入 {len(result.placements)} 颗尾孔。",
            )
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "写入失败")
            self.show_error("写入失败", str(exc))

        self.run_async(lambda: self._service.apply(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._layer_rows.values():
            row._refresh()


class EndholeWindow:
    """加尾孔窗体封装。"""

    def __init__(
        self,
        service: EndholeServiceProtocol,
        context: Optional[EndholeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _EndholeDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _EndholeDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewEndholeService:
    """无 Genesis 环境下的加尾孔预览服务。"""

    def load_context(self) -> EndholeContext:
        layers = (
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("pth", "board", "drill", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
        )
        return EndholeContext("2S42823A0", "pnl", ("edit", "set", "pnl"), layers)

    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        if drill_layer == "pth":
            return (300.0, 500.0, 1000.0)
        return (250.0, 300.0, 400.0, 500.0, 700.0, 850.0, 1000.0, 1200.0, 1600.0, 2200.0, 3175.0)

    def apply(self, request: EndholeRequest) -> EndholeResult:
        sizes = self.load_tools(request.job, request.step, request.drill_layer)
        placements = compute_endhole_placements(
            sizes, request.start_x, request.start_y, request.gap_mm, request.direction
        )
        return EndholeResult(
            ok=True,
            drill_layer=request.drill_layer,
            placements=placements,
            message=f"预览写入 {len(placements)} 颗尾孔至 {request.drill_layer}",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        EndholeWindow(_PreviewEndholeService()).show()
