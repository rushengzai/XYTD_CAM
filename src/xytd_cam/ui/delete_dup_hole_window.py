"""删除重孔前端窗体：确认参与检查的钻孔层 → 一次执行 DFM 重孔删除。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional, Tuple

from PyQt5.QtWidgets import (
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import (
    LayerSelectionDialog,
    LayerSelectCard,
    LayerSelectRow,
    StatusBanner,
    repolish,
    show_confirm_dialog,
)
from xytd_cam.contracts import (
    DeleteDupHoleContext,
    DeleteDupHoleRequest,
    DeleteDupHoleResult,
)
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget

__all__ = [
    "DeleteDupHoleContext",
    "DeleteDupHoleRequest",
    "DeleteDupHoleResult",
    "DeleteDupHoleWindow",
]

_RULE_TOOLTIP = (
    "对所选钻孔层执行 Genesis DFM 检查表 valor_dfm_nfpr，删除类型为 Duplicate（重复孔）的特征；\n"
    "钻孔类型含 PTH / NPTH / Via / PTH - Pressfit / Via - Laser / Via - Photo，\n"
    "非钻孔图元不动，重复孔标记一并清除，执行后核对临时层清理结果。"
)
_WARN_TOOLTIP = "直接删除 STEP 内的重复孔图元，Genesis 侧无撤销通道，执行前请确认料号已备份。"


class _DupLayerRow(LayerSelectRow):
    """钻孔层勾选行（制程指示条 + 统一复选框 + 层名 + 参与状态）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "dupLayerRow")
        row = self.layout()

        self.state_label = QLabel("", self)
        row.addWidget(self.state_label)

        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与检查" if self._checked else "不参与")
        repolish(self.state_label, badge="brand" if self._checked else "monoNeutral")
        super()._refresh()


class DeleteDupHoleWindow(LayerSelectionDialog):
    """删除重孔对话框：列钻孔层 → 确认 → 执行 → 报结果。"""

    def __init__(
        self,
        service: Any,
        context: Optional[DeleteDupHoleContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("删除重孔", parent, version=module_version("delete_dup_hole"))
        self._service = service
        self._context = resolved_context

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(640, 460, min_w=580, min_h=400)
        self._refresh_summary()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "删除重孔",
            "DFM · Duplicate",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)
        root.addWidget(self._build_card(), 1)
        root.addLayout(
            self._build_footer(
                "执行删除重孔",
                cancel_text="关闭",
                on_ok=self._on_run,
                on_cancel=self._on_cancel,
            )
        )

    def _build_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "参与检查的钻孔层",
            (("全选", self._select_all), ("清空", self._clear_selection)),
            empty="当前料号没有钻孔层",
            help_text=_RULE_TOOLTIP,
            warning=_WARN_TOOLTIP,
        )
        self.help_badge = card.help_badge
        self.warn_label = card.warning
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
        self._rebuild_layer_list()
        return card

    def _layer_names(self) -> Tuple[str, ...]:
        return self._context.layers

    def _rebuild_layer_list(self) -> None:
        layers = self._layer_names()
        # 刷新/换 Step 后只保留仍然存在的层的勾选状态；新出现的层默认不勾（不自动补选）
        self._selected = {name for name in self._selected if name in layers}
        if tuple(self._rows.keys()) == tuple(layers):
            for name, row in self._rows.items():
                row.set_checked(name in self._selected)
            return
        self.layer_list.setUpdatesEnabled(False)
        try:
            self._rows = self._layer_card.populate(
                layers,
                lambda name: _DupLayerRow(name, name in self._selected, self._on_toggle_layer, self.layer_list),
            )
        finally:
            self.layer_list.setUpdatesEnabled(True)

    # ---------- 状态 ----------

    def _refresh_summary(self) -> None:
        total = len(self._context.layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        repolish(self.count_label, badge="countActive" if picked > 0 else "count")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not self._busy and not self._needs_refresh and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy and not self._needs_refresh:
            if picked:
                self.status_label.setText(f"待检查 {picked} 个钻孔层")
            elif total:
                self.status_label.setText("请至少勾选一个钻孔层")
            else:
                self.status_label.setText("")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.setEnabled(not busy and not self._needs_refresh)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy and not self._needs_refresh)
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled(not busy and not self._needs_refresh and self._context.ready and picked > 0)
            self.btn_ok.setText("执行中…" if busy else "执行删除重孔")
        self.status_label.setText(text or ("执行中…" if busy else ""))

    # ---------- 交互 ----------

    def _on_toggle_layer(self, name: str) -> None:
        self.feedback_banner.set_banner("info", "")
        super()._on_toggle_layer(name)

    def _select_all(self) -> None:
        self.feedback_banner.set_banner("info", "")
        super()._select_all()

    def _clear_selection(self) -> None:
        self.feedback_banner.set_banner("info", "")
        super()._clear_selection()

    def _reload_context(self, step: Optional[str], *, keep_banner: bool = False) -> None:
        if not keep_banner:
            self.feedback_banner.set_banner("info", "")
        prev_job = self._context.job
        prev_step = self.current_step()
        was_locked = self._needs_refresh
        selected = set() if was_locked else self._selected.copy()
        self._needs_refresh = True
        self._set_busy(True, "正在读取钻孔层…")

        def _on_loaded(context: DeleteDupHoleContext) -> None:
            self._context = context
            self.update_header_job(context.job)
            steps = getattr(context, "steps", ())
            target = getattr(context, "step", "")
            if not step and prev_job and prev_job.strip().lower() == context.job.strip().lower():
                step_map = {name.strip().lower(): name.strip() for name in steps if name.strip()}
                target = step_map.get(prev_step.lower(), target)
            self.sync_step_combo(self.step_combo, steps, target)
            self._needs_refresh = not context.ready
            if context.ready and not was_locked and prev_job.strip().casefold() == context.job.strip().casefold():
                self._selected = selected
            else:
                self._selected.clear()
            self._rebuild_layer_list()
            self._set_busy(False)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            self._needs_refresh = True
            self._selected.clear()
            for row in self._rows.values():
                row.set_checked(False)
            self._set_busy(False, f"刷新失败：{exc}")
            total = len(self._context.layers)
            self.count_label.setText(f"已选 0 / {total} 层")
            repolish(self.count_label, badge="count")

        self.run_async(
            lambda: self._service.load_context(step) if step else self._service.load_context(),
            on_success=_on_loaded,
            on_error=_on_err,
        )

    def _on_run(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            self.feedback_banner.set_banner("warn", "请至少勾选一个钻孔层。")
            shake_widget(self._layer_card)
            return
        request = DeleteDupHoleRequest(self._context.job, self._current_step(), layers)
        confirmed = show_confirm_dialog(
            self,
            "确认删除重孔",
            f"料号 {request.job} / Step {request.step}\n将在以下 {len(layers)} 个钻孔层中删除重复孔：\n\n{'、'.join(layers)}\n\n"
            "该操作不可撤销，确定继续？",
            confirm_text="确认删除",
            cancel_text="取消",
            tone="danger",
        )
        if not confirmed:
            return

        if self._busy or self._needs_refresh or not self._context.ready:
            return
        if request != DeleteDupHoleRequest(self._context.job, self._current_step(), self._selected_layers()):
            self._refresh_summary()
            return
        self.feedback_banner.set_banner("info", "")
        self._set_busy(True, f"正在删除 {len(layers)} 个钻孔层的重孔…")

        def _stop(title: str, detail: str) -> None:
            self._needs_refresh = True
            self.feedback_banner.set_banner("info", "")
            self._set_busy(False, "请核对现场后刷新并重新选层")
            super(DeleteDupHoleWindow, self)._clear_selection()
            self.show_error(title, detail)

        def _on_ok(result: DeleteDupHoleResult) -> None:
            if not result.ok:
                _stop("删除重孔未完成", result.message or "删除重孔失败。")
                return
            self.feedback_banner.set_banner("success", result.message or "已完成删除重孔。")
            self._reload_context(self._current_step(), keep_banner=True)

        def _on_err(exc: Exception) -> None:
            detail = "Genesis 响应超时。" if getattr(exc, "code", None) == "timeout" else str(exc)
            _stop("删除重孔结果未确认", f"{request.job}/{request.step}：{'、'.join(request.layers)}\n{detail}\n"
                  "删除操作可能已执行，请先在 Genesis 核对现场，不要重复执行。")

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDeleteDupHoleService

        DeleteDupHoleWindow(_PreviewDeleteDupHoleService()).show_modal()
