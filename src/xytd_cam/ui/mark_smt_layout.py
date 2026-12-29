"""Mark smt layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from xytd_cam.core.step_naming import primary_step_name, ROLE_SET
from .base_dialog import (
    make_help_badge, make_layer_type_badge, make_scale_spin, repolish, SegmentedControl, StatusBanner,
    ToggleOptionRow,
)
from xytd_cam.contracts import MarkSmtLayerTarget
from .tokens import COLORS, RADII, SPACING

from .mark_smt_diagram import _MarkSmtBlueprintCanvas


_ROLE_FALLBACK_TYPE = {
    "drill": "drill",
    "copper": "signal",
    "solder_mask": "solder_mask",
    "emi": "solder_mask",
    "outline": "rout",
}

_RULE_TOOLTIP = (
    "按板框 Profile 四角排布 SMT 定位孔与 MARK 点（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）；\n"
    "字符标注严格写入 t / b 层，不回退 gtl / gbl；缺失图层自动跳过。"
)


class _MarkSmtLayout:
    def _build_notice_section(self) -> Optional[QWidget]:
        ctx = self._context
        if ctx.error_message:
            return StatusBanner(self, ctx.error_message, level="danger")

        if ctx.warning_message or (ctx.step and not ctx.is_set_step):
            box = QFrame(self)
            box.setProperty("ruleBox", True)
            self._non_set_box = box
            col = QVBoxLayout(box)
            col.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            col.setSpacing(SPACING.xs)

            expected_set = primary_step_name(ROLE_SET)
            msg = ctx.warning_message or f"当前 Step 为 {ctx.step}（非连片 {expected_set}），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
            warn_banner = StatusBanner(box, msg, level="warn")
            self._non_set_banner = warn_banner
            self._non_set_label = warn_banner.label
            col.addWidget(warn_banner)

            self._non_set_guard = ToggleOptionRow(
                f"确认在当前 Step（{ctx.step}）继续添加",
                checked=False,
                tooltip=f"默认仅推荐在连片 Step（{expected_set}）中执行",
                on_change=lambda _c: self._update_action_state(),
                parent=box,
            )
            col.addWidget(self._non_set_guard)
            return box

        return None

    def _build_left_card(self) -> QFrame:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_EDGE_X, _DEFAULT_EDGE_Y

        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        edge_params = QVBoxLayout()
        edge_params.setSpacing(6)
        side_row = QHBoxLayout()
        side_row.setSpacing(6)
        side_lbl = QLabel("工艺边", card)
        side_lbl.setProperty("role", "secondary")
        self.edge_side_combo = SegmentedControl(
            (("左右工艺边", "left_right"), ("上下工艺边", "top_bottom")),
            card,
        )
        if self._initial_edge_side == "top_bottom":
            self.edge_side_combo.setCurrentIndex(1)
        self.edge_side_combo.changed.connect(lambda _v: self._refresh_preview())
        side_row.addWidget(side_lbl)
        side_row.addWidget(self.edge_side_combo, 1)
        edge_params.addLayout(side_row)

        self.edge_x_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_X)
        self.edge_y_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_Y)
        edge_tip = "四角统一按此距边排布（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）"
        for spin in (self.edge_x_spin, self.edge_y_spin):
            spin.setToolTip(edge_tip)
            spin.valueChanged.connect(lambda _v: self._refresh_preview())

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.md)
        grid.setVerticalSpacing(SPACING.xs)
        for col_idx, (text, spin) in enumerate((("距边 X (mm)", self.edge_x_spin), ("距边 Y (mm)", self.edge_y_spin))):
            lbl = QLabel(text, card)
            lbl.setProperty("role", "secondary")
            grid.addWidget(lbl, 0, col_idx)
            grid.addWidget(spin, 1, col_idx)
            grid.setColumnStretch(col_idx, 1)
        edge_params.addLayout(grid)
        layout.addLayout(edge_params)

        self.labels_toggle = ToggleOptionRow(
            "添加 SMT / M 字符标注",
            subtitle="写入 t / b 层，不回退 gtl / gbl",
            checked=True,
            tooltip="写入 t / b 层，不回退 gtl / gbl",
            on_change=lambda _c: self._refresh_preview(),
            parent=card,
        )
        layout.addWidget(self.labels_toggle)

        # 2 列紧凑目标图层芯片矩阵（一屏全览、零滚动条）
        layer_head = QHBoxLayout()
        ltitle = QLabel("目标图层命中", card)
        ltitle.setProperty("role", "sectionTitle")
        self.layer_count_badge = QLabel("", card)
        layer_head.addWidget(ltitle)
        layer_head.addStretch(1)
        layer_head.addWidget(self.layer_count_badge)
        targets = QVBoxLayout()
        targets.setSpacing(6)
        targets.addLayout(layer_head)

        self._chips_host = QWidget(card)
        self._chips_host.setStyleSheet("background: transparent;")
        self._chips_grid = QGridLayout(self._chips_host)
        self._chips_grid.setContentsMargins(0, 0, 0, 0)
        self._chips_grid.setHorizontalSpacing(6)
        self._chips_grid.setVerticalSpacing(6)
        targets.addWidget(self._chips_host)
        layout.addLayout(targets)
        layout.addStretch(1)

        self._rebuild_target_chips()
        return card

    def _rebuild_target_chips(self) -> None:
        while self._chips_grid.count():
            item = self._chips_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._disconnect_theme_signals(widget)
                widget.setParent(None)
                widget.deleteLater()

        matched_cnt = len(self._context.matched_layers)
        total_cnt = len(self._context.targets)
        self.layer_count_badge.setText(f"命中 {matched_cnt} / {total_cnt}")
        repolish(self.layer_count_badge, badge="board" if matched_cnt > 0 else "neutral")

        if not self._context.targets:
            empty = QLabel("未检测到可写入的目标图层", self._chips_host)
            empty.setProperty("role", "muted")
            self._chips_grid.addWidget(empty, 0, 0, 1, 2)
            return

        for idx, target in enumerate(self._context.targets):
            chip = self._build_target_chip(target, self._chips_host)
            self._chips_grid.addWidget(chip, idx // 2, idx % 2)

    def _build_target_chip(self, target: MarkSmtLayerTarget, parent: QWidget) -> QFrame:
        chip = QFrame(parent)
        chip.setProperty("ruleBox", True)
        chip.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        detail = (
            f"{target.layer_name}：SMT {target.smt_symbol}"
            if not target.mark_symbol
            else f"{target.layer_name}：SMT {target.smt_symbol} · M {target.mark_symbol}"
        )
        chip.setToolTip(detail if target.exists else f"{detail}（当前 Step 缺失，自动跳过）")
        if not target.exists:
            chip.setStyleSheet(
                f"background-color: {COLORS.bg_canvas}; border: 1px dashed {COLORS.border_strong};"
                f"border-radius: {RADII.control}px;"
            )

        row = QHBoxLayout(chip)
        row.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
        row.setSpacing(6)

        name_lbl = QLabel(target.layer_name, chip)
        name_lbl.setProperty("role", "mono" if target.exists else "monoSmall")
        row.addWidget(name_lbl, 1)

        if target.exists:
            fallback_type = _ROLE_FALLBACK_TYPE.get(target.role, "")
            type_badge = make_layer_type_badge(fallback_type, chip, layer_name=target.layer_name)
            if type_badge is not None:
                row.addWidget(type_badge)
        else:
            skip = QLabel("跳过", chip)
            skip.setProperty("badge", "planned")
            row.addWidget(skip)
        return chip

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("板框四角空间蓝图", card)
        title.setProperty("role", "sectionTitle")
        self.profile_label = QLabel("", card)
        self.profile_label.setProperty("role", "monoSmall")
        self.preview_badge = QLabel("就绪", card)
        self.preview_badge.setProperty("badge", "board")
        top.addWidget(title)
        top.addWidget(self.profile_label)
        top.addStretch(1)
        top.addWidget(self.preview_badge)
        layout.addLayout(top)
        self._refresh_profile_label()

        self.param_error_banner = StatusBanner(card, "", level="danger")
        self.param_error_label = self.param_error_banner.label
        layout.addWidget(self.param_error_banner)

        # 等比空间蓝图画布（QPainter 自绘）
        self.blueprint_canvas = _MarkSmtBlueprintCanvas(card)
        layout.addWidget(self.blueprint_canvas, 1)

        # 紧凑 2×2 坐标矩阵（零滚动条，精确数值辅助）
        matrix = QGridLayout()
        matrix.setContentsMargins(0, 0, 0, 0)
        matrix.setHorizontalSpacing(SPACING.md)
        matrix.setVerticalSpacing(SPACING.md)
        self._corner_views = []
        for idx in range(4):
            cframe = QFrame(card)
            cframe.setProperty("ruleBox", True)
            cframe.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            clayout = QVBoxLayout(cframe)
            clayout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
            clayout.setSpacing(SPACING.xs)

            head = QHBoxLayout()
            head.setSpacing(SPACING.xs)
            name_lbl = QLabel("", cframe)
            name_lbl.setProperty("role", "sectionTitle")
            tag_lbl = QLabel("", cframe)
            tag_lbl.setProperty("badge", "neutral")
            head.addWidget(name_lbl)
            head.addStretch(1)
            head.addWidget(tag_lbl)
            clayout.addLayout(head)

            smt_lbl = QLabel("", cframe)
            smt_lbl.setProperty("role", "monoSmall")
            mark_lbl = QLabel("", cframe)
            mark_lbl.setProperty("role", "monoSmall")
            clayout.addWidget(smt_lbl)
            clayout.addWidget(mark_lbl)

            matrix.addWidget(cframe, idx // 2, idx % 2)
            self._corner_views.append((name_lbl, tag_lbl, smt_lbl, mark_lbl))
        layout.addLayout(matrix)
        return card
