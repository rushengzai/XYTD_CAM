"""Line check report."""

from __future__ import annotations

from dataclasses import replace
from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from .base_dialog import repolish
from .contracts import LineCheckResult, LineFinding
from .line_check_layout import format_limit_mm
from .tokens import SPACING


_CATEGORIES = {
    "p2p": "Pad to Pad",
    "p2c": "Pad to Circuit",
    "c2c": "Circuit to Circuit",
    "l2l": "Line to Line",
    "c2l": "Circuit to Line",
    "pth2c": "PTH to Copper",
}
_KINDS = {
    "limit": "异网络超限",
    "short": "网络短路",
    "review": "待复核",
    "same_limit": "同网细缝提示",
    "acid": "锐角风险",
    "neck": "铜面颈缩",
    "same": "同网络间距",
    "spacing": "异网络间距",
    "width": "有效线宽",
}


class _LineCheckReport:
    def _build_findings(self, body, layout):
        self._table_box = QFrame(body)
        self._table_box.setProperty("ruleBox", True)
        table_layout = QVBoxLayout(self._table_box)
        table_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        table_layout.setSpacing(SPACING.xs)

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.xs)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        self._category_rows = {}

        headings = ("异网络间距", "最小值 (mm)", "门禁(未设)", "位置")
        for col, heading in enumerate(headings):
            label = QLabel(heading, self._table_box)
            label.setProperty("role", "secondary")
            if col == 2:
                self._limit_col_header = label
            grid.addWidget(label, 0, col, Qt.AlignLeft if col == 2 else Qt.Alignment())

        self._table_divider = QFrame(self._table_box)
        self._table_divider.setFixedHeight(1)
        grid.addWidget(self._table_divider, 1, 0, 1, 4)

        row = 2
        for key, title in _CATEGORIES.items():
            if key == "pth2c":
                self._pth_divider = QFrame(self._table_box)
                self._pth_divider.setFixedHeight(1)
                grid.addWidget(self._pth_divider, row, 0, 1, 4)
                row += 1
                name_box = QFrame(self._table_box)
                name_box.setStyleSheet("background: transparent; border: none;")
                name_row = QHBoxLayout(name_box)
                name_row.setContentsMargins(0, 0, 0, 0)
                name_row.setSpacing(6)
                name_lbl = QLabel(title, name_box)
                ref_badge = QLabel("独立参考项", name_box)
                ref_badge.setProperty("badge", "monoNeutral")
                name_row.addWidget(name_lbl)
                name_row.addWidget(ref_badge, 0, Qt.AlignVCenter)
                name_row.addStretch(1)
                name = name_box
            else:
                name = QLabel(title, self._table_box)
            minimum = QLabel("—", self._table_box)
            minimum.setProperty("role", "mono")
            count = QLabel("—", self._table_box)
            count.setProperty("role", "mono")
            locate = self._action("定位", self._table_box)
            locate.clicked.connect(lambda _, category=key: self._locate_category(category))
            locate.setEnabled(False)
            for col, widget in enumerate((name, minimum, count, locate)):
                grid.addWidget(widget, row, col, Qt.AlignLeft if col == 2 else Qt.Alignment())
            self._category_rows[key] = minimum, count, locate
            row += 1

        table_layout.addLayout(grid)
        layout.addWidget(self._table_box)

        self._groups = {}
        self._minima = {}
        self._finding = None

        self._finding_box = QFrame(body)
        self._finding_box.setProperty("ruleBox", True)
        finding_layout = QVBoxLayout(self._finding_box)
        finding_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        finding_layout.setSpacing(SPACING.xs)

        self._finding_bar = QFrame(self._finding_box)
        controls = QHBoxLayout(self._finding_bar)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(SPACING.xs)
        self._kind_combo = QComboBox(self._finding_bar)
        self._kind_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._kind_combo.currentIndexChanged.connect(lambda: self._show_finding(0))
        self._prev = self._action("上一处", self._finding_bar)
        self._prev.setToolTip("上一处异常（Shift+F3）")
        self._next = self._action("下一处", self._finding_bar)
        self._next.setToolTip("下一处异常（F3）")
        self._position = QLabel(self._finding_bar)
        self._position.setProperty("role", "monoSmall")
        self._auto_locate_btn = self._action("自动定位", self._finding_bar)
        self._auto_locate_btn.setCheckable(True)
        self._auto_locate_btn.setChecked(False)
        self._auto_locate_btn.setToolTip("开启后，切换上一处/下一处或按 F3 时自动在 Genesis 中高亮定位")
        self._auto_locate_btn.toggled.connect(self._on_toggle_auto_locate)
        self._locate_btn = self._action("定位", self._finding_bar)
        self._prev.clicked.connect(lambda: self._step_finding(-1))
        self._next.clicked.connect(lambda: self._step_finding(1))
        self._locate_btn.clicked.connect(lambda: self._locate_finding(self._finding))
        controls.addWidget(self._kind_combo, 1)
        for widget in (self._prev, self._position, self._next, self._auto_locate_btn, self._locate_btn):
            controls.addWidget(widget)
        finding_layout.addWidget(self._finding_bar)

        self._finding_text = QLabel(self._finding_box)
        self._finding_text.setTextFormat(Qt.PlainText)
        self._finding_text.setWordWrap(True)
        self._finding_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._finding_text.setProperty("role", "secondary")
        self._finding_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        finding_layout.addWidget(self._finding_text)

        layout.addWidget(self._finding_box)
        self._finding_box.hide()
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
        limit_mm = result.spacing_limit_mm if result is not None else None
        if limit_mm is not None:
            self._limit_col_header.setText(f"低于 {format_limit_mm(limit_mm)} mm")
        else:
            self._limit_col_header.setText("门禁(未设)")

        counts = {}
        for item in result.findings if result else ():
            self._groups.setdefault(item.kind, []).append(item)
            key = item.category
            if item.kind == "limit":
                counts[key] = counts.get(key, 0) + item.count
            # 每类异网络最小值包含超限项（spacing + limit），确保展示真实最小线距
            if item.kind in ("spacing", "limit") and item.place.size_mm:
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
                repolish(count, badge="")
                locate.setEnabled(bool(result and result.pth2c_place.ready))
            elif limit_mm is None:
                count.setText("—")
                repolish(count, badge="")
                locate.setEnabled(bool(item and item.place.ready))
            else:
                amount = counts.get(key, 0)
                incomplete = bool(result and "检查不完整" in result.states)
                count.setText(f"{amount} 处" if amount or (result and not incomplete) else "—")
                repolish(count, badge="danger" if amount else "")
                locate.setEnabled(bool(item and item.place.ready))

        self._kind_combo.blockSignals(True)
        self._kind_combo.clear()
        for kind, title in _KINDS.items():
            if kind in self._groups:
                total = sum(f.count for f in self._groups[kind])
                self._kind_combo.addItem(f"{title} · {total} 处", kind)
        self._kind_combo.blockSignals(False)

        visible = self._kind_combo.count() > 0
        self._finding_box.setVisible(visible)
        self._finding_bar.setVisible(visible)
        self._finding_text.setVisible(visible)
        if visible:
            self._show_finding(0)
        self._sync_summary_badges()
        self._results_scroll.verticalScrollBar().setValue(0)

    def _sync_summary_badges(self) -> None:
        if not hasattr(self, "_badge_short"):
            return
        short_cnt = sum(f.count for f in self._groups.get("short", ()))
        limit_cnt = sum(f.count for f in self._groups.get("limit", ()))
        self._badge_short.setText(f"短路 {short_cnt} 处")
        self._badge_short.setVisible(short_cnt > 0)
        self._badge_limit.setText(f"超限 {limit_cnt} 处")
        self._badge_limit.setVisible(limit_cnt > 0)

    def _jump_to_finding_kind(self, kind: str) -> None:
        idx = self._kind_combo.findData(kind)
        if idx < 0:
            return
        if self._kind_combo.currentIndex() != idx:
            self._kind_combo.setCurrentIndex(idx)
        else:
            self._show_finding(0)
        self._results_scroll.ensureWidgetVisible(self._finding_box)

    def _on_toggle_auto_locate(self, checked: bool) -> None:
        self._auto_locate = bool(checked)
        if hasattr(self, "_style_auto_locate_btn"):
            self._style_auto_locate_btn()

    def _step_finding(self, delta: int) -> None:
        if self._busy or self._finding_bar.isHidden():
            return
        group = self._groups.get(self._kind_combo.currentData(), ())
        if not group:
            return
        target = getattr(self, "_cursor", 0) + delta
        if not 0 <= target < len(group):
            return
        self._show_finding(target, from_step=True)

    @staticmethod
    def _size_text(value: str) -> str:
        whole, _, fraction = value.partition(".")
        return whole + "." + fraction.rstrip("0").ljust(3, "0")

    @staticmethod
    def _finding_description(item: LineFinding) -> str:
        category = _CATEGORIES.get(item.category, item.category if item.category != "unknown" else "未分类")
        size = f"{item.place.size_mm} mm" if item.place.size_mm else ""
        return " · ".join(filter(None, (category, size, item.place.text, item.source, item.note)))

    def _show_finding(self, index: int, *, from_step: bool = False) -> None:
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
        if from_step or self.sender() in (self._next, self._prev, self._kind_combo):
            self._results_scroll.ensureWidgetVisible(self._finding_box)
        self._finding_text.setToolTip(text)
        if hasattr(self, "_save_progress") and not getattr(self, "_restoring_progress", False):
            self._save_progress()
        if from_step and getattr(self, "_auto_locate", False) and self._finding.place.ready:
            self._locate_finding(self._finding)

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

    def _build_status_summary(self, result: LineCheckResult) -> str:
        """生成收敛到底栏状态栏的精炼结果摘要（不再使用顶部报警横幅）。"""
        parts = []
        if result.states:
            states = tuple(s for s in result.states if s != "同网提示") or ("检查通过",)
            if "short" in self._groups and "网络短路" not in states:
                states = (*states, "网络短路")
            parts.append(" · ".join(states))
        elif result.warning_banner:
            parts.append(result.warning_banner)

        amount = sum(item.count for item in self._groups.get("limit", ()))
        if amount and result.spacing_limit_mm is not None:
            parts.append(f"低于 {format_limit_mm(result.spacing_limit_mm)} mm 异网 {amount} 处")

        if "检查不完整" in result.states and result.notes:
            reason = result.notes[0]
            if reason not in " ".join(parts):
                parts.append(reason)
        elif result.empty_layers and not any("空层" in p for p in parts):
            parts.append(f"含空层：{'、'.join(result.empty_layers)}")

        if parts:
            return f"{result.step}：" + "；".join(parts)
        return (result.message or "检查完成").splitlines()[0]

    def _render_result(self, result: LineCheckResult) -> None:
        all_empty = bool(result.layers) and len(result.empty_layers) == len(result.layers)
        non_empty_count = max(0, len(result.layers) - len(result.empty_layers))
        all_no_trace = (not all_empty) and non_empty_count > 0 and len(result.no_trace_layers) == non_empty_count

        if result.min_width:
            self.width_value.setText(result.min_width)
            self._width_unit.show()
            self.width_count.setText(f"出现 {result.min_width_count} 处")
            self._width_tone = "normal"
        elif all_empty:
            self.width_value.setText("空层")
            self._width_unit.hide()
            self.width_count.setText("所选线路层无图元")
            self._width_tone = "danger"
        elif all_no_trace:
            self.width_value.setText("无走线")
            self._width_unit.hide()
            self.width_count.setText("未检出有效走线")
            self._width_tone = "warn"
        else:
            self.width_value.setText("—")
            self._width_unit.hide()
            self.width_count.setText("未取到线宽结果")
            self._width_tone = "danger"

        if result.min_spacing:
            self.spacing_value.setText(result.min_spacing)
            self._spacing_unit.show()
            self.spacing_count.setText(
                f"最小值出现 {result.min_spacing_count} 处"
                if result.min_spacing_count else "已取到最小值"
            )
            has_short = any(f.kind == "short" for f in result.findings)
            has_limit = any(f.kind == "limit" for f in result.findings)
            below_limit = False
            if result.spacing_limit_mm is not None:
                try:
                    below_limit = float(result.min_spacing) < float(result.spacing_limit_mm) - 1e-9
                except ValueError:
                    below_limit = False
            if has_short:
                self._spacing_tone = "danger"
            elif has_limit or below_limit:
                self._spacing_tone = "warn"
            else:
                self._spacing_tone = "normal"
        elif all_empty:
            self.spacing_value.setText("空层")
            self._spacing_unit.hide()
            self.spacing_count.setText("所选线路层无图元")
            self._spacing_tone = "danger"
        elif result.states:
            self.spacing_value.setText("—")
            self._spacing_unit.hide()
            self.spacing_count.setText("未检出异网络间距")
            self._spacing_tone = "warn"
        elif result.spacing_threshold_mm and result.warning_level == "warn":
            self.spacing_value.setText(f"> {result.spacing_threshold_mm}")
            self._spacing_unit.hide()
            self.spacing_count.setText("阈值内无不同网络间距")
            self._spacing_tone = "warn"
        else:
            self.spacing_value.setText("—")
            self._spacing_unit.hide()
            self.spacing_count.setText("未取到线距结果")
            self._spacing_tone = "danger"

        if result.min_annular:
            self.annular_value.setText(result.min_annular)
            self._annular_unit.show()
            self.annular_count.setText(
                f"最小值出现 {result.min_annular_count} 处"
                if result.min_annular_count else "已取到最小值"
            )
            self._annular_tone = "normal"
        elif all_empty:
            self.annular_value.setText("空层")
            self._annular_unit.hide()
            self.annular_count.setText("所选线路层无图元")
            self._annular_tone = "danger"
        else:
            self.annular_value.setText("—")
            self._annular_unit.hide()
            self.annular_count.setText("未检出孔环测量")
            self._annular_tone = "normal"

        self._set_findings(result)

        for kind, prefix, place in (
            ("width", "最小线宽", result.width_place),
            ("spacing", "最小线距", result.spacing_place),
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
        if result.spacing_limit_mm is not None:
            detail.append(f"线距门禁：{format_limit_mm(result.spacing_limit_mm)} mm")
        else:
            detail.append("线距门禁：未启用")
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
            f"最小线宽 {result.min_width or '—'} mm（{result.min_width_count} 处），"
            f"最小线距 {result.min_spacing or '—'} mm"
        )
        if result.min_annular:
            text += f"，最小孔环尺寸 {result.min_annular} mm"
        if result.min_pth2c:
            text += f"，PTH to Copper {result.min_pth2c} mm"
        if result.spacing_limit_mm is not None:
            limit_str = format_limit_mm(result.spacing_limit_mm)
            text += f"，线距门禁 {limit_str} mm"
        else:
            limit_str = ""
        if result.states:
            copied_states = tuple(s for s in result.states if s != "同网提示") or ("检查通过",)
            text += "\n" + " · ".join(copied_states)
            for key, title in _CATEGORIES.items():
                minimum, count, _ = self._category_rows[key]
                if key == "pth2c" or not limit_str:
                    text += f"\n{title}  {minimum.text()} mm"
                else:
                    text += f"\n{title}  {minimum.text()} mm，低于 {limit_str} mm  {count.text()}"
            text += "\n" + "\n".join(self._kind_combo.itemText(i) for i in range(self._kind_combo.count()))
            if result.notes:
                text += "\n" + "\n".join(result.notes)
        if (
            result.spacing_place.ready
            or result.width_place.ready
            or result.annular_place.ready
            or result.pth2c_place.ready
        ):
            text += "\n位置可在对应指标卡点「Genesis 定位」，在 Genesis 对应线路层显示"
        self.btn_copy.copy(text)
        self.status_label.setText("结果已复制到剪贴板")
