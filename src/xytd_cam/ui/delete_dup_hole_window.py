"""删除重孔前端窗体：确认参与检查的钻孔层 → 一次执行 DFM 重孔删除。"""

from __future__ import annotations

import os
import sys
from typing import Dict, Optional, Set, Tuple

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

from .base_dialog import BaseToolDialog, make_checkbox_badge, style_checkbox_badge
from .contracts import (
    DeleteDupHoleContext,
    DeleteDupHoleRequest,
    DeleteDupHoleResult,
    DeleteDupHoleServiceProtocol,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "DeleteDupHoleContext",
    "DeleteDupHoleRequest",
    "DeleteDupHoleResult",
    "DeleteDupHoleServiceProtocol",
    "DeleteDupHoleWindow",
    "_PreviewDeleteDupHoleService",
]

_RULE_TEXT = (
    "口径：对所选钻孔层执行 Genesis DFM 检查表 `valor_dfm_nfpr`，"
    "删除类型为 Duplicate（重复孔）的特征；钻孔类型含 PTH/NPTH/Via/PTH - Pressfit/Via - Laser/Via - Photo，"
    "非钻孔图元不动，重复孔标记一并清除。"
)
_WARN_TEXT = (
    "此操作直接删除 STEP 内的重复孔图元，Genesis 侧没有撤销通道。"
    "执行前请确认料号已备份或可重新出图；执行后不留任何临时层。"
)


class _DupLayerRow(QFrame):
    """钻孔层勾选行（制程指示条 + 统一复选框 + 层名 + drill 徽标 + 参与状态）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.name = name
        self._checked = checked
        self._hovered = False
        self._on_click = on_click
        self.setObjectName("dupLayerRow")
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

        self.drill_badge = QLabel("drill", self)
        self.drill_badge.setProperty("badge", "brand")
        row.addWidget(self.drill_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh()

    def is_checked(self) -> bool:
        return self._checked

    def _refresh(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        self.state_label.setText("参与检查" if self._checked else "不参与")
        if self._checked:
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#dupLayerRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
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


class _DeleteDupHoleDialog(BaseToolDialog):
    """删除重孔对话框：列钻孔层 → 确认 → 执行 → 报结果。"""

    def __init__(
        self,
        service: DeleteDupHoleServiceProtocol,
        context: DeleteDupHoleContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("删除重孔", parent, version=module_version("delete_dup_hole"))
        self._service = service
        self._context = context
        # 默认一个都不勾选：删除重孔不可撤销，必须由用户显式指定参与层
        self._selected: Set[str] = set()
        self._rows: Dict[str, _DupLayerRow] = {}

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(680, 520, min_w=600, min_h=460)
        self._refresh_summary()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "删除重孔",
            "钻孔层内重复孔一键删除 · 不可撤销",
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
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        rule = QLabel(_RULE_TEXT, card)
        rule.setWordWrap(True)
        rule.setProperty("role", "muted")
        layout.addWidget(rule)

        self.warn_label = QLabel(_WARN_TEXT, card)
        self.warn_label.setWordWrap(True)
        layout.addWidget(self.warn_label)

        top = QHBoxLayout()
        title = QLabel("参与检查的钻孔层", card)
        title.setProperty("role", "sectionTitle")
        self.count_label = QLabel("", card)
        self.count_label.setProperty("badge", "count")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.count_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        quick = QHBoxLayout()
        quick.setSpacing(6)
        for label, handler in (("全选", self._select_all), ("清空", self._clear_selection)):
            btn = QPushButton(label, card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            quick.addWidget(btn)
        self.select_hint = QLabel("点层名可切换该层是否参与（默认不勾选）", card)
        self.select_hint.setProperty("role", "muted")
        quick.addSpacing(4)
        quick.addWidget(self.select_hint)
        quick.addStretch(1)
        layout.addLayout(quick)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)

        self.empty_label = QLabel("当前料号没有钻孔层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)

        self._rebuild_layer_list()
        return card

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        # 刷新/换 Step 后只保留仍然存在的层的勾选状态；新出现的层默认不勾（不自动补选）
        self._selected = {name for name in self._selected if name in layers}
        self.layer_list.clear()
        self._rows.clear()
        for name in layers:
            row = _DupLayerRow(name, name in self._selected, self._on_toggle_layer, self.layer_list)
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(QSize(0, row.sizeHint().height()))
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row)
            self._rows[name] = row
        self.empty_label.setVisible(not layers)
        self.layer_list.setVisible(bool(layers))

    # ---------- 勾选 ----------

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy:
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
        if self._busy:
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
        self.warn_label.setStyleSheet(
            f"color: {COLORS.status_warn_fg}; font-size: {FONTS.small_size}px;"
            "background: transparent; border: none;"
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy:
            if picked:
                self.status_label.setText(f"待检查 {picked} 个钻孔层")
            else:
                self.status_label.setText(f"请至少勾选一个钻孔层（共 {total} 层）")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for widget in (self.step_combo, self.btn_cancel, self.btn_refresh):
            if widget is not None:
                widget.setEnabled(not busy)
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled((not busy) and self._context.ready and picked > 0)
            self.btn_ok.setText("执行中…" if busy else "执行删除重孔")
        self.status_label.setText(text or ("执行中…" if busy else ""))
        QApplication.processEvents()

    # ---------- 交互 ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        prev_job = self._context.job
        prev_step = self._current_step()
        self._set_busy(True, "正在读取钻孔层…")

        def _on_ok(context: DeleteDupHoleContext) -> None:
            self._set_busy(False, "")
            self._context = context
            self.update_header_job(context.job)
            step_map = {name.strip().lower(): name.strip() for name in context.steps if name.strip()}
            if (
                step is None
                and prev_job
                and context.job.strip().lower() == prev_job.strip().lower()
                and prev_step.lower() in step_map
            ):
                chosen_step = step_map[prev_step.lower()]
            else:
                chosen_step = context.step
            self.sync_step_combo(self.step_combo, context.steps, chosen_step)
            self._rebuild_layer_list()
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        self.run_async(lambda: self._service.load_context(step or None), on_success=_on_ok, on_error=_on_err)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择钻孔层", "请至少勾选一个要参与删除重孔的钻孔层。")
            return
        step = self._current_step()
        answer = QMessageBox.question(
            self, "确认删除重孔",
            f"将在 {step} 的以下 {len(layers)} 个钻孔层中删除重复孔：\n\n{'、'.join(layers)}\n\n"
            "该操作不可撤销，确定继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        request = DeleteDupHoleRequest(job=self._context.job, step=step, layers=layers)
        self._set_busy(True, f"正在删除 {len(layers)} 个钻孔层的重孔…")

        def _on_ok(result: DeleteDupHoleResult) -> None:
            self._set_busy(False, "")
            if not result.ok:
                self.status_label.setText((result.message or "删除重孔失败").splitlines()[0])
                self.show_error("删除重孔失败", result.message or "删除重孔失败。")
                return
            self.status_label.setText((result.message or "完成").splitlines()[0])
            QMessageBox.information(self, "删除重孔完成", result.message or "已完成删除重孔。")
            self._reload_context(self._current_step())

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "删除重孔失败")
            self.show_error("删除重孔失败", str(exc))

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_summary()


class DeleteDupHoleWindow:
    """删除重孔窗体封装。"""

    def __init__(
        self,
        service: DeleteDupHoleServiceProtocol,
        context: Optional[DeleteDupHoleContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _DeleteDupHoleDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _DeleteDupHoleDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewDeleteDupHoleService:
    """无 Genesis 环境下的删除重孔预览服务。"""

    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext:
        return DeleteDupHoleContext(
            "2P43217A0", (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"), ("1.txt", "f01"),
        )

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult:
        return DeleteDupHoleResult(
            ok=True, step=request.step, layers=tuple(request.layers),
            message=f"{request.step}：{'、'.join(request.layers)} 已执行删除重孔（Duplicate）",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        DeleteDupHoleWindow(_PreviewDeleteDupHoleService()).show()
