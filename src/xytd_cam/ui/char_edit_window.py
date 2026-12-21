"""字符编辑前端窗体：紧凑参数设置 + 右上角置顶悬浮连续框选栏。"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, SegmentedControl, StatusBanner, repolish
from .contracts import CharEditContext, CharEditRequest, CharEditResult
from .tokens import SPACING, module_version
from .window_utils import apply_win10_window_chrome, bring_to_front, ensure_qt_app

__all__ = ["CharEditWindow"]

_TIPS = (
    "1. 请先在 Genesis 当前工作层框选一组文字再执行",
    "2. 连续框选期间切换工作层时，后端将实时按活动工作层处理",
)


def _mm_spin(parent: QWidget, default: float, maximum: float = 50.0) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(0.0, maximum)
    spin.setSingleStep(0.01)
    spin.setValue(default)
    spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return spin


class _SelectionBar(QWidget):
    """右上角置顶悬浮连续框选栏：纯 UI 组件，完整支持浅/深双主题。"""

    def __init__(
        self,
        summary: str,
        work_layer: str = "",
        parent: Optional[QWidget] = None,
        on_closed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_closed = on_closed
        self._closing_silently = False
        self.setWindowTitle("字符编辑 · 框选栏")
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)
        self.setObjectName("charEditSelectionBar")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(0)

        self._card = QFrame(self)
        self._card.setProperty("card", True)
        root = QVBoxLayout(self._card)
        root.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        root.setSpacing(SPACING.xs)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACING.sm)
        title = QLabel("连续框选 · 字符编辑", self._card)
        title.setProperty("role", "sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.layer_badge = QLabel(f"层: {work_layer or '实时读取'}", self._card)
        self.layer_badge.setProperty("badge", "brand")
        self.layer_badge.setObjectName("charEditSelectionLayer")
        head.addWidget(self.layer_badge)
        root.addLayout(head)

        hint = QLabel("请在 Genesis 图形上框选一组文字，选好后点「执行修正」。", self._card)
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.summary_label = QLabel(summary, self._card)
        self.summary_label.setProperty("role", "monoSmall")
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("charEditSelectionSummary")
        root.addWidget(self.summary_label)

        self.status_label = QLabel("已修正 0 组 · 可继续框选下一组文字", self._card)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("charEditSelectionStatus")
        root.addWidget(self.status_label)

        row = QHBoxLayout()
        row.setContentsMargins(0, SPACING.xs, 0, 0)
        row.setSpacing(SPACING.sm)
        row.addStretch(1)
        self.cancel_button = QPushButton("完成退出", self._card)
        self.cancel_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.cancel_button.setObjectName("charEditSelectCancel")
        row.addWidget(self.cancel_button)
        self.execute_button = QPushButton("执行修正", self._card)
        self.execute_button.setProperty("variant", "primary")
        self.execute_button.setDefault(True)
        self.execute_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.execute_button.setObjectName("charEditSelectExecute")
        row.addWidget(self.execute_button)
        root.addLayout(row)

        outer.addWidget(self._card)
        self.setMinimumWidth(330)
        self.refresh_theme()

    def set_summary(self, summary: str) -> None:
        self.summary_label.setText(summary)

    def set_work_layer(self, work_layer: str) -> None:
        self.layer_badge.setText(f"层: {work_layer or '实时读取'}")

    def set_busy(self, busy: bool) -> None:
        self.execute_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        self.execute_button.setText("修正中…" if busy else "执行修正")
        QApplication.processEvents()

    def set_done_count(self, count: int, message: str = "", *, is_error: bool = False) -> None:
        if message:
            text = f"已修正 {count} 组 · {message}"
        else:
            text = f"已修正 {count} 组 · 可继续框选下一组文字"
        self.status_label.setText(text)
        self.status_label.setToolTip(message or text)
        self.status_label.setProperty("role", "secondary" if not is_error else "muted")
        self.status_label.setProperty("badge", "danger" if is_error else "")
        repolish(self.status_label)

    def refresh_theme(self) -> None:
        apply_win10_window_chrome(self)
        repolish(self)
        repolish(self._card)
        repolish(self.layer_badge)
        repolish(self.status_label)
        self.update()

    def place_top_right(self, margin: int = 16) -> None:
        """固定到主屏幕可用区域右上角，避免遮挡 Genesis 图形中央。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.right() - self.width() - margin
        y = geo.top() + margin
        self.move(max(geo.left(), x), max(geo.top(), y))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_theme()
        self.place_top_right()

    def closeEvent(self, event) -> None:
        if not self._closing_silently and self._on_closed is not None:
            self._on_closed()
        super().closeEvent(event)


class CharEditWindow(BaseToolDialog):
    """字符编辑主窗体：参数配置 + 单次确定 / 右上角悬浮连续框选模式。"""

    def __init__(
        self,
        service: Any,
        context: Optional[CharEditContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved = context if context is not None else service.load_context()
        super().__init__("字符编辑", parent, version=module_version("char_edit"))
        self._service = service
        self._context: CharEditContext = resolved
        self._selection_bar: Optional[_SelectionBar] = None
        self._done_count = 0
        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(420, 340, min_w=360, min_h=280, auto_height=True)

    def _param_row(self, parent: QWidget, label: str, widget: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.sm)
        key = QLabel(label, parent)
        key.setProperty("role", "secondary")
        key.setMinimumWidth(72)
        row.addWidget(key)
        row.addWidget(widget, 1)
        return row

    def _subtitle_text(self, context: Optional[CharEditContext] = None) -> str:
        ctx = self._context if context is None else context
        work = (ctx.work_layer or "").strip() or "实时读取"
        return f"当前层 {work} · 已选 {ctx.selected_count} 项"

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        header, self.step_combo = self._build_header_card(
            "字符编辑",
            self._subtitle_text(),
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        self._header_subtitle_label.setWordWrap(True)
        self._header_subtitle_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if self._header_job_badge is not None:
            self._header_job_badge.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        if self.step_combo is not None:
            self.step_combo.setMinimumWidth(72)
        root.addWidget(header)

        # 参数设置卡片
        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        card_layout.setSpacing(SPACING.sm)

        title = QLabel("参数设置", card)
        title.setProperty("role", "sectionTitle")
        card_layout.addWidget(title)

        self.height_spin = _mm_spin(card, CharEditRequest.height)
        self.dot_spin = _mm_spin(card, CharEditRequest.dot_diameter, maximum=5.0)
        self.spacing_spin = _mm_spin(card, CharEditRequest.spacing)
        card_layout.addLayout(self._param_row(card, "字符高度(mm)", self.height_spin))
        card_layout.addLayout(self._param_row(card, "字符D码(mm)", self.dot_spin))
        card_layout.addLayout(self._param_row(card, "字符间距(mm)", self.spacing_spin))

        self.direction_control = SegmentedControl(
            (("X 横向", "X"), ("Y 纵向", "Y")),
            parent=card,
        )
        card_layout.addLayout(self._param_row(card, "字符方向", self.direction_control))

        # 卡片内子提示块使用 ruleBox（同心内圆角，不卡片套卡片）
        tip_box = QFrame(card)
        tip_box.setProperty("ruleBox", True)
        tip_layout = QVBoxLayout(tip_box)
        tip_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        tip_layout.setSpacing(SPACING.xs)
        for tip in _TIPS:
            note = QLabel(tip, tip_box)
            note.setProperty("role", "muted")
            note.setWordWrap(True)
            tip_layout.addWidget(note)
        card_layout.addWidget(tip_box)

        root.addWidget(card)

        self.feedback_banner = StatusBanner(self, "", "info")
        root.addWidget(self.feedback_banner)

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)

        footer = self._build_footer(
            "确定",
            cancel_text="退出",
            on_ok=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.btn_select = QPushButton("框选", self)
        self.btn_select.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_select.setObjectName("charEditSelect")
        self.btn_select.clicked.connect(self._on_select)
        footer.insertWidget(1, self.btn_select)

        self.btn_about = QPushButton("关于", self)
        self.btn_about.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_about.setObjectName("charEditAbout")
        self.btn_about.clicked.connect(self._on_about)
        footer.insertWidget(2, self.btn_about)
        root.addLayout(footer)

        for spin in (self.height_spin, self.dot_spin, self.spacing_spin):
            spin.valueChanged.connect(self._clear_banners)
        self.direction_control.changed.connect(lambda _v: self._clear_banners())

    def current_direction(self) -> str:
        return str(self.direction_control.currentData() or "X").upper()

    def _clear_banners(self, *_args) -> None:
        self.hide_result_banner()
        self.feedback_banner.set_banner("info", "")

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy,
            self.step_combo,
            getattr(self, "btn_refresh", None),
            self.height_spin,
            self.dot_spin,
            self.spacing_spin,
            self.direction_control,
            self.btn_select,
            self.btn_about,
            self.btn_cancel,
            self.btn_ok,
        )
        if self.btn_ok is not None:
            self.btn_ok.setText("处理中…" if busy else "确定")
        self._set_status(text or ("正在编辑字符…" if busy else ""))
        QApplication.processEvents()

    def _params_summary(self) -> str:
        return (
            f"高度 {self.height_spin.value():.3f} mm · D码 {self.dot_spin.value():.3f} mm"
            f" · 间距 {self.spacing_spin.value():.3f} mm · 方向 {self.current_direction()}"
        )

    def _sync_work_layer_display(self, work_layer: str) -> None:
        cleaned = (work_layer or "").strip()
        if cleaned and cleaned != self._context.work_layer:
            self._context = CharEditContext(
                job=self._context.job,
                step=self._context.step,
                layers=self._context.layers,
                steps=self._context.steps,
                work_layer=cleaned,
                selected_count=self._context.selected_count,
            )
            self._header_subtitle_label.setText(self._subtitle_text())
        if self._selection_bar is not None:
            self._selection_bar.set_work_layer(self._context.work_layer)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self.current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        self._clear_banners()

        def _loaded(context: CharEditContext) -> None:
            self._header_subtitle_label.setText(self._subtitle_text(context))
            self._set_status(f"已刷新：{context.job}/{context.step} · 层 {context.work_layer or '未设定'}")

        self.reload_step_context(step, "正在刷新工单与选区状态…", _loaded)

    def _on_select(self) -> None:
        """点「框选」：主窗体让位隐藏，弹出右上角置顶悬浮连续框选栏。"""
        if self._busy:
            return
        self._close_selection_bar()
        self._done_count = 0
        bar = _SelectionBar(
            self._params_summary(),
            work_layer=self._context.work_layer,
            parent=None,
            on_closed=self._on_selection_bar_closed,
        )
        bar.set_done_count(self._done_count)
        bar.execute_button.clicked.connect(self._on_selection_execute)
        bar.cancel_button.clicked.connect(self._on_selection_cancel)
        self._selection_bar = bar
        bar.show()
        bring_to_front(bar, keep_on_top=True)
        self.hide()
        self._set_status("已让位到 Genesis，请在图形上框选文字")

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

    def _restore_from_selection(self) -> None:
        self._close_selection_bar()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=False)

    def _on_selection_bar_closed(self) -> None:
        if self._selection_bar is None or self._closed:
            return
        self._selection_bar = None
        count = self._done_count
        self.showNormal()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=False)
        self._set_status(f"框选完成，共修正 {count} 组" if count else "已退出框选，未执行修正")

    def _on_selection_execute(self) -> None:
        """悬浮栏「执行修正」：连续框选模式，执行后不唤回主窗体。"""
        if self._busy:
            return
        bar = self._selection_bar
        if bar is None:
            return
        bar.set_summary(self._params_summary())
        bar.set_busy(True)
        self._run_char_edit(on_done=self._on_batch_done)

    def _on_batch_done(self, result: Optional[CharEditResult], error_text: str) -> None:
        bar = self._selection_bar
        if bar is None:
            return
        bar.set_busy(False)
        if result is not None and result.work_layer:
            self._sync_work_layer_display(result.work_layer)
        if result is not None and result.ok:
            self._done_count += 1
            layer_tip = f"层 {result.work_layer} · {result.processed_chars} 字"
            bar.set_done_count(self._done_count, f"{layer_tip}，可继续框选", is_error=False)
        else:
            raw = (result.message if result is not None else error_text) or "执行失败"
            first_line = raw.splitlines()[0]
            short = first_line if len(first_line) <= 36 else first_line[:35] + "…"
            bar.set_done_count(self._done_count, f"上组失败：{short}", is_error=True)
        bring_to_front(bar, keep_on_top=True)

    def _on_selection_cancel(self) -> None:
        """悬浮栏「完成退出」：唤回主窗体并汇总已修正组数，不额外下发请求。"""
        if self._busy:
            return
        count = self._done_count
        self._restore_from_selection()
        summary = f"框选完成，共修正 {count} 组" if count else "已退出框选，未执行修正"
        self._set_status(summary)
        if count > 0:
            self.show_result_banner(summary, "")

    def closeEvent(self, event) -> None:
        self._close_selection_bar()
        super().closeEvent(event)

    def on_theme_changed(self, _theme: str) -> None:
        self.direction_control._sync_styles()
        self.direction_control.update()
        self.feedback_banner.refresh()
        if self._selection_bar is not None:
            self._selection_bar.refresh_theme()

    def _run_char_edit(
        self,
        *,
        on_done: Optional[Callable[[Optional[CharEditResult], str], None]] = None,
    ) -> None:
        if self._busy:
            return
        step = self.current_step()
        req = CharEditRequest(
            job=self._context.job,
            step=step,
            work_layer=self._context.work_layer,
            height=self.height_spin.value(),
            dot_diameter=self.dot_spin.value(),
            spacing=self.spacing_spin.value(),
            direction=self.current_direction(),
            selected_count=self._context.selected_count,
        )
        self._clear_banners()
        self._set_busy(True, "正在编辑字符…")

        def _on_ok(result: CharEditResult) -> None:
            if result.work_layer:
                self._sync_work_layer_display(result.work_layer)
            raw_msg = (result.message or "").strip()
            first_line = raw_msg.splitlines()[0] if raw_msg else ("字符编辑完成" if result.ok else "字符编辑失败")
            self._set_busy(False, first_line)
            self.status_label.setToolTip(raw_msg or first_line)
            if result.ok:
                self.show_result_banner(raw_msg or "字符编辑完成", "")
            elif on_done is None:
                self.feedback_banner.set_banner("danger", raw_msg or "字符编辑失败。")
            if on_done is not None:
                on_done(result, "")

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            first_line = detail.splitlines()[0]
            self._set_busy(False, f"执行失败：{first_line}")
            self.status_label.setToolTip(detail)
            if on_done is not None:
                on_done(None, detail)
            else:
                self.feedback_banner.set_banner("danger", detail)

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_confirm(self) -> None:
        """主窗体「确定」：按当前参数执行单次字符编辑。"""
        self._run_char_edit()

    def _on_about(self) -> None:
        self.hide_result_banner()
        self.feedback_banner.set_banner(
            "info",
            f"字符编辑 {module_version('char_edit')} · 将当前活动工作层选中文字打散为圆点阵列，"
            "按高度 / D码 / 间距 / 方向逐字符精确缩放与重排。",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewCharEditService

        app = QApplication.instance() or QApplication(sys.argv)
        window = CharEditWindow(_PreviewCharEditService())
        window.show()
        sys.exit(app.exec_())
