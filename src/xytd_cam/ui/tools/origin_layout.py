"""Origin layout."""

from __future__ import annotations

from PyQt5.QtCore import QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QStyle, QStyleOption, QVBoxLayout, QWidget,
)

from ..widgets.base_dialog import (
    LayerSelectCard, ToggleOptionRow, _ElidedStatusLabel,
    make_help_badge, render_vector_pixmap, repolish,
)
from .origin_diagram import OriginDiagram
from ..theme.tokens import COLORS, RADII, SPACING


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
    layout.setSpacing(6)
    return frame, layout


def _heading(text, help_text, warn=False):
    top = QHBoxLayout()
    top.setSpacing(6)
    top.addWidget(_label(text, "sectionTitle"))
    top.addWidget(make_help_badge(help_text))
    top.addStretch()
    if warn:
        top.addWidget(_label("不可撤销", badge="warn"))
    return top


class _ElidedBadgeLabel(_ElidedStatusLabel):
    """兼容 QSS 徽章底色/圆角且随布局自适应省略的标签。"""

    def __init__(self, text="", parent=None, *, badge="brand", elide_mode=Qt.ElideMiddle, min_width=48):
        super().__init__(text, parent, elide_mode=elide_mode)
        self._min_width = min_width
        self.setTextFormat(Qt.PlainText)
        self.setProperty("badge", badge)

    def minimumSizeHint(self):
        hint = super().sizeHint()
        return QSize(min(self._min_width, hint.width()), hint.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        opt = QStyleOption()
        opt.initFrom(self)
        self.style().drawPrimitive(QStyle.PE_Widget, opt, painter, self)
        raw = self.text()
        if raw:
            rect = self.contentsRect()
            elided = QFontMetrics(self.font()).elidedText(raw, self._elide_mode, max(0, rect.width()))
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(rect, int(self.alignment()) | Qt.AlignVCenter | Qt.TextSingleLine, elided)
        painter.end()


class _LegendSwatch(QWidget):
    """矢量线型样本（实线/虚线），替代字符画图例。"""

    def __init__(self, tone, dashed=False, parent=None):
        super().__init__(parent)
        self._tone = tone
        self._dashed = dashed
        self.setFixedSize(16, 10)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = COLORS.status_warn_fg if self._tone == "warn" else COLORS.brand_fg
        pen = QPen(QColor(color), 2.0, Qt.DashLine if self._dashed else Qt.SolidLine, Qt.RoundCap)
        painter.setPen(pen)
        y = self.height() / 2.0
        painter.drawLine(QPointF(1.0, y), QPointF(self.width() - 1.0, y))


class _LegendChip(QFrame):
    """轮廓预览图例胶囊（矢量线型 + 语义文字，自动响应双主题）。"""

    def __init__(self, text, tone="brand", dashed=False, parent=None):
        super().__init__(parent)
        self._tone = tone
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 9, 3)
        row.setSpacing(6)
        self._swatch = _LegendSwatch(tone, dashed=dashed, parent=self)
        self._text = _label(text, role="secondary")
        row.addWidget(self._swatch, 0, Qt.AlignVCenter)
        row.addWidget(self._text, 0, Qt.AlignVCenter)
        self.refresh_theme()

    def refresh_theme(self):
        fg = COLORS.status_warn_fg if self._tone == "warn" else COLORS.brand_fg
        self._text.setStyleSheet(f"color: {fg}; font-weight: 600; background: transparent;")  # qss-exempt: 色块文字动态前景色
        self._swatch.update()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bg = COLORS.status_warn_bg if self._tone == "warn" else COLORS.bg_selected
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(self.rect(), RADII.badge, RADII.badge)


class _FlowArrow(QWidget):
    """矢量右箭头，替代字符箭头。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 28)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(COLORS.brand_fg), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        cy = self.height() / 2.0
        painter.drawLine(QPointF(4.0, cy), QPointF(22.0, cy))
        head = QPainterPath()
        head.moveTo(16.5, cy - 5.0)
        head.lineTo(22.5, cy)
        head.lineTo(16.5, cy + 5.0)
        painter.drawPath(head)


class _StageStepCard(ToggleOptionRow):
    """一键整理 1-2-3 编号步骤卡，自带编号徽章与执行状态徽章。"""

    def __init__(self, index, title, *, checked=True, on_change=None, parent=None):
        super().__init__(title, checked=checked, on_change=on_change, parent=parent)
        self._index = index
        self._state = "pending"

        self.step_badge = QLabel(str(index), self)
        self.step_badge.setAlignment(Qt.AlignCenter)
        self.step_badge.setProperty("badge", "neutral")

        self.state_badge = _label("待执行", badge="neutral")
        self.state_badge.setAlignment(Qt.AlignCenter)

        row = self.layout()
        row.insertWidget(0, self.step_badge, 0, Qt.AlignVCenter)
        row.insertWidget(2, self.state_badge, 0, Qt.AlignVCenter)

    def set_stage_state(self, state, *, resuming=False):
        self._state = state
        if state == "done":
            self.step_badge.setText("")
            self.step_badge.setPixmap(render_vector_pixmap("check", 12, COLORS.status_success_fg, stroke_width=2.0))
            repolish(self.step_badge, badge="board")
            self.state_badge.setText("已完成")
            repolish(self.state_badge, badge="board")
        elif state == "current":
            self.step_badge.clear()
            self.step_badge.setText(str(self._index))
            repolish(self.step_badge, badge="brand")
            self.state_badge.setText("下一步" if resuming else "待执行")
            repolish(self.state_badge, badge="brand")
        elif state == "skipped":
            self.step_badge.clear()
            self.step_badge.setText(str(self._index))
            repolish(self.step_badge, badge="count")
            self.state_badge.setText("已跳过")
            repolish(self.state_badge, badge="count")
        else:
            self.step_badge.clear()
            self.step_badge.setText(str(self._index))
            repolish(self.step_badge, badge="neutral")
            self.state_badge.setText("待执行")
            repolish(self.state_badge, badge="neutral")

    def _on_theme_changed(self, theme):
        super()._on_theme_changed(theme)
        if self._state == "done":
            self.step_badge.setPixmap(render_vector_pixmap("check", 12, COLORS.status_success_fg, stroke_width=2.0))


class _OriginLayout:
    def _build_geometry(self, row):
        card, layout = _card(self.body)
        row.addWidget(card, 6)
        hint = "按真实坐标等比显示，尺寸为叠加范围。实线为外形，虚线为已有 Profile。"
        if self.action in ("prepare_origin", "zero_point"):
            hint += "\n归零时，靶心准星标记外框最低处的最左点。该点左侧的图形归零后 X 为负值。"
        heading = _heading("轮廓预览", hint)
        layout.addLayout(heading)
        legend = QHBoxLayout()
        legend.setSpacing(6)
        self._outline_legend = _LegendChip("外形", tone="brand", dashed=False, parent=card)
        self.old_legend = _LegendChip("原 Profile", tone="warn", dashed=True, parent=card)
        legend.addWidget(self._outline_legend)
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
            layout.addSpacing(SPACING.md - layout.spacing())
            step_bar = QHBoxLayout()
            step_bar.setSpacing(6)
            step_bar.addWidget(_label("执行步骤", "secondary"))
            step_bar.addStretch()
            self.stage_progress = _label("待执行 0/3", badge="count")
            step_bar.addWidget(self.stage_progress)
            layout.addLayout(step_bar)
            for idx, stage in enumerate(_STAGES, 1):
                toggle = _StageStepCard(idx, _TITLES[stage][0], checked=True, on_change=self._changed, parent=controls)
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
            help_text=("仅列出以恰好三个加号结尾的图层。删除作用范围为整个料号，不可撤销；支持按住 Shift 区间连选。"
                       if delete else "默认选择顶层和底层，可勾选内层；支持按住 Shift 区间连选。筛选不改变已选范围。"),
            warning="删除作用范围为整个料号，不可撤销。" if delete else "写回会修改所选图层。",
        )
        if delete and self.layer_card.warning is not None:
            repolish(self.layer_card.warning, badge="danger")
        row.addWidget(self.layer_card, 6)
        if not delete:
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
        flow.setSpacing(SPACING.md)
        self.source = _ElidedBadgeLabel("", card, badge="count", elide_mode=Qt.ElideMiddle)
        self.destination = _ElidedBadgeLabel("", card, badge="brand", elide_mode=Qt.ElideMiddle)
        self._flow_arrow = _FlowArrow(card)
        for title, label in (("源 Step", self.source), ("目标单片", self.destination)):
            if label is self.destination:
                flow.addWidget(self._flow_arrow, 0, Qt.AlignBottom)
            column = QVBoxLayout()
            column.setSpacing(SPACING.xs)
            column.addWidget(_label(title), 0, Qt.AlignHCenter)
            label.setAlignment(Qt.AlignCenter)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setMinimumHeight(36)
            column.addWidget(label)
            flow.addLayout(column, 1)
        layout.addLayout(flow)

    def _build_issues(self, layout):
        self.issue = _ElidedStatusLabel("", self.body, elide_mode=Qt.ElideRight)
        self.issue.setTextFormat(Qt.PlainText)
        self.issue.setProperty("role", "secondary")
        self.issue.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.issue)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.previous = _button("上一处", lambda: self._locate(-1))
        self.position = _button("定位", lambda: self._locate(0))
        self.next = _button("下一处", lambda: self._locate(1))
        for item in (self.previous, self.position, self.next):
            bar.addWidget(item)
        layout.addLayout(bar)

    def _upgrade_header_job_badge(self, header):
        old_badge = self._header_job_badge
        elided_badge = _ElidedBadgeLabel(old_badge.text(), header, badge="brand", elide_mode=Qt.ElideMiddle)
        elided_badge.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        elided_badge.setAlignment(Qt.AlignCenter)
        header.layout().replaceWidget(old_badge, elided_badge)
        old_badge.deleteLater()
        self._header_job_badge = elided_badge

    def _sync_stage_cards(self):
        if not self._stages:
            return
        selected = [stage for stage, toggle in self._stages.items() if stage in self._completed or toggle.is_checked()]
        done_count = sum(1 for stage in selected if stage in self._completed)
        next_stage = next((stage for stage in selected if stage not in self._completed), None)
        resuming = bool(self._resuming or self._completed)
        for stage, toggle in self._stages.items():
            done = stage in self._completed
            toggle.set_enabled(not done)
            toggle.set_checked(done or toggle.is_checked())
            toggle.setToolTip("已完成" if done else "")
            if done:
                toggle.set_stage_state("done", resuming=resuming)
            elif stage == next_stage:
                toggle.set_stage_state("current", resuming=resuming)
            elif toggle.is_checked():
                toggle.set_stage_state("pending", resuming=resuming)
            else:
                toggle.set_stage_state("skipped", resuming=resuming)
        if self.stage_progress is not None:
            total = len(selected)
            if total and done_count == total:
                self.stage_progress.setText(f"已完成 {done_count}/{total}")
                repolish(self.stage_progress, badge="board")
            elif done_count > 0:
                self.stage_progress.setText(f"进度 {done_count}/{total}")
                repolish(self.stage_progress, badge="countActive")
            else:
                self.stage_progress.setText(f"共 {total} 步")
                repolish(self.stage_progress, badge="count")

    def _sync_diff_badge(self, result):
        if result and result.ok and result.added_pads:
            self.diff.setText(f"新增 {result.added_pads} 个 PAD · 差异 {result.count} 处")
            repolish(self.diff, badge="danger" if result.count else "countActive")
        elif result and result.ok and not result.count:
            self.diff.setText("无新增 PAD")
            repolish(self.diff, badge="neutral")
        elif result and result.count:
            self.diff.setText(f"差异 {result.count} 处")
            repolish(self.diff, badge="danger")
        else:
            self.diff.setText("等待检查")
            repolish(self.diff, badge="count")

    def on_theme_changed(self, _theme):
        if self.diagram:
            self.diagram.update()
        for widget in (self._outline_legend, getattr(self, "old_legend", None)):
            if widget is not None:
                widget.refresh_theme()
        if self._flow_arrow is not None:
            self._flow_arrow.update()
