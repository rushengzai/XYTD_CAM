"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QSize, Qt
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QListWidgetItem,
    QWidget,
)

from .base_dialog import BaseToolDialog, repolish
from xytd_cam.contracts import (
    EndholeContext,
    EndholePlacement,
    EndholeRequest,
    EndholeResult,
    LayerMeta,
)
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

from .endhole_layout import _DrillLayerRow, _EndholeLayout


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


class EndholeWindow(_EndholeLayout, BaseToolDialog):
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
        self._fit_dynamic_content(self.span_label.parentWidget(), self.feedback_banner)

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
        from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements, format_endhole_coordinate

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
            rl.addWidget(coord, 0, 2, Qt.AlignVCenter)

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
        width = self.preview_list.viewport().width()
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
                    grid.addWidget(coord, 0, 2, Qt.AlignVCenter)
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


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewEndholeService

        EndholeWindow(_PreviewEndholeService()).show_modal()
