"""2 层 / 4 层封边状态诊断与执行弹窗（自然撑开零压扁，状态异常清晰可见）。"""

from __future__ import annotations

import os
import sys
from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog
from .contracts import (
    FengbianContext,
    FengbianLayerStatus,
    FengbianRequest,
    FengbianResult,
    FengbianServiceProtocol,
)
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "FengbianContext",
    "FengbianLayerStatus",
    "FengbianRequest",
    "FengbianResult",
    "FengbianServiceProtocol",
    "FengbianWindow",
    "_PreviewFengbianService",
]


class _FengbianDialog(BaseToolDialog):
    """2 层 / 4 层封边状态窗体：仅展示层映射检查与缺失诊断，绝不压缩裁切。"""

    def __init__(
        self,
        service: FengbianServiceProtocol,
        context: FengbianContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(context.title, parent, version=module_version(f"fengbian_{context.mode}"))
        self._service = service
        self._context = context
        self._missing = context.missing_layers

        self._build_layout()
        self.bind_standard_shortcuts(
            on_confirm=None if self._missing else self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.finalize_window(520, min_w=460, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, _ = self._build_header_card(
            self._context.title,
            f"{BRAND_NAME} · {module_version(f'fengbian_{self._context.mode}')}",
            self._context.job,
            step=self._context.step,
        )
        root.addWidget(header)
        root.addWidget(self._build_layers_card())
        root.addWidget(self._build_notice_banner())
        root.addLayout(
            self._build_footer(
                f"开始{self._context.title}",
                cancel_text="关闭" if self._missing else "取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=not self._missing,
            )
        )
        self.status_label.setText(
            f"缺失 {len(self._missing)} 个必需图层，无法执行" if self._missing else "全部图层就绪"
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
        summary = QLabel(
            f"共 {len(self._context.pairs)} 组 · "
            + ("全部就绪" if not self._missing else f"缺失 {len(self._missing)} 层"),
            card,
        )
        if not self._missing:
            summary.setProperty("badge", "board")
        else:
            summary.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border-radius: {RADII.badge}px; padding: 3px 8px;"
                f"font-size: {FONTS.small_size}px; font-weight: 600;"
            )
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(summary, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        for pair in self._context.pairs:
            row_frame = QFrame(card)
            row_frame.setProperty("ruleBox", True)
            row_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_frame.setMinimumHeight(40)
            row = QHBoxLayout(row_frame)
            row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            row.setSpacing(SPACING.sm)

            mapping = QLabel(f"{pair.source_layer}  →  {pair.target_layer}", row_frame)
            mapping.setProperty("role", "mono")
            row.addWidget(mapping, 0, Qt.AlignVCenter)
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
                st.setStyleSheet(
                    f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                    f"border-radius: {RADII.badge}px; padding: 3px 8px;"
                    f"font-size: {FONTS.small_size}px; font-weight: 600;"
                )
            row.addWidget(st, 0, Qt.AlignVCenter)
            layout.addWidget(row_frame)

        return card

    def _build_notice_banner(self) -> QLabel:
        banner = QLabel(self)
        banner.setWordWrap(True)
        banner.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        if self._missing:
            banner.setText(
                f"当前 STEP ({self._context.step}) 缺少必需图层：{', '.join(self._missing)}。\n"
                "请先切换到正确的拼板 Step（如 pnl）并补齐上述图层后再重新执行。"
            )
            banner.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border: 1px solid #FECACA; border-radius: {RADII.control}px;"
                f"padding: 10px 12px; font-size: {FONTS.small_size}px; line-height: 1.5;"
            )
        else:
            targets = ", ".join(p.target_layer for p in self._context.pairs)
            banner.setText(f"提示：执行前将清空目标层（{targets}）已有图形并重新生成封边。")
            banner.setStyleSheet(
                f"background-color: {COLORS.status_warn_bg}; color: {COLORS.status_warn_fg};"
                f"border: 1px solid #FDE68A; border-radius: {RADII.control}px;"
                f"padding: 10px 12px; font-size: {FONTS.small_size}px;"
            )
        return banner

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and (not self._missing))
            self.btn_ok.setText("封边中…" if busy else f"开始{self._context.title}")
        self.btn_cancel.setEnabled(not busy)
        self.status_label.setText(text or ("处理中…" if busy else "就绪"))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if self._busy or self._missing:
            return
        self._set_busy(True, f"正在执行{self._context.title}…")
        try:
            result = self._service.run(
                FengbianRequest(
                    job=self._context.job,
                    step=self._context.step,
                    mode=self._context.mode,
                )
            )
        except Exception as exc:
            self._set_busy(False, "执行失败")
            QMessageBox.critical(self, "执行失败", str(exc))
            return

        self._set_busy(False, result.message or "完成")
        if not result.ok:
            QMessageBox.critical(self, "执行失败", result.message or f"{self._context.title}失败。")
            return
        self.accept()


class FengbianWindow:
    """2 层 / 4 层封边窗体封装。"""

    def __init__(
        self,
        service: FengbianServiceProtocol,
        context: Optional[FengbianContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _FengbianDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewFengbianService:
    """无 Genesis 环境下的封边窗体预览服务。"""

    def __init__(self, mode: str = "2l", simulate_missing: bool = False) -> None:
        self._mode = mode
        self._simulate_missing = simulate_missing

    def load_context(self) -> FengbianContext:
        if self._mode == "4l":
            pairs = (
                FengbianLayerStatus("t", "t++", "gtl", True, True),
                FengbianLayerStatus("2", "2++", "l2", not self._simulate_missing, not self._simulate_missing),
                FengbianLayerStatus("3", "3++", "l3", not self._simulate_missing, not self._simulate_missing),
                FengbianLayerStatus("b", "b++", "gbl", True, True),
            )
            return FengbianContext("4S43456A0", "PNL", "4l", "4 层封边", pairs)
        pairs = (
            FengbianLayerStatus("t", "t++", "gtl", True, True),
            FengbianLayerStatus("b", "b++", "gbl", True, not self._simulate_missing),
        )
        return FengbianContext("2S43456A0", "PNL", "2l", "2 层封边", pairs)

    def run(self, request: FengbianRequest) -> FengbianResult:
        QMessageBox.information(
            None,
            "预览模式",
            f"预览执行成功：{request.job} / {request.step}（模式：{request.mode}）",
        )
        return FengbianResult(ok=True, mode=request.mode, message="预览完成")


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        mode_arg = "4l" if "--4l" in sys.argv else "2l"
        FengbianWindow(_PreviewFengbianService(mode_arg, "--missing" in sys.argv)).show()
