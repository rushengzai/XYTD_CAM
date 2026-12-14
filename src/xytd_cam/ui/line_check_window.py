"""线宽线距检查前端窗体：勾选线路层 → 跑 DFM 信号层分析 → 报最小线距/最小线宽。"""
from __future__ import annotations

import threading
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QLabel, QMessageBox, QPushButton, QWidget

from .base_dialog import (
    BaseToolDialog, CopyButton, LayerSelectRow, StatusBanner, hbox, make_btn, make_card, make_help_badge, make_label, vbox,
)
from .contracts import LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult, LineCheckRequest, LineCheckResult
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

_RULE_TOOLTIP = (
    "按顶栏选定 STEP 显式绑定并只读执行信号层分析检查表 valor_analysis_signal（ERF：Outer (Mils)）：\n"
    "• 最小线距：默认按 0.254 mm 阈值取五类不同网络间距最小值；若非空层无检出则自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测；\n"
    "• 最小线宽：实时读取 Genesis 内存图元（免存盘），取全部线路层的最小 D 码；\n"
    "• 点击「查看」自动绑定结果所属 STEP、隔离该线路层并用原生高亮与自适应视野定位（关闭窗体时自动卸载清理，不改动任何图元）。"
)
_LAYER_TOOLTIP = "仅显示现场口径线路层：GTL、GBL、L2~L11；空层自动标记。"


class _LineLayerRow(LayerSelectRow):
    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None, *, empty: bool = False) -> None:
        super().__init__(parent, name, checked, on_click, "lineLayerRow")
        self.empty = empty
        self.empty_badge = make_label("空层", self, badge="warn", tooltip="该线路层当前无任何图元")
        self.empty_badge.setVisible(empty)
        self.state_label = make_label("", self, badge="monoNeutral")
        self.layout().addWidget(self.empty_badge)
        self.layout().addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()
        self.state_label.setText("参与检查" if self._checked else "不参与")


class LineCheckWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[LineCheckContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("线宽线距检查", parent, version=module_version("line_check"))
        self._service, self._context = service, context
        self._selected: Set[str] = set(context.layers)
        self._rows: Dict[str, _LineLayerRow] = {}
        self._last_result: Optional[LineCheckResult] = None
        self._cached_results_target: Optional[Tuple[str, str]] = None
        self._alert_level = self._alert_text = ""
        self._spacing_tone = self._width_tone = "normal"

        header, self.step_combo = self._build_header_card("线宽线距检查", "DFM · mm", context.job, step=context.step, steps=context.steps,
                                                          on_step_changed=lambda _s="": (not self._busy) and self._reload_context(self.current_step()),
                                                          on_refresh=lambda: (not self._busy) and self._reload_context(None))
        left = self.bind_layer_card("参与检查的线路层", (("全选", self._select_all), ("清空", self._clear_selection)),
                                    empty="当前料号没有 GTL / GBL / L2~L11 线路层", help_text=_LAYER_TOOLTIP)
        self.layer_help_badge = left.help_badge
        self._rebuild_layer_list()
        vbox(header, (hbox((left, 3), (self._build_result_card(), 4), spacing=SPACING.md), 1),
             self._build_footer("开始检查", on_ok=self._on_run), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self.finish_tool(self._on_run, 840, 540, min_w=720, min_h=460)
        self._refresh_summary()
        self._sync_context_alert()

    def _build_result_card(self) -> QFrame:
        card, lay = make_card(self)
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_copy = CopyButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        lay.addLayout(hbox(make_label("检查结果", card, role="sectionTitle"), (self.help_badge, 0, Qt.AlignVCenter), None, (self.btn_copy, 0, Qt.AlignVCenter), spacing=6))
        self.alert_banner = StatusBanner(card)
        self.alert_label = self.alert_banner.label
        lay.addWidget(self.alert_banner)
        self.spacing_card, self.spacing_value, self.spacing_count = self._build_stat(card, "最小线距（mm）")
        self.width_card, self.width_value, self.width_count = self._build_stat(card, "最小线宽（mm）")
        lay.addLayout(hbox((self.spacing_card, 1), (self.width_card, 1), spacing=SPACING.md))
        pbox, pl = make_card(card, margin=SPACING.sm, spacing=4)
        pl.addLayout(hbox(make_label("位置查看", pbox, role="sectionTitle"), None, make_label("Genesis 图形定位", pbox, role="muted")))
        self.spacing_place, self.btn_view_spacing = self._build_place_row(pl, pbox, "最小线距", "spacing")
        self.width_place, self.btn_view_width = self._build_place_row(pl, pbox, "最小线宽", "width")
        lay.addWidget(pbox)
        self.detail_label = make_label("尚未检查", card, role="muted", wrap=True, selectable=True)
        lay.addWidget(self.detail_label, 1)
        return card

    def _build_place_row(self, pl, card: QWidget, label: str, kind: str) -> Tuple[QLabel, QPushButton]:
        txt = make_label(f"{label}：等待检查…", card, role="muted", wrap=True, selectable=True)
        btn = make_btn("查看", card, variant="pill", clicked=lambda: self._on_locate(kind))
        btn.setEnabled(False)
        pl.addLayout(hbox((txt, 1), btn))
        return txt, btn

    @staticmethod
    def _build_stat(card: QWidget, title: str) -> Tuple[QFrame, QLabel, QLabel]:
        box, col = make_card(card, margin=SPACING.sm, spacing=2)
        box.setObjectName("lineCheckStatCard")
        val = make_label("—", box)
        val.setStyleSheet(f"font-family:'{FONTS.mono}',monospace;font-size:30px;font-weight:700;color:{COLORS.brand_primary};background:transparent;border:none;")
        cnt = make_label("等待检查…", box, role="muted", wrap=True)
        for w in (make_label(title, box, role="muted"), val, cnt):
            col.addWidget(w)
        return box, val, cnt

    def _rebuild_layer_list(self) -> None:
        empty_set = {n.lower() for n in self._context.empty_layers}
        self._selected &= set(self._context.layers)
        self._rows = self._layer_card.populate(self._context.layers, lambda n: _LineLayerRow(n, n in self._selected, self._on_toggle_layer, self.layer_list, empty=n.lower() in empty_set))

    def _after_select(self) -> None:
        self._refresh_summary()
        if self._last_result is None:
            self._sync_context_alert()

    _on_toggle_layer = lambda self, name: self.toggle_layer_item(name, self._rows, after=self._after_select)
    _select_all = lambda self: self.apply_layer_selection(self._context.layers, lambda _n: True, self._rows, after=self._after_select)
    _clear_selection = lambda self: self.apply_layer_selection(self._context.layers, lambda _n: False, self._rows, after=self._after_select)
    _selected_layers = lambda self: tuple(n for n in self._context.layers if n in self._selected)

    def _refresh_summary(self) -> None:
        total, picked = len(self._context.layers), len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy:
            self.status_label.setText(f"待检查 {picked} 个线路层" if picked else f"请至少勾选一个线路层（共 {total} 层）")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        res = self._last_result
        self.btn_copy.setEnabled((not busy) and res is not None)
        self.btn_view_spacing.setEnabled((not busy) and res is not None and res.spacing_place.ready)
        self.btn_view_width.setEnabled((not busy) and res is not None and res.width_place.ready)
        self.set_busy_footer(busy, "开始检查", "检查中…", (not busy) and self._context.ready and bool(self._selected_layers()), text,
                             self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh, default_busy_status="检查中…")

    _reload_context = lambda self, step: self.reload_step_context(
        step, "正在读取线路层…", lambda _c: (setattr(self, "_last_result", None), self._rebuild_layer_list(), self._refresh_summary(), self._sync_context_alert())
    )

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择线路层", "请至少勾选一个要检查的线路层。")
            return
        step = self.current_step()
        req = LineCheckRequest(job=self._context.job, step=step, layers=layers)

        def _on_ok(res: LineCheckResult) -> None:
            self._set_busy(False, "")
            self._last_result = res
            if not res.ok:
                self._cached_results_target = None
                self.status_label.setText((res.message or "检查失败").splitlines()[0])
                self.show_error("线宽线距检查失败", res.message or "线宽线距检查失败。")
                return
            self._cached_results_target = (self._context.job, res.step or step) if res.min_spacing else None
            self._render_result(res)
            self.status_label.setText((res.message or "检查完成").splitlines()[0])
            self.btn_copy.setEnabled(True)

        self.exec_service(f"正在检查 {len(layers)} 个线路层…", lambda: self._service.run(req), _on_ok, err_title="线宽线距检查失败", err_status="检查失败")

    def _set_alert(self, level: str, text: str) -> None:
        clean = text.strip()
        self._alert_level, self._alert_text = (level if clean else ""), clean
        self.alert_banner.set_banner(level or "warn", f"⚠ {clean}" if clean else "")

    def _sync_context_alert(self) -> None:
        sel, es = self._selected_layers(), {n.lower() for n in self._context.empty_layers}
        se = tuple(n for n in sel if n.lower() in es)
        if sel and len(se) == len(sel):
            self._set_alert("danger", f"所选线路层均为空层（{'、'.join(se)}），无图元可检查")
        elif se:
            self._set_alert("warn", f"包含空层（{'、'.join(se)}），检查结果将基于非空线路层")
        else:
            self._set_alert("", "")

    def _render_result(self, res: LineCheckResult) -> None:
        all_empty = bool(res.layers) and len(res.empty_layers) == len(res.layers)
        all_no_trace = (not all_empty) and max(0, len(res.layers) - len(res.empty_layers)) > 0 and len(res.no_trace_layers) == max(0, len(res.layers) - len(res.empty_layers))
        sv, sc, self._spacing_tone = (
            (res.min_spacing, f"该分类共 {res.min_spacing_count} 处" if res.min_spacing_count else "已取到最小值", "normal") if res.min_spacing else
            ("空层", "所选线路层无图元", "danger") if all_empty else
            (f"> {res.spacing_threshold_mm}", "阈值内无不同网络间距", "warn") if (res.spacing_threshold_mm and res.warning_level == "warn") else
            ("—", "未取到线距结果", "danger")
        )
        wv, wc, self._width_tone = (
            (res.min_width, f"出现 {res.min_width_count} 处", "normal") if res.min_width else
            ("空层", "所选线路层无图元", "danger") if all_empty else
            ("无走线", "仅含焊盘或铜皮", "warn") if all_no_trace else ("—", "未取到线宽结果", "danger")
        )
        self.spacing_value.setText(sv)
        self.spacing_count.setText(sc)
        self.width_value.setText(wv)
        self.width_count.setText(wc)
        self._set_alert(res.warning_level, res.warning_banner)
        self._apply_theme_styles()
        for lbl, btn, title, p in ((self.spacing_place, self.btn_view_spacing, "最小线距", res.spacing_place), (self.width_place, self.btn_view_width, "最小线宽", res.width_place)):
            lbl.setText(f"{title}：{p.category or '—'} · {p.layer or '—'}" + ("" if p.ready else "（位置未取到）"))
            btn.setEnabled(p.ready)
        detail = [f"{res.step}：{'、'.join(res.layers)}"] + ([f"报告摘要：\n{res.raw_text}"] if res.raw_text else []) + list(res.notes)
        self.detail_label.setText("\n".join(detail) or "检查完成，未取到报告内容。")

    def _on_copy(self) -> None:
        res = self._last_result
        if res is None:
            return
        text = f"{self._context.job.upper()} {res.step} 线宽线距检查：最小线距 {res.min_spacing or '—'} mm，最小线宽 {res.min_width or '—'} mm（{res.min_width_count} 处）"
        if res.spacing_place.ready or res.width_place.ready:
            text += "\n位置可在「位置查看栏」点「查看」，在 Genesis 对应线路层显示"
        self.btn_copy.copy(text)
        self.status_label.setText("结果已复制到剪贴板")

    def _on_locate(self, kind: str) -> None:
        res = self._last_result
        if self._busy or res is None:
            return
        place, label = (res.spacing_place, "最小线距") if kind == "spacing" else (res.width_place, "最小线宽")
        if not place.ready:
            self.status_label.setText(f"没有可用的{label}位置，请重新跑一次检查。")
            return
        job, step = (place.job or self._context.job).strip(), (place.step or res.step or self.current_step()).strip()
        req = LineCheckLocateRequest(kind, place, index=place.index or 1, job=job, step=step)

        def _on_ok(loc: LineCheckLocateResult) -> None:
            self._set_busy(False, "")
            if not loc.ok:
                self.show_error("位置查看失败", loc.message or "Genesis 定位失败。")
                return
            if job and step:
                self._cached_results_target = (job, step)
            self.status_label.setText(loc.message or f"已显示{label}位置")

        self.exec_service(f"正在 Genesis 线路层显示{label}位置…", lambda: self._service.locate(req), _on_ok, err_title="位置查看失败", err_status="定位失败")

    def _apply_theme_styles(self) -> None:
        for card, val, cnt, tone in ((self.spacing_card, self.spacing_value, self.spacing_count, self._spacing_tone),
                                     (self.width_card, self.width_value, self.width_count, self._width_tone)):
            bg, bd, vfg, cfg, fpx = (
                (COLORS.status_danger_bg, COLORS.status_danger_border, COLORS.status_danger_fg, COLORS.status_danger_fg, 24 if len(val.text()) > 4 else 28) if tone == "danger" else
                (COLORS.status_warn_bg, COLORS.status_warn_border, COLORS.status_warn_fg, COLORS.status_warn_fg, 22 if len(val.text()) > 4 else 26) if tone == "warn" else
                (COLORS.bg_surface, COLORS.border, COLORS.brand_primary, COLORS.text_muted, 30)
            )
            card.setStyleSheet(f"QFrame#lineCheckStatCard{{background:{bg};border:1px solid {bd};border-radius:{RADII.card}px;}}")
            val.setStyleSheet(f"font-family:'{FONTS.mono}',monospace;font-size:{fpx}px;font-weight:700;color:{vfg};background:transparent;border:none;")
            cnt.setStyleSheet(f"color:{cfg};background:transparent;border:none;")

    def closeEvent(self, event) -> None:
        target, self._cached_results_target = self._cached_results_target, None
        fn = getattr(self._service, "close_results", None)
        if target is not None and callable(fn):
            threading.Thread(target=lambda: fn(*target), daemon=True, name="xytd-line-check-cleanup").start()
        super().closeEvent(event)

    on_theme_changed = lambda self, _t: self._apply_theme_styles()
