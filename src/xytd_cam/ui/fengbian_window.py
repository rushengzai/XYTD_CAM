"""2 层 / 4 层封边状态诊断与执行弹窗（自然撑开零压扁，状态异常清晰可见）。"""

from __future__ import annotations

import os
import sys
from typing import Any, List, Optional

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import ROLE_PNL, primary_step_name

from .base_dialog import BaseToolDialog, StatusBanner, repolish
from .contracts import (
    FengbianContext,
    FengbianLayerStatus,
    FengbianRequest,
    FengbianResult,
)
from .tokens import COLORS, SPACING, module_version
from .window_utils import ensure_qt_app, make_vector_icon

__all__ = [
    "FengbianContext",
    "FengbianLayerStatus",
    "FengbianRequest",
    "FengbianResult",
    "FengbianWindow",
]


class FengbianWindow(BaseToolDialog):
    """2 层 / 4 层封边状态窗体：仅展示层映射检查与缺失诊断，绝不压缩裁切。"""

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
        self._header_step_badge: Optional[QLabel] = None
        self._arrow_labels: List[QLabel] = []

        self._build_layout()
        self._refresh_context_ui(resize_window=False)
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(520, min_w=460, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            self._context.title,
            "",
            self._context.job,
            step=self._context.step or "—",
            on_refresh=self._on_refresh,
        )
        self._header_step_badge = next(
            (lbl for lbl in header.findChildren(QLabel) if lbl.text().startswith("STEP:")),
            None,
        )
        if self.btn_refresh is not None:
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        root.addWidget(header)

        self.notice_banner = StatusBanner(self)
        root.addWidget(self.notice_banner)

        root.addWidget(self._build_layers_card())
        root.addLayout(
            self._build_footer(
                f"开始{self._context.title}",
                cancel_text="关闭" if self._missing else "取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )

    def _build_layers_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("源层 → 目标层状态检查", card)
        title.setProperty("role", "sectionTitle")
        self._summary_badge = QLabel("", card)
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self._summary_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self._layers_card = card
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(SPACING.sm)
        layout.addLayout(self._rows_layout)
        return card

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _arrow_style(self) -> str:
        return f"color: {COLORS.brand_fg}; font-weight: 700; background: transparent;"

    def _rebuild_pair_rows(self) -> None:
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._arrow_labels = []

        arrow_css = self._arrow_style()
        for pair in self._context.pairs:
            row_frame = QFrame(self._layers_card)
            row_frame.setProperty("ruleBox", True)
            row_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_frame.setMinimumHeight(38)
            row = QHBoxLayout(row_frame)
            row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            row.setSpacing(SPACING.sm)

            src_lbl = QLabel(pair.source_layer, row_frame)
            src_lbl.setProperty("role", "mono")
            arrow_lbl = QLabel("→", row_frame)
            arrow_lbl.setStyleSheet(arrow_css)
            dst_lbl = QLabel(pair.target_layer, row_frame)
            dst_lbl.setProperty("role", "mono")
            self._arrow_labels.append(arrow_lbl)

            row.addWidget(src_lbl, 0, Qt.AlignVCenter)
            row.addWidget(arrow_lbl, 0, Qt.AlignVCenter)
            row.addWidget(dst_lbl, 0, Qt.AlignVCenter)
            row.addStretch(1)

            if pair.source_exists and pair.target_exists:
                st = QLabel("就绪", row_frame)
                st.setProperty("badge", "board")
            else:
                parts = []
                if not pair.source_exists:
                    parts.append(f"缺 {pair.source_layer}")
                if not pair.target_exists:
                    parts.append(f"缺 {pair.target_layer}")
                st = QLabel(" / ".join(parts), row_frame)
                st.setProperty("badge", "danger")
            row.addWidget(st, 0, Qt.AlignVCenter)
            self._rows_layout.addWidget(row_frame)

    def _fit_window_height(self) -> None:
        layout = self.layout()
        if layout is not None:
            layout.activate()
        screen = QApplication.primaryScreen()
        max_h = int(screen.availableGeometry().height() * 0.88) if screen is not None else 760
        hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height()) + 8
        target_h = min(hint_h, max_h)
        self.setMinimumHeight(target_h)
        self.resize(self.width(), target_h)

    def _refresh_context_ui(self, *, resize_window: bool = True) -> None:
        self._missing = self._context.missing_layers
        self.update_header_job(self._context.job)
        if self._header_step_badge is not None:
            step_txt = self._context.step.upper() if self._context.step else "—"
            self._header_step_badge.setText(f"STEP: {step_txt}")
            self._header_step_badge.setVisible(bool(self._context.step))

        self._summary_badge.setText(
            f"共 {len(self._context.pairs)} 组 · "
            + ("全部就绪" if not self._missing else f"缺失 {len(self._missing)} 层")
        )
        repolish(self._summary_badge, badge="board" if not self._missing else "danger")
        self._rebuild_pair_rows()

        if self._missing:
            self.notice_banner.set_banner(
                "danger",
                f"当前 STEP ({self._context.step}) 缺少必需图层：{', '.join(self._missing)}。\n"
                f"请先切换到拼板 Step（如 {primary_step_name(ROLE_PNL)}）并补齐上述图层后点「刷新」。",
            )
        else:
            targets = ", ".join(p.target_layer for p in self._context.pairs)
            self.notice_banner.set_banner(
                "warn",
                f"提示：执行前将清空目标层（{targets}）已有图形并重新生成封边。",
            )

        self.btn_cancel.setText("关闭" if self._missing else "取消")
        if self.btn_ok is not None:
            self.btn_ok.setText(f"开始{self._context.title}")
            self.btn_ok.setVisible(not self._missing)
            self.btn_ok.setEnabled((not self._busy) and (not self._missing))
            self.btn_ok.setDefault(not self._missing)
        self._set_status(
            f"缺失 {len(self._missing)} 个必需图层，无法执行" if self._missing else "全部图层就绪"
        )
        if resize_window:
            self._fit_window_height()

    def on_theme_changed(self, _theme: str) -> None:
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        arrow_css = self._arrow_style()
        for lbl in self._arrow_labels:
            lbl.setStyleSheet(arrow_css)
        if hasattr(self, "notice_banner"):
            self.notice_banner.refresh()
        if hasattr(self, "_summary_badge"):
            repolish(self._summary_badge)

    def _set_busy(self, busy: bool, text: str = "", *, running: bool = False) -> None:
        self._busy = busy
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and (not self._missing))
            self.btn_ok.setText("封边中…" if (busy and running) else f"开始{self._context.title}")
        self.btn_cancel.setEnabled(not busy)
        self._set_status(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "正在从 Genesis 刷新工单与图层状态…")

        def _on_ok(new_ctx: FengbianContext) -> None:
            self._context = new_ctx
            self._refresh_context_ui(resize_window=True)
            status = (
                f"已刷新：缺失 {len(self._missing)} 个必需图层"
                if self._missing
                else f"已刷新：{new_ctx.job.upper()} / {new_ctx.step} 全部图层就绪"
            )
            self._set_busy(False, status)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "刷新失败")
            self.show_error("刷新失败", str(exc))

        self.run_async(lambda: self._service.load_context(), on_success=_on_ok, on_error=_on_err)

    def _on_confirm(self) -> None:
        if self._busy or self._missing:
            return
        req = FengbianRequest(
            job=self._context.job,
            step=self._context.step,
            mode=self._context.mode,
        )
        self._set_busy(True, f"正在执行{self._context.title}…", running=True)

        def _on_ok(result: FengbianResult) -> None:
            self._set_busy(False, result.message or "完成")
            if not result.ok:
                self.show_error("执行失败", result.message or f"{self._context.title}失败。")
                return
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewFengbianService

        mode_arg = "4l" if "--4l" in sys.argv else "2l"
        FengbianWindow(_PreviewFengbianService(mode_arg, "--missing" in sys.argv)).show_modal()
