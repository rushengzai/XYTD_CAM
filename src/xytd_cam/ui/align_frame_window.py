"""模板框对齐与模板文字联动窗体（高度对齐 + 自动填宽/高/PCS + 顶边文字打散转焊盘）。"""

from __future__ import annotations

import os
import re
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
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, ToggleOptionRow
from .contracts import (
    AlignFrameContext,
    AlignFrameLine,
    AlignFrameRequest,
    AlignFrameResult,
    AlignFrameServiceProtocol,
)
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "AlignFrameContext",
    "AlignFrameLine",
    "AlignFrameRequest",
    "AlignFrameResult",
    "AlignFrameServiceProtocol",
    "AlignFrameWindow",
    "_PreviewAlignFrameService",
    "format_spec_preview",
]

_SPEC_RE = re.compile(r"(?i)\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+(?=\s*PCS/PNL\b)")


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _fmt_dim(value: float) -> str:
    rounded = round(value)
    if abs(value - rounded) < 0.005:
        return str(int(rounded))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _fmt_delta(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm（已对齐）"
    direction = "向上" if delta > 0 else "向下"
    sign = "+" if delta > 0 else "-"
    return f"{direction} {sign}{_fmt_mm(abs(delta))} mm"


def format_spec_preview(width: float, height: float, pcs: int, sample: str = "") -> str:
    """预览即将填入模板底边的板规格字符串。"""
    prefix = f"{_fmt_dim(width)}*{_fmt_dim(height)}*{max(0, int(pcs))}"
    if sample and _SPEC_RE.search(sample):
        return _SPEC_RE.sub(prefix, sample, count=1)
    return f"{prefix}PCS/PNL $$yyyy -$$mm -$$dd  FW"


class _AlignFrameDialog(BaseToolDialog):
    """模板框高度对齐、底边规格文字自动填入与顶边文字打散联动确认弹窗。"""

    def __init__(
        self,
        service: AlignFrameServiceProtocol,
        context: AlignFrameContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("模板框对齐", parent, version=module_version("align_frame"))
        self._service = service
        self._context = context
        self._reloading = False
        self.step_combo = None
        self._has_spec_layers = bool(context.spec_text_layers)
        self._has_break_layers = bool(context.break_text_layers)
        self._base_ready = context.ready and (not context.error_message)

        self._build_layout()
        self._refresh_text_preview()
        self._update_action_state()
        self.bind_standard_shortcuts(
            on_confirm=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.finalize_window(580, min_w=520, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "模板框对齐",
            f"{BRAND_NAME} · {module_version('align_frame')} · 高度对齐 / 规格文字 / 顶边打散",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
        )
        root.addWidget(header)

        self._body_host = QWidget(self)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(SPACING.md)
        root.addWidget(self._body_host)

        root.addLayout(
            self._build_footer(
                "确认执行",
                cancel_text="取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )
        self._rebuild_body()

    def _rebuild_body(self) -> None:
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for attr in ("spec_toggle", "pcs_spin", "spec_preview_lbl", "break_toggle"):
            if hasattr(self, attr):
                delattr(self, attr)

        self._has_spec_layers = bool(self._context.spec_text_layers)
        self._has_break_layers = bool(self._context.break_text_layers)
        self._base_ready = self._context.ready and (not self._context.error_message)

        self._body_layout.addWidget(self._build_summary_card())
        if self._base_ready:
            self._body_layout.addWidget(self._build_text_card())
        banner = self._build_notice_banner()
        if banner is not None:
            self._body_layout.addWidget(banner)

        if self.btn_ok is not None:
            self.btn_ok.setVisible(self._base_ready)
        self.btn_cancel.setText("关闭" if not self._base_ready else "取消")
        self._refresh_text_preview()
        self._update_action_state()

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reloading = True
        self.status_label.setText(f"正在检测 {clean}…")
        QApplication.processEvents()
        try:
            new_ctx = self._service.load_context(clean)
        except TypeError:
            self._reloading = False
            return
        except Exception as exc:
            self._reloading = False
            self.status_label.setText(f"切换 Step 失败：{exc}")
            return
        if not new_ctx.steps and self._context.steps:
            from dataclasses import replace
            new_ctx = replace(new_ctx, steps=self._context.steps)
        self._context = new_ctx
        self._rebuild_body()
        self.adjustSize()
        self._reloading = False

    def _build_summary_card(self) -> QFrame:
        ctx = self._context
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("高度契合预览", card)
        title.setProperty("role", "sectionTitle")
        self.state_badge = QLabel(card)
        if ctx.error_message:
            self.state_badge.setText("无法执行")
            self.state_badge.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border-radius: {RADII.badge}px; padding: 3px 8px;"
                f"font-size: {FONTS.small_size}px; font-weight: 600;"
            )
        elif ctx.already_aligned:
            self.state_badge.setText("高度已对齐")
            self.state_badge.setProperty("badge", "board")
        else:
            self.state_badge.setText("待对齐")
            self.state_badge.setStyleSheet(
                f"background-color: {COLORS.status_info_bg}; color: {COLORS.status_info_fg};"
                f"border-radius: {RADII.badge}px; padding: 3px 8px;"
                f"font-size: {FONTS.small_size}px; font-weight: 600;"
            )
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        pnl_text = (
            f"{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm（顶 Y = {_fmt_mm(ctx.profile_ymax)}）"
            if ctx.profile_height > 0
            else "未检测到有效 Profile"
        )
        tpl_text = (
            f"{_fmt_mm(ctx.template_height)} mm（顶 Y = {_fmt_mm(ctx.template_ymax)}）"
            if ctx.template_height > 0
            else "未识别"
        )
        delta_text = _fmt_delta(ctx.delta_y) if ctx.template_height > 0 and ctx.profile_height > 0 else "—"
        layers_text = (
            f"全部 board 层（{ctx.board_layer_count} 层）+ {ctx.frame_layer} 层"
            if ctx.frame_layer_exists
            else f"缺少 {ctx.frame_layer} 层"
        )
        lines_text = (
            f"{len(ctx.vertical_lines)} 条贯穿竖线（X = {', '.join(_fmt_mm(item.x) for item in ctx.vertical_lines)}）"
            if ctx.vertical_lines
            else f"{ctx.frame_layer} 层未识别到贯穿竖线"
        )

        rows = (
            ("当前拼板外形", pnl_text, False),
            ("当前模板高度", tpl_text, False),
            ("预计垂直移动", delta_text, not ctx.error_message and not ctx.already_aligned),
            ("受影响图层", layers_text, False),
            ("竖框线调整", lines_text, False),
        )
        for label_text, value_text, highlight in rows:
            row_frame = QFrame(card)
            row_frame.setProperty("ruleBox", True)
            row_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_frame.setMinimumHeight(38)
            row = QHBoxLayout(row_frame)
            row.setContentsMargins(SPACING.md, 6, SPACING.md, 6)
            row.setSpacing(SPACING.sm)

            key_lbl = QLabel(label_text, row_frame)
            key_lbl.setProperty("role", "secondary")
            val_lbl = QLabel(value_text, row_frame)
            if highlight:
                val_lbl.setStyleSheet(
                    f"color: {COLORS.brand_primary}; font-family: '{FONTS.mono}', '{FONTS.ui}';"
                    f"font-size: {FONTS.body_size}px; font-weight: 700;"
                )
            else:
                val_lbl.setProperty("role", "mono")
            row.addWidget(key_lbl, 0, Qt.AlignVCenter)
            row.addStretch(1)
            row.addWidget(val_lbl, 0, Qt.AlignVCenter)
            layout.addWidget(row_frame)

        return card

    def _build_text_card(self) -> QFrame:
        ctx = self._context
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        title = QLabel("模板文字更新与打散", card)
        title.setProperty("role", "sectionTitle")
        layout.addWidget(title)

        spec_sub = (
            f"命中 {len(ctx.spec_text_layers)} 层（{', '.join(ctx.spec_text_layers)}）"
            if self._has_spec_layers
            else "未检测到 PCS/PNL 规格文字"
        )
        self.spec_toggle = ToggleOptionRow(
            "自动填入板宽 / 板高 / PCS",
            spec_sub,
            checked=self._has_spec_layers,
            on_change=lambda _c: self._on_option_changed(),
            parent=card,
        )
        self.spec_toggle.set_enabled(self._has_spec_layers)
        layout.addWidget(self.spec_toggle)

        pcs_box = QFrame(card)
        pcs_box.setProperty("ruleBox", True)
        pcs_col = QVBoxLayout(pcs_box)
        pcs_col.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        pcs_col.setSpacing(6)

        pcs_row = QHBoxLayout()
        pcs_row.setSpacing(SPACING.sm)
        pcs_lbl = QLabel("PCS / PNL 数量", pcs_box)
        pcs_lbl.setProperty("role", "secondary")

        self.pcs_spin = QSpinBox(pcs_box)
        self.pcs_spin.setRange(0, 99999)
        self.pcs_spin.setValue(max(0, int(ctx.detected_pcs)))
        self.pcs_spin.setMinimumWidth(96)
        self.pcs_spin.setStyleSheet(
            f"QSpinBox {{ background-color: {COLORS.bg_surface}; border: 1px solid {COLORS.border};"
            f"border-radius: {RADII.control}px; padding: 4px 8px; font-family: '{FONTS.mono}', monospace; }}"
            f"QSpinBox:focus {{ border-color: {COLORS.brand_primary}; }}"
        )
        self.pcs_spin.valueChanged.connect(lambda _v: self._refresh_text_preview())

        source_badge = QLabel(
            "SR 自动统计（可改）" if ctx.detected_pcs > 0 else "未检出 SR，请手动填写",
            pcs_box,
        )
        source_badge.setProperty("badge", "board" if ctx.detected_pcs > 0 else "mask")

        pcs_row.addWidget(pcs_lbl)
        pcs_row.addWidget(self.pcs_spin)
        pcs_row.addStretch(1)
        pcs_row.addWidget(source_badge)
        pcs_col.addLayout(pcs_row)

        self.spec_preview_lbl = QLabel("", pcs_box)
        self.spec_preview_lbl.setWordWrap(True)
        self.spec_preview_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.brand_primary}; background: transparent;"
        )
        pcs_col.addWidget(self.spec_preview_lbl)
        layout.addWidget(pcs_box)

        break_sub = (
            f"命中 {len(ctx.break_text_layers)} 层（{', '.join(ctx.break_text_layers)}）"
            if self._has_break_layers
            else "顶边 -FK 文字已打散或不存在"
        )
        self.break_toggle = ToggleOptionRow(
            "自动打散顶边文字并转焊盘",
            break_sub,
            checked=self._has_break_layers,
            on_change=lambda _c: self._on_option_changed(),
            parent=card,
        )
        self.break_toggle.set_enabled(self._has_break_layers)
        layout.addWidget(self.break_toggle)

        return card

    def _build_notice_banner(self) -> Optional[QLabel]:
        ctx = self._context
        if ctx.error_message:
            text = ctx.error_message
            bg, fg, border = COLORS.status_danger_bg, COLORS.status_danger_fg, "#FECACA"
        elif ctx.warning_message:
            text = ctx.warning_message
            bg, fg, border = COLORS.status_warn_bg, COLORS.status_warn_fg, "#FDE68A"
        elif ctx.already_aligned and not self._has_spec_layers and not self._has_break_layers:
            text = "模板框高度已对齐，且未检测到待处理的模板文字，无需操作。"
            bg, fg, border = COLORS.status_success_bg, COLORS.status_success_fg, "#BBF7D0"
        elif ctx.already_aligned:
            text = "模板框高度已与当前 PNL 一致（跳过高度移动），仍可直接执行下方勾选的文字更新与打散。"
            bg, fg, border = COLORS.status_success_bg, COLORS.status_success_fg, "#BBF7D0"
        else:
            return None

        banner = QLabel(text, self)
        banner.setWordWrap(True)
        banner.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        banner.setStyleSheet(
            f"background-color: {bg}; color: {fg};"
            f"border: 1px solid {border}; border-radius: {RADII.control}px;"
            f"padding: 9px 12px; font-size: {FONTS.small_size}px;"
        )
        return banner

    def _want_spec(self) -> bool:
        return hasattr(self, "spec_toggle") and self._has_spec_layers and self.spec_toggle.is_checked()

    def _want_break(self) -> bool:
        return hasattr(self, "break_toggle") and self._has_break_layers and self.break_toggle.is_checked()

    def _want_align(self) -> bool:
        return self._base_ready and (not self._context.already_aligned)

    def _can_run(self) -> bool:
        if not self._base_ready or self._busy:
            return False
        return self._want_align() or self._want_spec() or self._want_break()

    def _ok_button_label(self) -> str:
        align = self._want_align()
        spec = self._want_spec()
        brk = self._want_break()
        if align and (spec or brk):
            return "确认对齐并处理文字"
        if align:
            return "确认对齐模板框"
        if spec and brk:
            return "更新文字并打散"
        if spec:
            return "更新规格文字"
        if brk:
            return "打散顶边文字"
        return "无需执行"

    def _on_option_changed(self) -> None:
        self._refresh_text_preview()
        self._update_action_state()

    def _refresh_text_preview(self) -> None:
        if not hasattr(self, "pcs_spin"):
            return
        active = self._want_spec()
        self.pcs_spin.setEnabled(active and not self._busy)
        if active:
            text = format_spec_preview(
                self._context.profile_width,
                self._context.profile_height,
                int(self.pcs_spin.value()),
                self._context.current_spec_sample,
            )
            self.spec_preview_lbl.setText(f"将写入：{text}")
        else:
            self.spec_preview_lbl.setText("已关闭规格文字更新" if self._has_spec_layers else "当前板层无 PCS/PNL 文字")

    def _update_action_state(self) -> None:
        can = self._can_run()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
            self.btn_ok.setText(self._ok_button_label())
        if self._context.error_message:
            self.status_label.setText("检查未通过，无法执行")
        elif not can:
            self.status_label.setText("当前无需执行任何操作")
        elif self._context.already_aligned:
            self.status_label.setText("高度已对齐，将仅执行已勾选的文字处理")
        else:
            self.status_label.setText("检测就绪，确认后执行")

    def _build_request(self) -> AlignFrameRequest:
        pcs = int(self.pcs_spin.value()) if hasattr(self, "pcs_spin") else self._context.detected_pcs
        return AlignFrameRequest(
            job=self._context.job,
            step=self._context.step,
            frame_layer=self._context.frame_layer,
            update_spec_text=self._want_spec(),
            pcs_count=pcs,
            break_top_text=self._want_break(),
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        if hasattr(self, "spec_toggle"):
            self.spec_toggle.set_enabled((not busy) and self._has_spec_layers)
        if hasattr(self, "break_toggle"):
            self.break_toggle.set_enabled((not busy) and self._has_break_layers)
        if hasattr(self, "pcs_spin"):
            self.pcs_spin.setEnabled((not busy) and self._want_spec())
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_run())
            self.btn_ok.setText("执行中…" if busy else self._ok_button_label())
        self.btn_cancel.setEnabled(not busy)
        self.status_label.setText(text or ("处理中…" if busy else "就绪"))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if not self._can_run():
            return
        req = self._build_request()
        self._set_busy(True, "正在执行模板框对齐与文字处理…")
        try:
            result = self._service.run(req)
        except Exception as exc:
            self._set_busy(False, "执行失败")
            QMessageBox.critical(self, "执行失败", str(exc))
            return

        self._set_busy(False, result.message or "完成")
        if not result.ok:
            QMessageBox.critical(self, "执行失败", result.message or "模板框对齐失败。")
            return
        self.accept()


class AlignFrameWindow:
    """模板框对齐窗体封装。"""

    def __init__(
        self,
        service: AlignFrameServiceProtocol,
        context: Optional[AlignFrameContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _AlignFrameDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewAlignFrameService:
    """无 Genesis 环境下的模板框对齐预览服务。"""

    def __init__(self, mode: str = "grow") -> None:
        self._mode = mode

    def load_context(self, step: Optional[str] = None) -> AlignFrameContext:
        lines = (
            AlignFrameLine(5, 0.0, 0.0, 350.0, False),
            AlignFrameLine(7, 250.0, 0.0, 350.0, True),
        )
        steps = ("orig", "edit", "set", "pnl")
        spec_layers = ("t", "b", "gto", "gbo", "gts", "gbs", "ly1", "ly2")
        break_layers = ("ct", "cb", "ym-1", "ym-2", "f01")
        sample = "250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW"

        mode = "missing" if step == "edit" else ("grow" if step == "pnl" else self._mode)
        if mode == "missing":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "edit",
                frame_layer="mk",
                frame_layer_exists=False,
                profile_width=120.0,
                profile_height=80.0,
                profile_ymin=0.0,
                profile_ymax=80.0,
                board_layer_count=8,
                ready=False,
                error_message=f"当前 Step（{step or 'edit'}）缺少 mk 图层，请先切换到 pnl 并导入模板框后再执行。",
                steps=steps,
            )
        if mode == "aligned":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=True,
                profile_width=250.0,
                profile_height=350.0,
                profile_ymin=0.0,
                profile_ymax=350.0,
                template_height=350.0,
                template_ymax=350.0,
                delta_y=0.0,
                board_layer_count=10,
                vertical_lines=lines,
                ready=True,
                already_aligned=True,
                detected_pcs=10,
                spec_text_layers=spec_layers,
                break_text_layers=break_layers,
                current_spec_sample=sample,
                steps=steps,
            )
        if mode == "shrink":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=True,
                profile_width=250.0,
                profile_height=280.0,
                profile_ymin=0.0,
                profile_ymax=280.0,
                template_height=350.0,
                template_ymax=350.0,
                delta_y=-70.0,
                board_layer_count=10,
                vertical_lines=lines,
                ready=True,
                detected_pcs=8,
                spec_text_layers=spec_layers,
                break_text_layers=break_layers,
                current_spec_sample=sample,
                steps=steps,
            )
        return AlignFrameContext(
            job="2S43484A0",
            step=step or "pnl",
            frame_layer="mk",
            frame_layer_exists=True,
            profile_width=250.0,
            profile_height=645.0,
            profile_ymin=0.0,
            profile_ymax=645.0,
            template_height=350.0,
            template_ymax=350.0,
            delta_y=295.0,
            board_layer_count=10,
            vertical_lines=lines,
            ready=True,
            detected_pcs=10,
            spec_text_layers=spec_layers,
            break_text_layers=break_layers,
            current_spec_sample=sample,
            steps=steps,
        )

    def run(self, request: AlignFrameRequest) -> AlignFrameResult:
        QMessageBox.information(
            None,
            "预览模式",
            f"预览执行成功：{request.job}/{request.step}"
            f"（填规格={request.update_spec_text}, PCS={request.pcs_count}, 打散={request.break_top_text}）",
        )
        return AlignFrameResult(ok=True, delta_y=295.0, stretched_lines=2, message="预览完成")


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        mode_arg = "grow"
        for candidate in ("shrink", "aligned", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        AlignFrameWindow(_PreviewAlignFrameService(mode_arg)).show()
