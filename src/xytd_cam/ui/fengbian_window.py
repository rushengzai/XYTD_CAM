"""2 层 / 4 层封边状态诊断与执行弹窗（自然撑开零压扁，状态异常清晰可见）。"""
from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QSizePolicy, QWidget

from .base_dialog import BaseToolDialog, StatusBanner, hbox, make_card, make_label, make_rule_row, vbox
from .contracts import FengbianContext, FengbianRequest, FengbianResult
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app


class FengbianWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[FengbianContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__(context.title, parent, version=module_version(f"fengbian_{context.mode}"))
        self._service, self._context, self._missing = service, context, context.missing_layers
        header, _ = self._build_header_card(context.title, "", context.job, step=context.step)
        banner = StatusBanner(
            self,
            (f"当前 STEP ({context.step}) 缺少必需图层：{', '.join(self._missing)}。\n请先切换到正确的拼板 Step（如 pnl）并补齐上述图层后再重新执行。"
             if self._missing else f"提示：执行前将清空目标层（{', '.join(p.target_layer for p in context.pairs)}）已有图形并重新生成封边。"),
            "danger" if self._missing else "warn",
        )
        vbox(
            header, self._build_layers_card(), banner,
            self._build_footer(f"开始{context.title}", cancel_text="关闭" if self._missing else "取消", on_ok=self._on_confirm, show_ok=not self._missing),
            spacing=SPACING.md, margins=SPACING.md, parent=self,
        )
        self.status_label.setText(f"缺失 {len(self._missing)} 个必需图层，无法执行" if self._missing else "全部图层就绪")
        self.finish_tool(None if self._missing else self._on_confirm, 520, min_w=460, auto_height=True)

    def _build_layers_card(self) -> QFrame:
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        summary = make_label(f"共 {len(self._context.pairs)} 组 · " + ("全部就绪" if not self._missing else f"缺失 {len(self._missing)} 层"),
                             card, badge="danger" if self._missing else "board")
        lay.addLayout(hbox(make_label("源层 → 目标层状态检查", card, role="sectionTitle"), None, (summary, 0, Qt.AlignVCenter)))
        for p in self._context.pairs:
            parts = ([] if p.source_exists else [f"缺 {p.source_layer}"]) + ([] if p.target_exists else [f"缺 {p.target_layer}"])
            lay.addWidget(make_rule_row(
                card, (make_label(f"{p.source_layer}  →  {p.target_layer}", card, role="mono"), 0, Qt.AlignVCenter), None,
                (make_label(" / ".join(parts) if parts else "就绪", card, badge="danger" if parts else "board"), 0, Qt.AlignVCenter),
                min_h=40, margins=(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm),
            ))
        return card

    _set_busy = lambda self, busy, text="": self.set_busy_footer(busy, f"开始{self._context.title}", "封边中…", (not busy) and (not self._missing), text, self.btn_cancel)

    def _on_confirm(self) -> None:
        if self._busy or self._missing:
            return
        req = FengbianRequest(job=self._context.job, step=self._context.step, mode=self._context.mode)
        self.exec_service(
            f"正在执行{self._context.title}…", lambda: self._service.run(req),
            lambda res: (self._set_busy(False, res.message or "完成"), self.accept() if res.ok else self.show_error("执行失败", res.message or f"{self._context.title}失败。")),
        )
