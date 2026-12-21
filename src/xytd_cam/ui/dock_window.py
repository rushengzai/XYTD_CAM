"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""

from __future__ import annotations

import importlib
import os
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import (
    PRESET_CUSTOM,
    PRESET_LABELS,
    PRESET_NET_PCS,
    PRESET_ORIG_EDIT,
    ROLE_LABELS,
    STEP_NAMING_PRESETS,
    STEP_ROLES,
    StepNamingConfig,
    load_step_naming_config,
    parse_alias_text,
    save_step_naming_config,
)

from .base_dialog import BaseToolDialog, SegmentedControl, repolish
from .contracts import (
    COPPER_TOOLS, GEOMETRY_TOOLS, OPERATION_TOOLS, OriginRequest, OriginResult,
    DockLaunchResult,
    DockToolItem,
    FengbianRequest,
    GenesisConnectionStatus,
)
from .liquid_theme import (
    LiquidThemeController,
    get_theme_manager,
    load_dock_prefs as _load_dock_prefs,
    save_dock_prefs as _save_dock_prefs,
)
from .tokens import (
    APP_TITLE_DOCK,
    APP_VERSION,
    BRAND_SHORT,
    COLORS,
    FONTS,
    RADII,
    SPACING,
    THEME_DARK,
)
from .window_utils import (
    bring_to_front,
    ensure_qt_app,
    install_smooth_scroll,
    load_logo_pixmap,
    make_vector_icon,
    set_window_topmost,
)

__all__ = [
    "DockLaunchResult",
    "DockToolItem",
    "DockWindow",
    "GenesisConnectionStatus",
    "StepNamingDialog",
]

_EXPANDED_WIDTH = 308
_COLLAPSED_HEIGHT = 40
_EDGE_MARGIN = 10

# 旧分组名也用于侧栏搜索和已保存的折叠状态。
_PREVIOUS_GROUP_NAMES = {
    "单片处理": "单只处理",
    "SET 处理": "SET处理",
    "PNL 处理": "PNL处理",
    "资料导出": "资料输出",
}

_WINDOW_FACTORY_SPECS: Dict[str, Tuple[str, str]] = {
    "makedwg": (".makedwg_window", "MakeDwgWindow"),
    "makedwg_smt": (".makedwg_smt_window", "MakeDwgSmtWindow"),
    "fengbian_pnl": (".fengbian_window", "FengbianWindow"),
    "fengbian_set": (".fengbian_window", "FengbianWindow"),
    "output_tgz": (".output_tgz_window", "OutputTgzWindow"),
    "output_dxf": (".output_dxf_window", "OutputDxfWindow"),
    "output_gerber": (".output_gerber_window", "OutputGerberWindow"),
    "output_drl": (".output_drl_window", "OutputDrlWindow"),
    "stretch_edge": (".stretch_edge_window", "StretchEdgeWindow"),
    "char_edit": (".char_edit_window", "CharEditWindow"),
    "align_frame": (".align_frame_window", "AlignFrameWindow"),
    "add_mark_smt": (".add_mark_smt_window", "AddMarkSmtWindow"),
    "endhole": (".endhole_window", "EndholeWindow"),
    "gold_area": (".gold_area_window", "GoldAreaWindow"),
    "slot_add_one": (".slot_add_one_window", "SlotAddOneWindow"),
    "delete_dup_hole": (".delete_dup_hole_window", "DeleteDupHoleWindow"),
    "drill_resize": (".drill_resize_window", "DrillResizeWindow"),
    **{name: (".origin_window", "OriginWindow")
       for name in (*GEOMETRY_TOOLS, *OPERATION_TOOLS) if name != "select_pad"},
    "analyze_width_spacing": (".line_check_window", "LineCheckWindow"),
    "line_check": (".line_check_window", "LineCheckWindow"),
    "netlist_compare": (".netlist_compare_window", "NetlistCompareWindow"),
    **{name: (".copper_script_window", "CopperScriptWindow") for name in COPPER_TOOLS},
}
_WINDOW_FACTORY_CACHE: Dict[str, Any] = {}


class StepNamingDialog(BaseToolDialog):
    """Step 命名规范设置弹窗：一键切预设与 4 语义角色自定义别名。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        config: Optional[StepNamingConfig] = None,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__("Step 命名规范", parent)
        self._initial_config = config if config is not None else load_step_naming_config()
        self.saved_config: Optional[StepNamingConfig] = None
        self._role_inputs: Dict[str, QLineEdit] = {}
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        # 1. 顶部说明卡
        header = QFrame(self)
        header.setProperty("headerCard", True)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        h_layout.setSpacing(SPACING.sm)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("Step 命名规范", header)
        title.setProperty("role", "pageTitle")
        sub = QLabel("4 语义角色自动识别 · 个人偏好优先级", header)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        h_layout.addLayout(col, 1)
        self.preset_badge = QLabel("", header)
        self.preset_badge.setProperty("badge", "brand")
        h_layout.addWidget(self.preset_badge, 0, Qt.AlignVCenter)
        root.addWidget(header)

        # 2. 快捷预设卡
        preset_card = QFrame(self)
        preset_card.setProperty("card", True)
        p_layout = QVBoxLayout(preset_card)
        p_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        p_layout.setSpacing(SPACING.sm)
        p_title = QLabel("快捷预设", preset_card)
        p_title.setProperty("role", "sectionTitle")
        p_layout.addWidget(p_title)

        self.preset_segment = SegmentedControl(
            [
                (PRESET_LABELS[PRESET_ORIG_EDIT], PRESET_ORIG_EDIT),
                (PRESET_LABELS[PRESET_NET_PCS], PRESET_NET_PCS),
            ],
            preset_card,
        )
        self.preset_segment.changed.connect(self._on_preset_segment_changed)
        p_layout.addWidget(self.preset_segment)

        p_hint = QLabel(
            "内置兼容 orig/net、edit/pcs、set、pnl/panel；若同一工单存在多套命名，按下方顺序优先匹配。",
            preset_card,
        )
        p_hint.setProperty("role", "muted")
        p_hint.setWordWrap(True)
        p_layout.addWidget(p_hint)
        root.addWidget(preset_card)

        # 3. 4 语义角色别名编辑卡
        roles_card = QFrame(self)
        roles_card.setProperty("card", True)
        r_layout = QVBoxLayout(roles_card)
        r_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        r_layout.setSpacing(SPACING.sm)
        r_title = QLabel("角色映射（首位为主名，多个别名用逗号分隔）", roles_card)
        r_title.setProperty("role", "sectionTitle")
        r_layout.addWidget(r_title)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SPACING.md)
        form.setVerticalSpacing(SPACING.sm)
        placeholders = {
            "orig": "例如：orig, net",
            "edit": "例如：edit, pcs",
            "set": "例如：set",
            "pnl": "例如：pnl, panel",
        }
        for role in STEP_ROLES:
            lbl = QLabel(f"{ROLE_LABELS[role]} Step", roles_card)
            lbl.setProperty("role", "secondary")
            edit = QLineEdit(roles_card)
            edit.setPlaceholderText(placeholders.get(role, ""))
            edit.textChanged.connect(self._on_role_text_changed)
            self._role_inputs[role] = edit
            form.addRow(lbl, edit)
        r_layout.addLayout(form)
        root.addWidget(roles_card)

        # 4. 底部操作栏
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(lambda: self._apply_preset(PRESET_ORIG_EDIT))
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("保存", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_save)
        footer.addWidget(self.btn_ok)
        root.addLayout(footer)

        self._load_into_inputs(self._initial_config)
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self.reject)
        self.finalize_window(500, min_w=460, auto_height=True)

    def _load_into_inputs(self, config: StepNamingConfig) -> None:
        self._syncing = True
        try:
            for role in STEP_ROLES:
                self._role_inputs[role].setText(", ".join(config.aliases_for(role)))
        finally:
            self._syncing = False
        self._refresh_preset_state()

    def _apply_preset(self, preset: str) -> None:
        self._load_into_inputs(StepNamingConfig.from_preset(preset))

    def _detect_preset(self) -> str:
        current = {role: parse_alias_text(self._role_inputs[role].text()) for role in STEP_ROLES}
        for key, mapping in STEP_NAMING_PRESETS.items():
            if all(current[role] == mapping[role] for role in STEP_ROLES):
                return key
        return PRESET_CUSTOM

    def _on_role_text_changed(self, _text: str) -> None:
        if not self._syncing:
            self._refresh_preset_state()

    def _on_preset_segment_changed(self, preset: object) -> None:
        if self._syncing or not isinstance(preset, str):
            return
        self._apply_preset(preset)

    def _clear_preset_segment(self) -> None:
        self.preset_segment._slide_anim.stop()
        self.preset_segment._index = -1
        self.preset_segment._pill_initialized = False
        self.preset_segment._sync_styles()
        self.preset_segment.update()

    def _refresh_preset_state(self) -> None:
        active = self._detect_preset()
        if active in (PRESET_ORIG_EDIT, PRESET_NET_PCS):
            self.preset_segment.setCurrentData(active, animate=False, emit_signal=False)
            repolish(self.preset_badge, badge="brand")
        else:
            self._clear_preset_segment()
            repolish(self.preset_badge, badge="warn")
        self.preset_badge.setText(PRESET_LABELS.get(active, "自定义映射"))

    def on_theme_changed(self, _theme: str) -> None:
        self.preset_segment._sync_styles()
        self.preset_segment.update()
        repolish(self.preset_badge)

    def current_config(self) -> StepNamingConfig:
        preset = self._detect_preset()
        defaults = STEP_NAMING_PRESETS[PRESET_ORIG_EDIT]
        values = {
            role: parse_alias_text(self._role_inputs[role].text()) or defaults[role]
            for role in STEP_ROLES
        }
        return StepNamingConfig(preset=preset, **values)

    def _on_save(self) -> None:
        config = self.current_config()
        try:
            save_step_naming_config(config)
        except (OSError, ValueError, RuntimeError) as exc:
            self.show_error("保存失败", f"无法写入 Step 命名配置：{exc}")
            return
        self.saved_config = config
        self.accept()


class _ChevronIcon(QWidget):
    """抗锯齿平滑旋转分组箭头：跟随抽屉进度 t (0=折叠 -90°, 1=展开 0°) 同步旋转。"""

    def __init__(self, expanded: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._progress = 1.0 if expanded else 0.0
        self._hovered = False
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_progress(self, progress: float) -> None:
        clamped = max(0.0, min(1.0, float(progress)))
        if clamped != self._progress and (clamped in (0.0, 1.0) or abs(clamped - self._progress) > 1e-4):
            self._progress = clamped
            self.update()

    def set_hovered(self, hovered: bool) -> None:
        hovered = bool(hovered)
        if self._hovered != hovered:
            self._hovered = hovered
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(-90.0 * (1.0 - self._progress))
        color = QColor(COLORS.brand_fg if self._hovered else COLORS.text_secondary)
        pen = QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(-3.6, -1.7))
        path.lineTo(QPointF(0.0, 2.0))
        path.lineTo(QPointF(3.6, -1.7))
        painter.drawPath(path)
        painter.end()


class _GroupHeaderButton(QPushButton):
    """分组标题栏按钮：把悬停状态同步给内部平滑旋转箭头，避免整块跳变。"""

    def __init__(self, chevron: _ChevronIcon, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._chevron = chevron

    def enterEvent(self, event) -> None:
        self._chevron.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._chevron.set_hovered(False)
        super().leaveEvent(event)


class _CollapsibleSection(QWidget):
    """零闪烁、零字体挤压的双层原生裁剪抽屉：内层真控件锁死完整高度，外层平滑裁切可见高度。"""

    def __init__(self, parent: Optional[QWidget] = None, on_progress: Optional[Any] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._on_progress = on_progress
        self._expanded = True
        self._progress = 1.0
        self._full_h = 0
        self._content = QWidget(self)
        self._content.setStyleSheet("background: transparent;")
        self.content_layout = QVBoxLayout(self._content)
        # 顶部的 4px 间距收进抽屉内部，折叠到 0px 隐藏时消除外层布局最后一帧 4px 跳变
        self.content_layout.setContentsMargins(0, 4, 0, 0)
        self.content_layout.setSpacing(3)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_step)
        self._anim.finished.connect(self._on_anim_finished)

    @property
    def content_widget(self) -> QWidget:
        return self._content

    def _calc_content_height(self) -> int:
        self.content_layout.activate()
        return max(0, int(self._content.sizeHint().height()))

    def _resolve_target_width(self) -> int:
        if self.width() > 20:
            return self.width()
        parent = self.parentWidget()
        if parent is not None and parent.width() > 20:
            return max(20, parent.width() - SPACING.sm * 2)
        return max(180, self._content.sizeHint().width())

    def _lock_inner_geometry(self, full_h: int) -> None:
        w = self._resolve_target_width()
        if self._content.width() != w or self._content.height() != full_h or self._content.pos() != QPoint(0, 0):
            self._content.setGeometry(0, 0, w, full_h)

    def sync_static_state(self, *, expanded: bool) -> None:
        """立即同步静态展开/折叠高度（用于初始化、搜索过滤与取消动画）。"""
        self._anim.stop()
        self._expanded = bool(expanded)
        self._progress = 1.0 if self._expanded else 0.0
        full_h = self._calc_content_height()
        self._full_h = full_h
        if self._expanded and full_h > 0:
            self._lock_inner_geometry(full_h)
            self._content.setVisible(True)
            self.setFixedHeight(full_h)
            self.setVisible(True)
        else:
            self._content.setVisible(False)
            self.setFixedHeight(0)
            self.setVisible(False)
        if self._on_progress is not None:
            self._on_progress(self._progress)

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        if not animate:
            self.sync_static_state(expanded=expanded)
            return

        full_h = self._calc_content_height()
        if full_h <= 0:
            self.sync_static_state(expanded=expanded)
            return

        self._expanded = expanded
        self._full_h = full_h
        self._anim.stop()

        start_t = self._progress
        end_t = 1.0 if expanded else 0.0
        if abs(end_t - start_t) < 1e-3:
            self.sync_static_state(expanded=expanded)
            return

        # 全程保持真实 ClearType 子控件可见且几何锁死在 (0, 0, w, full_h)，由父容器原生裁切，零快照切换零闪烁
        self._lock_inner_geometry(full_h)
        self._content.setVisible(True)
        self.setVisible(True)

        if expanded:
            base_dur = max(210, min(285, int(185 + full_h * 0.22)))
            self._anim.setEasingCurve(QEasingCurve.OutQuint)
        else:
            base_dur = max(180, min(235, int(160 + full_h * 0.16)))
            self._anim.setEasingCurve(QEasingCurve.OutQuart)
        self._anim.setDuration(max(100, int(round(base_dur * abs(end_t - start_t)))))
        self._anim.setStartValue(start_t)
        self._anim.setEndValue(end_t)
        self._on_anim_step(start_t)
        self._anim.start()

    def _on_anim_step(self, value: object) -> None:
        t = max(0.0, min(1.0, float(value)))
        self._progress = t
        cur_h = max(0, int(round(self._full_h * t)))
        self.setFixedHeight(cur_h)
        if self._on_progress is not None:
            self._on_progress(t)

    def _on_anim_finished(self) -> None:
        if self._expanded:
            full_h = self._calc_content_height()
            self._full_h = full_h
            self._progress = 1.0
            self._lock_inner_geometry(full_h)
            self._content.setVisible(True)
            self.setFixedHeight(full_h)
            self.setVisible(True)
        else:
            self._progress = 0.0
            self._content.setVisible(False)
            self.setFixedHeight(0)
            self.setVisible(False)
        if self._on_progress is not None:
            self._on_progress(self._progress)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.width() > 0 and self._full_h > 0:
            self._lock_inner_geometry(self._full_h)


class _ToolCardButton(QPushButton):
    """侧栏单项功能项：无外框套娃、悬停稳不抖动（仅松绿竖条平滑伸展与柔底点亮）。"""

    def __init__(self, tool: DockToolItem, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tool = tool
        self._hovered = False
        self._keyboard_active = False
        self._opened = False
        self._loading = False
        self.setProperty("variant", "toolItem")
        self.setProperty("keyboardActive", "false")
        self.setEnabled(tool.enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if tool.enabled else Qt.ArrowCursor))
        self.setFixedHeight(38)
        tip_parts = [f"{tool.name} {tool.badge}".strip()]
        if tool.description:
            tip_parts.append(tool.description)
        self.setToolTip("\n".join(tip_parts))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(SPACING.sm)

        self._accent_bar = QLabel(self)
        self._accent_bar.setFixedSize(3, 14)
        layout.addWidget(self._accent_bar, 0, Qt.AlignVCenter)

        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setDuration(130)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_height)

        self._name_lbl = QLabel(tool.name, self)
        self._name_lbl.setWordWrap(True)
        layout.addWidget(self._name_lbl, 1)

        self._loading_lbl = QLabel("…", self)
        self._loading_lbl.setProperty("role", "monoSmall")
        self._loading_lbl.setAlignment(Qt.AlignCenter)
        self._loading_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._loading_lbl.setVisible(False)
        layout.addWidget(self._loading_lbl, 0, Qt.AlignVCenter)

        self._open_dot = QLabel(self)
        self._open_dot.setFixedSize(6, 6)
        self._open_dot.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._open_dot.setVisible(False)
        layout.addWidget(self._open_dot, 0, Qt.AlignVCenter)

        self._planned_badge: Optional[QLabel] = None
        if not tool.enabled and tool.badge:
            badge = QLabel(tool.badge, self)
            badge.setProperty("badge", "planned")
            layout.addWidget(badge, 0, Qt.AlignVCenter)
            self._planned_badge = badge

        self._refresh_visuals()

    def set_keyboard_active(self, active: bool) -> None:
        target = bool(active) if self.tool.enabled else False
        if self._keyboard_active == target:
            return
        self._keyboard_active = target
        self._refresh_visuals()
        if self.tool.enabled:
            self._animate_bar(20 if (self._hovered or self._keyboard_active) else 14)

    def set_runtime_state(self, *, opened: bool = False, loading: bool = False) -> None:
        self._opened = bool(opened) if self.tool.enabled else False
        self._loading = bool(loading) if self.tool.enabled else False
        self._loading_lbl.setVisible(self._loading)
        self._open_dot.setVisible(self._opened and not self._loading)
        self._refresh_visuals()

    def _on_bar_height(self, value: object) -> None:
        h = max(8, min(22, int(round(float(value)))))
        self._accent_bar.setFixedHeight(h)

    def _animate_bar(self, target_h: int) -> None:
        self._bar_anim.stop()
        if self.isVisible():
            self._bar_anim.setStartValue(float(self._accent_bar.height()))
            self._bar_anim.setEndValue(float(target_h))
            self._bar_anim.start()
        else:
            self._accent_bar.setFixedHeight(target_h)

    def _refresh_visuals(self) -> None:
        is_active = self.tool.enabled and (self._hovered or self._keyboard_active)
        if not self.tool.enabled:
            bar_color = COLORS.border
            name_color = COLORS.text_muted
            weight = "400"
        elif is_active:
            bar_color = COLORS.brand_primary
            name_color = COLORS.brand_fg
            weight = "700"
        else:
            bar_color = COLORS.border_brand
            name_color = COLORS.text_primary
            weight = "600"

        self.setProperty("keyboardActive", "true" if self._keyboard_active else "false")
        if self._keyboard_active:
            self.setStyleSheet(
                f'QPushButton[variant="toolItem"] {{ background-color: {COLORS.bg_selected};'
                f' border: none; border-radius: {RADII.control}px; text-align: left; padding: 8px 12px; }}'
                f'QPushButton[variant="toolItem"]:hover {{ background-color: {COLORS.bg_selected}; }}'
            )
        else:
            self.setStyleSheet("")

        self._accent_bar.setStyleSheet(
            f"background-color: {bar_color}; border-radius: 2px; border: none;"
        )
        self._name_lbl.setStyleSheet(
            f"color: {name_color}; font-weight: {weight}; background: transparent; border: none;"
        )
        self._open_dot.setStyleSheet(
            f"background-color: {COLORS.brand_accent}; border-radius: 3px; border: none;"
        )
        self._loading_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.brand_fg}; background: transparent; border: none;"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh_visuals()
        if self.tool.enabled:
            self._animate_bar(20)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh_visuals()
        if self.tool.enabled:
            self._animate_bar(20 if self._keyboard_active else 14)
        super().leaveEvent(event)


class DockWindow(QWidget):
    """无边框贴边侧栏主窗口，支持折叠、左右贴边吸附、搜索与非模态多窗体调度。"""

    connection_updated = pyqtSignal(object)
    launch_finished = pyqtSignal(object)
    tool_ready = pyqtSignal(object)

    def __init__(
        self,
        service: Any,
        *,
        preview_mode: bool = False,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__()
        self._service = service
        self._preview_mode = preview_mode
        self._tools: Tuple[DockToolItem, ...] = service.list_tools()
        self._tools_by_id: Dict[str, DockToolItem] = {tool.tool_id: tool for tool in self._tools}
        raw_group_order = getattr(service, "list_groups", None)
        self._group_order: Tuple[str, ...] = tuple(raw_group_order()) if callable(raw_group_order) else ()
        self._collapsed = False
        prefs = {} if preview_mode else _load_dock_prefs()
        raw_side = prefs.get("dock_side")
        self._dock_side = raw_side if raw_side in ("left", "right") else "right"
        raw_screen = prefs.get("dock_screen")
        self._dock_screen: Optional[str] = (
            raw_screen.strip() or None if isinstance(raw_screen, str) else None
        )
        self._geometry_initialized = False
        self._pinned = True
        self._loading_tools: Set[str] = set()
        self._open_windows: Dict[str, Any] = {}
        self._tool_buttons: Dict[str, _ToolCardButton] = {}
        self._keyboard_active_btn: Optional[_ToolCardButton] = None
        # RPC 每次启动工具都会新建服务。进度随工作台存活，关子窗时不保留窗口或服务。
        self._tool_progress = {"prepare_origin": {}, "makedwg": {}, "makedwg_smt": {}}
        self._closed = False
        self._brought_once = False
        self._last_connected = False
        self._feedback_is_error = False
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._hide_feedback)
        self._raw_status_text = "检测连接中…"
        self._drag_offset: Optional[QPoint] = None
        self._group_sections: "OrderedDict[str, Dict[str, object]]" = OrderedDict()
        raw_folded = prefs.get("group_collapsed")
        self._group_collapsed: Dict[str, bool] = (
            {str(k): bool(v) for k, v in raw_folded.items()} if isinstance(raw_folded, dict) else {}
        )
        for group, previous in _PREVIOUS_GROUP_NAMES.items():
            if previous in self._group_collapsed:
                self._group_collapsed.setdefault(group, self._group_collapsed.pop(previous))

        self.setWindowTitle(APP_TITLE_DOCK)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)

        self.connection_updated.connect(self._apply_connection_status)
        self.launch_finished.connect(self._on_launch_finished)
        self.tool_ready.connect(self._on_tool_ready)

        self._build_ui()
        self._init_menu_sections()
        self._rebuild_groups()
        self._liquid_controller = LiquidThemeController(
            self,
            initial_theme=get_theme_manager().current_theme,
            apply_theme_fn=self._apply_theme_from_controller,
        )
        get_theme_manager().theme_changed.connect(self._on_theme_changed)
        self._refresh_theme_styles()
        self._apply_geometry()

        # 周期性低开销检测 Genesis 在线状态
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(8000)
        self._poll_timer.timeout.connect(self._refresh_connection_async)
        self._poll_timer.start()
        QTimer.singleShot(150, self._refresh_connection_async)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.shell = QFrame(self)
        self.shell.setProperty("dockShell", True)
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.expanded_panel = self._build_expanded_panel()
        self.collapsed_panel = self._build_collapsed_panel()
        self.collapsed_panel.hide()

        shell_layout.addWidget(self.expanded_panel, 1)
        shell_layout.addWidget(self.collapsed_panel, 1)
        self._set_dot_color(COLORS.text_muted)

    def _build_expanded_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        layout.setSpacing(SPACING.sm)

        # 1. 顶部品牌 + 操作按钮栏（带松林绿识别顶边，可拖拽）
        top_card = QFrame(panel)
        top_card.setProperty("headerCard", True)
        top_layout = QHBoxLayout(top_card)
        top_layout.setContentsMargins(6, 6, 4, 6)
        top_layout.setSpacing(1)

        pix = load_logo_pixmap(18)
        if pix is not None:
            logo = QLabel(top_card)
            logo.setPixmap(pix)
            top_layout.addWidget(logo)

        title = QLabel(BRAND_SHORT, top_card)
        title.setProperty("role", "brandTitle")
        top_layout.addWidget(title, 1)

        self.btn_theme = self._make_icon_btn("moon", "切换深色主题")
        self.btn_theme.clicked.connect(self._on_toggle_theme)
        top_layout.addWidget(self.btn_theme)

        self.btn_pin = self._make_icon_btn(
            "pin",
            "切换始终置顶",
            checkable=True,
            checked=True,
            filled_when_active=True,
        )
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        top_layout.addWidget(self.btn_pin)

        self.btn_side = self._make_icon_btn("swap", "切换贴靠左/右侧边缘")
        self.btn_side.clicked.connect(self._on_switch_side)
        top_layout.addWidget(self.btn_side)

        self.btn_collapse = self._make_icon_btn("chevron_up", "向上隐身（收起到顶部小条）")
        self.btn_collapse.clicked.connect(lambda: self._set_collapsed(True))
        top_layout.addWidget(self.btn_collapse)

        self._top_sep = QFrame(top_card)
        self._top_sep.setFixedSize(1, 14)
        self._top_sep.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        top_layout.addWidget(self._top_sep, 0, Qt.AlignVCenter)

        self.btn_close = self._make_icon_btn("close", "退出工作台", danger=True)
        self.btn_close.clicked.connect(self.close)
        top_layout.addWidget(self.btn_close)

        self.drag_bar = top_card
        layout.addWidget(top_card)

        # 2. 即时搜索框
        self.search_input = QLineEdit(panel)
        self.search_input.setPlaceholderText("搜索功能…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_groups)
        self.search_input.installEventFilter(self)
        layout.addWidget(self.search_input)

        # 3. 可滚动分组菜单区
        scroll = QScrollArea(panel)
        self._menu_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 恒定预留透明滚动条槽宽，避免长分组展开/收起时滚动条显隐引发整栏横向跳动 7px
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        install_smooth_scroll(scroll, step_px=48)
        scroll.verticalScrollBar().valueChanged.connect(self._on_menu_scrolled)
        self.menu_container = QWidget()
        self.menu_container.setStyleSheet("background: transparent;")
        self.menu_layout = QVBoxLayout(self.menu_container)
        self.menu_layout.setContentsMargins(0, 0, 2, 0)
        self.menu_layout.setSpacing(SPACING.sm)
        scroll.setWidget(self.menu_container)
        layout.addWidget(scroll, 1)

        # 4. 轻量操作反馈条（仅在触发/报错时提示）
        self.feedback_label = QLabel("", panel)
        self.feedback_label.setWordWrap(True)
        self.feedback_label.setVisible(False)
        layout.addWidget(self.feedback_label)

        # 5. 底部 Genesis 连接状态条
        self.status_card = QFrame(panel)
        self.status_card.setProperty("card", True)
        st_layout = QHBoxLayout(self.status_card)
        st_layout.setContentsMargins(10, 7, 10, 7)
        st_layout.setSpacing(6)

        self.status_dot = QLabel(self.status_card)
        self.status_dot.setFixedSize(8, 8)
        st_layout.addWidget(self.status_dot)

        self.status_text = QLabel("检测连接中…", self.status_card)
        self.status_text.setProperty("role", "secondary")
        self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        st_layout.addWidget(self.status_text, 1)

        self.btn_settings = self._make_icon_btn("settings", "Step 命名规范设置")
        self.btn_settings.clicked.connect(self._open_step_naming_dialog)
        st_layout.addWidget(self.btn_settings)

        self.btn_refresh = self._make_icon_btn("refresh", "重新检测 Genesis 连接")
        self.btn_refresh.clicked.connect(self._refresh_connection_async)
        st_layout.addWidget(self.btn_refresh)

        ver = QLabel(APP_VERSION, self.status_card)
        ver.setProperty("badge", "monoNeutral")
        st_layout.addWidget(ver)

        layout.addWidget(self.status_card)
        return panel

    def _build_collapsed_panel(self) -> QWidget:
        """向上隐身：收起后只在屏幕顶部留一条细横条，点击任意处展开。"""
        panel = QWidget(self.shell)
        panel.setObjectName("collapsedDock")
        panel.setCursor(QCursor(Qt.PointingHandCursor))
        panel.setToolTip("点击展开鑫盈通达工作台")
        panel.setStyleSheet(
            f"QWidget#collapsedDock {{ background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary}; }}"
            f"QWidget#collapsedDock:hover {{ background-color: {COLORS.bg_hover}; }}"
        )
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(8, 2, 6, 2)
        layout.setSpacing(SPACING.sm)
        layout.setAlignment(Qt.AlignVCenter)

        pix = load_logo_pixmap(18)
        if pix is not None:
            logo = QLabel(panel)
            logo.setPixmap(pix)
            logo.setAlignment(Qt.AlignVCenter)
            logo.setStyleSheet("background: transparent; border: none;")
            layout.addWidget(logo, 0, Qt.AlignVCenter)

        self._collapsed_title = QLabel(BRAND_SHORT, panel)
        self._collapsed_title.setAlignment(Qt.AlignVCenter)
        self._collapsed_title.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-weight: 700; font-size: {FONTS.small_size}px;"
            "background: transparent; border: none;"
        )
        layout.addWidget(self._collapsed_title, 1, Qt.AlignVCenter)

        self.btn_expand = self._make_icon_btn("chevron_down", "展开鑫盈通达工作台")
        self.btn_expand.clicked.connect(lambda: self._set_collapsed(False))
        layout.addWidget(self.btn_expand, 0, Qt.AlignVCenter)

        self.collapsed_dot = QLabel(panel)
        self.collapsed_dot.setFixedSize(8, 8)
        layout.addWidget(self.collapsed_dot, 0, Qt.AlignVCenter)
        return panel

    def _make_icon_btn(
        self,
        icon_name: str,
        tooltip: str,
        checkable: bool = False,
        checked: bool = False,
        *,
        danger: bool = False,
        filled_when_active: bool = False,
    ) -> QPushButton:
        btn = QPushButton("")
        btn.setProperty("variant", "iconDanger" if danger else "icon")
        btn.setFixedSize(28, 28)
        btn.setIcon(
            make_vector_icon(
                icon_name,
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.status_danger_fg if danger else COLORS.brand_fg,
                filled_when_active=filled_when_active,
            )
        )
        btn.setIconSize(QSize(14, 14))
        btn.setToolTip(tooltip)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        if checkable:
            btn.setCheckable(True)
            btn.setChecked(checked)
            btn.setProperty("checked", "true" if checked else "false")
        return btn

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _persist_prefs(self) -> None:
        if self._preview_mode:
            return
        payload: Dict[str, object] = {
            "dock_side": self._dock_side,
            "group_collapsed": self._group_collapsed,
        }
        if self._dock_screen:
            payload["dock_screen"] = self._dock_screen
        _save_dock_prefs(payload, remove=("recent_tools",))

    def _init_menu_sections(self) -> None:
        """一次性构建各功能分组与空态提示，后续筛选/折叠仅切换可见性以保留滚动位置。"""
        self._clear_layout(self.menu_layout)
        self._group_sections.clear()
        self._tool_buttons.clear()
        self._keyboard_active_btn = None

        # 1. 按分组常驻卡片（顺序取服务显式目录；未列出的分组按工具出现顺序追加，空分组保留占位）
        grouped: "OrderedDict[str, List[DockToolItem]]" = OrderedDict()
        for tool in self._tools:
            grouped.setdefault(tool.group, []).append(tool)
        group_names: List[str] = [name for name in self._group_order]
        group_names += [name for name in grouped if name not in group_names]

        for group_name in group_names:
            items = grouped.get(group_name, [])
            is_empty = not items
            card = QFrame(self.menu_container)
            if is_empty:
                card.setObjectName("emptyGroupCard")
                card_layout = QHBoxLayout(card)
                card_layout.setContentsMargins(SPACING.sm, 4, SPACING.sm, 4)
                card_layout.setSpacing(SPACING.xs)
            else:
                card.setProperty("dockGroup", True)
                card_layout = QVBoxLayout(card)
                # 收起时卡片高度稍后才更新，避免多余空间把标题和工具项往下推。
                card_layout.setAlignment(Qt.AlignTop)
                card_layout.setContentsMargins(SPACING.sm, 6, SPACING.sm, SPACING.sm)
                card_layout.setSpacing(0)

            chevron = _ChevronIcon(expanded=True, parent=card)
            header_btn = _GroupHeaderButton(chevron, card)
            header_btn.setProperty("variant", "groupHeader")
            header_btn.setCursor(QCursor(Qt.PointingHandCursor))
            header_btn.clicked.connect(lambda _checked=False, g=group_name: self._toggle_group(g))

            hdr_inner = QHBoxLayout(header_btn)
            hdr_inner.setContentsMargins(6, 0, 6, 0)
            hdr_inner.setSpacing(4)
            chevron.setParent(header_btn)
            hdr_inner.addWidget(chevron, 0, Qt.AlignVCenter)
            name_lbl = QLabel(group_name, header_btn)
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px; font-weight: 700;"
                "background: transparent; border: none;"
            )
            name_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            count_lbl = QLabel(str(len(items)), header_btn)
            count_lbl.setProperty("role", "monoSmall")
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            count_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hdr_inner.addWidget(name_lbl, 1)
            hdr_inner.addWidget(count_lbl)
            header_btn.setFixedHeight(26 if is_empty else 28)

            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = []
            if is_empty:
                # 空分组（如「原稿处理」待接入）收拢为单行轻量占位，保留组头与待接入提示
                items_host: QWidget = QWidget(card)
                items_host.setStyleSheet("background: transparent;")
                items_layout = QHBoxLayout(items_host)
                items_layout.setContentsMargins(0, 0, 0, 0)
                items_layout.setSpacing(0)
                placeholder = QLabel("待接入", items_host)
                placeholder.setProperty("badge", "planned")
                items_layout.addWidget(placeholder, 0, Qt.AlignVCenter)
                card_layout.addWidget(header_btn, 1)
                card_layout.addWidget(items_host, 0, Qt.AlignVCenter)
            else:
                collapsible = _CollapsibleSection(card, on_progress=chevron.set_progress)
                for tool in items:
                    btn = _ToolCardButton(tool, collapsible.content_widget)
                    if tool.enabled:
                        btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
                    collapsible.content_layout.addWidget(btn)
                    buttons.append((tool, btn))
                    self._tool_buttons[tool.tool_id] = btn
                    self._sync_tool_button_state(tool.tool_id)
                card_layout.addWidget(header_btn)
                card_layout.addWidget(collapsible)
                items_host = collapsible

            self.menu_layout.addWidget(card)
            self._group_sections[group_name] = {
                "card": card,
                "header_btn": header_btn,
                "chevron": chevron,
                "name_lbl": name_lbl,
                "count_lbl": count_lbl,
                "items_host": items_host,
                "buttons": buttons,
            }

        # 2. 搜索空态提示
        self.empty_label = QLabel("未匹配到相关功能", self.menu_container)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setContentsMargins(0, 24, 0, 0)
        self.empty_label.setVisible(False)
        self.menu_layout.addWidget(self.empty_label)
        self.menu_layout.addStretch(1)

    def _filter_groups(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        any_visible = False
        for group_name, sec in self._group_sections.items():
            card: QFrame = sec["card"]  # type: ignore[assignment]
            chevron: _ChevronIcon = sec["chevron"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            items_host: QWidget = sec["items_host"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]

            matched_count = 0
            previous_group = _PREVIOUS_GROUP_NAMES.get(group_name, "").lower()
            for tool, btn in buttons:
                matched = True
                if keyword:
                    haystack = " ".join((tool.name, tool.tool_id, tool.group, *tool.keywords)).lower()
                    matched = keyword in haystack or keyword in previous_group
                btn.setVisible(matched)
                if matched:
                    matched_count += 1

            if not buttons:
                # 空分组无工具可筛：无关键词时常驻显示，输入搜索词时让位给命中分组
                card.setVisible(not keyword)
                if not keyword:
                    any_visible = True
                    is_folded = self._group_collapsed.get(group_name, False)
                    items_host.setVisible(not is_folded)
                    chevron.set_progress(0.0 if is_folded else 1.0)
                continue

            card.setVisible(matched_count > 0)
            if matched_count == 0:
                continue
            any_visible = True
            is_folded = self._group_collapsed.get(group_name, False) and not keyword
            if isinstance(items_host, _CollapsibleSection):
                items_host.sync_static_state(expanded=not is_folded)
            else:
                items_host.setVisible(not is_folded)
                chevron.set_progress(0.0 if is_folded else 1.0)
            count_lbl.setText(str(matched_count))
        self.empty_label.setVisible(not any_visible)
        if keyword:
            candidates = self._visible_enabled_buttons()
            self._set_keyboard_active_button(candidates[0] if candidates else None)
        else:
            self._set_keyboard_active_button(None)

    def _visible_enabled_buttons(self) -> List[_ToolCardButton]:
        result: List[_ToolCardButton] = []
        for sec in self._group_sections.values():
            card: QFrame = sec["card"]  # type: ignore[assignment]
            items_host: QWidget = sec["items_host"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]
            if card.isHidden() or not buttons:
                continue
            if isinstance(items_host, _CollapsibleSection):
                if not items_host._expanded or items_host.isHidden():
                    continue
            elif items_host.isHidden():
                continue
            for tool, btn in buttons:
                if tool.enabled and not btn.isHidden():
                    result.append(btn)
        return result

    def _set_keyboard_active_button(self, btn: Optional[_ToolCardButton]) -> None:
        prev = self._keyboard_active_btn
        if prev is btn:
            if btn is not None:
                btn.set_keyboard_active(True)
            return
        if prev is not None:
            try:
                prev.set_keyboard_active(False)
            except RuntimeError:
                pass
        self._keyboard_active_btn = btn
        if btn is not None:
            btn.set_keyboard_active(True)
            if hasattr(self, "_menu_scroll"):
                self._menu_scroll.ensureWidgetVisible(btn, 0, 12)

    def _move_keyboard_selection(self, step: int) -> None:
        candidates = self._visible_enabled_buttons()
        if not candidates:
            self._set_keyboard_active_button(None)
            return
        if self._keyboard_active_btn in candidates:
            idx = (candidates.index(self._keyboard_active_btn) + step) % len(candidates)
        else:
            idx = 0 if step > 0 else len(candidates) - 1
        self._set_keyboard_active_button(candidates[idx])

    def _activate_keyboard_selection(self) -> bool:
        candidates = self._visible_enabled_buttons()
        if not candidates:
            return False
        target = self._keyboard_active_btn if self._keyboard_active_btn in candidates else candidates[0]
        self._set_keyboard_active_button(target)
        self._on_click_tool(target.tool)
        return True

    def _sync_tool_button_state(self, tool_id: str) -> None:
        btn = self._tool_buttons.get(tool_id)
        if btn is None:
            return
        btn.set_runtime_state(
            opened=tool_id in self._open_windows,
            loading=tool_id in self._loading_tools,
        )

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "search_input", None) and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                self._move_keyboard_selection(1)
                return True
            if key == Qt.Key_Up:
                self._move_keyboard_selection(-1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._activate_keyboard_selection()
                return True
            if key == Qt.Key_Escape:
                if self.search_input.text():
                    self.search_input.clear()
                    return True
        return super().eventFilter(obj, event)

    def _rebuild_groups(self) -> None:
        """兼容历史调用入口：仅局部刷新分组可见性，不再销毁重建整个菜单区。"""
        self._filter_groups()

    def _toggle_group(self, group_name: str) -> None:
        folded = not self._group_collapsed.get(group_name, False)
        self._group_collapsed[group_name] = folded
        self._persist_prefs()

        keyword = self.search_input.text().strip() if hasattr(self, "search_input") else ""
        sec = self._group_sections.get(group_name)
        if sec is None or keyword or not sec.get("buttons"):
            self._filter_groups()
            return

        items_host = sec["items_host"]
        if isinstance(items_host, _CollapsibleSection):
            items_host.set_expanded(not folded, animate=self.isVisible())
        else:
            self._filter_groups()
        if self._keyboard_active_btn is not None and self._keyboard_active_btn not in self._visible_enabled_buttons():
            self._set_keyboard_active_button(None)

    @staticmethod
    def _window_factory(tool_id: str):
        cached = _WINDOW_FACTORY_CACHE.get(tool_id)
        if cached is not None:
            return cached
        spec = _WINDOW_FACTORY_SPECS.get(tool_id)
        if spec is None:
            return None
        module_name, cls_name = spec
        module = importlib.import_module(module_name, __package__)
        factory = getattr(module, cls_name)
        _WINDOW_FACTORY_CACHE[tool_id] = factory
        return factory

    def wait_for_launches(self, timeout_ms: int = 5000) -> bool:
        """等待侧栏正在进行的工具上下文拉取完成（供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._loading_tools and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return not self._loading_tools

    def _on_click_tool(self, tool: DockToolItem) -> None:
        existing = self._open_windows.get(tool.tool_id)
        if existing is not None:
            dlg = getattr(existing, "dialog", existing)
            try:
                if dlg.isVisible():
                    dlg.showNormal()
                    dlg.raise_()
                    dlg.activateWindow()
                    bring_to_front(dlg, keep_on_top=getattr(dlg, "_pinned", False))
                    self._sync_tool_button_state(tool.tool_id)
                    self._show_feedback(f"已切回「{tool.name}」窗口", is_error=False, auto_hide_ms=2000)
                    return
            except RuntimeError:
                pass
            self._open_windows.pop(tool.tool_id, None)
            self._sync_tool_button_state(tool.tool_id)

        if tool.tool_id in self._loading_tools:
            self._sync_tool_button_state(tool.tool_id)
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", is_error=False)
            return

        self._loading_tools.add(tool.tool_id)
        self._sync_tool_button_state(tool.tool_id)
        self._show_feedback(f"正在读取「{tool.name}」上下文…", is_error=False)
        resume_keys = tuple(self._tool_progress.get(tool.tool_id, ()))

        def worker() -> None:
            try:
                service = self._service.create_tool_service(tool.tool_id)
                res = None
                if tool.tool_id in ("fengbian_pnl", "fengbian_set"):
                    if hasattr(service, "run_if_ready"):
                        context, res = service.run_if_ready()
                    else:
                        context = service.load_context()
                        if not getattr(context, "missing_layers", ()) and getattr(context, "active_pairs", ()):
                            res = service.run(FengbianRequest(context.job, context.step, context.mode))
                elif resume_keys:
                    context = service.load_context(resume_keys=resume_keys)
                else:
                    context = service.load_context()
                if tool.tool_id == "select_pad":
                    if context.ready and context.work_layer:
                        res = service.run(OriginRequest(context.job, context.step, tool.tool_id,
                                                        layers=(context.work_layer,)))
                    else:
                        res = OriginResult(False, context.error_message or "请先指定工作层。")
                if tool.tool_id == "delete_plus_layers" and context.ready:
                    from xytd_cam.modules.origin_common import plus_layers
                    if not plus_layers(context.layers):
                        res = OriginResult(True, "当前料号没有以三个加号结尾的图层。")
                if res is not None:
                    if res.ok:
                        msg = res.message or f"{tool.name}已完成。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(True, tool.tool_id, msg)))
                    else:
                        msg = res.message or f"{tool.name}执行失败。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, msg)))
                    return
                self.tool_ready.emit((tool.tool_id, service, context, None))
            except Exception as exc:
                self.tool_ready.emit(
                    (tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, f"启动{tool.name}失败：{exc}"))
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_tool_ready(self, payload: object) -> None:
        tool_id, service, context, direct_result = payload  # type: ignore[misc]
        self._loading_tools.discard(tool_id)
        if self._closed:
            return
        self._sync_tool_button_state(tool_id)
        if direct_result is not None:
            self._on_launch_finished(direct_result)
            return

        tool = self._tools_by_id.get(tool_id)
        tool_name = tool.name if tool is not None else tool_id
        factory = self._window_factory(tool_id)
        if factory is None:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"未注册工具窗体：{tool_id}"))
            return

        try:
            options = {}
            if tool_id in self._tool_progress:
                options["progress"] = self._tool_progress[tool_id]
            if tool_id in GEOMETRY_TOOLS or tool_id in OPERATION_TOOLS:
                options["action"] = tool_id
            elif tool_id == "analyze_width_spacing":
                options["origin"] = True
            elif tool_id in COPPER_TOOLS:
                options["tool_id"] = tool_id
            win = factory(service, context, parent=None, **options)
            dlg = win.open_modeless()
        except Exception as exc:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"打开「{tool_name}」窗体失败：{exc}"))
            return

        self._open_windows[tool_id] = win
        self._sync_tool_button_state(tool_id)

        def _unregister(tid: str = tool_id, w: object = win) -> None:
            if self._open_windows.get(tid) is w:
                self._open_windows.pop(tid, None)
                if not self._closed:
                    self._sync_tool_button_state(tid)

        if hasattr(dlg, "window_closed"):
            dlg.window_closed.connect(_unregister)
        prefix = "预览模式：" if self._preview_mode else ""
        self._on_launch_finished(DockLaunchResult(True, tool_id, f"{prefix}已打开「{tool_name}」"))

    def _on_launch_finished(self, result: DockLaunchResult) -> None:
        self._sync_tool_button_state(result.tool_id)
        if result.ok:
            self._show_feedback(result.message or "执行完成", is_error=False, auto_hide_ms=3000)
        else:
            self._show_feedback(result.message or "启动失败", is_error=True)

    def _hide_feedback(self) -> None:
        self.feedback_label.setVisible(False)

    def _show_feedback(self, text: str, is_error: bool, auto_hide_ms: int = 0) -> None:
        self._feedback_timer.stop()
        self._feedback_is_error = bool(is_error)
        self._refresh_feedback_style()
        self.feedback_label.setText(text)
        self.feedback_label.setVisible(True)
        if not self._feedback_is_error and auto_hide_ms > 0:
            self._feedback_timer.start(int(auto_hide_ms))

    def _refresh_feedback_style(self) -> None:
        bg = COLORS.status_danger_bg if self._feedback_is_error else COLORS.status_success_bg
        fg = COLORS.status_danger_fg if self._feedback_is_error else COLORS.status_success_fg
        self.feedback_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: none;"
            f"border-radius: {RADII.control}px; padding: 6px 10px; font-size: {FONTS.small_size}px;"
        )

    def _refresh_connection_async(self) -> None:
        def worker() -> None:
            try:
                status = self._service.check_connection()
            except Exception as exc:
                status = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
            self.connection_updated.emit(status)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        self._last_connected = bool(status.connected)
        self._refresh_status_card_style()
        self._raw_status_text = status.message or ("已连接" if status.connected else "未连接")
        self._update_elided_status_text()
        self.status_text.setToolTip(status.session_id or self._raw_status_text)

    def _refresh_status_card_style(self) -> None:
        color = COLORS.brand_accent if self._last_connected else COLORS.text_muted
        self._set_dot_color(color)
        if self._last_connected:
            self.status_card.setStyleSheet(
                f"QFrame {{ background-color: {COLORS.bg_header_tint};"
                f"border: none; border-radius: {RADII.card}px; }}"
            )
        else:
            self.status_card.setStyleSheet("")

    def _update_elided_status_text(self) -> None:
        avail = max(90, self.status_text.width() or 140)
        fm = QFontMetrics(self.status_text.font())
        self.status_text.setText(fm.elidedText(self._raw_status_text, Qt.ElideRight, avail))

    def _set_dot_color(self, color: str) -> None:
        css = f"background-color: {color}; border-radius: 4px;"
        self.status_dot.setStyleSheet(css)
        if hasattr(self, "collapsed_dot"):
            self.collapsed_dot.setStyleSheet(css)

    def _find_screen_by_name(self, name: Optional[str]):
        if not name:
            return None
        for screen in QApplication.screens():
            if screen is not None and screen.name() == name:
                return screen
        return None

    def _target_screen(self, *, prefer_saved: bool = False):
        if prefer_saved:
            saved = self._find_screen_by_name(self._dock_screen)
            if saved is not None:
                return saved
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is not None:
            return screen
        saved = self._find_screen_by_name(self._dock_screen)
        if saved is not None:
            return saved
        return QApplication.primaryScreen()

    def _apply_geometry(self) -> None:
        screen = self._target_screen(prefer_saved=not self._geometry_initialized)
        if screen is None:
            return
        geo = screen.availableGeometry()
        width = min(_EXPANDED_WIDTH, int(geo.width() * 0.28))
        if self._collapsed:
            height = _COLLAPSED_HEIGHT
            y = geo.y() + _EDGE_MARGIN
            x = geo.x() + (geo.width() - width) // 2
        else:
            height = min(geo.height() - _EDGE_MARGIN * 2, max(520, int(geo.height() * 0.84)))
            y = geo.y() + max(_EDGE_MARGIN, (geo.height() - height) // 2)
            if self._dock_side == "left":
                x = geo.x() + _EDGE_MARGIN
            else:
                x = geo.x() + geo.width() - width - _EDGE_MARGIN
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)
        self.setGeometry(x, y, width, height)
        self._geometry_initialized = True
        if not self._dock_screen and hasattr(screen, "name") and screen.name():
            self._dock_screen = screen.name().strip() or None
        self.btn_collapse.setIcon(
            make_vector_icon(
                "chevron_up",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "chevron_down",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self._update_elided_status_text()

    def _on_toggle_theme(self) -> None:
        self._liquid_controller.toggle(origin_widget=self.btn_theme)

    def _open_step_naming_dialog(self) -> None:
        dlg = StepNamingDialog(parent=self)
        if dlg.show_modal() and dlg.saved_config is not None:
            summary = " / ".join(dlg.saved_config.primary_name(r).upper() for r in STEP_ROLES)
            self._show_feedback(f"已更新 Step 命名规范：{summary}", is_error=False, auto_hide_ms=3000)

    def _apply_theme_from_controller(self, theme: str) -> None:
        get_theme_manager().apply_theme(theme, persist=True)

    def _on_theme_changed(self, theme: str) -> None:
        self._liquid_controller.sync_theme_state(theme)
        self._refresh_theme_styles()

    def _on_menu_scrolled(self, _value: int) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()

    def _refresh_theme_styles(self) -> None:
        is_dark = get_theme_manager().current_theme == THEME_DARK
        self.btn_theme.setIcon(
            make_vector_icon(
                "sun" if is_dark else "moon",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_theme.setToolTip("切换浅色主题（液体揭示）" if is_dark else "切换深色主题（液体揭示）")
        self.btn_pin.setIcon(
            make_vector_icon(
                "pin",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
                filled_when_active=True,
            )
        )
        self.btn_side.setIcon(
            make_vector_icon("swap", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_collapse.setIcon(
            make_vector_icon(
                "chevron_up",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "chevron_down",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_close.setIcon(
            make_vector_icon("close", size=14, color=COLORS.text_secondary, active_color=COLORS.status_danger_fg)
        )
        self.btn_settings.setIcon(
            make_vector_icon("settings", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_refresh.setIcon(
            make_vector_icon("refresh", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self._top_sep.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        self.collapsed_panel.setStyleSheet(
            f"QWidget#collapsedDock {{ background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary}; }}"
            f"QWidget#collapsedDock:hover {{ background-color: {COLORS.bg_hover}; }}"
        )
        self._collapsed_title.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-weight: 700; font-size: {FONTS.small_size}px;"
            "background: transparent; border: none;"
        )
        for group_name, sec in self._group_sections.items():
            chevron: _ChevronIcon = sec["chevron"]  # type: ignore[assignment]
            name_lbl: QLabel = sec["name_lbl"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px; font-weight: 700;"
                "background: transparent; border: none;"
            )
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            chevron.update()
            if not buttons:
                card: QFrame = sec["card"]  # type: ignore[assignment]
                card.setStyleSheet(
                    f"QFrame#emptyGroupCard {{ background-color: {COLORS.bg_subtle};"
                    f"border: none; border-radius: {RADII.control}px; }}"
                )
            for _tool, btn in buttons:
                btn._refresh_visuals()
        self._refresh_feedback_style()
        self._refresh_status_card_style()
        self.update()

    def _set_collapsed(self, collapsed: bool) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()
        self._collapsed = collapsed
        self.expanded_panel.setVisible(not collapsed)
        self.collapsed_panel.setVisible(collapsed)
        self._apply_geometry()

    def _on_switch_side(self) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()
        screen = self._target_screen()
        if screen is not None and hasattr(screen, "name") and screen.name():
            self._dock_screen = screen.name().strip() or self._dock_screen
        self._dock_side = "left" if self._dock_side == "right" else "right"
        self._persist_prefs()
        self._apply_geometry()

    def closeEvent(self, event) -> None:
        self._closed = True
        if hasattr(self, "_poll_timer"):
            self._poll_timer.stop()
        if hasattr(self, "_feedback_timer"):
            self._feedback_timer.stop()
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        for win in list(self._open_windows.values()):
            dlg = getattr(win, "dialog", win)
            try:
                dlg.close()
            except RuntimeError:
                pass
        self._open_windows.clear()
        for progress in self._tool_progress.values():
            progress.clear()
        if hasattr(self, "_liquid_controller"):
            self._liquid_controller.cleanup()
        super().closeEvent(event)

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        self.btn_pin.setProperty("checked", "true" if checked else "false")
        self.btn_pin.style().unpolish(self.btn_pin)
        self.btn_pin.style().polish(self.btn_pin)
        set_window_topmost(self, checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._collapsed:
                self._set_collapsed(False)
                event.accept()
                return
            if self.drag_bar.geometry().contains(event.pos()):
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            screen = self._target_screen()
            if screen is not None:
                geo = screen.availableGeometry()
                center_x = self.x() + self.width() // 2
                self._dock_side = "left" if center_x < geo.x() + geo.width() // 2 else "right"
                screen_name = screen.name().strip() if hasattr(screen, "name") and screen.name() else ""
                self._dock_screen = screen_name or None
                self._persist_prefs()
                self._apply_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=self._pinned))

    @property
    def widget(self) -> "DockWindow":
        """兼容历史 `DockWindow.widget` 访问方式。"""
        return self

    def run(self) -> int:
        """显示贴边侧栏并进入 Qt 事件循环。"""
        self.show()
        bring_to_front(self, keep_on_top=True)
        return self._app.exec_()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDockService

        DockWindow(_PreviewDockService(), preview_mode=True).run()
