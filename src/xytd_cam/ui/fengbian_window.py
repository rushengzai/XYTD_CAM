"""PNL封边 / SET封边状态诊断与执行弹窗（自然撑开零压扁，状态异常清晰可见）。"""

from __future__ import annotations

import inspect
import os
import sys
from typing import Any, Optional, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from xytd_cam.core.step_naming import ROLE_PNL, ROLE_SET, primary_step_name

from .base_dialog import BaseToolDialog, StatusBanner, repolish
from xytd_cam.contracts import FengbianContext, FengbianLayerStatus, FengbianRequest, FengbianResult
from .dialog_prompts import make_help_badge
from .fengbian_controls import FengbianLayerRow, FengbianToolbar
from .window_effects import install_smooth_scroll
from .tokens import COLORS, MOTION, SPACING, module_version
from .window_utils import CollapsibleReveal, ensure_qt_app, make_vector_icon

__all__ = ["FengbianContext", "FengbianLayerStatus", "FengbianRequest", "FengbianResult", "FengbianWindow"]


class _LayerScroll(QScrollArea):
    def sizeHint(self) -> QSize:
        return self.widget().sizeHint()


class FengbianWindow(BaseToolDialog):
    """封边层对诊断、逐层设置和执行。"""

    def __init__(
        self,
        service: Any,
        context: Optional[FengbianContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__(resolved_context.title, parent, version=module_version(f"fengbian_{resolved_context.mode}"))
        self._service = service
        self._context = resolved_context
        self._missing = resolved_context.missing_layers
        self._reloading = False
        self._initialized = False
        self._skipped_expanded = False
        self._compact_before_toggle = False
        self.layer_rows: dict[str, FengbianLayerRow] = {}
        self._batching = False

        self._build_layout()
        self._refresh_context_ui(resize_window=False)
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        wide = resolved_context.mode == "complex"
        self.finalize_window(700 if wide else 520, min_w=620 if wide else 500, auto_height=True)
        self._initialized = True

    def _resolve_steps(self, ctx: FengbianContext) -> Tuple[str, ...]:
        steps = tuple(name for name in (getattr(ctx, "steps", ()) or ()) if name)
        if not steps and ctx.job:
            list_fn = getattr(self._service, "list_steps", None)
            if not callable(list_fn):
                client = getattr(self._service, "_client", None)
                list_fn = getattr(client, "list_steps", None)
            if callable(list_fn):
                try:
                    steps = tuple(name for name in (list_fn(ctx.job) or ()) if name)
                except (OSError, RuntimeError, ValueError, TypeError):
                    steps = ()
        if ctx.step and ctx.step not in steps:
            steps = (ctx.step, *steps)
        return steps

    def _load_context_for_step(self, step: Optional[str]) -> FengbianContext:
        loader = self._service.load_context
        clean = (step or "").strip()
        if clean:
            try:
                params = inspect.signature(loader).parameters.values()
                accepts_step = any(
                    p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                    or p.name == "step"
                    or p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                    for p in params
                )
            except (TypeError, ValueError):
                accepts_step = False
            if accepts_step:
                return loader(clean)
            if clean != self._context.step:
                ctx_builder = getattr(self._service, "_context", None)
                if callable(ctx_builder) and self._context.job:
                    return ctx_builder(self._context.job, clean, self._context.mode)
        return loader()

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        root.setSpacing(SPACING.sm)

        header, self.step_combo = self._build_header_card(
            self._context.title,
            "",
            self._context.job,
            step=self._context.step,
            steps=self._resolve_steps(self._context),
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        header.layout().setSpacing(SPACING.xs)
        header.layout().setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        root.addWidget(header)

        self.notice_banner = StatusBanner(self)
        root.addWidget(self.notice_banner)

        root.addWidget(self._build_layers_card())

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)

        root.addLayout(
            self._build_footer(
                f"开始{self._context.title}",
                cancel_text="关闭" if self._is_blocked() else "取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )

    def _build_layers_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.xs)

        top = QHBoxLayout()
        title = QLabel("源层 → 目标层状态检查", card)
        title.setProperty("role", "sectionTitle")
        self._summary_badge = QLabel("", card)
        top.addWidget(title)
        self.selected_only = self._help = None
        if not self._auto_mode():
            self._help = make_help_badge(
                "排气槽：8 mm 线宽 / 10 mm 线距斜线，不铺四周实心铜。\n"
                "$$ 动态文字 3 mm 负性开窗并正性叠回。未选层完全跳过。", card)
            top.addWidget(self._help)
        top.addStretch(1)
        top.addWidget(self._summary_badge)
        layout.addLayout(top)
        if not self._auto_mode():
            self._toolbar = toolbar = FengbianToolbar(self._context.mode, card)
            self.selected_only = toolbar.selected_only
            toolbar.manual_changed.connect(self._set_manual)
            toolbar.batch.connect(self._batch)
            layout.addWidget(toolbar)

        self._layers_card = card
        self._scroll = scroll = _LayerScroll(card)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        self._body = QWidget()
        contents = QVBoxLayout(self._body)
        contents.setContentsMargins(0, 0, 0, 0)
        contents.setSpacing(SPACING.xs)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(SPACING.xs)
        contents.addLayout(self._rows_layout)
        scroll.setWidget(self._body)
        self._body.setAutoFillBackground(False)
        install_smooth_scroll(scroll)
        layout.addWidget(scroll, 1)

        self._btn_toggle_skipped = QPushButton("", card)
        self._btn_toggle_skipped.setProperty("variant", "groupHeader")
        self._btn_toggle_skipped.setAutoDefault(False)
        self._btn_toggle_skipped.setCursor(QCursor(Qt.PointingHandCursor))
        self._btn_toggle_skipped.setIconSize(QSize(12, 12))
        self._btn_toggle_skipped.clicked.connect(self._toggle_skipped)
        self._btn_toggle_skipped.setVisible(False)
        skipped_group = QVBoxLayout()
        skipped_group.setSpacing(SPACING.xs)
        skipped_group.addWidget(self._btn_toggle_skipped)

        self._skipped_box = QWidget(card)
        self._skipped_box.setAutoFillBackground(False)
        self._skipped_rows_layout = QVBoxLayout(self._skipped_box)
        self._skipped_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._skipped_rows_layout.setSpacing(SPACING.xs)

        self._skipped_reveal = CollapsibleReveal(
            self._skipped_box,
            card,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
            on_progress=self._on_skipped_reveal_progress,
        )
        skipped_group.addWidget(self._skipped_reveal)
        contents.addLayout(skipped_group)
        contents.addStretch(1)
        return card

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _auto_mode(self) -> bool:
        return self._context.mode in ("pnl", "mesh_pnl", "set")

    def _is_blocked(self) -> bool:
        return bool(self._missing or not self._context.active_pairs)

    def _set_manual(self, enabled: bool) -> None:
        self._batch("manual" if enabled else "automatic")

    def _batch(self, value: str) -> None:
        self._batching = True
        try:
            for row in self.layer_rows.values():
                if value in ("manual", "automatic"):
                    row.set_manual(value == "manual")
                elif value in ("all", "clear"):
                    row.checkbox.setChecked(value == "all")
                elif value in ("45", "135"):
                    row.angle_control.setCurrentData(value)
                else:
                    row.style_control.setCurrentData(value)
        finally:
            self._batching = False
        self._selection_changed()

    def _request(self) -> FengbianRequest:
        ctx = self._context
        angles, styles = [], []
        manual = bool(self.selected_only and self.selected_only.is_checked())
        for row in self.layer_rows.values():
            target = row.pair.target_layer
            if ctx.mode == "vent_pnl" and (not manual or row.manual_checked()):
                angles.append((target, row.angle_control.currentData()))
            elif ctx.mode == "complex":
                style = row.style_control.currentData()
                if style == "vent":
                    style += ":" + row.angle_control.currentData()
                styles.append((target, style))
        return FengbianRequest(ctx.job, self.current_step() or ctx.step, ctx.mode,
                               fill_angles=tuple(angles), only_selected=manual, layer_styles=tuple(styles))

    def _selection_changed(self) -> None:
        if self._batching or self._is_blocked():
            return
        self.hide_result_banner()
        req = self._request()
        count = len(req.fill_angles) + sum(style != "none" for _, style in req.layer_styles)
        total = len(self.layer_rows)
        selected = f"已选 {count} / {total} 层"
        if req.mode == "complex":
            text = f"逐层独立样式 · {selected}（未选层跳过）"
            if any(style.startswith("vent:") for _, style in req.layer_styles):
                text += " · 排气槽 8/10 mm"
        else:
            scope = selected if req.only_selected else f"全部 {total} 层"
            text = f"排气槽线宽 8 mm / 线距 10 mm · {scope}"
        self.notice_banner.set_banner("info", text)
        self.btn_cancel.setText("取消")
        self._set_status(f"将填铜 {count} 层" if count else "请选择填铜层")

    def _sync_skipped_toggle_visual(self) -> None:
        skipped_count = len(self._context.skipped_pairs) if self._auto_mode() else 0
        has_skipped = skipped_count > 0
        self._btn_toggle_skipped.setVisible(has_skipped)
        if not has_skipped:
            self._skipped_expanded = False
            self._skipped_reveal.set_revealed(False, animate=False)
            return
        action = "收起" if self._skipped_expanded else "展开"
        self._btn_toggle_skipped.setText(f"{action}未配置跳过层（{skipped_count} 组）")
        self._btn_toggle_skipped.setIcon(
            make_vector_icon(
                "chevron_up" if self._skipped_expanded else "chevron_down",
                size=12,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )

    def _toggle_skipped(self) -> None:
        if not (self._auto_mode() and self._context.skipped_pairs):
            return
        self._compact_before_toggle = self.height() <= self.minimumHeight() + 4
        self._skipped_expanded = not self._skipped_expanded
        self._sync_skipped_toggle_visual()
        self._skipped_reveal.set_revealed(self._skipped_expanded, animate=self.isVisible())

    def _on_skipped_reveal_progress(self, _progress: float) -> None:
        if self._initialized:
            self._fit_window_height(shrink_if_compact=self._compact_before_toggle)

    def _rebuild_pair_rows(self) -> None:
        old, self.layer_rows = self.layer_rows, {}
        for layout in (self._rows_layout, self._skipped_rows_layout):
            while layout.count():
                widget = layout.takeAt(0).widget()
                widget.setParent(None)
                widget.deleteLater()
        for pair in self._context.pairs:
            skipped = not (pair.source_exists or pair.target_exists)
            if skipped and not self._auto_mode():
                continue
            layout = self._skipped_rows_layout if skipped else self._rows_layout
            row = FengbianLayerRow(pair, self._context.mode, layout.parentWidget())
            layout.addWidget(row)
            if pair.source_exists and pair.target_exists:
                self.layer_rows[pair.source_layer] = row
                previous = old.get(pair.source_layer)
                if previous and row.angle_control:
                    row.angle_control.setCurrentData(previous.angle_control.currentData(), animate=False)
                    if row.checkbox:
                        row.checkbox.setChecked(previous.manual_checked())
                    else:
                        row.style_control.setCurrentData(previous.style_control.currentData(), animate=False)
                if row.checkbox:
                    row.set_manual(self.selected_only.is_checked())
                row.changed.connect(self._selection_changed)
            row.show()
        if not self._rows_layout.count():
            empty = QLabel("当前 Step 暂无生效或异常封边层对", self._body)
            empty.setProperty("role", "muted")
            self._rows_layout.addWidget(empty)
        self._sync_skipped_toggle_visual()
        if self._auto_mode():
            self._skipped_reveal.set_revealed(self._skipped_expanded, animate=False)
        self._body.updateGeometry()

    def _fit_window_height(self, *, shrink_if_compact: bool = False) -> None:
        self._scroll.updateGeometry()
        self.setMinimumHeight(0)
        for widget in (self._body, self._layers_card, self):
            if widget.layout() is not None:
                widget.layout().invalidate()
                widget.layout().activate()
        screen = QApplication.primaryScreen()
        max_h = int(screen.availableGeometry().height() * 0.88) if screen is not None else 760
        hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height()) + 8
        target_h = min(hint_h, max_h)
        self.setMinimumHeight(target_h)
        if shrink_if_compact and target_h < self.height():
            self.resize(self.width(), target_h)

    def _refresh_context_ui(self, *, resize_window: bool = True) -> None:
        self._missing = self._context.missing_layers
        self.update_header_job(self._context.job)
        self.sync_step_combo(self.step_combo, self._resolve_steps(self._context), self._context.step)

        ctx = self._context
        active, skipped = len(ctx.active_pairs), len(ctx.skipped_pairs)
        blocked = self._is_blocked()
        summary = f"生效 {active} 组 · 跳过 {skipped} 组"
        if self._missing:
            summary += f" · 异常 {len(self._missing)} 层"
        self._summary_badge.setText(summary)
        repolish(self._summary_badge, badge="danger" if blocked else "board")
        self._rebuild_pair_rows()
        self._set_status("图层未就绪，无法执行" if blocked else summary)
        if self._missing:
            self.notice_banner.set_banner("danger", f"图层不成对，缺少 {', '.join(self._missing)}。请补齐后刷新。")
        elif not active:
            step = primary_step_name(ROLE_SET if ctx.mode == "set" else ROLE_PNL)
            self.notice_banner.set_banner("danger", f"没有可执行的封边层对，请切换 Step（如 {step}）或补齐后刷新。")
        elif self._auto_mode():
            margin = "0.2" if ctx.mode == "set" else "0.3"
            self.notice_banner.set_banner("warn", f"封边间距 {margin} mm，试算和备份完成后写回目标层。")
        else:
            self._selection_changed()
        self.btn_cancel.setText("关闭" if blocked else "取消")
        self.btn_ok.setVisible(not blocked)
        self.btn_ok.setEnabled(not self._busy and not blocked)
        self.btn_ok.setDefault(not blocked)
        if resize_window:
            self._fit_window_height()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self.findChildren(FengbianLayerRow):
            row.refresh_theme()
        self.notice_banner.refresh()
        repolish(self._summary_badge)
        if self._help:
            self._help.update()
        self._sync_skipped_toggle_visual()

    def _set_busy(self, busy: bool, text: str = "", *, running: bool = False) -> None:
        self._busy = busy
        self._layers_card.setEnabled(not busy)
        self.step_combo.setEnabled(not busy)
        self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and (not self._is_blocked()))
            self.btn_ok.setText("封边中…" if (busy and running) else f"开始{self._context.title}")
        self.btn_cancel.setEnabled(not busy)
        self._set_status(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _reload_context(self, step: Optional[str], *, is_refresh: bool = False) -> None:
        if self._busy or self._reloading:
            return
        was_compact = self.height() <= self.minimumHeight() + 4
        self.hide_result_banner()
        self._reloading = True
        busy_msg = "正在从 Genesis 刷新工单与图层状态…" if is_refresh else f"正在切换至 Step {step or self._context.step}…"
        self._set_busy(True, busy_msg)

        def _on_ok(new_ctx: FengbianContext) -> None:
            if new_ctx.job != self._context.job:
                self.layer_rows.clear()
                if self.selected_only:
                    self._toolbar.reset_manual()
            self._context = new_ctx
            self._reloading = False
            self._refresh_context_ui(resize_window=True)
            if was_compact:
                self._fit_window_height(shrink_if_compact=True)
            if self._missing:
                status = f"已刷新：存在 {len(self._missing)} 个不成对异常图层"
            elif self._is_blocked():
                status = "已刷新：当前 STEP 没有可执行的封边层对"
            else:
                status = f"已刷新 · {self.status_label.text()}"
            self._set_busy(False, status)

        def _on_err(exc: Exception) -> None:
            self._reloading = False
            self.sync_step_combo(self.step_combo, self._resolve_steps(self._context), self._context.step)
            self._set_busy(False, "刷新失败" if is_refresh else f"切换 Step 失败：{exc}")
            self.show_error("刷新失败" if is_refresh else "切换 Step 失败", str(exc))

        self.run_async(lambda: self._load_context_for_step(step), on_success=_on_ok, on_error=_on_err)

    def _on_refresh(self) -> None:
        # 刷新由后端读取活动页面并解析 SET。仅手动切换 Step 时传入指定名称。
        self._reload_context(None, is_refresh=True)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reload_context(clean, is_refresh=False)

    def _on_confirm(self) -> None:
        if self._busy or self._is_blocked():
            return
        self.hide_result_banner()
        req = self._request()
        if req.mode == "vent_pnl" and not req.fill_angles:
            self.notice_banner.set_banner("danger", "请至少勾选一层填铜。")
            return
        if req.mode == "complex" and not any(style != "none" for _, style in req.layer_styles):
            self.notice_banner.set_banner("danger", "请至少为一层选择填铜样式。")
            return
        self._set_busy(True, f"正在执行{self._context.title}…", running=True)

        def _on_ok(result: FengbianResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or f"{self._context.title}失败。")
                return
            msg = (result.message or f"{self._context.title}完成").strip()
            self._set_busy(False, "")
            self.btn_cancel.setText("关闭")
            self.show_result_banner(msg, "")
            self._fit_window_height()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewFengbianService

        mode_arg = "set" if "--set" in sys.argv else "pnl"
        FengbianWindow(_PreviewFengbianService(mode_arg, "--missing" in sys.argv)).show_modal()
