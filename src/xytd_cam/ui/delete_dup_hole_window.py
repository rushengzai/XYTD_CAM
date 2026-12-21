"""删除重孔前端窗体：确认参与检查的钻孔层 → 一次执行 DFM 重孔删除。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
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

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
)
from .contracts import (
    DeleteDupHoleContext,
    DeleteDupHoleRequest,
    DeleteDupHoleResult,
)
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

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
    """钻孔层勾选行（制程指示条 + 统一复选框 + 层名 + drill 徽标 + 参与状态）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "dupLayerRow")
        row = self.layout()

        self.drill_badge = QLabel("drill", self)
        self.drill_badge.setProperty("badge", "brand")
        row.addWidget(self.drill_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与检查" if self._checked else "不参与")
        super()._refresh()


class DeleteDupHoleWindow(BaseToolDialog):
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
        # 默认一个都不勾选：删除重孔不可撤销，必须由用户显式指定参与层
        self._selected: Set[str] = set()
        self._needs_refresh = False
        self._rows: Dict[str, _DupLayerRow] = {}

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

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        # 刷新/换 Step 后只保留仍然存在的层的勾选状态；新出现的层默认不勾（不自动补选）
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _DupLayerRow(name, name in self._selected, self._on_toggle_layer, self.layer_list),
        )

    # ---------- 勾选 ----------

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        if name in self._selected:
            self._selected.discard(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._selected = set(self._context.layers)
        for name, row in self._rows.items():
            row.set_checked(True)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(name for name in self._context.layers if name in self._selected)

    # ---------- 状态 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _refresh_summary(self) -> None:
        total = len(self._context.layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not self._busy and not self._needs_refresh and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy and not self._needs_refresh:
            if picked:
                self.status_label.setText(f"待检查 {picked} 个钻孔层")
            else:
                self.status_label.setText(f"请至少勾选一个钻孔层（共 {total} 层）")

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

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or self._needs_refresh:
            return
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        previous = self._context.job.strip().casefold()
        selected = self._selected.copy()
        self._clear_selection()
        self._needs_refresh = True

        def _on_loaded(context: DeleteDupHoleContext) -> None:
            self._needs_refresh = False
            if context.ready and previous == context.job.strip().casefold():
                self._selected = selected
            self._rebuild_layer_list()
            self._set_busy(False)
            self._refresh_summary()

        self.reload_step_context(step, "正在读取钻孔层…", _on_loaded)

    def _on_run(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择钻孔层", "请至少勾选一个要参与删除重孔的钻孔层。")
            return
        request = DeleteDupHoleRequest(self._context.job, self._current_step(), layers)
        answer = QMessageBox.question(
            self, "确认删除重孔",
            f"料号 {request.job} / Step {request.step}\n将在以下 {len(layers)} 个钻孔层中删除重复孔：\n\n{'、'.join(layers)}\n\n"
            "该操作不可撤销，确定继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        if self._busy or self._needs_refresh or not self._context.ready:
            return
        if request != DeleteDupHoleRequest(self._context.job, self._current_step(), self._selected_layers()):
            self._refresh_summary()
            return
        self._set_busy(True, f"正在删除 {len(layers)} 个钻孔层的重孔…")

        def _stop(title: str, detail: str) -> None:
            self._needs_refresh = True
            self._set_busy(False, "请核对现场后刷新并重新选层")
            self._clear_selection()
            self.show_error(title, detail)

        def _on_ok(result: DeleteDupHoleResult) -> None:
            if not result.ok:
                _stop("删除重孔未完成", result.message or "删除重孔失败。")
                return
            self._set_busy(False, "")
            self.status_label.setText((result.message or "完成").splitlines()[0])
            QMessageBox.information(self, "删除重孔完成", result.message or "已完成删除重孔。")
            self._reload_context(self._current_step())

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
