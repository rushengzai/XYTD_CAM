"""取整窗口布局、孔径信息和图层预览展示。"""

from __future__ import annotations

import math
from typing import Optional, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QVBoxLayout,
)

from xytd_cam.modules.drill_resize import compensated_size, format_mm

from .base_dialog import LayerSelectCard, StatusBanner, _ElidedStatusLabel, make_help_badge, repolish
from .contracts import DrillAnalysisRequest, SlotTool
from .tokens import SPACING
from .window_utils import install_smooth_scroll
from .drill_resize_rows import _ResizeLayerRow, _ResizePreviewRow


_RULE_TOOLTIP = (
    "非整档圆孔默认按 50 µm 就近取整（余数 25 µm 进一档），任意有加工数圆孔刀均可直接编辑目标孔径。\n"
    "槽孔参与间距检查不改径；先缩径再按扩径量从小到大、加工数从多到少选刀，成品径与原刀号不变。\n"
    "取整或自定义改径后孔壁间距须 ≥ 100 µm；悬停风险行可查孔位，顶部支持虚拟标尺定位最小孔距。"
)


def _valid_tools(tools: Tuple[SlotTool, ...]) -> Tuple[SlotTool, ...]:
    """只保留 drill_size>0 的有效钻孔刀。"""
    return tuple(tool for tool in tools if tool.drill_size_um > 0)


class _DrillResizeLayout:
    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻孔取整",
            "50 µm 取整 / 自定义孔径 · 孔距 ≥ 100 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)
        self.diameter_card = self._build_diameters()
        root.addWidget(self.diameter_card)
        self._analysis_loc: Optional[DrillAnalysisRequest] = None
        self.analysis_card = self._build_analysis_card()
        root.addWidget(self.analysis_card)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_card(), 6)
        root.addLayout(body, 1)

        root.addWidget(self._build_confirm_bar())

        root.addLayout(
            self._build_footer(
                "执行补偿",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

    def _build_analysis_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("ruleBox", True)
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.md)

        info = QVBoxLayout()
        info.setSpacing(SPACING.xs)
        value_row = QHBoxLayout()
        value_row.setSpacing(SPACING.xs)
        caption = QLabel("Genesis 最小孔距", card)
        caption.setProperty("role", "sectionTitle")
        value_row.addWidget(caption, 0, Qt.AlignBottom)
        self.min_distance_value_label = QLabel("—", card)
        self.min_distance_value_label.setProperty("role", "metricHero")
        self.min_distance_value_label.setTextFormat(Qt.PlainText)
        self.min_distance_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        value_row.addWidget(self.min_distance_value_label, 0, Qt.AlignBottom)
        self.min_distance_unit_label = QLabel("mm", card)
        self.min_distance_unit_label.setProperty("role", "muted")
        value_row.addWidget(self.min_distance_unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        info.addLayout(value_row)

        self.analysis_label = _ElidedStatusLabel(parent=card)
        self.analysis_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.analysis_label.setTextFormat(Qt.PlainText)
        info.addWidget(self.analysis_label)
        row.addLayout(info, 1)

        self.clear_ruler_button = QPushButton("清除标尺", card)
        self.clear_ruler_button.setProperty("variant", "ghost")
        self.clear_ruler_button.setAutoDefault(False)
        self.clear_ruler_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.clear_ruler_button.setVisible(False)
        self.clear_ruler_button.clicked.connect(self._on_clear_ruler)
        row.addWidget(self.clear_ruler_button, 0, Qt.AlignVCenter)

        self.locate_button = QPushButton("定位最小孔距", card)
        self.locate_button.setProperty("variant", "ghost")
        self.locate_button.setAutoDefault(False)
        self.locate_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.locate_button.setEnabled(False)
        self.locate_button.clicked.connect(self._on_locate)
        row.addWidget(self.locate_button, 0, Qt.AlignVCenter)
        return card

    def _build_diameters(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        grid = QGridLayout(card)
        grid.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.xs)
        for col, title in enumerate(("孔径 (mm)", "最小孔径 · 当前 → 预计", "最大孔径 · 当前 → 预计")):
            label = QLabel(title, card)
            label.setProperty("role", "sectionTitle")
            grid.addWidget(label, 0, col)
            grid.setColumnStretch(col, 1 if not col else 2)
        self.diameter_scope = QLabel("全部钻孔层", card)
        grid.addWidget(self.diameter_scope, 1, 0)
        self.diameter_layer = QComboBox(card)
        self.diameter_layer.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.diameter_layer.currentTextChanged.connect(self._update_diameters)
        grid.addWidget(self.diameter_layer, 2, 0)
        self.diameter_labels = []
        for row in (1, 2):
            labels = []
            for col in (1, 2):
                value = _ElidedStatusLabel(parent=card)
                value.setProperty("role", "mono")
                value.setTextFormat(Qt.PlainText)
                value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                grid.addWidget(value, row, col)
                labels.append(value)
            self.diameter_labels.append(labels)
        return card

    def _update_diameters(self):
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

    def _build_left_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "钻孔层",
            (
                ("全选可补偿", self._select_all),
                ("清空", self._clear_selection),
            ),
            empty="当前料号没有可补偿的钻孔刀（drill_size>0）",
        )
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("刀具预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.preview_badge = QLabel("未选层", card)
        self.preview_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.preview_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名预览刀具，勾选左侧层或右侧刀具后执行", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        self.preview_empty.setWordWrap(True)
        layout.addWidget(self.preview_empty, 1)
        return card

    def _build_confirm_bar(self) -> QFrame:
        bar = self.confirm_bar = QFrame(self)
        bar.setProperty("ruleBox", True)
        bar.setVisible(False)
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.confirm_badge = QLabel("待确认 · 不可撤销", bar)
        self.confirm_badge.setProperty("badge", "warn")
        row.addWidget(self.confirm_badge, 0, Qt.AlignVCenter)

        self.confirm_label = QLabel("", bar)
        self.confirm_label.setWordWrap(True)
        self.confirm_label.setProperty("role", "secondary")
        row.addWidget(self.confirm_label, 1)

        self.btn_cancel_confirm = QPushButton("取消确认", bar)
        self.btn_cancel_confirm.setProperty("variant", "ghost")
        self.btn_cancel_confirm.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel_confirm.clicked.connect(self._cancel_confirm)
        row.addWidget(self.btn_cancel_confirm, 0, Qt.AlignVCenter)
        return bar


    def _update_analysis(self):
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

    def _sync_context_banner(self) -> None:
        if self._context.error_message:
            self.feedback_banner.set_banner("danger", self._context.error_message)
        elif self._context.warning_message:
            self.feedback_banner.set_banner("warn", self._context.warning_message)
        else:
            self.feedback_banner.set_banner("info", "")

    # ---------- 左侧层列表 ----------

    def _rebuild_layer_list(self) -> None:
        infos = self._context.layers
        self.empty_label.setText("检查未通过，未加载补偿刀具" if self._context.error_message
                                 else "当前料号没有可补偿的钻孔刀（drill_size>0）")
        self.diameter_layer.blockSignals(True)
        self.diameter_layer.clear()
        self.diameter_layer.addItems(list(self._tool_index.diameters))
        self.diameter_layer.blockSignals(False)
        self._picked.intersection_update(self._effective_eligible())
        self._rows = self._layer_card.populate(
            infos,
            lambda info: _ResizeLayerRow(
                info,
                len(self._need_numbers(info.name)),
                len(_valid_tools(self._tools_of(info.name))),
                self._layer_fully_selected(info.name),
                info.name == self._preview_layer,
                self._is_unread(info.name),
                self._on_toggle_layer,
                self._on_preview_layer,
                self.layer_list,
                read_only=not self._context.ready,
            ),
        )
        self._mark_risks()
        self._refresh_summary()

    def _mark_risks(self):
        for layer, row in self._rows.items():
            reasons = [v for (name, n), v in self._reasons.items() if layer == name]
            if reasons:
                row.need_badge.setText(f"跳过 {len(reasons)}")
                row.need_badge.setToolTip("\n".join(reasons))
                repolish(row.need_badge, badge="warn")

    def _sync_layer_rows(self) -> None:
        for name, row in self._rows.items():
            row.set_checked(self._layer_fully_selected(name))

    def _sync_preview_highlight(self) -> None:
        for name, row in self._rows.items():
            row.set_previewing(name == self._preview_layer)

    def _pick_initial_preview(self) -> None:
        self._preview_layer = self._context.layers[0].name if self._context.layers else ""
        self._sync_preview_highlight()
        if self._preview_layer:
            self._load_preview(self._preview_layer)
        else:
            self._render_preview("", ())

    # ---------- 右侧预览 ----------

    def _load_preview(self, layer: str) -> None:
        if not layer:
            self._render_preview("", ())
            return
        self._preview_layer = layer
        self.diameter_layer.setCurrentText(layer)
        self._sync_preview_highlight()
        step = self._current_step()
        if self._context.step == step and not self._is_unread(layer):
            self._render_preview(layer, self._tools_of(layer))
            self._refresh_summary()
            return
        self._render_preview(layer, (), unread=True)
        self._refresh_summary()

    def _clear_preview_list(self) -> None:
        for idx in range(self.preview_list.count()):
            old_widget = self.preview_list.itemWidget(self.preview_list.item(idx))
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self.preview_list.clear()
        self._preview_rows = []

    def _update_preview_badge(self, layer: str, selected_count: int, *, unread: bool = False) -> None:
        if unread and layer:
            self.preview_badge.setText(f"{layer} · 读取失败")
            repolish(self.preview_badge, badge="danger")
            return
        if layer:
            self.preview_badge.setText(f"{layer} · 改 {selected_count} 把" if self._context.ready else f"{layer} · 只读")
        else:
            self.preview_badge.setText("未选层")
        repolish(self.preview_badge, badge="countActive" if selected_count else "count")

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...], *, unread: bool = False) -> None:
        valid = () if unread else _valid_tools(tuple(tools))
        self._preview_tools = valid
        self._clear_preview_list()
        selected_count = self._layer_selected_count(layer) if (layer and not unread) else 0
        self._update_preview_badge(layer, selected_count, unread=unread)
        self.preview_list.setVisible(bool(valid))
        self.preview_empty.setVisible(not valid)
        if not valid:
            if unread and layer:
                self.preview_empty.setText(f"图层 {layer} 刀具表读取失败，请检查后点击「刷新」")
            elif layer:
                self.preview_empty.setText(f"图层 {layer} 没有可补偿的钻孔刀（drill_size>0）")
            else:
                self.preview_empty.setText(self.empty_label.text())
            return
        for tool in valid:
            key = (layer, tool.number)
            editable = self._context.ready and key in self._tool_index.editable_holes
            row_w = _ResizePreviewRow(
                layer, tool, key in self._picked, self._on_toggle_tool, self.preview_list,
                editable=editable, target_um=self._custom_targets.get(key),
                raw_text=self._custom_inputs.get(key), on_target=self._on_target_changed,
                read_only=not self._context.ready,
            )
            row_w.set_reason(self._reason(layer, tool.number))
            row_w.setEnabled(not self._busy and not self._needs_refresh)
            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.preview_list.addItem(item)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append(row_w)

    def _reason(self, layer, number):
        if (layer, number) in self._tool_index.empty:
            return "空刀"
        return self._reasons.get((layer, number), "")

    def _sync_preview_checks(self, layer: str) -> None:
        for row in self._preview_rows:
            row.set_checked((layer, row.tool.number) in self._picked)
            row.set_reason(self._reason(layer, row.tool.number))
