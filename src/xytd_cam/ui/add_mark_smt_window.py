"""加 MARK 点与定位孔 前端窗体（等比板框空间蓝图、2 列目标层芯片矩阵、非 set 确认防呆）。"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import (
    BaseToolDialog,
    StatusBanner,
    ToggleOptionRow,
    repolish,
)
from xytd_cam.contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    MarkSmtCorner,
    MarkSmtLayerTarget,
)
from .liquid_theme import get_theme_manager
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

from .mark_smt_diagram import _fmt_mm
from .mark_smt_layout import _MarkSmtLayout


if TYPE_CHECKING:
    from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners


__all__ = [
    "AddMarkSmtContext",
    "AddMarkSmtRequest",
    "AddMarkSmtResult",
    "AddMarkSmtWindow",
    "MarkSmtCorner",
    "MarkSmtLayerTarget",
    "compute_mark_smt_corners",
]

def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name == "compute_mark_smt_corners":
        from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners
        return compute_mark_smt_corners
    raise AttributeError(name)


class AddMarkSmtWindow(_MarkSmtLayout, BaseToolDialog):
    """加 MARK 点与定位孔 参数配置与等比空间蓝图实时预览弹窗。"""

    def __init__(
        self,
        service: Any,
        context: Optional[AddMarkSmtContext] = None,
        *,
        initial_edge_side: str = "left_right",
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("加 MARK 点与定位孔", parent, version=module_version("add_mark_smt"))
        self._service = service
        self._context = resolved_context
        self._initial_edge_side = initial_edge_side
        self._reloading = False
        self.step_combo = None
        self._non_set_guard: Optional[ToggleOptionRow] = None
        self._non_set_box: Optional[QFrame] = None
        self._non_set_banner: Optional[StatusBanner] = None
        self._non_set_label: Optional[QLabel] = None
        self._corner_views: List[Tuple[QLabel, QLabel, QLabel, QLabel]] = []
        self._current_corners: Tuple[MarkSmtCorner, ...] = ()
        self._param_error = ""

        self._build_layout()
        self._refresh_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(860, 620, min_w=740, min_h=540)
        self.setMinimumWidth(min(self.width(), max(self.minimumWidth(), self.minimumSizeHint().width())))
        self._fit_dynamic_content()

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加 MARK 点与定位孔",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.status_banner = StatusBanner(self)
        root.addWidget(self.status_banner)

        self._notice_host = QWidget(self)
        self._notice_layout = QVBoxLayout(self._notice_host)
        self._notice_layout.setContentsMargins(0, 0, 0, 0)
        self._notice_layout.setSpacing(0)
        root.addWidget(self._notice_host)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 10)
        body.addWidget(self._build_right_card(), 12)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "添加 MARK 与 SMT 孔",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )
        policy = self.status_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.status_label.setSizePolicy(policy)
        self._rebuild_notice()

    @staticmethod
    def _disconnect_theme_signals(widget: QWidget) -> None:
        theme_signal = get_theme_manager().theme_changed
        for child in (widget, *widget.findChildren(QWidget)):
            for slot_name in ("refresh", "_on_theme_changed"):
                slot = getattr(child, slot_name, None)
                if callable(slot):
                    try:
                        theme_signal.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass

    def _rebuild_notice(self) -> None:
        while self._notice_layout.count():
            item = self._notice_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._disconnect_theme_signals(widget)
                widget.setParent(None)
                widget.deleteLater()
        self._non_set_guard = None
        self._non_set_box = None
        self._non_set_banner = None
        self._non_set_label = None
        notice = self._build_notice_section()
        if notice is not None:
            self._notice_layout.addWidget(notice)
            self._notice_host.setVisible(True)
        else:
            self._notice_host.setVisible(False)
        if self.btn_ok is not None:
            self.btn_ok.setVisible(not bool(self._context.error_message))

    def _set_success(self, message: str = "") -> None:
        self.status_banner.set_banner("success" if message else "info", message)
        # 横幅显示完整回执时，保留底栏占位及状态原文，不重复显示摘要。
        self.status_label.setVisible(not message)
        self.status_label.setToolTip(message)

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._set_success()
        self._reloading = True
        self._set_busy(True, f"正在读取 {step or self._context.step} 板框与图层…")

        def _read() -> AddMarkSmtContext:
            ctx = self._service.load_context(step) if step else self._service.load_context()
            if step and ctx.ready and ctx.step.casefold() != step.casefold():
                raise RuntimeError(f"请求 {step}，实际返回 {ctx.step}。")
            return ctx

        def _loaded(new_ctx: AddMarkSmtContext, detail: str = "") -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            self._rebuild_notice()
            self._rebuild_target_chips()
            self._refresh_profile_label()
            self._refresh_preview()
            # 重建非连片确认和预览后才允许处理下一次点击或快捷键。
            self._reloading = False
            self._set_busy(False, detail or self.status_label.text())

        def _on_err(exc: Exception) -> None:
            _loaded(AddMarkSmtContext(self._context.job, step or self._context.step,
                                      error_message="未能读取 Step，板框和图层尚未确认，请刷新后重试。"), str(exc))

        self.run_async(_read, on_success=_loaded, on_error=_on_err)

    def _on_refresh(self) -> None:
        self._reload_context(None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _refresh_profile_label(self) -> None:
        ctx = self._context
        prof_text = (
            f"{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "未检测到 Profile"
        )
        self.profile_label.setText(prof_text)
        self.profile_label.setToolTip(
            f"X: {_fmt_mm(ctx.profile_xmin)}..{_fmt_mm(ctx.profile_xmax)} mm, "
            f"Y: {_fmt_mm(ctx.profile_ymin)}..{_fmt_mm(ctx.profile_ymax)} mm"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "当前 Step 未检测到有效 Profile 外形"
        )

    def _current_edge_side(self) -> str:
        return str(self.edge_side_combo.currentData() or "left_right")

    def _build_request(self) -> AddMarkSmtRequest:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM, _DEFAULT_SPACING

        return AddMarkSmtRequest(
            job=self._context.job,
            step=self._context.step,
            edge_side=self._current_edge_side(),
            edge_x_mm=float(self.edge_x_spin.value()),
            edge_y_mm=float(self.edge_y_spin.value()),
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
            include_labels=self.labels_toggle.is_checked(),
        )

    def _reset_defaults(self) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_EDGE_X, _DEFAULT_EDGE_Y

        self.edge_side_combo.setCurrentIndex(0)
        self.edge_x_spin.setValue(_DEFAULT_EDGE_X)
        self.edge_y_spin.setValue(_DEFAULT_EDGE_Y)
        self.labels_toggle.set_checked(True)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners, _DEFAULT_ASYM, _DEFAULT_SPACING

        self._set_success()
        ctx = self._context
        edge_side = self._current_edge_side()
        edge_x = float(self.edge_x_spin.value())
        edge_y = float(self.edge_y_spin.value())
        corners, err = compute_mark_smt_corners(
            ctx.profile_xmin,
            ctx.profile_ymin,
            ctx.profile_xmax,
            ctx.profile_ymax,
            edge_side=edge_side,
            edge_x_mm=edge_x,
            edge_y_mm=edge_y,
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
        )
        self._current_corners = corners
        self._param_error = err

        self.blueprint_canvas.set_state(
            xmin=ctx.profile_xmin,
            ymin=ctx.profile_ymin,
            xmax=ctx.profile_xmax,
            ymax=ctx.profile_ymax,
            edge_side=edge_side,
            edge_x=edge_x,
            edge_y=edge_y,
            include_labels=self.labels_toggle.is_checked(),
            corners=corners,
            error=err,
        )

        if err:
            # 没有可用板框时，不能据此判定距边参数越界。
            self.param_error_banner.set_banner("danger", "" if ctx.error_message else err)
            self.preview_badge.setText("未就绪" if ctx.error_message else "参数越界")
            repolish(self.preview_badge, badge="neutral" if ctx.error_message else "danger")
            for name_lbl, tag_lbl, smt_lbl, mark_lbl in self._corner_views:
                name_lbl.setText("—")
                tag_lbl.setText("未就绪")
                repolish(tag_lbl, badge="neutral")
                smt_lbl.setText("SMT : —")
                mark_lbl.setText("MARK: —")
        else:
            self.param_error_banner.set_banner("danger", "")
            self.preview_badge.setText("4 组已计算")
            repolish(self.preview_badge, badge="board")

            for (name_lbl, tag_lbl, smt_lbl, mark_lbl), corner in zip(self._corner_views, corners):
                name_lbl.setText(corner.label)
                if corner.is_asymmetric:
                    tag_lbl.setText(f"防呆 +{_fmt_mm(_DEFAULT_ASYM)}")
                    repolish(tag_lbl, badge="warn")
                else:
                    tag_lbl.setText("标准")
                    repolish(tag_lbl, badge="neutral")
                smt_lbl.setText(f"SMT  ({_fmt_mm(corner.smt_x)}, {_fmt_mm(corner.smt_y)})")
                mark_lbl.setText(f"MARK ({_fmt_mm(corner.mark_x)}, {_fmt_mm(corner.mark_y)})")

        self._update_action_state()

    def _can_submit(self) -> bool:
        if self._busy or self.current_step() != self._context.step:
            return False
        if self._context.error_message or not self._context.ready:
            return False
        if not self._context.matched_layers:
            return False
        if self._param_error or not self._current_corners:
            return False
        if self._non_set_guard is not None and not self._non_set_guard.is_checked():
            return False
        return True

    def _update_action_state(self) -> None:
        can = self._can_submit()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
        if self._context.error_message:
            self.status_label.setText("前置检查未通过，无法执行")
        elif self._param_error:
            self.status_label.setText("参数越界，请调整后重试")
        elif self._non_set_guard is not None and not self._non_set_guard.is_checked():
            self.status_label.setText(f"当前为非连片 Step（{self._context.step}），勾选确认后可执行")
        else:
            self.status_label.setText(
                f"命中 {len(self._context.matched_layers)} 层，跳过 {len(self._context.missing_layers)} 层"
            )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (
            self.edge_side_combo,
            self.edge_x_spin,
            self.edge_y_spin,
            self.btn_reset,
            self.btn_cancel,
        ):
            w.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.labels_toggle.set_enabled(not busy)
        if self._non_set_guard is not None:
            self._non_set_guard.set_enabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_submit())
            self.btn_ok.setText("写入中…" if busy else "添加 MARK 与 SMT 孔")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_apply(self) -> None:
        if not self._can_submit():
            return
        self._set_success()
        req = self._build_request()
        self._set_busy(True, f"正在向 {len(self._context.matched_layers)} 层写入 MARK 点与 SMT 孔…")

        def _on_ok(result: AddMarkSmtResult) -> None:
            msg = (result.message or f"已向 {len(result.written_layers)} 个图层写入 MARK 点与 SMT 孔。").strip()
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "添加 MARK 点与 SMT 孔失败。")
                return
            summary = msg.splitlines()[0]
            self._set_busy(False, summary)
            self._set_success(msg)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "写入失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self.status_banner.refresh()
        if self._non_set_banner is not None:
            self._non_set_banner.refresh()
        self._rebuild_target_chips()
        self.blueprint_canvas.update()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewAddMarkSmtService

        mode_arg = "set"
        for candidate in ("non-set", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        side_arg = "top_bottom" if "--top-bottom" in sys.argv else "left_right"
        AddMarkSmtWindow(_PreviewAddMarkSmtService(mode_arg), initial_edge_side=side_arg).show_modal()
