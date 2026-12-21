"""Origin layout."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout
from .base_dialog import LayerSelectCard, make_help_badge, ToggleOptionRow
from .origin_diagram import OriginDiagram
from .tokens import SPACING


_TITLES = {
    "prepare_origin": ("一键整理", "执行整理"),
    "zero_point": ("图形归零", "执行归零"),
    "tidy_outline": ("整理外形", "执行整理"),
    "build_profile": ("建立 Profile", "建立 Profile"),
    "construct_pads": ("焊盘转 PAD", "写回焊盘"),
    "delete_plus_layers": ("删除+++层", "删除"),
    "copy_edit": ("创建单片", "创建单片"),
}
_STAGES = ("tidy_outline", "zero_point", "build_profile")
_OUTLINES = {}


def _label(text, role="secondary", badge=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setProperty("badge" if badge else "role", badge or role)
    return label


def _button(text, handler):
    button = QPushButton(text)
    button.setProperty("variant", "pill")
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(handler)
    return button


def _card(parent):
    frame = QFrame(parent)
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*([SPACING.md] * 4))
    layout.setSpacing(SPACING.sm)
    return frame, layout


def _heading(text, help_text, warn=False):
    top = QHBoxLayout()
    top.setSpacing(SPACING.sm)
    top.addWidget(_label(text, "sectionTitle"))
    top.addWidget(make_help_badge(help_text))
    top.addStretch()
    if warn:
        top.addWidget(_label("不可撤销", badge="warn"))
    return top


class _OriginLayout:
    def _build_geometry(self, row):
        card, layout = _card(self.body)
        row.addWidget(card, 6)
        hint = "按真实坐标等比显示，尺寸为叠加范围。实线为外形，虚线为已有 Profile。"
        if self.action in ("prepare_origin", "zero_point"):
            hint += "\n归零时，十字标记外框最低处的最左点。该点左侧的图形归零后 X 为负值。"
        heading = _heading("轮廓预览", hint)
        layout.addLayout(heading)
        legend = QHBoxLayout()
        legend.addWidget(_label("━ 外形", badge="brand"))
        self.old_legend = _label("┄ 原 Profile", badge="warn")
        legend.addWidget(self.old_legend)
        legend.addStretch()
        layout.addLayout(legend)
        self.diagram = OriginDiagram(card)
        layout.addWidget(self.diagram, 1)
        self.offset = _label("", "mono")
        self.offset.setWordWrap(True)
        layout.addWidget(self.offset)

        controls, layout = _card(self.body)
        row.addWidget(controls, 5)
        help_text = "默认使用 GKO，可指定其他图层。同一料号、Step 共享选择。"
        if self.action in ("prepare_origin", "zero_point", "build_profile"):
            help_text += "\n有多个外框时，请在该层选中一个完整的独立闭合外框。"
        layout.addLayout(_heading("外形图层", help_text, True))
        self.outline_combo = QComboBox()
        self.outline_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.outline_combo.currentTextChanged.connect(self._outline_changed)
        layout.addWidget(self.outline_combo)
        if self.action == "prepare_origin":
            for stage in _STAGES:
                toggle = ToggleOptionRow(_TITLES[stage][0], checked=True, on_change=self._changed)
                self._stages[stage] = toggle
                layout.addWidget(toggle)
        else:
            text = {
                "zero_point": "以闭合外框最底边的左端点归零，同步移动全部图层和已有 Profile，允许负 X。",
                "tidy_outline": "外形线宽统一为 r1，检查缺口、孤立线及交叉。",
                "build_profile": "只取外围闭合轮廓，保留内部镂空图形。",
            }[self.action]
            description = _label(text)
            description.setWordWrap(True)
            layout.addWidget(description)
        layout.addStretch()
        self._build_issues(layout)

    def _build_layers(self, row):
        delete = self.action == "delete_plus_layers"
        self.layer_card = LayerSelectCard(
            self.body, "待删除图层" if delete else "线路图层",
            (("全选", lambda: self._select(True)), ("清空", lambda: self._select(False))),
            enable_search=True, empty="没有匹配图层",
            help_text=("仅列出以恰好三个加号结尾的图层。删除将影响整个料号。"
                       if delete else "默认选择顶层和底层，可勾选内层。筛选不改变已选范围。"),
            warning="删除影响整个料号。" if delete else "写回会修改所选图层。",
        )
        row.addWidget(self.layer_card, 6)
        if delete:
            self.layer_card.insert_hint(_label("删除范围 · 整个料号"))
        else:
            info, layout = _card(self.body)
            row.addWidget(info, 5)
            layout.addLayout(_heading("铜面对比", "铜面比较容差 0.03 mil，差异为零时可写回。"))
            self.diff = _label("等待检查", badge="count")
            layout.addWidget(self.diff, 0, Qt.AlignLeft)
            instruction = _label("先检查转换结果，再决定是否写回。")
            instruction.setWordWrap(True)
            layout.addWidget(instruction)
            layout.addStretch()
            self._build_issues(layout)

    def _build_copy(self, row):
        card, layout = _card(self.body)
        row.addWidget(card)
        layout.addLayout(_heading("复制方向", "按当前单片命名习惯创建并打开，已有单片禁止覆盖。"))
        flow = QHBoxLayout()
        self.source, self.destination = _label("", badge="count"), _label("", badge="brand")
        for title, label in (("源 Step", self.source), ("目标单片", self.destination)):
            if label is self.destination:
                flow.addWidget(_label("→", "pageTitle"))
            column = QVBoxLayout()
            column.setSpacing(SPACING.sm)
            column.addWidget(_label(title), 0, Qt.AlignHCenter)
            label.setAlignment(Qt.AlignCenter)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setMinimumHeight(36)
            column.addWidget(label)
            flow.addLayout(column, 1)
        layout.addLayout(flow)

    def _build_issues(self, layout):
        self.issue = _label("")
        self.issue.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.issue)
        bar = QHBoxLayout()
        bar.setSpacing(SPACING.sm)
        self.previous = _button("上一处", lambda: self._locate(-1))
        self.position = _button("定位", lambda: self._locate(0))
        self.next = _button("下一处", lambda: self._locate(1))
        for item in (self.previous, self.position, self.next):
            bar.addWidget(item)
        layout.addLayout(bar)
