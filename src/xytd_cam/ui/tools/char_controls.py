"""Char controls."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from PyQt5.QtCore import QPoint, QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QKeySequence, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QShortcut, QSizePolicy,
    QVBoxLayout, QWidget,
)
from xytd_cam.contracts import CharSelectionInfo
from ..widgets.base_dialog import repolish
from ..widgets.dialog_layout import _HeaderCard
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import COLORS, FONTS, RADII, SPACING
from ..widgets.window_utils import apply_win10_window_chrome, bring_to_front

_SAVED_BAR_POS: Dict[str, QPoint] = {}

_GLYPH_A = (".XXX.", "X...X", "XXXXX", "X...X", "X...X")
_GLYPH_1 = (".X.", "XX.", ".X.", ".X.", "XXX")

_TIPS = (
    "1. 请在 Genesis 当前工作层每次只框选一组文字（支持原文字、已打散线/圆点及 surface 实体）",
    "2. 默认「自动」识别横排、旋转竖排、正立竖排与任意斜角，整组统一等比缩放",
    "3. 字符高度与间距均按油墨外轮廓（表面到表面）计算，连续框选期间实时跟随活动工作层",
)


def _mm_spin(parent: QWidget, default: float, maximum: float = 50.0, *, minimum: float = 0.01) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(minimum, maximum)
    spin.setSingleStep(0.01)
    spin.setValue(max(minimum, min(maximum, default)))
    spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return spin


def _lock_check(parent: QWidget) -> QPushButton:
    btn = QPushButton("锁定参数", parent)
    btn.setCheckable(True)
    btn.setAutoDefault(False)
    btn.setCursor(QCursor(Qt.PointingHandCursor))
    btn.setProperty("variant", "choice")
    btn.setProperty("active", "false")
    btn.setToolTip("勾选后框选新字符不覆盖输入框数值，仍显示当前实测值供核对")
    btn.toggled.connect(lambda checked: repolish(btn, active="true" if checked else "false"))
    return btn


class _MeasuredStrip(QLabel):
    """同一行优先保留实测数据，完整说明可悬停查看。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("charEditMeasuredStrip")
        self.setProperty("role", "monoSmall")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setTextFormat(Qt.PlainText)
        self.set_selection(None, False)

    def set_selection(self, info: Optional[CharSelectionInfo], locked: bool) -> None:
        warn = info is not None and info.status in ("multi_group", "unsupported")
        if self.property("ruleBox") != (not warn):
            repolish(self, ruleBox=not warn, badge="warn" if warn else "")
            pad = 0 if warn else SPACING.sm
            self.setContentsMargins(pad, SPACING.xs if pad else 0, pad, SPACING.xs if pad else 0)
        prefix = "已锁定 · " if locked else ""
        self._compact_text = ""
        if not info or info.status == "empty":
            text = prefix + "未选中字符 · 请在 Genesis 框选一组文字"
        elif info.status == "multi_group":
            text = f"检测到 {info.group_count} 组分散字符，请改为单组框选"
        elif info.status != "ok":
            text = info.message or "当前选区无法测量"
        else:
            def mm(value: Optional[float]) -> str:
                return "—" if value is None else f"{value:.3f}"

            values = f"高 {mm(info.height)} / D {mm(info.dot_diameter)} / 距 {mm(info.spacing)}"
            title = "已锁定目标值" if locked else f"已选 {info.char_count} 字 · {info.orientation_label}"
            text = f"{title} · 实测 {values}"
            short_title = "已锁定" if locked else f"{info.char_count}字 {info.orientation_label}"
            short_values = f"高{mm(info.height)} D{mm(info.dot_diameter)} 距{mm(info.spacing)}"
            self._compact_text = f"{short_title} · 实测 {short_values}"
            if info.message:
                text += " · " + info.message
        self._full_text = text
        self.setToolTip(text)
        self._fit_text()

    def _fit_text(self) -> None:
        width = self.contentsRect().width()
        metrics = self.fontMetrics()
        text = self._full_text
        if self._compact_text and metrics.horizontalAdvance(text) > width:
            text = self._compact_text
        self.setText(metrics.elidedText(text, Qt.ElideRight, width))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_text()


def evaluate_dot_matrix_risk(height: float, dot_diameter: float, spacing: float) -> Tuple[str, str, str]:
    """评估圆点字参数防粘连风险，返回 (level, headline, detail)。"""
    h, d, s = max(float(height), 1e-6), max(float(dot_diameter), 0.0), max(float(spacing), 0.0)
    sym = f"r{int(round(d * 1000))}"
    if d >= h:
        return ("danger", "D 码 ≥ 字高，无法成型", f"{sym} · 需小于字高 {h:.3f}mm")
    ratio, pitch = d / h, (h - d) / 4.0
    dot_thick = ratio > 0.22
    gap_tight = s < max(0.04, d * 0.35)
    if dot_thick and gap_tight:
        return ("warn", "D 码偏粗且字距过窄，易粘连", f"D/H {ratio * 100:.0f}% · 净空 {s:.3f}mm")
    if dot_thick:
        return ("warn", "D 码偏粗，易糊字粘连", f"{sym} · D/H {ratio * 100:.0f}% · 点距 {pitch:.3f}mm")
    if gap_tight:
        return ("warn", "字距过窄，相邻字易粘连", f"{sym} · 净空 {s:.3f}mm")
    return ("ok", f"点阵清晰 · {sym}", f"D/H {ratio * 100:.0f}% · 净空 {s:.3f}mm")


class _DotMatrixPreview(QWidget):
    """52px 实时圆点阵「A1」防粘连预览条：按比例绘制圆点并随风险与主题实时切换色阶。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._height, self._dot, self._spacing = 0.8, 0.12, 0.1
        self.risk_level, self.risk_headline, self.risk_detail = "ok", "", ""
        self.setObjectName("charEditDotPreview")
        self.setFixedHeight(52)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.set_params(self._height, self._dot, self._spacing)
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _on_theme_changed(self, _theme: str) -> None:
        try:
            self.update()
        except RuntimeError:
            pass

    def set_params(self, height: float, dot_diameter: float, spacing: float) -> None:
        self._height, self._dot, self._spacing = max(0.01, float(height)), max(0.001, float(dot_diameter)), max(0.0, float(spacing))
        self.risk_level, self.risk_headline, self.risk_detail = evaluate_dot_matrix_risk(self._height, self._dot, self._spacing)
        self.setToolTip(f"{self.risk_headline}\n{self.risk_detail}")
        self.update()

    def _palette_tokens(self) -> Tuple[str, str, str, str, str]:
        if self.risk_level == "danger":
            fg = COLORS.status_danger_fg
            return (COLORS.status_danger_bg, COLORS.status_danger_border, fg, fg, fg)
        if self.risk_level == "warn":
            fg = COLORS.status_warn_fg
            return (COLORS.status_warn_bg, COLORS.status_warn_border, fg, fg, fg)
        return (COLORS.bg_subtle, COLORS.rule_border, COLORS.brand_fg, COLORS.text_primary, COLORS.text_secondary)

    def paintEvent(self, _event) -> None:
        w, h = float(self.width()), float(self.height())
        if w <= 2.0 or h <= 2.0:
            return
        bg_hex, border_hex, dot_hex, title_hex, sub_hex = self._palette_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor(border_hex), 1.0))
        painter.setBrush(QColor(bg_hex))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), float(RADII.control), float(RADII.control))

        # 左侧模拟点阵「A1」画布区
        canvas_w = min(104.0, max(76.0, w * 0.30))
        pad_x, pad_y = 8.0, 7.0
        box_w, box_h = max(24.0, canvas_w - pad_x * 2.0), max(16.0, h - pad_y * 2.0)
        sep_color = QColor(border_hex)
        sep_color.setAlpha(180)
        painter.setPen(QPen(sep_color, 1.0))
        painter.drawLine(int(canvas_w), 8, int(canvas_w), int(h) - 8)

        ch_h, d, sp = self._height, self._dot, self._spacing
        pitch = max(0.0, ch_h - d) / 4.0
        w_a, w_1 = 4.0 * pitch + d, 2.0 * pitch + d
        total_w, total_h = max(0.01, w_a + sp + w_1), max(0.01, max(ch_h, d))
        scale = min((box_h - 4.0) / total_h, (box_w - 4.0) / total_w)
        ox = pad_x + (box_w - total_w * scale) * 0.5
        oy = pad_y + (box_h - ch_h * scale) * 0.5

        guide_color = QColor(border_hex if self.risk_level != "ok" else COLORS.border_strong)
        guide_color.setAlpha(150)
        painter.setPen(QPen(guide_color, 1.0, Qt.DotLine))
        painter.drawLine(int(pad_x), int(round(oy)), int(canvas_w - pad_x), int(round(oy)))
        painter.drawLine(int(pad_x), int(round(oy + ch_h * scale)), int(canvas_w - pad_x), int(round(oy + ch_h * scale)))

        radius = max(1.0, min(box_h * 0.45, d * scale * 0.5))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(dot_hex))
        for glyph, x_offset in ((_GLYPH_A, 0.0), (_GLYPH_1, w_a + sp)):
            for r_idx, row in enumerate(glyph):
                cy = oy + (d * 0.5 + r_idx * pitch) * scale
                for c_idx, ch in enumerate(row):
                    if ch == "X":
                        cx = ox + (x_offset + d * 0.5 + c_idx * pitch) * scale
                        painter.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0))

        # 右侧精炼状态文案
        text_x, text_w = int(canvas_w) + 10, max(20, int(w) - int(canvas_w) - 20)
        title_font = QFont(FONTS.ui)
        title_font.setPixelSize(FONTS.small_size)
        title_font.setWeight(QFont.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(title_hex))
        painter.drawText(QRectF(text_x, 7.0, text_w, 19.0), Qt.AlignLeft | Qt.AlignVCenter,
                         QFontMetrics(title_font).elidedText(self.risk_headline, Qt.ElideRight, text_w))
        sub_font = QFont(FONTS.mono)
        sub_font.setPixelSize(11)
        painter.setFont(sub_font)
        painter.setPen(QColor(sub_hex))
        painter.drawText(QRectF(text_x, 26.0, text_w, 18.0), Qt.AlignLeft | Qt.AlignVCenter,
                         QFontMetrics(sub_font).elidedText(self.risk_detail, Qt.ElideRight, text_w))
        painter.end()


class _SelectionBar(QWidget):
    """方案 B 精密 HUD 悬浮连续框选栏：多屏自适应、位置记忆、键盘直跑、可选预设快切与实时换肤。"""

    def __init__(
        self,
        summary: str,
        work_layer: str = "",
        parent: Optional[QWidget] = None,
        on_closed: Optional[Callable[[], None]] = None,
        *,
        title: str = "连续框选 · 转圆点字",
        hint: str = "请在 Genesis 图形上框选一组文字，选好后按 Space 或点「执行修正」。",
        execute_text: str = "执行修正",
        busy_text: str = "修正中…",
        done_prefix: str = "已修正",
        done_unit: str = "组",
        idle_tip: str = "可继续框选下一组文字",
        object_name: str = "charEditSelectionBar",
        window_title: str = "转圆点字 · 框选栏",
        quick_presets: Sequence[Tuple[str, Any]] = (),
        preset_label: str = "",
        active_preset: Any = None,
        on_preset_selected: Optional[Callable[[Any], None]] = None,
        char_edit: bool = False,
    ) -> None:
        super().__init__(parent)
        self._on_closed = on_closed
        self._char_edit = char_edit
        self._closing_silently = False
        self._placed_once = False
        self._user_moved = False
        self._execute_text = execute_text
        self._busy_text = busy_text
        self._done_prefix = done_prefix
        self._done_unit = done_unit
        self._idle_tip = idle_tip
        self._preset_buttons: List[Tuple[Any, QPushButton]] = []
        self._on_preset_selected = on_preset_selected
        self.setWindowTitle(window_title)
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)
        self.setObjectName(object_name)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(0)

        self._card = _HeaderCard(self)
        root = QVBoxLayout(self._card)
        root.setContentsMargins(SPACING.md, SPACING.sm if char_edit else 9, SPACING.md, SPACING.sm)
        root.setSpacing(SPACING.sm if char_edit else 6)

        self._build_description(root, title, work_layer, hint, summary)
        self._build_presets(root, quick_presets, preset_label, active_preset)

        self.status_label = QLabel(self._format_done_text(0), self._card)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("charEditSelectionStatus")
        root.addWidget(self.status_label)

        self._build_actions(root, execute_text)
        outer.addWidget(self._card)
        if char_edit:
            # 字体回退时数字可能宽于 Consolas，优先保证三位小数及微调箭头完整。
            self.ensurePolished()
            self.setFixedWidth(max(392, self.minimumSizeHint().width()))
            self.execute_button.setDefault(False)
            self.setFocusPolicy(Qt.StrongFocus)
            self.setFocus()
        else:
            self.setMinimumWidth(348)

        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._trigger_execute_shortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._trigger_execute_shortcut)
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self._trigger_space_shortcut)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._trigger_cancel_shortcut)

        get_theme_manager().subscribe(self, "_on_theme_signal")
        self.refresh_theme()

    def _build_description(self, root, title, work_layer, hint, summary) -> None:
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACING.sm if self._char_edit else 6)
        title_lbl = QLabel(title, self._card)
        title_lbl.setProperty("role", "sectionTitle")
        head.addWidget(title_lbl)
        head.addStretch(1)
        self.layer_badge = QLabel(f"层: {work_layer or '实时读取'}", self._card)
        self.layer_badge.setProperty("badge", "brand")
        self.layer_badge.setObjectName("charEditSelectionLayer")
        head.addWidget(self.layer_badge)
        root.addLayout(head)

        self.summary_label = QLabel(summary, self._card)
        self.summary_label.setProperty("role", "monoSmall")
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("charEditSelectionSummary")
        if self._char_edit:
            self.summary_label.hide()
            self.layer_badge.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            self.layer_badge.setMinimumWidth(0)
            self.lock_check = _lock_check(self._card)
            head.addWidget(self.lock_check)
            self._build_inputs(root)
            return

        hint_lbl = QLabel(hint, self._card)
        hint_lbl.setProperty("role", "muted")
        hint_lbl.setWordWrap(True)
        root.addWidget(hint_lbl)
        root.addWidget(self.summary_label)

    def _build_inputs(self, root: QVBoxLayout) -> None:
        self.measured_strip = _MeasuredStrip(self._card)
        root.addWidget(self.measured_strip)
        self.height_spin = _mm_spin(self._card, 0.8, minimum=0.05)
        self.dot_spin = _mm_spin(self._card, 0.12, maximum=5.0)
        self.spacing_spin = _mm_spin(self._card, 0.1, minimum=0.0)
        fields = QGridLayout()
        fields.setSpacing(SPACING.xs)
        for column, (label, spin) in enumerate((
            ("字高 (mm)", self.height_spin),
            ("D 码 (mm)", self.dot_spin),
            ("间距 (mm)", self.spacing_spin),
        )):
            key = QLabel(label, self._card)
            key.setProperty("role", "secondary")
            key.setBuddy(spin)
            fields.addWidget(key, 0, column)
            fields.addWidget(spin, 1, column)
            fields.setColumnStretch(column, 1)
        root.addLayout(fields)

    def _build_presets(self, root, quick_presets, preset_label, active_preset) -> None:
        if quick_presets and self._on_preset_selected is not None:
            preset_row = QHBoxLayout()
            preset_row.setContentsMargins(0, 0, 0, 0)
            preset_row.setSpacing(SPACING.xs)
            if preset_label:
                p_lbl = QLabel(preset_label, self._card)
                p_lbl.setProperty("role", "secondary")
                preset_row.addWidget(p_lbl)
            for label, val in quick_presets:
                p_btn = QPushButton(label, self._card)
                p_btn.setProperty("variant", "choice")
                p_btn.setCursor(QCursor(Qt.PointingHandCursor))
                p_btn.setAutoDefault(False)
                p_btn.clicked.connect(lambda _c=False, v=val: self._trigger_preset(v))
                preset_row.addWidget(p_btn)
                self._preset_buttons.append((val, p_btn))
            preset_row.addStretch(1)
            root.addLayout(preset_row)
            self.set_active_preset(active_preset)

    def _build_actions(self, root, execute_text) -> None:
        row = QHBoxLayout()
        spacing = SPACING.xs if self._char_edit else 6
        row.setContentsMargins(0, spacing, 0, 0)
        row.setSpacing(spacing)
        kbd_tip = QLabel("Ctrl+Enter 执行" if self._char_edit else "Space 执行 · Esc 退出", self._card)
        if self._char_edit:
            kbd_tip.setToolTip("编辑数字时按 Ctrl+Enter 执行，Esc 结束输入。其他区域可按 Space 执行，Esc 退出。")
        kbd_tip.setProperty("badge", "kbd")
        row.addWidget(kbd_tip, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.cancel_button = QPushButton("完成退出", self._card)
        self.cancel_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setObjectName("charEditSelectCancel")
        row.addWidget(self.cancel_button)
        self.execute_button = QPushButton(execute_text, self._card)
        self.execute_button.setProperty("variant", "primary")
        self.execute_button.setDefault(True)
        self.execute_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.execute_button.setObjectName("charEditSelectExecute")
        row.addWidget(self.execute_button)
        root.addLayout(row)

    def _trigger_preset(self, value: Any) -> None:
        self.set_active_preset(value)
        if self._on_preset_selected is not None:
            self._on_preset_selected(value)

    def set_active_preset(self, value: Any) -> None:
        for preset_val, btn in self._preset_buttons:
            matched = (
                abs(float(preset_val) - float(value)) < 1e-6
                if isinstance(preset_val, (int, float)) and isinstance(value, (int, float))
                else preset_val == value
            )
            repolish(btn, active="true" if matched else "false")

    def _trigger_execute_shortcut(self) -> None:
        if self.execute_button.isEnabled():
            self.execute_button.click()

    def _editing_number(self) -> bool:
        return self._char_edit and isinstance(self.focusWidget(), (QDoubleSpinBox, QLineEdit))

    def _trigger_space_shortcut(self) -> None:
        if not self._editing_number():
            self._trigger_execute_shortcut()

    def _trigger_cancel_shortcut(self) -> None:
        if self._editing_number():
            self.setFocus()
            return
        if self.cancel_button.isEnabled():
            self.cancel_button.click()

    def _on_theme_signal(self, _theme: str) -> None:
        self.refresh_theme()

    def _format_done_text(self, count: int, message: str = "") -> str:
        head = f"{self._done_prefix} {count} {self._done_unit}"
        return f"{head} · {message or self._idle_tip}"

    def set_summary(self, summary: str) -> None:
        self.summary_label.setText(summary)

    def set_work_layer(self, work_layer: str) -> None:
        self.layer_badge.setText(f"层: {work_layer or '实时读取'}")

    def set_busy(self, busy: bool) -> None:
        if self._char_edit:
            for widget in (self.height_spin, self.dot_spin, self.spacing_spin, self.lock_check):
                widget.setEnabled(not busy)
        self.execute_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        for _val, btn in self._preset_buttons:
            btn.setEnabled(not busy)
        self.execute_button.setText(self._busy_text if busy else self._execute_text)
        QApplication.processEvents()

    def set_done_count(self, count: int, message: str = "", *, is_error: bool = False) -> None:
        text = self._format_done_text(count, message)
        self.status_label.setText(text)
        self.status_label.setToolTip(message or text)
        self.status_label.setProperty("role", "secondary" if not is_error else "muted")
        self.status_label.setProperty("badge", "danger" if is_error else "")
        repolish(self.status_label)

    def refresh_theme(self) -> None:
        apply_win10_window_chrome(self)
        repolish(self)
        repolish(self._card)
        self._card.update()
        repolish(self.layer_badge)
        if self._char_edit:
            repolish(self.lock_check)
        repolish(self.status_label)
        self.update()

    def place_top_right(self, margin: int = 16) -> None:
        """优先恢复用户上次拖拽位置，否则定位至当前光标/活动屏幕可用区域右上角。"""
        saved = _SAVED_BAR_POS.get(self.objectName())
        self.adjustSize()
        if saved is not None:
            screen = QApplication.screenAt(saved)
            if screen is not None:
                geo = screen.availableGeometry()
                x = max(geo.left(), min(geo.right() - self.width(), saved.x()))
                y = max(geo.top(), min(geo.bottom() - self.height(), saved.y()))
                self.move(x, y)
                self._placed_once = True
                return
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.right() - self.width() - margin
        y = geo.top() + margin
        self.move(max(geo.left(), x), max(geo.top(), y))
        self._placed_once = True

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._placed_once and self.isVisible():
            self._user_moved = True
            _SAVED_BAR_POS[self.objectName()] = QPoint(self.pos())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_theme()
        if not self._placed_once:
            self.place_top_right()

    def closeEvent(self, event) -> None:
        if not self._closing_silently and self._on_closed is not None:
            self._on_closed()
        super().closeEvent(event)


class _SelectionBarMixin:
    """复用右上角悬浮连续框选栏的打开、关闭、唤回与主题联动生命周期。"""

    _selection_bar: Optional[_SelectionBar] = None
    _done_count: int = 0

    def _selection_exit_summary(self, count: int) -> str:
        return f"框选完成，共处理 {count} 组" if count else "已退出框选，未执行操作"

    @staticmethod
    def _format_selection_error(raw: str) -> str:
        first_line = (raw or "执行失败").splitlines()[0]
        return first_line if len(first_line) <= 36 else first_line[:35] + "…"

    def _open_selection_bar(
        self,
        summary: str,
        *,
        work_layer: str = "",
        on_execute: Callable[[], None],
        on_cancel: Callable[[], None],
        status_message: str = "",
        char_edit: bool = False,
        **bar_kwargs,
    ) -> _SelectionBar:
        self._close_selection_bar()
        self._done_count = 0
        bar = _SelectionBar(
            summary,
            work_layer=work_layer,
            parent=None,
            on_closed=self._on_selection_bar_closed,
            char_edit=char_edit,
            **bar_kwargs,
        )
        bar.set_done_count(self._done_count)
        bar.execute_button.clicked.connect(on_execute)
        bar.cancel_button.clicked.connect(on_cancel)
        self._selection_bar = bar
        bar.show()
        bring_to_front(bar, keep_on_top=True)
        self.hide()
        if status_message:
            self._set_status(status_message)
        return bar

    def _close_selection_bar(self) -> None:
        bar = getattr(self, "_selection_bar", None)
        if bar is None:
            return
        self._selection_bar = None
        try:
            bar._closing_silently = True
            bar.hide()
            bar.deleteLater()
        except RuntimeError:
            pass

    def _restore_from_selection(self, message: str = "") -> None:
        self._close_selection_bar()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=False)
        if message:
            self._set_status(message)

    def _on_selection_bar_closed(self) -> None:
        if self._selection_bar is None or getattr(self, "_closed", False):
            return
        self._selection_bar = None
        self._restore_from_selection(self._selection_exit_summary(self._done_count))

    def _refresh_selection_bar_theme(self) -> None:
        if self._selection_bar is not None:
            self._selection_bar.refresh_theme()
