"""取整窗口顶部双仪表卡：最小孔距定位卡与孔径统计卡。"""

from __future__ import annotations

import math
from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
)

from ..widgets.base_dialog import _ElidedStatusLabel, repolish
from xytd_cam.contracts import DrillAnalysisRequest
from ..theme.tokens import SPACING


def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name in ("format_mm",):
        from xytd_cam.modules.drill import table
        return getattr(table, name)
    raise AttributeError(name)


class _DrillResizeOverviewMixin:
    """顶部 4:6 并排双仪表卡（最小孔距 + 孔径统计）及其刷新与定位状态。"""

    def _build_analysis_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.sm + 2, SPACING.sm, SPACING.sm + 2, SPACING.sm)
        layout.setSpacing(SPACING.xs)

        head = QHBoxLayout()
        head.setSpacing(SPACING.xs)
        caption = QLabel("最小孔距", card)
        caption.setProperty("role", "sectionTitle")
        head.addWidget(caption)
        head.addStretch(1)
        self.locate_button = QPushButton("定位最小孔距", card)
        self.locate_button.setProperty("variant", "inlineChip")
        self.locate_button.setProperty("chipTone", "brand")
        self.locate_button.setAutoDefault(False)
        self.locate_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.locate_button.setEnabled(False)
        self.locate_button.clicked.connect(self._on_locate)
        head.addWidget(self.locate_button, 0, Qt.AlignVCenter)

        self.clear_ruler_button = QPushButton("清除标尺", card)
        self.clear_ruler_button.setProperty("variant", "inlineChip")
        self.clear_ruler_button.setAutoDefault(False)
        self.clear_ruler_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.clear_ruler_button.setVisible(False)
        self.clear_ruler_button.clicked.connect(self._on_clear_ruler)
        head.addWidget(self.clear_ruler_button, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        metric_box = QFrame(card)
        metric_box.setProperty("ruleBox", True)
        metric_col = QVBoxLayout(metric_box)
        metric_col.setContentsMargins(SPACING.sm + 2, SPACING.xs, SPACING.sm + 2, SPACING.xs)
        metric_col.setSpacing(SPACING.xs)

        value_row = QHBoxLayout()
        value_row.setSpacing(SPACING.xs)
        self.min_distance_value_label = QLabel("—", metric_box)
        self.min_distance_value_label.setProperty("role", "metricHero")
        self.min_distance_value_label.setTextFormat(Qt.PlainText)
        self.min_distance_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        value_row.addWidget(self.min_distance_value_label, 0, Qt.AlignBottom)
        self.min_distance_unit_label = QLabel("mm", metric_box)
        self.min_distance_unit_label.setProperty("role", "secondary")
        value_row.addWidget(self.min_distance_unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        metric_col.addLayout(value_row)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        self.analysis_label = _ElidedStatusLabel(parent=metric_box)
        self.analysis_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.analysis_label.setTextFormat(Qt.PlainText)
        meta_row.addWidget(self.analysis_label)
        meta_row.addStretch(1)
        metric_col.addLayout(meta_row)
        layout.addWidget(metric_box, 1)
        return card

    def _build_diameters(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.sm + 2, SPACING.sm, SPACING.sm + 2, SPACING.sm)
        layout.setSpacing(SPACING.xs)

        head = QHBoxLayout()
        head.setSpacing(SPACING.xs)
        title = QLabel("孔径统计 (mm)", card)
        title.setProperty("role", "sectionTitle")
        head.addWidget(title)
        sub = QLabel("当前 → 预计", card)
        sub.setProperty("role", "secondary")
        head.addWidget(sub)
        head.addStretch(1)
        self.diameter_layer = QComboBox(card)
        self.diameter_layer.setFocusPolicy(Qt.ClickFocus)
        self.diameter_layer.setMinimumWidth(116)
        self.diameter_layer.setMaximumWidth(188)
        self.diameter_layer.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.diameter_layer.currentTextChanged.connect(self._on_diameter_layer_changed)
        head.addWidget(self.diameter_layer)
        layout.addLayout(head)

        self.diameter_labels = []
        self.diameter_scope = QLabel("全部钻孔层", card)
        self.diameter_scope.setAlignment(Qt.AlignCenter)
        self.diameter_scope.setMinimumWidth(78)
        self._single_scope_badge = QLabel("当前单层", card)
        self._single_scope_badge.setAlignment(Qt.AlignCenter)
        self._single_scope_badge.setMinimumWidth(78)
        self._single_scope_badge.setProperty("badge", "count")

        slot = QFrame(card)
        slot.setProperty("ruleBox", True)
        grid = QGridLayout(slot)
        grid.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        grid.setHorizontalSpacing(SPACING.md)
        grid.setVerticalSpacing(SPACING.xs)
        for idx, col_title in enumerate(("最小孔径", "最大孔径")):
            cap = QLabel(col_title, slot)
            cap.setProperty("role", "secondary")
            grid.addWidget(cap, 0, idx + 1)
            grid.setColumnStretch(idx + 1, 1)
        for r_idx, scope_badge in enumerate((self.diameter_scope, self._single_scope_badge), 1):
            grid.addWidget(scope_badge, r_idx, 0, Qt.AlignVCenter)
            labels = []
            for idx in range(2):
                val = _ElidedStatusLabel(parent=slot)
                val.setProperty("role", "mono")
                val.setTextFormat(Qt.PlainText)
                val.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                grid.addWidget(val, r_idx, idx + 1, Qt.AlignVCenter)
                labels.append(val)
            self.diameter_labels.append(labels)
        layout.addWidget(slot, 1)
        return card

    def _on_diameter_layer_changed(self, layer: str) -> None:
        if (
            layer
            and hasattr(self, "_rows")
            and layer in self._rows
            and layer != getattr(self, "_preview_layer", "")
            and not getattr(self, "_busy", False)
            and not getattr(self, "_needs_refresh", False)
        ):
            self._load_preview(layer)
            return
        self._update_diameters()

    def _update_diameters(self):
        from xytd_cam.modules.drill.table import format_mm

        index = self._tool_index
        layer = self.diameter_layer.currentText()
        self.diameter_layer.setToolTip(layer)
        self.diameter_layer.setEnabled(bool(layer) and not self._diameters_stale)
        incomplete = bool(index.failed) or not index.diameters or self._diameters_stale
        self.diameter_scope.setText("全层未确认" if incomplete else "全部钻孔层")
        repolish(self.diameter_scope, badge="warn" if incomplete else "monoNeutral")
        reason = "读取失败：" + "、".join(index.failed) if index.failed else "未取得刀径，请刷新"
        if self._diameters_stale:
            reason = "刀径待重新核对，请刷新"
        self.diameter_scope.setToolTip(reason if incomplete else "全部钻孔层的在用圆孔刀和槽刀，勾选只影响预计值")
        local = index.diameters.get(layer)
        single = tuple((layer, n, d) for n, d in local or ())
        for labels, sizes, error in (
            (self.diameter_labels[0], index.all_sizes, reason if incomplete else ""),
            (self.diameter_labels[1], single, "读取失败" if layer and local is None else ""),
        ):
            if self._diameters_stale or error or not sizes:
                for label in labels:
                    label.setText("—" if self._diameters_stale or error or not layer else "无在用刀具")
                    label.setToolTip(reason if self._diameters_stale else error)
                continue
            # 极值可能换刀，必须把未选刀、槽刀和辅助层一起重新比较。
            projected = tuple(
                (name, n, self._projected_size(name, n, d) if (name, n) in self._picked else d)
                for name, n, d in sizes
            ) if self._picked else sizes
            for label, extreme in zip(labels, (min, max)):
                name, n, before = extreme(sizes, key=lambda item: item[2])
                dest, num, after = extreme(projected, key=lambda item: item[2])
                value = format_mm(before)
                source = f"{name} #{n}"
                if self._picked:
                    value += f" → {format_mm(after)}"
                    if (name, n) != (dest, num):
                        source += f" → {dest} #{num}"
                label.setText(f"{value}   {source}")
                label.setToolTip(f"当前 {format_mm(before)} mm（{name} 刀{n}）\n"
                                 f"预计 {format_mm(after)} mm（{dest} 刀{num}）")

    def _update_analysis(self):
        from xytd_cam.modules.drill.table import format_mm

        result = self._context.analysis
        original = [e for e in self._context.clearances if e.gap_um < 100]
        value = "—"
        bad_analysis = not result or not result.ok or result.incomplete
        if bad_analysis:
            text = "检查不完整，禁止写入"
            if result and result.finding_count:
                value = format_mm(result.min_distance_um)
                text += f" · 局部最小值 {value} mm"
        else:
            if result.finding_count:
                value = format_mm(result.min_distance_um)
                text = f"{result.screen} · {result.layer}"
            else:
                text = "未检出测量"
            if self._context.ready:
                text += f" · 风险跳过 {len(self._reasons)} 把"
        if original:
            text += f" · 原稿异常 {len(original)} 组"
        if result and result.ok and not result.incomplete and not self._context.ready:
            text += " · 禁止写入"
        details = [result.message if result else self._context.error_message]
        details.extend(f"{e.location} 原距 {e.gap_um:.4f} µm" for e in original)
        details.extend(self._reasons.values())
        # 视觉告警覆盖原稿异常/风险跳过/禁止写入；存在有效坐标时即允许只读定位，不完整结果仍禁止写入。
        warning = bad_analysis or bool(original) or bool(self._reasons) or not self._context.ready
        self.min_distance_value_label.setText(value)
        repolish(self.min_distance_value_label, warn="true" if warning else "false")
        self.analysis_label.setText(text)
        self.analysis_label.setToolTip("\n".join(details))
        repolish(self.analysis_label, badge="warn" if warning else "monoNeutral")
        self._analysis_loc = self._build_locate_request(result)
        self._analysis_loc_partial = bad_analysis and self._analysis_loc is not None
        self._update_locate_state()

    def _build_locate_request(self, result) -> Optional[DrillAnalysisRequest]:
        from xytd_cam.modules.drill.table import format_mm

        if not result or result.finding_count <= 0:
            return None
        bad_analysis = not result.ok or result.incomplete
        place = None if bad_analysis else getattr(self._context, "min_gap_place", None)
        size_mm = format_mm(result.min_distance_um) if result.min_distance_um > 0 else ""
        if place is not None and place.has_ruler:
            return DrillAnalysisRequest(
                job=self._context.job, step=self._current_step(),
                layer=place.layer, layer2=place.layer2,
                x=(result.x or "").strip(), y=(result.y or "").strip(),
                x1=place.x1, y1=place.y1, x2=place.x2, y2=place.y2,
                size_mm=size_mm, ruler_layer=self._ruler_layer,
            )
        x, y = (result.x or "").strip(), (result.y or "").strip()
        try:
            if math.isfinite(float(x)) and math.isfinite(float(y)):
                return DrillAnalysisRequest(
                    job=self._context.job, step=self._current_step(),
                    layer=(result.layer or "").strip(), x=x, y=y,
                    size_mm=size_mm, ruler_layer=self._ruler_layer,
                )
        except ValueError:
            pass
        return None

    def _update_locate_state(self) -> None:
        button = getattr(self, "locate_button", None)
        if button is not None:
            loc = getattr(self, "_analysis_loc", None)
            partial = bool(getattr(self, "_analysis_loc_partial", False))
            stale = self._needs_refresh and self._context.ready
            button.setEnabled(loc is not None and not self._busy and not stale)
            button.setToolTip(
                "检测到有效最小孔距后可定位" if loc is None else (
                    "检查未完整，仅定位当前已采集的局部最小孔距（±2 mm）" if partial else (
                        "在 Genesis 打开目标钻孔层、绘制虚拟双端标尺并缩放定位"
                        if (loc.x1 and loc.x2) else "在 Genesis 打开目标钻孔层并定位最小孔距（±2 mm）"
                    )
                )
            )
        clear_btn = getattr(self, "clear_ruler_button", None)
        if clear_btn is not None:
            has_ruler = bool(getattr(self, "_ruler_layer", ""))
            clear_btn.setVisible(has_ruler)
            clear_btn.setEnabled(has_ruler and not self._busy)
            clear_btn.setToolTip(f"清除临时虚拟标尺层 {self._ruler_layer}" if has_ruler else "")
