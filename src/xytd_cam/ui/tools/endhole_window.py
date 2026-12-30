"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.contracts import (
    EndholeContext,
    EndholePlacement,
    EndholeRequest,
    EndholeResult,
    LayerMeta,
)

from ..widgets.base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    StatusBanner,
    make_scale_spin,
    repolish,
)
from .endhole_diagram import _EndholeDiagramCanvas
from ..theme.tokens import COLORS, RADII, SPACING, module_version
from ..widgets.window_utils import ensure_qt_app, install_smooth_scroll

if TYPE_CHECKING:
    from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements


__all__ = [
    "EndholeContext",
    "EndholePlacement",
    "EndholeRequest",
    "EndholeResult",
    "EndholeWindow",
    "compute_endhole_placements",
]


def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name == "compute_endhole_placements":
        from xytd_cam.modules.endhole import calculate_placements
        return calculate_placements
    raise AttributeError(name)


class _DrillLayerRow(LayerSelectRow):
    """DRILL 钻孔层单选行（制程指示条 + 单选圆点指示器 + 层名 + 目标层徽标）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "endholeDrillRow")
        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "brand" if checked else "monoNeutral")
        row = self.layout()
        assert row is not None
        row.addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("目标层" if self._checked else "")
        self.state_label.setVisible(self._checked)
        repolish(self.state_label, badge="brand" if self._checked else "monoNeutral")
        super()._refresh()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if self._checked or self._hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))
            painter.setBrush(QColor(COLORS.brand_fg if self._checked else COLORS.border_brand))
            bar_h = min(20.0, max(12.0, h - 10.0))
            painter.drawRoundedRect(QRectF(8.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)

        # 单选圆点语义（Radio 环 + 选中实心圆点，区别于多选方形复选框）
        outer_d = 16.0
        cx = 28.0
        cy = h / 2.0
        outer_rect = QRectF(cx - outer_d / 2.0, cy - outer_d / 2.0, outer_d, outer_d)
        ring_color = COLORS.brand_fg if self._checked else (
            COLORS.border_brand if self._hovered else COLORS.border_strong
        )
        painter.setPen(QPen(QColor(ring_color), 1.8 if self._checked else 1.4))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawEllipse(outer_rect)
        if self._checked:
            inner_d = 8.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.brand_fg))
            painter.drawEllipse(QRectF(cx - inner_d / 2.0, cy - inner_d / 2.0, inner_d, inner_d))
        painter.end()


class EndholeWindow(BaseToolDialog):
    """加尾孔对话框：默认不预选钻孔层，选层后直接展示坐标并一步写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[EndholeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("加尾孔", parent, version=module_version("endhole"))
        self._service = service
        self._context = resolved_context
        # 只保留 DRILL 钻孔层（层属性 layer_type == drill），非钻孔层一律不显示
        self._layers: List[LayerMeta] = [
            item for item in resolved_context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected_layer: str = ""
        self._needs_refresh = False
        self._layer_rows: Dict[str, _DrillLayerRow] = {}
        self._tool_sizes: Tuple[float, ...] = ()
        self._preview_rows: List[Tuple[QListWidgetItem, QGridLayout, QLabel, QLabel, QLabel]] = []
        self._tool_cache: Dict[Tuple[str, str, str], Tuple[float, ...]] = {
            (resolved_context.job, resolved_context.step, name): tuple(sizes)
            for name, sizes in resolved_context.tools_by_layer
        }

        self._build_layout()
        self._refresh_preview_list()
        self._sync_controls_state()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(760, 560, min_w=640, min_h=480)
        summary = self.span_label.parentWidget()
        assert summary is not None
        self._fit_dynamic_content(summary, self.feedback_banner)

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
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)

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

    def _build_left_card(self) -> QWidget:
        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(SPACING.md)

        card = self._layer_card = LayerSelectCard(panel, "目标钻孔层")
        self.layer_count_badge = card.count
        self.layer_list = card.layers

        self.layer_hint = QLabel("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）", card)
        self.layer_hint.setProperty("role", "muted")
        card.insert_hint(self.layer_hint)

        self.layer_list.setMinimumHeight(74)
        self.layer_list.setMaximumHeight(140)
        self._rebuild_layer_list()
        panel_layout.addWidget(card, 0)

        preview_card = self._preview_card = QFrame(panel)
        preview_card.setProperty("card", True)
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        preview_layout.setSpacing(SPACING.sm)

        tool_top = QHBoxLayout()
        sub = QLabel("尾孔刀径与坐标列表", preview_card)
        sub.setProperty("role", "sectionTitle")
        self.tool_count_badge = QLabel("未选层", preview_card)
        self.tool_count_badge.setProperty("badge", "count")
        tool_top.addWidget(sub)
        tool_top.addStretch(1)
        tool_top.addWidget(self.tool_count_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        preview_layout.addLayout(tool_top)

        self.preview_list = QListWidget(preview_card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview_list.setMinimumHeight(104)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        viewport = self.preview_list.viewport()
        assert viewport is not None
        viewport.installEventFilter(self)
        install_smooth_scroll(self.preview_list, step_px=38)
        preview_layout.addWidget(self.preview_list, 1)

        self.empty_label = QLabel("请在上方选择目标钻孔层", preview_card)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        preview_layout.addWidget(self.empty_label, 1)
        panel_layout.addWidget(preview_card, 1)
        return panel

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.param_lock_badge = QLabel("", card)
        self.param_lock_badge.setProperty("badge", "warn")
        self.param_lock_badge.hide()
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setToolTip("重置为起始 (20, -10) mm、净距 1.0 mm、水平向右")
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addWidget(self.param_lock_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        self.x_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=20.0)
        self.y_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=-10.0)
        self.gap_spin = make_scale_spin(card, low=0.1, high=50.0, step=0.5, decimals=3, default=1.0)
        for spin in (self.x_spin, self.y_spin, self.gap_spin):
            spin.valueChanged.connect(lambda _v: self._refresh_preview_list())

        origin = QVBoxLayout()
        placement = QVBoxLayout()
        origin.setSpacing(6)
        placement.setSpacing(6)
        for group, label, spin in (
            (origin, "起始 X (mm)", self.x_spin),
            (origin, "起始 Y (mm)", self.y_spin),
            (placement, "孔边净距 (mm)", self.gap_spin),
        ):
            row = QHBoxLayout()
            row.setSpacing(6)
            l = QLabel(label, card)
            l.setProperty("role", "secondary")
            row.addWidget(l)
            row.addWidget(spin, 1)
            group.addLayout(row)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        dl = QLabel("排布方向", card)
        dl.setProperty("role", "secondary")
        self.dir_combo = SegmentedControl(
            (("水平向右", "horizontal"), ("垂直向上", "vertical")),
            card,
        )
        self.dir_combo.changed.connect(lambda _v: self._refresh_preview_list())
        dir_row.addWidget(dl)
        dir_row.addWidget(self.dir_combo, 1)
        placement.addLayout(dir_row)
        layout.addLayout(origin)
        layout.addLayout(placement)

        summary_box = QFrame(card)
        summary_box.setProperty("ruleBox", True)
        s_layout = QVBoxLayout(summary_box)
        s_layout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        self.span_label = QLabel("", summary_box)
        self.span_label.setWordWrap(True)
        self.span_label.setProperty("role", "secondary")
        s_layout.addWidget(self.span_label)
        preview = QVBoxLayout()
        preview.setSpacing(6)
        preview.addWidget(summary_box)
        self.diagram_canvas = _EndholeDiagramCanvas(card)
        preview.addWidget(self.diagram_canvas, 1)
        layout.addLayout(preview, 1)
        return card

    def _rebuild_layer_list(self) -> None:
        """按 DRILL 层属性重建单选列表（默认不选；换 Step/刷新后只保留仍存在的选中项）。"""
        self._selected_layer = self._selected_layer if self._selected_layer in {
            item.name for item in self._layers
        } else ""
        self._layer_rows = self._layer_card.populate(
            self._layers,
            lambda item: _DrillLayerRow(
                item.name, item.name == self._selected_layer, self._on_select_layer, self.layer_list
            ),
        )
        has_layers = bool(self._layers)
        self.layer_list.setVisible(has_layers)
        self.layer_count_badge.setText(f"DRILL {len(self._layers)} 层")
        self.layer_hint.setText(
            "点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）" if has_layers
            else "当前工单无 DRILL 钻孔层（层属性 drill）"
        )
        if hasattr(self, "x_spin"):
            self._sync_controls_state()

    def _on_select_layer(self, name: str) -> None:
        """单选：点选某 DRILL 层，取消其它层的勾选并重新加载刀径。"""
        if self._busy or self._needs_refresh:
            return
        self.feedback_banner.set_banner("info", "")
        if self._selected_layer == name:
            return
        self._selected_layer = name
        for layer_name, row in self._layer_rows.items():
            row.set_checked(layer_name == name)
        self._reload_tools()

    def _on_step_changed(self, _step: str = "") -> None:
        self.feedback_banner.set_banner("info", "")
        self._reload_tools()

    def _current_layer(self) -> str:
        return self._selected_layer.strip()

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
        if self._busy or self._needs_refresh or not self._has_prerequisites():
            return
        self.x_spin.setValue(20.0)
        self.y_spin.setValue(-10.0)
        self.gap_spin.setValue(1.0)
        self.dir_combo.setCurrentIndex(0)
        self._refresh_preview_list()

    def _has_prerequisites(self) -> bool:
        return bool(self._context.job) and bool(self._current_step()) and bool(self._layers)

    def _sync_controls_state(self) -> None:
        locked = self._busy or self._needs_refresh
        prereq_ok = self._has_prerequisites()
        right_enabled = (not locked) and prereq_ok
        for widget in (self.x_spin, self.y_spin, self.gap_spin, self.dir_combo, self.btn_reset):
            widget.setEnabled(right_enabled)
        self.layer_list.setEnabled((not locked) and bool(self._layers))
        if self.step_combo is not None:
            self.step_combo.setEnabled((not locked) and bool(self._context.job))
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not self._busy)
        if self.btn_cancel is not None:
            self.btn_cancel.setEnabled(not self._busy)
        if self.btn_ok is not None:
            can_apply = right_enabled and bool(self._current_layer()) and bool(self._tool_sizes)
            self.btn_ok.setEnabled(can_apply)
            self.btn_ok.setText("写入中…" if self._busy else "添加尾孔")
        if hasattr(self, "param_lock_badge"):
            if self._busy:
                badge_text, badge_tone, tip = "执行中", "neutral", "正在执行任务，参数暂不可编辑"
            elif self._needs_refresh:
                badge_text, badge_tone, tip = "待刷新锁定", "warn", "预览已失效或写入结果待核对，请点击顶栏「刷新」解锁"
            elif not self._context.job or not self._current_step():
                badge_text, badge_tone, tip = "未就绪", "warn", "未检测到有效工单或 Step，请刷新后重试"
            elif not self._layers:
                badge_text, badge_tone, tip = "无钻孔层", "warn", "当前工单缺少 DRILL 钻孔层，无法设置尾孔参数"
            else:
                badge_text, badge_tone, tip = "", "neutral", ""
            self.param_lock_badge.setText(badge_text)
            self.param_lock_badge.setToolTip(tip)
            self.param_lock_badge.setVisible(bool(badge_text))
            if badge_text:
                repolish(self.param_lock_badge, badge=badge_tone)

    def _invalidate_preview(self) -> None:
        """工单读取或写入结果未确认时，禁用旧刀表、右栏参数和快捷键，等用户手动刷新。"""
        self._needs_refresh = True
        self._tool_cache.clear()
        self._tool_sizes = ()
        self._refresh_preview_list()
        self._sync_controls_state()

    def _on_refresh(self) -> None:
        """从 Genesis 重读最新工单、STEP 与钻孔层列表，并按需刷新已选层刀径。"""
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
        prev_job = self._context.job
        prev_step = self._current_step()
        self._invalidate_preview()

        def _on_ok(ctx: EndholeContext) -> None:
            self._context = ctx
            self._needs_refresh = False
            self._layers = [item for item in ctx.layers if item.layer_type.lower() == "drill"]
            self._tool_cache = {
                (ctx.job, ctx.step, name): tuple(sizes) for name, sizes in ctx.tools_by_layer
            }
            self.update_header_job(ctx.job)
            if prev_job and prev_job.strip().lower() == ctx.job.strip().lower():
                step_map = {name.strip().lower(): name.strip() for name in ctx.steps if name.strip()}
                target_step = step_map.get(prev_step.lower(), ctx.step)
            else:
                target_step = ctx.step
                self._selected_layer = ""
            self.sync_step_combo(self.step_combo, ctx.steps, target_step)
            self._rebuild_layer_list()
            self._set_busy(
                False,
                f"已刷新：{ctx.job.upper()} / {self._current_step()}（{len(self._layers)} 个钻孔层）",
            )
            if self._selected_layer:
                self._reload_tools()
            else:
                self._tool_sizes = ()
                self._refresh_preview_list()

        self.exec_service(
            "正在从 Genesis 刷新工单与钻孔层…",
            self._service.load_context,
            _on_ok,
            err_title="刷新失败",
            err_status="刷新失败",
        )

    def _reload_tools(self) -> None:
        if self._busy or self._needs_refresh:
            return
        step = self._current_step()
        layer = self._current_layer()
        if not step or not layer:
            self._tool_sizes = ()
            self.status_label.setText("请先选择目标钻孔层")
            self._refresh_preview_list()
            return
        job = self._context.job
        cache_key = (job, step, layer)
        if cache_key in self._tool_cache:
            self._tool_sizes = self._tool_cache[cache_key]
            self.status_label.setText(f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()
            return
        self._tool_sizes = ()
        self._refresh_preview_list()
        self._set_busy(True, f"正在读取 {layer} 刀径…")

        def _on_ok(tools) -> None:
            if cache_key != (self._context.job, self._current_step(), self._current_layer()):
                self._invalidate_preview()
                self._set_busy(False, "目标已变化，请刷新后重新确认")
                return
            resolved = tuple(tools)
            self._tool_sizes = resolved
            self._tool_cache[cache_key] = resolved
            self._set_busy(False, f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()

        def _on_err(exc: Exception) -> None:
            self._tool_sizes = ()
            self._set_busy(False, f"读取刀径失败：{exc}")
            self._refresh_preview_list()

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _refresh_preview_list(self) -> None:
        from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements
        from xytd_cam.modules.endhole import format_endhole_coordinate

        layer = self._current_layer()
        start_x = float(self.x_spin.value())
        start_y = float(self.y_spin.value())
        gap_mm = float(self.gap_spin.value())
        direction = str(self.dir_combo.currentData() or "horizontal")
        placements = compute_endhole_placements(
            self._tool_sizes,
            start_x=start_x,
            start_y=start_y,
            gap_mm=gap_mm,
            direction=direction,
        )
        self.diagram_canvas.set_state(
            placements=placements if layer else (),
            start_x=start_x,
            start_y=start_y,
            gap_mm=gap_mm,
            direction=direction,
            layer_name=layer,
        )
        self._preview_rows.clear()
        self.preview_list.clear()
        self._sync_controls_state()

        if not layer:
            self.tool_count_badge.setText("未选层")
            repolish(self.tool_count_badge, badge="count")
            self.preview_list.setVisible(False)
            self.empty_label.setText("请在上方选择目标钻孔层")
            self.empty_label.setVisible(True)
            self.span_label.setText("选择钻孔层后自动计算每把刀的尾孔坐标。")
            return

        self.tool_count_badge.setText(f"共 {len(placements)} 把刀")
        repolish(self.tool_count_badge, badge="countActive" if placements else "count")
        if not placements:
            self.preview_list.setVisible(False)
            self.empty_label.setText("请刷新工单后重新核对刀径" if self._needs_refresh
                                     else f"图层 {layer} 未检测到有效钻孔刀径")
            self.empty_label.setVisible(True)
            self.span_label.setText("预览已失效，请核对现场后刷新。" if self._needs_refresh
                                    else "当前钻孔层无有效刀径，无法添加尾孔。")
            return

        self.preview_list.setVisible(True)
        self.empty_label.setVisible(False)
        for idx, p in enumerate(placements, 1):
            row_w = QFrame(self.preview_list)
            rl = QGridLayout(row_w)
            rl.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
            rl.setHorizontalSpacing(6)
            rl.setVerticalSpacing(SPACING.xs)
            rl.setColumnStretch(1, 1)

            num = QLabel(f"#{idx}", row_w)
            num.setProperty("role", "monoSmall")
            diameter_mm = Decimal(str(p.diameter_um)) / 1000
            size_text = format(diameter_mm, ".3f" if p.diameter_um % 1 == 0 else "f")
            sym = QLabel(f"{p.symbol} ({size_text}mm)", row_w)
            sym.setProperty("role", "mono")
            coord = QLabel(f"X={format_endhole_coordinate(p.x)}, Y={format_endhole_coordinate(p.y)}", row_w)
            coord.setProperty("badge", "monoNeutral")

            rl.addWidget(num, 0, 0)
            rl.addWidget(sym, 0, 1)
            rl.addWidget(coord, 0, 2, Qt.AlignmentFlag.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append((item, rl, num, sym, coord))
        self._fit_preview_rows()

        first, last = placements[0], placements[-1]
        span = abs(last.x - first.x) if self.dir_combo.currentData() == "horizontal" else abs(last.y - first.y)
        self.span_label.setText(
            f"首孔 ({format_endhole_coordinate(first.x)}, {format_endhole_coordinate(first.y)}) → "
            f"末孔 ({format_endhole_coordinate(last.x)}, {format_endhole_coordinate(last.y)})，"
            f"中心跨度 {format_endhole_coordinate(span)} mm。"
        )

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched is self.preview_list.viewport():
            self._fit_preview_rows()
            self.preview_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def _fit_preview_rows(self) -> None:
        """窄栏将坐标移至下一行，保留完整的小数位。"""
        if not self._preview_rows:
            return
        viewport = self.preview_list.viewport()
        assert viewport is not None
        width = viewport.width()
        number_width = max(num.sizeHint().width() for _, _, num, *_ in self._preview_rows)
        for item, grid, num, symbol, coord in self._preview_rows:
            num.setFixedWidth(number_width)
            needed = number_width + symbol.sizeHint().width() + 2 * SPACING.sm + 2 * grid.horizontalSpacing()
            narrow = width < needed + coord.fontMetrics().horizontalAdvance(coord.text()) + coord.frameWidth() * 2
            if coord.wordWrap() != narrow:
                grid.removeWidget(coord)
                coord.setWordWrap(narrow)
                if narrow:
                    grid.addWidget(coord, 1, 0, 1, 3)
                else:
                    grid.addWidget(coord, 0, 2, Qt.AlignmentFlag.AlignVCenter)
            height = grid.heightForWidth(width) if narrow else grid.sizeHint().height()
            item.setSizeHint(QSize(0, max(2 * SPACING.lg, height) + SPACING.xs))

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self._sync_controls_state()
        self.status_label.setText(text or ("处理中…" if busy else ""))
        self.status_label.setToolTip(self.status_label.text())

    def _on_apply(self) -> None:
        if self._busy or self._needs_refresh:
            return
        req = self._build_request()
        preview = tuple(self._tool_sizes)
        if not req.drill_layer or not preview:
            return
        if self._tool_cache.get((req.job, req.step, req.drill_layer)) != preview:
            self._invalidate_preview()
            self._set_busy(False, "目标与预览不符，请刷新后重新确认")
            return
        self.feedback_banner.set_banner("info", "")
        self._set_busy(True, f"正在向 {req.drill_layer} 写入尾孔…")

        def _on_ok(result: EndholeResult) -> None:
            if not result.ok:
                self._invalidate_preview()
                self._set_busy(False, "写入未完成，请核对后刷新")
                self.show_error("写入失败", result.message or "尾孔写入失败。")
                return
            summary = f"已向 {result.drill_layer} 写入 {len(result.placements)} 颗尾孔。"
            self._set_busy(False)
            self.feedback_banner.setToolTip(result.message or summary)
            self.feedback_banner.set_banner("success", summary)

        def _on_err(exc: Exception) -> None:
            self._invalidate_preview()
            self._set_busy(False, "写入结果未确认，请核对后刷新")
            detail = "Genesis 响应超时。" if getattr(exc, "code", None) == "timeout" else str(exc)
            self.show_error("写入结果未确认", f"{req.job}/{req.step}/{req.drill_layer}：{detail}\n"
                            "尾孔可能已写入，请先在 Genesis 核对后刷新，不要重复执行。")

        self.run_async(lambda: self._service.apply(req, expected_tool_sizes_um=preview),
                       on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._layer_rows.values():
            row._refresh()
        self.diagram_canvas.update()
