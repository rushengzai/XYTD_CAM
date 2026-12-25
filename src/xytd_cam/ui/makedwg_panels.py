"""Makedwg panels."""

from __future__ import annotations

from dataclasses import replace
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget
from xytd_cam.core.makedwg_frame import save_makedwg_frame_config
from xytd_cam.core.makedwg_layout import protected_drawing_layers
from xytd_cam.core.makedwg_rules import resolve_units
from .makedwg_rules_dialog import LayerRulesDialog
from .base_dialog import (
    LayerSelectCard, repolish, SegmentedControl, StatusBanner, ToggleOptionRow, _ElidedStatusLabel,
)
from .export_widgets import OutputDirCard
from .tokens import COLORS, MOTION, SPACING
from .window_utils import CollapsibleReveal, make_vector_icon

from .makedwg_controls import MakeDwgFrameDialog


class _MakedwgPanels:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        output_name = self._output_label(self._context.step.lower())
        header, self.step_combo = self._build_header_card(
            self._title_text(),
            f"输出 {output_name}",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
            stacked_context=True,
        )
        self.btn_restart = QPushButton("重新开始", header)
        self.btn_restart.setProperty("variant", "pin")
        self.btn_restart.setAutoDefault(False)
        self.btn_restart.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_restart.setToolTip("放弃此料号和 STEP 的进度，保留 Genesis 中的图层")
        self.btn_restart.clicked.connect(self._restart)
        heading = header.layout().itemAt(0).layout()
        if heading is not None:
            refresh_idx = heading.indexOf(self.btn_refresh) if self.btn_refresh is not None else heading.count()
            heading.insertWidget(max(0, refresh_idx), self.btn_restart, 0, Qt.AlignVCenter)
        if self.btn_refresh is not None:
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        root.addWidget(header)
        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)
        root.addWidget(self._build_layers_card(), 1)
        self.config_card = self._build_config_card()
        root.addWidget(self.config_card)
        root.addWidget(self._build_export_panel())
        root.addWidget(self._build_result_banner())
        footer = self._build_footer(
            f"生成{self._drawing_label()}",
            cancel_text="关闭",
            on_ok=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.btn_export_dwg = QPushButton("导出为 DWG", self)
        self.btn_export_dwg.setProperty("variant", "primary")
        self.btn_export_dwg.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_export_dwg.setVisible(False)
        self.btn_export_dwg.setEnabled(False)
        self.btn_export_dwg.clicked.connect(self._on_export_dwg)
        footer.addWidget(self.btn_export_dwg)
        root.addLayout(footer)

    def _frame_summary_text(self) -> str:
        if not self._frame_config.enabled:
            return f"已关闭 · 仅按紧凑网格输出 1:1 {self._drawing_label()}"
        return f"绘图：{self._frame_config.drawer} · 版本：{self._frame_config.revision}"

    def _build_config_card_extra(self, card: QFrame, layout: QVBoxLayout) -> None:
        """子类覆写钩子：在统一出图配置卡顶部追加模式专属控件（如贴片图 BOM 切换）。"""
        return

    def _build_config_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.sm)

        self.outline_control = None
        if self._frame_variant() == "dwg":
            outline_row = QHBoxLayout()
            outline_row.setContentsMargins(0, 0, 0, 0)
            outline_row.setSpacing(SPACING.sm)
            outline_lbl = QLabel("外形来源", card)
            outline_lbl.setProperty("role", "secondary")
            outline_tip = "PROFILE：优先实时板框，无 PROFILE 时自动回退 GKO；GKO：使用 gko 层副本并统一改为 r10。"
            outline_lbl.setToolTip(outline_tip)
            self.outline_control = SegmentedControl((("PROFILE", "profile"), ("GKO", "gko")), card)
            self.outline_control.setToolTip(outline_tip)
            self.outline_control.changed.connect(self._on_outline_source_changed)
            outline_row.addWidget(outline_lbl, 0, Qt.AlignVCenter)
            outline_row.addStretch(1)
            outline_row.addWidget(self.outline_control, 0, Qt.AlignVCenter)
            layout.addLayout(outline_row)

        self._build_config_card_extra(card, layout)

        layout_row = QHBoxLayout()
        layout_row.setContentsMargins(0, 0, 0, 0)
        layout_row.setSpacing(SPACING.sm)
        self.layout_summary = QLabel(card)
        self.layout_summary.setProperty("role", "secondary")
        self.layout_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout_row.addWidget(self.layout_summary, 1)
        if self._rules is not None:
            self.btn_rules = QPushButton("图层规则设置", card)
            self.btn_rules.setAutoDefault(False)
            self.btn_rules.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_rules.clicked.connect(self._open_rules)
            layout_row.addWidget(self.btn_rules)
        self.btn_preview = QPushButton("排版与预览", card)
        self.btn_preview.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_preview.setAutoDefault(False)
        self.btn_preview.clicked.connect(self._on_preview_layout)
        layout_row.addWidget(self.btn_preview)
        layout.addLayout(layout_row)

        frame_row = QHBoxLayout()
        frame_row.setContentsMargins(0, 0, 0, 0)
        frame_row.setSpacing(SPACING.sm)
        self.frame_toggle = ToggleOptionRow(
            "添加标准图框",
            subtitle=self._frame_summary_text(),
            checked=self._frame_config.enabled,
            tooltip="生成时在 Genesis 中显示独立参考框，导出 DXF 时合成原生粗线图框与实心宋体文字（打印清晰、可编辑）；产品号与日期自动填充。",
            on_change=self._on_frame_toggled,
            parent=card,
        )
        frame_row.addWidget(self.frame_toggle, 1)

        self.btn_frame_settings = QPushButton("图框设置", card)
        self.btn_frame_settings.setProperty("variant", "ghost")
        self.btn_frame_settings.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_frame_settings.setToolTip("修改绘图/审核/QAE/批准姓名、版本与更改说明")
        self.btn_frame_settings.setIconSize(QSize(14, 14))
        self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        self.btn_frame_settings.clicked.connect(self._on_open_frame_settings)
        frame_row.addWidget(self.btn_frame_settings, 0, Qt.AlignVCenter)
        layout.addLayout(frame_row)
        return card

    def _refresh_frame_summary(self) -> None:
        if getattr(self.frame_toggle, "_sub", None) is not None:
            self.frame_toggle._sub.setText(self._frame_summary_text())

    def _on_outline_source_changed(self, source: str) -> None:
        if self._busy or self._blocked or source == self._options.outline_source:
            return
        self._options = replace(self._options, outline_source=source)
        self._clear_validation()
        self._update_layout_summary()
        self._update_export_hint()
        self._save_progress()

    def _on_frame_toggled(self, checked: bool) -> None:
        self._frame_config = replace(self._frame_config, enabled=bool(checked))
        self._refresh_frame_summary()
        try:
            self._frame_config = save_makedwg_frame_config(self._frame_config, preserve_ratio=True)
        except OSError:
            pass

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _open_rules(self):
        if self._busy or self._blocked:
            return
        outputs = {name.casefold() for name in protected_drawing_layers(self._context.step)}
        dialog = LayerRulesDialog(self, self._rules, [l for l in self._layers if l.name.casefold() not in outputs])
        if dialog.show_modal():
            self._rules = dialog.rules
            self._rule_error = ""
            self._clear_validation()
            self._rebuild_layer_list()
            self._update_export_hint()
            self._save_progress()
            self._set_status("已保存图层规则，当前任务的临时修改优先")
        dialog.deleteLater()

    def _on_open_frame_settings(self) -> None:
        if self._busy:
            return
        dlg = MakeDwgFrameDialog(
            self, job=self._context.job, config=self._frame_config, title_suffix=self._drawing_label(),
        )
        if dlg.show_modal() and dlg.saved_config is not None:
            self._frame_config = dlg.saved_config
            self.frame_toggle.set_checked(self._frame_config.enabled)
            self._refresh_frame_summary()
            self._set_status(
                f"已保存图框设置：绘图 {self._frame_config.drawer} · 版本 {self._frame_config.revision}"
            )

    def _build_export_panel(self) -> CollapsibleReveal:
        """生成单体图后通过 CollapsibleReveal 平滑展开的导出区，不挤跳列表。"""
        self.export_panel = QWidget(self)
        self.export_panel.setVisible(False)
        layout = QVBoxLayout(self.export_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(2, 0, 2, 0)
        meta_row.setSpacing(SPACING.sm)
        meta_lbl = QLabel("已生成目标层", self.export_panel)
        meta_lbl.setProperty("role", "secondary")
        self.export_layer_badge = QLabel("", self.export_panel)
        self.export_layer_badge.setProperty("badge", "brand")
        self.export_hint = _ElidedStatusLabel(parent=self.export_panel)
        self.export_hint.setProperty("role", "muted")
        meta_row.addWidget(meta_lbl, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_layer_badge, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_hint, 1, Qt.AlignVCenter)
        self.export_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addLayout(meta_row)

        self.dir_card = OutputDirCard(
            "",
            title=self._export_dir_title(),
            parent=self.export_panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self._on_dir_changed,
        )
        layout.addWidget(self.dir_card)
        self._export_reveal = CollapsibleReveal(
            self.export_panel,
            self,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        self._export_reveal.setStyleSheet("")
        self._export_reveal.setAutoFillBackground(False)
        return self._export_reveal

    def _build_layers_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "选择输出图层",
            self._layer_card_actions(),
            enable_search=self._enable_layer_search(),
            empty=self._layer_empty_text(),
        )
        self.count_label = card.count
        self.search_input = card.search
        self.layer_list = card.layers
        return card

    def _rebuild_layer_list(self) -> None:
        if self._rules is not None:
            self._resolved_sides = {n: u.side for u in resolve_units(self._layers, self._rules, self._overrides)
                                    for n in u.members}
        self._row_widgets = self._layer_card.populate(
            self._visible_layers(),
            self._make_layer_row,
        )
        self._update_count_state()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._row_widgets.values():
            row.update()
        if hasattr(self, "btn_frame_settings"):
            self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        if hasattr(self, "count_label"):
            repolish(self.count_label)
        if hasattr(self, "export_layer_badge"):
            repolish(self.export_layer_badge)
        if self.btn_ok is not None:
            repolish(self.btn_ok)
        if hasattr(self, "btn_export_dwg"):
            repolish(self.btn_export_dwg)
        if getattr(self, "outline_control", None) is not None:
            self.outline_control.update()
        if hasattr(self, "dir_card") and self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()
