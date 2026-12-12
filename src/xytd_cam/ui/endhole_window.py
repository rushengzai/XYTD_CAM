"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""

from __future__ import annotations

import os
import sys
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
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

from .base_dialog import BaseToolDialog, SegmentedControl, make_scale_spin
from .contracts import (
    EndholeContext,
    EndholePlacement,
    EndholeRequest,
    EndholeResult,
    EndholeServiceProtocol,
    LayerMeta,
)
from .tokens import BRAND_NAME, SPACING, module_version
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
        self._layers: List[LayerMeta] = sorted(
            context.layers, key=lambda item: (0 if item.layer_type.lower() == "drill" else 1)
        )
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

        layer_row = QHBoxLayout()
        layer_row.setSpacing(SPACING.sm)
        lbl = QLabel("目标钻孔层", card)
        lbl.setProperty("role", "sectionTitle")
        self.layer_combo = QComboBox(card)
        self.layer_combo.addItem("请选择目标钻孔层…", "")
        for item in self._layers:
            suffix = "  [钻孔]" if item.layer_type.lower() == "drill" else ""
            self.layer_combo.addItem(f"{item.name}{suffix}", item.name)
        self.layer_combo.setCurrentIndex(0)
        self.layer_combo.currentIndexChanged.connect(self._reload_tools)
        layer_row.addWidget(lbl)
        layer_row.addWidget(self.layer_combo, 1)
        layout.addLayout(layer_row)

        top = QHBoxLayout()
        sub = QLabel("尾孔刀径与坐标列表", card)
        sub.setProperty("role", "sectionTitle")
        self.tool_count_badge = QLabel("未选层", card)
        self.tool_count_badge.setProperty("badge", "count")
        top.addWidget(sub)
        top.addStretch(1)
        top.addWidget(self.tool_count_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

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

    def _current_layer(self) -> str:
        data = self.layer_combo.currentData()
        return str(data).strip() if data else ""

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
            self.layer_combo,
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
