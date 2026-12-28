"""全模块复用 UI 基座：统一自适应弹窗、顶栏/底栏、结果横幅、勾选行与层类型徽章。"""

from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QShortcut, QVBoxLayout, QWidget,
)

from xytd_cam.core.logging_utils import resolve_log_dir
from .diagnostic_actions import dialog_report, export_feedback, setup_notice
from .export_widgets import open_in_explorer
from .liquid_theme import get_theme_manager, is_reduced_motion_enabled
from .tokens import APP_VERSION, BRAND_NAME, COLORS, FONTS, RADII, SPACING
from .icon_paint import make_vector_icon, render_vector_pixmap
from .window_effects import install_smooth_scroll, repolish
from .window_presentation import apply_win10_window_chrome, bring_to_front, load_logo_pixmap
from .choice_controls import AnimatedSwitch, SegmentedControl, ToggleOptionRow
from .dialog_layout import _DialogLayout, _HeaderCard, _ElidedStatusLabel
from .dialog_prompts import ConfirmDialog, InlineConfirmBar, StatusBanner, show_confirm_dialog
from .dialog_tasks import _AsyncTaskBridge, _DialogTasks, tool_progress, progress_key
from .layer_controls import (
    LAYER_NAME_BADGES, LAYER_TYPE_BADGES, _EMI_LAYER_NAMES, _SOLDER_MASK_LAYER_NAMES,
    _BOTTOM_LAYER_NAMES, is_solder_mask_layer, is_bottom_layer, make_checkbox_badge, _HelpBadge,
    make_help_badge, style_checkbox_badge, make_layer_type_badge, make_scale_spin, LayerSelectCard,
    LayerSelectRow,
)


class CopyButton(QPushButton):
    """统一剪贴板复制按钮：点击后锁宽切柔和成功色阶显示「已复制 ✓」，1.5 秒后复位零位移。"""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(title, parent)
        self._default_title = title
        self._saved_min_width: Optional[int] = None
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._reset_timer = QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.timeout.connect(self._restore)

    def copy(self, text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        if self._saved_min_width is None:
            self._saved_min_width = self.minimumWidth()
            cur_w = max(self.width(), self.sizeHint().width())
            if cur_w > 0:
                self.setMinimumWidth(cur_w)
        self.setText("已复制 ✓")
        repolish(self, copied="true")
        self._reset_timer.start(1500)

    def _restore(self) -> None:
        self.setText(self._default_title)
        repolish(self, copied="false")
        if self._saved_min_width is not None:
            self.setMinimumWidth(self._saved_min_width)
            self._saved_min_width = None


class _ErrorDialog(QDialog):
    """统一报错弹窗：点「复制报错」「打开日志目录」不关窗，便于产线对照排障。"""

    def __init__(self, parent: Optional[QWidget], title: str, message: str, report=None, *,
                 level: str = "", action: Optional[Tuple[str, Callable[[QDialog], None]]] = None) -> None:
        super().__init__(parent)
        self.report = report
        self._warning = level == "warn"
        self._title_text = title
        self._message_text = message
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setProperty("canvas", True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        card = QFrame(self)
        card.setProperty("card", True)
        card_row = QHBoxLayout(card)
        card_row.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_row.setSpacing(SPACING.md)

        self._icon_lbl = QLabel(card)
        self._icon_lbl.setFixedSize(32, 32)
        self._icon_lbl.setAlignment(Qt.AlignCenter)
        card_row.addWidget(self._icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        self._head_lbl = QLabel(title, card)
        self._head_lbl.setProperty("role", "sectionTitle")
        if level:
            msg_lbl = QPlainTextEdit(message, card)
            msg_lbl.setReadOnly(True)
            msg_lbl.setAccessibleName(title)
            install_smooth_scroll(msg_lbl, step_px=msg_lbl.fontMetrics().height())
        else:
            msg_lbl = QLabel(message, card)
            msg_lbl.setTextFormat(Qt.PlainText)
            msg_lbl.setWordWrap(True)
            msg_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            msg_lbl.setStyleSheet("background: transparent;")
        msg_col.addWidget(self._head_lbl)
        msg_col.addWidget(msg_lbl)
        card_row.addLayout(msg_col, 1)
        root.addWidget(card)
        self._refresh_theme_styles()
        get_theme_manager().subscribe(self, "_on_theme_changed")
        self.note = QLabel(self)
        setup_notice(self.note, report)
        root.addWidget(self.note)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACING.sm)
        self.btn_copy = CopyButton("复制报错", self)
        self.btn_log = QPushButton("打开日志目录", self)
        self.btn_close = QPushButton("关闭", self)
        self.btn_close.setProperty("variant", "primary")
        self.btn_close.setDefault(True)
        self.btn_export = QPushButton("导出诊断包", self)
        self.btn_export.setVisible(bool(report))
        self.btn_export.clicked.connect(self._on_export)
        self.btn_action = None
        if action:
            self.btn_action = QPushButton(action[0], self)
            self.btn_action.setAutoDefault(False)
            self.btn_action.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_action.clicked.connect(lambda: action[1](self))
            btn_row.addWidget(self.btn_action)
        for btn in (self.btn_log, self.btn_close, self.btn_export):
            btn.setCursor(QCursor(Qt.PointingHandCursor))
        for btn in (self.btn_copy, self.btn_export, self.btn_log):
            btn_row.addWidget(btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.btn_copy.clicked.connect(self._on_copy)
        self.btn_log.clicked.connect(self._on_open_logs)
        self.btn_close.clicked.connect(self.accept)
        self.adjustSize()
        if level:
            self.setMinimumWidth(max(self.minimumWidth(), self.minimumSizeHint().width()))
            self.resize(self.maximumWidth(), max(self.height(), 340))

    def buttons(self) -> List[QPushButton]:
        """兼容 QMessageBox.buttons() 契约，供单测与调用方检索操作按钮。"""
        buttons = [self.btn_copy, *([self.btn_export] if self.report else []), self.btn_log, self.btn_close]
        return [self.btn_action, *buttons] if self.btn_action else buttons

    def _on_export(self):
        text, _ = export_feedback(self, self.report)
        if text:
            self.note.setText(f"{self.report['id']}  {text}")

    def _on_copy(self) -> None:
        self.btn_copy.copy(f"{self._title_text}\n{self._message_text}")

    def _on_open_logs(self) -> None:
        log_dir = resolve_log_dir()
        try:
            os.makedirs(log_dir, exist_ok=True)
            open_in_explorer(log_dir)
        except OSError:
            self.note.setText("无法打开日志目录，请检查权限。")
            self.note.show()

    def _refresh_theme_styles(self) -> None:
        bg = COLORS.status_warn_bg if self._warning else COLORS.status_danger_bg
        fg = COLORS.status_warn_fg if self._warning else COLORS.status_danger_fg
        self._icon_lbl.setStyleSheet(f"background-color: {bg}; border: none; border-radius: 16px;")
        self._icon_lbl.setPixmap(render_vector_pixmap("error", 18, fg, stroke_width=1.8))
        self._head_lbl.setStyleSheet(f"color: {fg}; font-weight: 700; background: transparent;")

    def _on_theme_changed(self, _theme: str) -> None:
        apply_win10_window_chrome(self)
        self._refresh_theme_styles()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)


def build_error_dialog(parent: Optional[QWidget], title: str, message: str, report=None, **options) -> _ErrorDialog:
    """构建带「复制报错」与「打开日志目录」快捷按钮的统一报错弹窗（操作不关窗）。"""
    return _ErrorDialog(parent, title, message, report, **options)


def show_error_dialog(parent: Optional[QWidget], title: str, message: str, **options) -> int:
    """展示统一报错弹窗，便于产线一键复制详情或定位日志目录。"""
    return build_error_dialog(parent, title, message, dialog_report(parent, title, message), **options).exec_()


class BaseToolDialog(_DialogLayout, _DialogTasks, QDialog):
    """统一子功能对话框基类：非模态多窗体、异步任务桥、顶栏/底栏/成功横幅与快捷键。"""

    window_closed = pyqtSignal()

    def __init__(self, window_title: str, parent: Optional[QWidget] = None, *, version: Optional[str] = None) -> None:
        super().__init__(parent)
        self._busy_flag = self._pinned = self._brought_once = self._closed = self._modeless_auto_delete = False
        self._last_result_path = ""
        self._pending_tasks = 0
        self._task_bridges: Set[_AsyncTaskBridge] = set()
        self.btn_refresh: Optional[QPushButton] = None
        self._header_card: Optional[_HeaderCard] = None
        self._header_job_badge: Optional[QLabel] = None
        self._tool_name = window_title
        self._tool_version = version or APP_VERSION
        self.setWindowTitle(f"{window_title} {self._tool_version} - {BRAND_NAME}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    @property
    def _busy(self) -> bool:
        return self._busy_flag

    @_busy.setter
    def _busy(self, value: bool) -> None:
        self._busy_flag = bool(value)
        self._sync_busy_indicator()

    def _sync_busy_indicator(self) -> None:
        card = getattr(self, "_header_card", None)
        if card is not None:
            card.set_busy(self._busy_flag or self._pending_tasks > 0)

    @property
    def dialog(self) -> "BaseToolDialog":
        """兼容历史 `*Window.dialog` 访问方式。"""
        return self

    def show_modal(self) -> int:
        """模态显示并强制前台唤醒（不覆写 QDialog.show()）。"""
        self._modeless_auto_delete = False
        self.show()
        bring_to_front(self, keep_on_top=False)
        return self.exec_()

    def open_modeless(self) -> "BaseToolDialog":
        """以非模态独立顶层窗体打开，不阻塞侧栏与 Genesis 交互。"""
        self._closed = False
        self._modeless_auto_delete = True
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlag(Qt.Window, True)
        self.show()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=self._pinned)
        return self

    def current_step(self) -> str:
        combo = getattr(self, "step_combo", None)
        if combo is not None:
            return combo.currentText().strip()
        ctx = getattr(self, "_context", None)
        return getattr(ctx, "step", "")

    def _current_step(self) -> str:
        """兼容沿用旧方法名的工具窗。"""
        return self.current_step()

    def _on_theme_changed(self, theme: str) -> None:
        if self._closed:
            return
        apply_win10_window_chrome(self)
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(
                make_vector_icon("refresh", size=13, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
            )
        if self._header_card is not None:
            self._header_card.update()
        self.on_theme_changed(theme)
        self.update()

    def on_theme_changed(self, _theme: str) -> None:
        """供子窗体按需覆写刷新局部内联样式。"""

    def show_error(self, title: str, message: str) -> int:
        """展示带复制详情与打开日志目录的统一报错框。"""
        return show_error_dialog(self, title, message)

    def _handle_escape(self, on_cancel: Callable[[], None]) -> None:
        """Esc 分层退避：优先取消内联确认态或清空聚焦搜索框，最后才关闭窗口。"""
        confirm_bar = getattr(self, "confirm_bar", None)
        cancel_confirm = getattr(self, "_cancel_confirm", None)
        if confirm_bar is not None and confirm_bar.isVisible() and callable(cancel_confirm):
            cancel_confirm()
            return
        focus = self.focusWidget()
        if isinstance(focus, QLineEdit) and focus.isClearButtonEnabled() and focus.text():
            focus.clear()
            return
        on_cancel()

    def keyPressEvent(self, event) -> None:
        # 禁止输入控件内普通回车冒泡到 QDialog 默认按钮造成误执行，统一用 Ctrl+Enter 确认。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ControlModifier):
            focus = self.focusWidget()
            if isinstance(focus, QAbstractSpinBox):
                focus.interpretText()
                event.accept()
                return
            if isinstance(focus, (QLineEdit, QComboBox)):
                event.accept()
                return
        super().keyPressEvent(event)

    def bind_standard_shortcuts(
        self, on_confirm: Optional[Callable[[], None]] = None, on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        cancel_fn = on_cancel if on_cancel is not None else self._on_cancel
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=lambda: self._handle_escape(cancel_fn))
        if on_confirm is not None:
            QShortcut(QKeySequence("Ctrl+Return"), self, activated=on_confirm)
            QShortcut(QKeySequence("Ctrl+Enter"), self, activated=on_confirm)

    def finalize_window(
        self, preferred_w: int, preferred_h: int = 0, *, min_w: int = 480, min_h: int = 0, auto_height: bool = False,
    ) -> None:
        """在布局全部构建完毕后再确定窗体尺寸，防止硬编码高度压扁内容行。"""
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            max_w = max(min_w, geo.width() - 64)
            max_h = max(320, int(geo.height() * 0.88))
        else:
            geo = None
            max_w = max(min_w, preferred_w)
            max_h = max(480, preferred_h or 640)

        self.ensurePolished()
        lay = self.layout()
        min_hint_h = max(self.minimumSizeHint().height(), (lay.activate() or lay.minimumSize().height()) if lay else 0)
        w = min(max(preferred_w, self.minimumSizeHint().width()), max_w)
        self.setMinimumWidth(min(min_w, w))

        if auto_height:
            self.resize(w, 100)
            if self.layout() is not None:
                self.layout().activate()
            hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height(), min_hint_h) + 8
            h = min(max(hint_h, min_h), max_h)
            self.setMinimumHeight(min(h, max_h))
            self.resize(w, h)
        else:
            target_h = max(preferred_h or 600, min_hint_h + 8)
            h = min(target_h, max_h)
            floor_h = min(max(min_h or 480, min_hint_h), h)
            self.setMinimumHeight(floor_h)
            self.resize(w, h)

        if geo is not None:
            x = geo.x() + max(0, (geo.width() - self.width()) // 2)
            y = geo.y() + max(0, (geo.height() - self.height()) // 2)
            self.move(x, y)

    def _cleanup_on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        self.window_closed.emit()
        try:
            self.window_closed.disconnect()
        except (TypeError, RuntimeError):
            pass
        if self._modeless_auto_delete:
            self.deleteLater()

    def _block_if_busy(self) -> bool:
        if self._busy or self._pending_tasks > 0:
            if hasattr(self, "status_label"):
                self.status_label.setText("任务正在执行中，请稍候完成后再关闭")
            return True
        return False

    def _on_cancel(self) -> None:
        if not self._block_if_busy():
            self.close()

    def done(self, result: int) -> None:
        if self._block_if_busy():
            return
        self._cleanup_on_close()
        super().done(result)

    def closeEvent(self, event) -> None:
        if self._block_if_busy():
            event.ignore()
            return
        self._cleanup_on_close()
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=False))


class LayerSelectionDialog(BaseToolDialog):
    """铜皮处理与删除重孔的显式多选。刷新锁定期间允许清空，禁止新增选择。"""

    def __init__(self, window_title: str, parent: Optional[QWidget] = None, *,
                 version: Optional[str] = None) -> None:
        super().__init__(window_title, parent, version=version)
        self._selected: Set[str] = set()
        self._needs_refresh = False
        self._rows: Dict[str, LayerSelectRow] = {}
        self._last_anchor_layer: Optional[str] = None

    def _layer_names(self) -> Tuple[str, ...]:
        """由工具提供当前矩阵顺序下的可选层名。"""
        raise NotImplementedError

    def _visible_layer_names(self) -> Tuple[str, ...]:
        names = self._layer_names()
        card = getattr(self, "_layer_card", None)
        if card is None or not getattr(card, "items", None):
            return names
        hidden = {key for key, item in card.items if item.isHidden()}
        if not hidden:
            return names
        return tuple(name for name in names if name.lower() not in hidden)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        select_target = name not in self._selected
        modifiers = QApplication.keyboardModifiers()
        anchor = self._last_anchor_layer
        visible_names = self._visible_layer_names()
        targets = (name,)
        if (modifiers & Qt.ShiftModifier) and anchor is not None and anchor in visible_names and name in visible_names:
            s_idx, e_idx = visible_names.index(anchor), visible_names.index(name)
            low, high = (s_idx, e_idx) if s_idx <= e_idx else (e_idx, s_idx)
            targets = visible_names[low : high + 1]
        for layer_name in targets:
            (self._selected.add if select_target else self._selected.discard)(layer_name)
            row = self._rows.get(layer_name)
            if row is not None:
                row.set_checked(layer_name in self._selected)
        self._last_anchor_layer = name
        self._refresh_summary()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._selected = set(self._layer_names())
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _selected_layers(self) -> Tuple[str, ...]:
        """严格按矩阵原序返回已勾选图层。"""
        return tuple(name for name in self._layer_names() if name in self._selected)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or self._needs_refresh:
            return
        self._reload_context(self.current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)
