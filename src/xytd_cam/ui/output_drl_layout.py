"""钻带导出布局、文件名预览和图层行。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor, QPainter
from PyQt5.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, load_step_naming_config, primary_step_name
from xytd_cam.modules.output_drl_format import DRILL_SCALE_DECIMALS, format_drill_scale

from .base_dialog import (
    LayerSelectCard, LayerSelectRow, SegmentedControl, StatusBanner, ToggleOptionRow,
    make_layer_type_badge, make_scale_spin,
)
from .contracts import LayerMeta
from .export_widgets import OutputDirCard
from .tokens import SPACING


class _FilenamePreview(QLabel):
    """每个文件名只占一行，绘制时省略中段，保留原文供悬停查看。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def paintEvent(self, _event) -> None:
        rect = self.contentsRect()
        metrics = self.fontMetrics()
        lines = (metrics.elidedText(line, Qt.ElideMiddle, rect.width()) for line in self.text().splitlines())
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, int(self.alignment()), "\n".join(lines))
        painter.end()


class _DrlLayerRow(LayerSelectRow):
    """导出钻带图层勾选行（含左侧松绿选中/悬停指示条）。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "drlRow")
        self.layer = layer
        row = self.layout()

        if layer.layer_type.lower() == "drill":
            badge = QLabel("钻孔", self)
            badge.setProperty("badge", "board")
            row.addWidget(badge)
        else:
            badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
            if badge is not None:
                row.addWidget(badge)


class _DrlLayout:
    def _on_step_or_option_changed(self, *_args) -> None:
        self.hide_result_banner()

    def _on_machine_edited(self, _text: str) -> None:
        self._machine_touched = True

    def _on_preset_clicked(self) -> None:
        sender = self.sender()
        scale = sender.property("_preset_scale") if sender is not None else None
        if scale is not None:
            self._apply_preset(float(scale[0]), float(scale[1]))

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "导出钻带",
            "Excellon NC · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_selected,
            on_refresh=self._on_refresh,
        )
        # 再次点选当前项也算明确选定。刷新列表时 sync_step_combo 会屏蔽信号。
        self.step_combo.activated.connect(self._on_step_selected)
        root.addWidget(header)

        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_panel(), 5)
        root.addLayout(body, 1)

        root.addWidget(self._build_result_banner())
        footer = self._build_footer("导出钻带", on_ok=self._on_export)
        self.btn_review = QPushButton("钻带复核", self)
        self.btn_review.setAutoDefault(False)
        self.btn_review.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_review.setToolTip("离线查看隔离件和核验依据，不清孔、不导出")
        self.btn_review.clicked.connect(self._open_review)
        footer.insertWidget(1, self.btn_review)
        root.addLayout(footer)

    def _build_left_card(self) -> QFrame:
        naming = load_step_naming_config()
        edit_name = primary_step_name(ROLE_EDIT, naming)
        pnl_name = primary_step_name(ROLE_PNL, naming)
        dedup_tooltip = (
            f"导出前只对已勾选的钻孔层，在单片（{edit_name}）、拼板（{pnl_name}）及当前导出 Step "
            "自动执行删除重孔预处理。\n"
            "该预处理会直接移除重叠钻孔且不可撤销，导出前请确认已保存工单。"
        )
        card = self._layer_card = LayerSelectCard(
            self,
            "钻孔图层",
            (
                ("选主钻", self._select_main_drill),
                ("选本步板层", self._select_drill_layers),
                ("清空", self._clear_selection),
            ),
            enable_search=True,
            empty="未匹配到符合条件的钻孔图层",
            help_text=dedup_tooltip,
            warning=dedup_tooltip,
        )
        self.help_badge = card.help_badge
        self.warn_label = card.warning
        self.count_label = card.count
        self.search_input = card.search
        self._quick_btns = list(card.buttons)
        card.buttons[0].setToolTip("仅选择唯一名为 f01 的板层钻孔，不区分大小写")
        card.buttons[1].setToolTip("替换当前勾选，选择本 Step 的板层钻孔，排除已确认无加工的副钻层")
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.md)

        self.dir_card = OutputDirCard(
            self._context.default_output_dir,
            title="钻带输出目录",
            parent=panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        layout.addWidget(self.dir_card)

        opt_card = QFrame(panel)
        opt_card.setProperty("card", True)
        opt_layout = QVBoxLayout(opt_card)
        opt_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        opt_layout.setSpacing(SPACING.md)

        machine_group = QVBoxLayout()
        machine_group.setSpacing(6)
        opt_layout.addLayout(machine_group)

        title = QLabel("机台与涨缩参数", opt_card)
        title.setProperty("role", "sectionTitle")
        machine_group.addWidget(title)

        m_row = QHBoxLayout()
        m_row.setSpacing(6)
        m_lbl = QLabel("钻孔机台", opt_card)
        m_lbl.setProperty("role", "secondary")
        self.machine_input = QLineEdit(self._context.default_machine or "lt_excellon", opt_card)
        self.machine_input.textEdited.connect(self._on_machine_edited)
        self.machine_input.textChanged.connect(self._on_step_or_option_changed)
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.machine_input, 1)
        machine_group.addLayout(m_row)

        s_row = QHBoxLayout()
        s_row.setSpacing(6)
        scale_step = 10 ** -DRILL_SCALE_DECIMALS
        sx_lbl = QLabel("X 涨缩", opt_card)
        sx_lbl.setProperty("role", "secondary")
        self.x_scale_spin = make_scale_spin(opt_card, decimals=DRILL_SCALE_DECIMALS, step=scale_step)
        self.x_scale_spin.valueChanged.connect(self._on_param_changed)
        sy_lbl = QLabel("Y 涨缩", opt_card)
        sy_lbl.setProperty("role", "secondary")
        self.y_scale_spin = make_scale_spin(opt_card, decimals=DRILL_SCALE_DECIMALS, step=scale_step)
        self.y_scale_spin.valueChanged.connect(self._on_param_changed)
        s_row.addWidget(sx_lbl)
        s_row.addWidget(self.x_scale_spin, 1)
        s_row.addWidget(sy_lbl)
        s_row.addWidget(self.y_scale_spin, 1)
        machine_group.addLayout(s_row)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(6)
        presets = (
            ("原大 1.0000", 1.0, 1.0, "原大"),
            ("常用 X+1 / Y+3", 1.0001, 1.0003, "400 mm 以内"),
            ("X+1 / Y+4", 1.0001, 1.0004, "400–500 mm"),
            ("X+2 / Y+5", 1.0002, 1.0005, "500 mm 以上"),
        )
        for index, (label, sx, sy, hint) in enumerate(presets):
            btn = QPushButton(label, opt_card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setToolTip(f"{hint} · X {format_drill_scale(sx)} / Y {format_drill_scale(sy)}")
            btn.setProperty("_preset_scale", (sx, sy))
            btn.clicked.connect(self._on_preset_clicked)
            self._preset_btns.append(btn)
            preset_grid.addWidget(btn, index // 2, index % 2)
        self._quick_btns.extend(self._preset_btns)
        machine_group.addLayout(preset_grid)

        orientation_group = QVBoxLayout()
        orientation_group.setSpacing(6)
        opt_layout.addLayout(orientation_group)

        ang_row = QHBoxLayout()
        ang_row.setSpacing(6)
        ang_lbl = QLabel("旋转角度", opt_card)
        ang_lbl.setProperty("role", "secondary")
        self.angle_combo = SegmentedControl(
            (("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)),
            opt_card,
        )
        self.angle_combo.changed.connect(self._on_step_or_option_changed)
        ang_row.addWidget(ang_lbl)
        ang_row.addWidget(self.angle_combo, 1)
        orientation_group.addLayout(ang_row)

        self.opt_mirror = ToggleOptionRow(
            "镜像输出钻带",
            checked=False,
            on_change=self._on_step_or_option_changed,
            parent=opt_card,
        )
        orientation_group.addWidget(self.opt_mirror)

        prev_box = QFrame(opt_card)
        prev_box.setProperty("ruleBox", True)
        p_layout = QVBoxLayout(prev_box)
        p_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        p_layout.setSpacing(SPACING.xs)
        p_head = QLabel("输出文件名预览", prev_box)
        p_head.setProperty("role", "secondary")
        self.preview_label = _FilenamePreview(prev_box)
        self.preview_label.setProperty("role", "monoSmall")
        self._refresh_preview_style(has_selection=False)
        p_layout.addWidget(p_head)
        p_layout.addWidget(self.preview_label)
        opt_layout.addWidget(prev_box)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel
