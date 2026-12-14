"""网络对比前端窗体：按录制命令链打开 Genesis Netlist Compare 窗口。"""
from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel, QWidget

from .base_dialog import BaseToolDialog, hbox, make_card, make_help_badge, make_label, repolish, vbox
from .contracts import NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_RULE_TOOLTIP = "调用原生 Genesis 网络对比命令对比 orig（原稿）与 edit（编辑后），\n结果直接打开 Genesis 自带 Netlist Compare 窗口显示。"


class NetlistCompareWindow(BaseToolDialog):
    """网络对比对话框：检测 orig/edit 就绪态并一键打开 Genesis 对比窗口。"""

    def __init__(self, service: Any, context: Optional[NetlistCompareContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("网络对比", parent, version=module_version("netlist_compare"))
        self._service, self._context = service, context

        header, _ = self._build_header_card("网络对比", "orig ↔ edit", context.job, on_refresh=self._on_refresh)
        card, cl = make_card(self)
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.orig_badge, self.edit_badge = make_label("orig", card), make_label("edit", card)
        self.state_label = make_label("", card, wrap=True)
        cl.addLayout(hbox(make_label("对比基准", card, role="sectionTitle"), (self.help_badge, 0, Qt.AlignVCenter), None, spacing=6))
        cl.addLayout(hbox((self.orig_badge, 0, Qt.AlignVCenter), (make_label("↔", card, role="muted"), 0, Qt.AlignVCenter), (self.edit_badge, 0, Qt.AlignVCenter), None))
        cl.addWidget(self.state_label)
        cl.addStretch(1)
        vbox(header, (card, 1), self._build_footer("开始对比", on_ok=self._on_run), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._refresh_state()
        self.finish_tool(self._on_run, 480, 240, min_w=440, min_h=220)

    _set_step_badge = lambda self, badge, name, ok: (badge.setText(f"{name} · 就绪" if ok else f"{name} · 缺失"), repolish(badge, badge="board" if ok else "danger"))
    _set_busy = lambda self, busy, text="": self.set_busy_footer(busy, "开始对比", "执行中…", (not busy) and self._context.ready, text, self.btn_cancel, self.btn_refresh, default_busy_status="执行中…")
    _on_refresh = lambda self: (not self._busy) and (self._set_busy(True, "正在刷新工单上下文…"), self.run_async(
        self._service.load_context,
        on_success=lambda ctx: (setattr(self, "_context", ctx), self.update_header_job(ctx.job), self._set_busy(False, ""), self._refresh_state()),
        on_error=lambda exc: self._set_busy(False, f"刷新失败：{exc}"),
    ))

    def _refresh_state(self) -> None:
        c = self._context
        missing, has_job = {i.strip().lower() for i in c.missing_steps}, bool(c.job) and not c.error_message
        self._set_step_badge(self.orig_badge, "orig", has_job and "orig" not in missing)
        self._set_step_badge(self.edit_badge, "edit", has_job and "edit" not in missing)
        txt, danger = (
            (c.error_message, True) if c.error_message else
            (f"缺少对比 Step：{'、'.join(c.missing_steps)}，补齐后点「刷新」", True) if c.missing_steps else
            ("未检测到工单，请先在 Genesis 打开料号后点「刷新」", True) if not c.job else
            ("orig 与 edit 已就绪，结果将在 Genesis 对比窗口显示", False)
        )
        self.state_label.setText(txt)
        repolish(self.state_label, bannerTone="danger" if danger else "", role="" if danger else "secondary")
        self.btn_ok is not None and self.btn_ok.setEnabled((not self._busy) and c.ready)
        if not self._busy and not c.ready:
            self.status_label.setText(txt.splitlines()[0])

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        if not self._context.job:
            return self.status_label.setText("未取到有效料号")
        req = NetlistCompareRequest(job=self._context.job)

        def _on_ok(res: NetlistCompareResult) -> None:
            self._set_busy(False, "")
            self.show_error("网络对比失败", res.message or "执行失败。") if not res.ok else self.status_label.setText((res.message or "已完成").splitlines()[0])

        self.exec_service("正在执行原生网络对比命令…", lambda: self._service.run(req), _on_ok, err_title="网络对比失败")
