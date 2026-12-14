"""模板框对齐与模板文字联动窗体（高度对齐 + 自动填宽/高/PCS + 顶边文字打散转焊盘）。"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QSizePolicy, QSpinBox, QWidget

from xytd_cam.modules.align_frame import replace_spec_text
from .base_dialog import BaseToolDialog, StatusBanner, ToggleOptionRow, clear_layout, hbox, make_card, make_label, make_rule_row, vbox
from .contracts import AlignFrameContext, AlignFrameRequest, AlignFrameResult
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_DEFAULT_SPEC_TEMPLATE = "0*0*0PCS/PNL $$yyyy -$$mm -$$dd  FW"
_fmt_mm = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
_fmt_delta = lambda d: "0 mm（已对齐）" if abs(d) < 0.01 else f"{'向上' if d > 0 else '向下'} {'+' if d > 0 else '-'}{_fmt_mm(abs(d))} mm"


def format_spec_preview(width: float, height: float, pcs: int, sample: str = "") -> str:
    target_pcs = max(0, int(pcs))
    if sample:
        replaced = replace_spec_text(sample, width, height, target_pcs)
        if replaced != sample:
            return replaced
    return replace_spec_text(_DEFAULT_SPEC_TEMPLATE, width, height, target_pcs)


class AlignFrameWindow(BaseToolDialog):
    """模板框高度对齐、底边规格文字自动填入与顶边文字打散联动确认弹窗。"""

    def __init__(self, service: Any, context: Optional[AlignFrameContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("模板框对齐", parent, version=module_version("align_frame"))
        self._service, self._context, self._reloading = service, context, False
        header, self.step_combo = self._build_header_card(
            "模板框对齐", "高度 · 规格 · 打散", context.job, step=context.step, steps=context.steps,
            on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
        )
        self._body_host = QWidget(self)
        self._body_layout = vbox(spacing=SPACING.md, margins=0, parent=self._body_host)
        vbox(header, self._body_host, self._build_footer("确认执行", cancel_text="取消", on_ok=self._on_confirm),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_body()
        self.finish_tool(self._on_confirm, 600, min_w=540, auto_height=True)

    def _rebuild_body(self) -> None:
        clear_layout(self._body_layout)
        for attr in ("spec_toggle", "pcs_spin", "spec_preview_lbl", "break_toggle"):
            hasattr(self, attr) and delattr(self, attr)
        self._has_spec_layers, self._has_break_layers = bool(self._context.spec_text_layers), bool(self._context.break_text_layers)
        self._base_ready = self._context.ready and (not self._context.error_message)
        self._body_layout.addWidget(self._build_summary_card())
        self._base_ready and self._body_layout.addWidget(self._build_text_card())
        banner = self._build_notice_banner()
        banner is not None and self._body_layout.addWidget(banner)
        self.btn_ok is not None and self.btn_ok.setVisible(self._base_ready)
        self.btn_cancel.setText("关闭" if not self._base_ready else "取消")
        self._refresh_text_preview()
        self._update_action_state()

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._reloading = True
        self._set_busy(True, f"正在检测 {step or self._context.step}…")

        def _on_ok(new_ctx: AlignFrameContext) -> None:
            self._context = replace(new_ctx, steps=self._context.steps) if (not new_ctx.steps and self._context.steps) else new_ctx
            self._context.job and self.update_header_job(self._context.job)
            self._reloading = False
            self._set_busy(False)
            self._rebuild_body()
            self.adjustSize()

        self.run_async(lambda: self._service.load_context(step) if step else self._service.load_context(),
                       on_success=_on_ok, on_error=lambda exc: (setattr(self, "_reloading", False), self._set_busy(False, f"切换 Step 失败：{exc}")))

    _on_refresh = lambda self: self._reload_context(self.current_step() or None)
    _on_step_changed = lambda self, step: (not (self._busy or self._reloading) and step.strip() and step.strip() != self._context.step) and self._reload_context(step.strip())

    def _build_summary_card(self) -> QFrame:
        c = self._context
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        st_txt, st_badge = ("无法执行", "danger") if c.error_message else (("高度已对齐", "board") if c.already_aligned else ("待对齐", "signal"))
        self.state_badge = make_label(st_txt, card, badge=st_badge)
        lay.addLayout(hbox(make_label("高度契合预览", card, role="sectionTitle"), None, (self.state_badge, 0, Qt.AlignVCenter)))
        rows = (
            ("当前拼板外形", f"{_fmt_mm(c.profile_width)} × {_fmt_mm(c.profile_height)} mm（顶 Y = {_fmt_mm(c.profile_ymax)}）" if c.profile_height > 0 else "未检测到有效 Profile", False),
            ("当前模板高度", f"{_fmt_mm(c.template_height)} mm（顶 Y = {_fmt_mm(c.template_ymax)}）" if c.template_height > 0 else "未识别", False),
            ("预计垂直移动", _fmt_delta(c.delta_y) if c.template_height > 0 and c.profile_height > 0 else "—", not c.error_message and not c.already_aligned),
            ("受影响图层", f"全部 board 层（{c.board_layer_count} 层）+ {c.frame_layer} 层" if c.frame_layer_exists else f"缺少 {c.frame_layer} 层", False),
            ("竖框线调整", f"{len(c.vertical_lines)} 条贯穿竖线（X = {', '.join(_fmt_mm(i.x) for i in c.vertical_lines)}）" if c.vertical_lines else f"{c.frame_layer} 层未识别到贯穿竖线", False),
        )
        for k, v, hi in rows:
            lay.addWidget(make_rule_row(card, (make_label(k, card, role="secondary"), 0, Qt.AlignVCenter), None,
                                        (make_label(v, card, role="accentTitle" if hi else "mono"), 0, Qt.AlignVCenter), min_h=38))
        return card

    def _build_text_card(self) -> QFrame:
        c = self._context
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        lay.addWidget(make_label("模板文字更新与打散", card, role="sectionTitle"))
        self.spec_toggle = ToggleOptionRow(
            "自动填入板宽 / 板高 / PCS",
            f"命中 {len(c.spec_text_layers)} 层（{', '.join(c.spec_text_layers)}）" if self._has_spec_layers else "未检测到 PCS/PNL 规格文字",
            checked=self._has_spec_layers, on_change=lambda _c: self._on_option_changed(), parent=card,
        )
        self.spec_toggle.set_enabled(self._has_spec_layers)
        pbox, pcol = make_card(card, margin=SPACING.sm, spacing=6, prop="ruleBox")
        pcol.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        self.pcs_spin = QSpinBox(pbox)
        self.pcs_spin.setRange(0, 99999)
        self.pcs_spin.setValue(max(0, int(c.detected_pcs)))
        self.pcs_spin.setMinimumWidth(104)
        self.pcs_spin.valueChanged.connect(lambda _v: self._refresh_text_preview())
        pcol.addLayout(hbox(
            make_label("PCS / PNL 数量", pbox, role="secondary"), self.pcs_spin, None,
            make_label("SR 自动统计（可改）" if c.detected_pcs > 0 else "未检出 SR，请手动填写", pbox, badge="board" if c.detected_pcs > 0 else "mask"),
        ))
        self.spec_preview_lbl = make_label("", pbox, role="accentTitle", wrap=True)
        pcol.addWidget(self.spec_preview_lbl)
        self.break_toggle = ToggleOptionRow(
            "自动打散顶边文字并转焊盘",
            f"命中 {len(c.break_text_layers)} 层（{', '.join(c.break_text_layers)}）" if self._has_break_layers else "顶边 -FK 文字已打散或不存在",
            checked=self._has_break_layers, on_change=lambda _c: self._on_option_changed(), parent=card,
        )
        self.break_toggle.set_enabled(self._has_break_layers)
        for w in (self.spec_toggle, pbox, self.break_toggle):
            lay.addWidget(w)
        return card

    def _build_notice_banner(self) -> Optional[StatusBanner]:
        c = self._context
        if c.error_message:
            return StatusBanner(self, c.error_message, "danger")
        if c.warning_message:
            return StatusBanner(self, c.warning_message, "warn")
        if c.already_aligned:
            msg = ("模板框高度已对齐，且未检测到待处理的模板文字，无需操作。" if not self._has_spec_layers and not self._has_break_layers
                   else "模板框高度已与当前 PNL 一致（跳过高度移动），仍可直接执行下方勾选的文字更新与打散。")
            return StatusBanner(self, msg, "success")
        return None

    _want_spec = lambda self: hasattr(self, "spec_toggle") and self._has_spec_layers and self.spec_toggle.is_checked()
    _want_break = lambda self: hasattr(self, "break_toggle") and self._has_break_layers and self.break_toggle.is_checked()
    _want_align = lambda self: self._base_ready and (not self._context.already_aligned)
    _can_run = lambda self: self._base_ready and not self._busy and (self._want_align() or self._want_spec() or self._want_break())
    _on_option_changed = lambda self: (self._refresh_text_preview(), self._update_action_state())
    _build_request = lambda self: AlignFrameRequest(self._context.job, self._context.step, self._context.frame_layer, self._want_spec(), int(self.pcs_spin.value()) if hasattr(self, "pcs_spin") else self._context.detected_pcs, self._want_break())

    def _ok_button_label(self) -> str:
        a, s, b = self._want_align(), self._want_spec(), self._want_break()
        return ("确认对齐并处理文字" if a and (s or b) else "确认对齐模板框" if a else
                "更新文字并打散" if s and b else "更新规格文字" if s else "打散顶边文字" if b else "无需执行")

    def _refresh_text_preview(self) -> None:
        if not hasattr(self, "pcs_spin"):
            return
        active = self._want_spec()
        self.pcs_spin.setEnabled(active and not self._busy)
        self.spec_preview_lbl.setText(
            f"将写入：{format_spec_preview(self._context.profile_width, self._context.profile_height, int(self.pcs_spin.value()), self._context.current_spec_sample)}"
            if active else ("已关闭规格文字更新" if self._has_spec_layers else "当前板层无 PCS/PNL 文字")
        )

    def _update_action_state(self) -> None:
        can = self._can_run()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
            self.btn_ok.setText(self._ok_button_label())
        self.status_label.setText("检查未通过，无法执行" if self._context.error_message else ("当前无需执行任何操作" if not can else ""))

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for ctrl, cond in ((getattr(self, "spec_toggle", None), self._has_spec_layers), (getattr(self, "break_toggle", None), self._has_break_layers), (getattr(self, "pcs_spin", None), self._want_spec())):
            ctrl is not None and (ctrl.set_enabled if hasattr(ctrl, "set_enabled") else ctrl.setEnabled)((not busy) and cond)
        self.set_busy_footer(busy, self._ok_button_label(), "执行中…", self._can_run(), text, self.step_combo, self.btn_refresh, self.btn_cancel)

    def _on_confirm(self) -> None:
        if not self._can_run():
            return
        req = self._build_request()
        self.exec_service(
            "正在执行模板框对齐与文字处理…", lambda: self._service.run(req),
            lambda res: (self._set_busy(False, res.message or "完成"), self.accept() if res.ok else self.show_error("执行失败", res.message or "模板框对齐失败。")),
        )
