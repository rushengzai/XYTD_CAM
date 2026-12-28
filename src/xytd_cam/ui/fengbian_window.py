"""PNL封边 / SET封边状态诊断与执行弹窗（自然撑开零压扁，状态异常清晰可见）。"""

from __future__ import annotations

import inspect
import os
import sys
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import ROLE_PNL, ROLE_SET, primary_step_name

from .base_dialog import BaseToolDialog, StatusBanner, repolish
from .contracts import (
    FengbianContext,
    FengbianLayerStatus,
    FengbianRequest,
    FengbianResult,
)
from .tokens import COLORS, MOTION, SPACING, module_version
from .window_utils import CollapsibleReveal, ensure_qt_app, make_vector_icon

__all__ = [
    "FengbianContext",
    "FengbianLayerStatus",
    "FengbianRequest",
    "FengbianResult",
    "FengbianWindow",
]


class FengbianWindow(BaseToolDialog):
    """PNL封边 / SET封边状态窗体：展示 2~10 层自动适配、跳过与不成对异常诊断。"""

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
        self.step_combo = None
        self._arrow_labels: List[QLabel] = []

        self._build_layout()
        self._refresh_context_ui(resize_window=False)
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(520, min_w=500, auto_height=True)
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
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            self._context.title,
            "",
            self._context.job,
            step=self._context.step,
            steps=self._resolve_steps(self._context),
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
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
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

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
        self._rows_layout.setSpacing(SPACING.xs)
        layout.addLayout(self._rows_layout)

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
        self._skipped_reveal.setStyleSheet("")
        self._skipped_reveal.setAutoFillBackground(False)
        skipped_group.addWidget(self._skipped_reveal)
        layout.addLayout(skipped_group)
        return card

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _arrow_style(self) -> str:
        return f"color: {COLORS.brand_fg}; font-weight: 700; background: transparent;"

    def _auto_mode(self) -> bool:
        return self._context.mode in ("pnl", "set")

    def _role_step_hint(self) -> str:
        role = ROLE_PNL if self._context.mode == "pnl" else ROLE_SET
        return primary_step_name(role)

    def _is_blocked(self) -> bool:
        if self._missing:
            return True
        return self._auto_mode() and not self._context.active_pairs

    @staticmethod
    def _clear_layout_widgets(layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _build_pair_row(self, pair: FengbianLayerStatus, parent: QWidget, arrow_css: str) -> QFrame:
        row_frame = QFrame(parent)
        row_frame.setProperty("ruleBox", True)
        row_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row_frame.setMinimumHeight(34)
        row = QHBoxLayout(row_frame)
        row.setContentsMargins(SPACING.md, SPACING.xs, SPACING.md, SPACING.xs)
        row.setSpacing(6)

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
        elif self._auto_mode() and not pair.source_exists and not pair.target_exists:
            st = QLabel("跳过（本 JOB 无此层）", row_frame)
            st.setProperty("badge", "monoNeutral")
        else:
            parts = []
            if not pair.source_exists:
                parts.append(f"缺 {pair.source_layer}")
            if not pair.target_exists:
                parts.append(f"缺 {pair.target_layer}")
            text = " / ".join(parts)
            if self._auto_mode():
                text = f"异常 · {text}"
            st = QLabel(text, row_frame)
            st.setProperty("badge", "danger")
        row.addWidget(st, 0, Qt.AlignVCenter)
        return row_frame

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
        self._clear_layout_widgets(self._rows_layout)
        self._clear_layout_widgets(self._skipped_rows_layout)
        self._arrow_labels = []

        arrow_css = self._arrow_style()
        auto = self._auto_mode()
        main_pairs = [p for p in self._context.pairs if not (auto and not p.source_exists and not p.target_exists)]
        skipped_pairs = [p for p in self._context.pairs if auto and not p.source_exists and not p.target_exists]

        if not main_pairs:
            empty = QLabel("当前 Step 暂无生效或异常封边层对", self._layers_card)
            empty.setProperty("role", "muted")
            self._rows_layout.addWidget(empty)
            if self._layers_card.isVisible():
                empty.show()
        else:
            for pair in main_pairs:
                row_frame = self._build_pair_row(pair, self._layers_card, arrow_css)
                self._rows_layout.addWidget(row_frame)
                if self._layers_card.isVisible():
                    row_frame.show()

        for pair in skipped_pairs:
            row_frame = self._build_pair_row(pair, self._skipped_box, arrow_css)
            self._skipped_rows_layout.addWidget(row_frame)

        self._sync_skipped_toggle_visual()
        if skipped_pairs:
            self._skipped_reveal.set_revealed(self._skipped_expanded, animate=False)

    def _fit_window_height(self, *, shrink_if_compact: bool = False) -> None:
        self.setMinimumHeight(0)
        for widget in (self._layers_card, self):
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

        auto = self._auto_mode()
        title = self._context.title
        active = self._context.active_pairs
        skipped = self._context.skipped_pairs
        blocked = self._is_blocked()
        if auto:
            summary = f"生效 {len(active)} 组 · 跳过 {len(skipped)} 组"
            if self._missing:
                summary += f" · 异常 {len(self._missing)} 层"
            self._summary_badge.setText(summary)
        else:
            self._summary_badge.setText(
                f"共 {len(self._context.pairs)} 组 · "
                + ("全部就绪" if not self._missing else f"缺失 {len(self._missing)} 层")
            )
        repolish(self._summary_badge, badge="board" if not blocked else "danger")
        self._rebuild_pair_rows()

        role_name = "拼板" if self._context.mode == "pnl" else "连片"
        if self._missing:
            self.notice_banner.set_banner(
                "danger",
                f"当前 STEP ({self._context.step}) 存在不成对图层：{', '.join(self._missing)}。\n"
                f"源层与目标层仅存在一端时无法执行 {title}；整对缺失的层已自动跳过，补齐后点「刷新」。",
            )
        elif auto and not active:
            self.notice_banner.set_banner(
                "danger",
                f"当前 STEP ({self._context.step}) 没有可执行的封边层对，"
                f"请切换到{role_name} Step（如 {self._role_step_hint()}）或补齐源/目标层后点「刷新」。",
            )
        else:
            targets = ", ".join(p.target_layer for p in active)
            margin_text = "0.2 mm" if self._context.mode == "set" else "0.3 mm"
            self.notice_banner.set_banner(
                "warn",
                f"提示：封边间距 {margin_text}，执行前将先在临时层试算并备份，"
                f"确认后写回目标层（{targets}）；未使用的 {len(skipped)} 组层对已自动跳过。",
            )

        self.btn_cancel.setText("关闭" if blocked else "取消")
        if self.btn_ok is not None:
            self.btn_ok.setText(f"开始{self._context.title}")
            self.btn_ok.setVisible(not blocked)
            self.btn_ok.setEnabled((not self._busy) and (not blocked))
            self.btn_ok.setDefault(not blocked)
        if blocked:
            status = f"异常 {len(self._missing)} 个图层，无法执行" if self._missing else "没有可执行的封边层对，无法执行"
        else:
            status = f"生效 {len(active)} 组，跳过 {len(skipped)} 组"
        self._set_status(status)
        if resize_window:
            self._fit_window_height()

    def on_theme_changed(self, _theme: str) -> None:
        arrow_css = self._arrow_style()
        for lbl in self._arrow_labels:
            lbl.setStyleSheet(arrow_css)
        if hasattr(self, "notice_banner"):
            self.notice_banner.refresh()
        if hasattr(self, "_summary_badge"):
            repolish(self._summary_badge)
        if hasattr(self, "_btn_toggle_skipped"):
            self._sync_skipped_toggle_visual()

    def _set_busy(self, busy: bool, text: str = "", *, running: bool = False) -> None:
        self._busy = busy
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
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
                status = f"已刷新：{new_ctx.job.upper()} / {new_ctx.step} 生效 {len(new_ctx.active_pairs)} 组，跳过 {len(new_ctx.skipped_pairs)} 组"
            self._set_busy(False, status)

        def _on_err(exc: Exception) -> None:
            self._reloading = False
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
        req = FengbianRequest(job=self._context.job, step=self.current_step() or self._context.step, mode=self._context.mode)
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
