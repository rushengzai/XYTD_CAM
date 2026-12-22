"""Line check report."""

from __future__ import annotations

from dataclasses import replace
from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy
from .contracts import line_check_level, LineCheckResult, LineFinding
from .tokens import COLORS, FONTS, RADII, SPACING


_CATEGORIES = {
    "p2p": "Pad to Pad", "p2c": "Pad to Circuit", "c2c": "Circuit to Circuit",
    "l2l": "Line to Line", "c2l": "Circuit to Line", "pth2c": "PTH to Copper",
}
_KINDS = {
    "limit": "异网络超限", "same_limit": "同网细缝提示", "review": "待复核",
    "short": "网络短路", "acid": "锐角风险", "neck": "铜面颈缩", "same": "同网络间距",
    "spacing": "异网络间距", "width": "有效线宽",
}


class _LineCheckReport:
    def _build_findings(self, body, layout):
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.xs)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        self._category_rows = {}
        for col, heading in enumerate(("异网络间距", "最小值 (mm)", "低于 0.040", "位置")):
            label = QLabel(heading, body)
            label.setProperty("role", "secondary")
            grid.addWidget(label, 0, col)
        for row, (key, title) in enumerate(_CATEGORIES.items(), 1):
            name = QLabel(title, body)
            minimum = QLabel("—", body)
            minimum.setProperty("role", "mono")
            count = QLabel("—", body)
            count.setProperty("role", "mono")
            locate = self._action("定位", body)
            locate.clicked.connect(lambda _, category=key: self._locate_category(category))
            locate.setEnabled(False)
            for col, widget in enumerate((name, minimum, count, locate)):
                grid.addWidget(widget, row, col, Qt.AlignLeft if col == 2 else Qt.Alignment())
            self._category_rows[key] = minimum, count, locate
        layout.addLayout(grid)

        self._groups = {}
        self._minima = {}
        self._finding = None
        self._finding_bar = QFrame(body)
        controls = QHBoxLayout(self._finding_bar)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(SPACING.xs)
        self._kind_combo = QComboBox(body)
        self._kind_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._kind_combo.currentIndexChanged.connect(lambda: self._show_finding(0))
        self._prev = self._action("上一处", body)
        self._next = self._action("下一处", body)
        self._position = QLabel(body)
        self._position.setProperty("role", "monoSmall")
        self._locate_btn = self._action("定位", body)
        self._prev.clicked.connect(lambda: self._show_finding(self._cursor - 1))
        self._next.clicked.connect(lambda: self._show_finding(self._cursor + 1))
        self._locate_btn.clicked.connect(lambda: self._locate_finding(self._finding))
        controls.addWidget(self._kind_combo, 1)
        for widget in (self._prev, self._position, self._next, self._locate_btn):
            controls.addWidget(widget)
        layout.addWidget(self._finding_bar)
        self._finding_text = QLabel(body)
        self._finding_text.setTextFormat(Qt.PlainText)
        self._finding_text.setWordWrap(True)
        self._finding_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._finding_text.setProperty("role", "secondary")
        self._finding_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self._finding_text)
        self._finding_bar.hide()
        self._finding_text.hide()

    @staticmethod
    def _action(text, parent):
        button = QPushButton(text, parent)
        button.setProperty("variant", "inlineChip")
        button.setCursor(QCursor(Qt.PointingHandCursor))
        button.setMinimumHeight(SPACING.lg * 2)
        return button

    def _set_findings(self, result: Optional[LineCheckResult]) -> None:
        self._groups.clear()
        self._minima.clear()
        self._finding = None
        counts = {}
        for item in result.findings if result else ():
            self._groups.setdefault(item.kind, []).append(item)
            key = item.category
            if item.kind == "limit":
                counts[key] = counts.get(key, 0) + item.count
            if item.kind == "spacing" and item.place.size_mm:
                previous = self._minima.get(key)
                if not previous or float(item.place.size_mm) < float(previous.place.size_mm):
                    self._minima[key] = item
        if result and (result.pth2c_place.size_mm or result.min_pth2c):
            pth2c_place = result.pth2c_place
            if not pth2c_place.size_mm and result.min_pth2c:
                pth2c_place = replace(pth2c_place, size_mm=result.min_pth2c)
            self._minima["pth2c"] = LineFinding("pth2c", "pth2c", pth2c_place, "Genesis")
        for key, (minimum, count, locate) in self._category_rows.items():
            item = self._minima.get(key)
            minimum.setText(self._size_text(item.place.size_mm) if item and item.place.size_mm else "—")
            minimum.setToolTip(self._finding_description(item) if item else "")
            if key == "pth2c":
                count.setText("—")
                count.setProperty("badge", "")
                locate.setEnabled(bool(result and result.pth2c_place.ready))
            else:
                amount = counts.get(key, 0)
                count.setText(f"{amount} 处" if amount or (result and result.states and "检查不完整" not in result.states) else "—")
                count.setProperty("badge", "danger" if amount else "")
                locate.setEnabled(bool(item and item.place.ready))
            count.style().unpolish(count)
            count.style().polish(count)
        self._kind_combo.blockSignals(True)
        self._kind_combo.clear()
        for kind, title in _KINDS.items():
            if kind in self._groups:
                total = sum(f.count for f in self._groups[kind])
                self._kind_combo.addItem(f"{title} · {total} 处", kind)
        self._kind_combo.blockSignals(False)
        visible = self._kind_combo.count() > 0
        self._finding_bar.setVisible(visible)
        self._finding_text.setVisible(visible)
        if visible:
            self._show_finding(0)
        self._results_scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _size_text(value: str) -> str:
        whole, _, fraction = value.partition(".")
        return whole + "." + fraction.rstrip("0").ljust(3, "0")

    @staticmethod
    def _finding_description(item: LineFinding) -> str:
        category = _CATEGORIES.get(item.category, item.category if item.category != "unknown" else "未分类")
        size = f"{item.place.size_mm} mm" if item.place.size_mm else ""
        return " · ".join(filter(None, (category, size, item.place.text, item.source, item.note)))

    def _show_finding(self, index: int) -> None:
        group = self._groups.get(self._kind_combo.currentData(), ())
        if not 0 <= index < len(group):
            return
        self._cursor = index
        self._finding = group[index]
        self._prev.setEnabled(index > 0)
        self._next.setEnabled(index + 1 < len(group))
        self._position.setText(f"{index + 1}/{len(group)}")
        self._locate_btn.setEnabled(self._finding.place.ready)
        text = self._finding_description(self._finding)
        self._finding_text.setText(text)
        if self.sender() in (self._next, self._prev, self._kind_combo):
            self._results_scroll.ensureWidgetVisible(self._finding_text)
        self._finding_text.setToolTip(text)
        if hasattr(self, "_save_progress") and not getattr(self, "_restoring_progress", False):
            self._save_progress()

    def _locate_category(self, key: str) -> None:
        if key == "pth2c":
            self._on_locate("pth2c")
            return
        self._locate_finding(self._minima.get(key))

    def _locate_finding(self, item: Optional[LineFinding]) -> None:
        if item:
            if item.kind == "short":
                item = replace(item, place=replace(item.place, index=0))
            self._on_locate("width" if item.kind in ("width", "neck") else "spacing", item)

    def _set_alert(self, level: str, text: str) -> None:
        self.alert_banner.setToolTip("")
        self._alert_text = text.strip()
        if level not in ("info", "success", "warn", "danger"):
            level = "warn"
        self._alert_level = level if self._alert_text else ""
        prefix = "⚠ " if self._alert_level in ("warn", "danger") else ""
        self.alert_banner.set_banner(level, prefix + self._alert_text)

    def _sync_context_alert(self) -> None:
        selected = self._selected_layers()
        empty_set = {name.lower() for name in self._context.empty_layers}
        selected_empty = tuple(name for name in selected if name.lower() in empty_set)
        if selected and len(selected_empty) == len(selected):
            self._set_alert("danger", f"所选线路层均为空层（{'、'.join(selected_empty)}），无图元可检查")
        elif selected_empty:
            self._set_alert("warn", f"包含空层（{'、'.join(selected_empty)}），检查结果将基于非空线路层")
        else:
            self._set_alert("", "")

    def _render_result(self, result: LineCheckResult) -> None:
        all_empty = bool(result.layers) and len(result.empty_layers) == len(result.layers)
        non_empty_count = max(0, len(result.layers) - len(result.empty_layers))
        all_no_trace = (not all_empty) and non_empty_count > 0 and len(result.no_trace_layers) == non_empty_count

        if result.min_spacing:
            self.spacing_value.setText(result.min_spacing)
            self.spacing_count.setText(
                f"最小值出现 {result.min_spacing_count} 处"
                if result.min_spacing_count else "已取到最小值"
            )
            self._spacing_tone = "normal"
        elif all_empty:
            self.spacing_value.setText("空层")
            self.spacing_count.setText("所选线路层无图元")
            self._spacing_tone = "danger"
        elif result.states:
            self.spacing_value.setText("—")
            self.spacing_count.setText("未检出正常异网络间距")
            self._spacing_tone = "warn"
        elif result.spacing_threshold_mm and result.warning_level == "warn":
            self.spacing_value.setText(f"> {result.spacing_threshold_mm}")
            self.spacing_count.setText("阈值内无不同网络间距")
            self._spacing_tone = "warn"
        else:
            self.spacing_value.setText("—")
            self.spacing_count.setText("未取到线距结果")
            self._spacing_tone = "danger"

        if result.min_width:
            self.width_value.setText(result.min_width)
            self.width_count.setText(f"出现 {result.min_width_count} 处")
            self._width_tone = "normal"
        elif all_empty:
            self.width_value.setText("空层")
            self.width_count.setText("所选线路层无图元")
            self._width_tone = "danger"
        elif all_no_trace:
            self.width_value.setText("无走线")
            self.width_count.setText("未检出有效走线")
            self._width_tone = "warn"
        else:
            self.width_value.setText("—")
            self.width_count.setText("未取到线宽结果")
            self._width_tone = "danger"

        if result.min_annular:
            self.annular_value.setText(result.min_annular)
            self.annular_count.setText(
                f"最小值出现 {result.min_annular_count} 处"
                if result.min_annular_count else "已取到最小值"
            )
            self._annular_tone = "normal"
        elif all_empty:
            self.annular_value.setText("空层")
            self.annular_count.setText("所选线路层无图元")
            self._annular_tone = "danger"
        else:
            self.annular_value.setText("—")
            self.annular_count.setText("未检出孔环测量")
            self._annular_tone = "normal"

        self._set_findings(result)
        if result.states:
            states = tuple(s for s in result.states if s != "同网提示")
            if not states:
                states = ("检查通过",)
            if "short" in self._groups and "网络短路" not in states:
                states = (*states, "网络短路")
            level = line_check_level(states)
            state = " · ".join(states)
            amount = sum(item.count for item in self._groups.get("limit", ()))
            if amount:
                state += f"   低于 0.040 mm  异网 {amount} 处"
            messages = [n for n in result.notes if "Profile" in n]
            if "检查不完整" in result.states:
                reason = next(iter(result.notes), result.warning_banner)
                if reason and reason not in state and reason not in messages:
                    messages.insert(0, reason)
            if messages:
                summary = " · ".join(messages)
                state += "\n" + (summary if len(summary) <= 66 else summary[:65] + "…")
            self._alert_level, self._alert_text = level, state
            self.alert_banner.set_banner(level, state)
            self.alert_banner.setToolTip("\n".join(result.notes) or result.warning_banner)
        else:
            self._set_alert(result.warning_level, result.warning_banner)
        for kind, prefix, place in (
            ("spacing", "最小线距", result.spacing_place),
            ("width", "最小线宽", result.width_place),
            ("annular", "最小孔环", result.annular_place),
        ):
            self._set_layer_badge(getattr(self, f"_{kind}_layer_badge"), place.layer)
            place_text = (
                f"{prefix}：{place.category or '—'} · {place.layer or '—'}"
                + ("" if place.ready else "（位置未取到）")
            )
            place_lbl = getattr(self, f"{kind}_place")
            place_lbl.setText(place_text)
            place_lbl.setToolTip(place_text)
            getattr(self, f"btn_view_{kind}").setEnabled(place.ready)
        self._apply_theme_styles()
        detail = [f"{result.step}：{'、'.join(result.layers)}"]
        if result.warning_banner:
            detail.append(result.warning_banner)
        detail.extend(result.notes)
        if result.raw_text:
            detail.append("报告摘要：\n" + result.raw_text)
        if "检查不完整" in result.states and result.notes and not self._detail_expanded:
            self._toggle_detail()
        self.detail_label.setText("\n".join(detail) or "检查完成，未取到报告内容。")

    def _on_copy(self) -> None:
        if self._last_result is None:
            return
        result = self._last_result
        text = (
            f"{self._context.job.upper()} {result.step} 线宽线距检查："
            f"最小线距 {result.min_spacing or '—'} mm，"
            f"最小线宽 {result.min_width or '—'} mm（{result.min_width_count} 处）"
        )
        if result.min_annular:
            text += f"，最小孔环尺寸 {result.min_annular} mm"
        if result.min_pth2c:
            text += f"，PTH to Copper {result.min_pth2c} mm"
        if result.states:
            copied_states = tuple(s for s in result.states if s != "同网提示") or ("检查通过",)
            text += "\n" + " · ".join(copied_states)
            for key, title in _CATEGORIES.items():
                minimum, count, _ = self._category_rows[key]
                if key == "pth2c":
                    text += f"\n{title}  {minimum.text()} mm"
                else:
                    text += f"\n{title}  {minimum.text()} mm，低于 0.040 mm  {count.text()}"
            text += "\n" + "\n".join(self._kind_combo.itemText(i) for i in range(self._kind_combo.count()))
            if result.notes:
                text += "\n" + "\n".join(result.notes)
        if (result.spacing_place.ready or result.width_place.ready
                or result.annular_place.ready or result.pth2c_place.ready):
            text += "\n位置可在对应指标卡点「Genesis 定位」，在 Genesis 对应线路层显示"
        self.btn_copy.copy(text)
        self.status_label.setText("结果已复制到剪贴板")

    def _apply_alert_style(self) -> None:
        self.alert_banner.refresh()

    def _style_stat_card(
        self,
        card: QFrame,
        title_lbl: QLabel,
        value_lbl: QLabel,
        count_lbl: QLabel,
        divider: QFrame,
        place_lbl: QLabel,
        locate_btn: QPushButton,
        tone: str,
    ) -> None:
        if tone == "danger":
            bg, border = COLORS.status_danger_bg, COLORS.status_danger_border
            val_fg = title_fg = cnt_fg = place_fg = COLORS.status_danger_fg
            div_color = COLORS.status_danger_border
            font_px = 24 if len(value_lbl.text()) > 4 else 28
        elif tone == "warn":
            bg, border = COLORS.status_warn_bg, COLORS.status_warn_border
            val_fg = title_fg = cnt_fg = place_fg = COLORS.status_warn_fg
            div_color = COLORS.status_warn_border
            font_px = 22 if len(value_lbl.text()) > 4 else 26
        else:
            bg, border = COLORS.bg_canvas, COLORS.border
            val_fg = COLORS.brand_fg
            title_fg = COLORS.text_secondary
            cnt_fg = COLORS.text_muted
            place_fg = COLORS.text_secondary
            div_color = COLORS.border
            font_px = 30
        card.setStyleSheet(
            f"QFrame#lineCheckStatCard {{ background-color: {bg}; border: none;"
            f" border-radius: {RADII.control}px; }}"
        )
        title_lbl.setStyleSheet(
            f"color: {title_fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            f" background: transparent; border: none;"
        )
        value_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {font_px}px; font-weight: 700;"
            f" color: {val_fg}; background: transparent; border: none;"
        )
        count_lbl.setStyleSheet(
            f"color: {cnt_fg}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )
        divider.setStyleSheet(f"background-color: {div_color}; border: none;")
        place_lbl.setStyleSheet(
            f"color: {place_fg}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )
        locate_btn.setStyleSheet(
            f"QPushButton {{"
            f" background-color: {COLORS.bg_selected};"
            f" border: 1px solid {COLORS.border_brand};"
            f" border-radius: {RADII.badge}px;"
            f" padding: 6px 8px;"
            f" color: {COLORS.brand_fg};"
            f" font-size: {FONTS.small_size}px;"
            f" font-weight: 600;"
            f" outline: none;"
            f"}}"
            f"QPushButton:hover {{"
            f" background-color: {COLORS.status_success_bg};"
            f" border-color: {COLORS.brand_primary};"
            f" color: {COLORS.brand_fg};"
            f"}}"
            f"QPushButton:pressed {{"
            f" background-color: {COLORS.bg_selected};"
            f" padding-top: 7px; padding-bottom: 5px;"
            f"}}"
            f"QPushButton:disabled {{"
            f" background-color: {COLORS.bg_subtle};"
            f" border-color: {COLORS.border};"
            f" color: {COLORS.text_muted};"
            f" font-weight: 500;"
            f"}}"
        )

    def _apply_theme_styles(self) -> None:
        self._apply_alert_style()
        for kind in ("spacing", "width", "annular"):
            self._style_stat_card(
                getattr(self, f"{kind}_card"),
                getattr(self, f"_{kind}_title"),
                getattr(self, f"{kind}_value"),
                getattr(self, f"{kind}_count"),
                getattr(self, f"_{kind}_divider"),
                getattr(self, f"{kind}_place"),
                getattr(self, f"btn_view_{kind}"),
                getattr(self, f"_{kind}_tone"),
            )
            badge = getattr(self, f"_{kind}_layer_badge")
            badge.style().unpolish(badge)
            badge.style().polish(badge)
        self._detail_scroll.viewport().setStyleSheet("background: transparent;")
        self.detail_label.setStyleSheet(
            f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px;"
            f" background: transparent; border: none;"
        )
