"""Step naming dialog."""

from __future__ import annotations

from typing import Dict, Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget,
)
from xytd_cam.core.step_naming import (
    load_step_naming_config, parse_alias_text, PRESET_CUSTOM, PRESET_LABELS, PRESET_NET_PCS,
    PRESET_ORIG_EDIT, ROLE_LABELS, save_step_naming_config, STEP_NAMING_PRESETS, STEP_ROLES,
    StepNamingConfig,
)
from .base_dialog import BaseToolDialog, SegmentedControl, _ElidedStatusLabel, _HeaderCard, repolish
from .tokens import SPACING
from .window_utils import ensure_qt_app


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
        header = _HeaderCard(self)
        self._header_card = header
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
        self.btn_reset.setAutoDefault(False)
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(lambda: self._apply_preset(PRESET_ORIG_EDIT))
        footer.addWidget(self.btn_reset)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("保存", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setAutoDefault(False)
        self.btn_ok.setDefault(False)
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
        self.preset_segment.clearSelection()

    def _refresh_preset_state(self) -> None:
        active = self._detect_preset()
        if active in (PRESET_ORIG_EDIT, PRESET_NET_PCS):
            self.preset_segment.setCurrentData(active, animate=False, emit_signal=False)
            repolish(self.preset_badge, badge="brand")
            self.status_label.setText(f"当前预设：{PRESET_LABELS[active]}")
        else:
            self._clear_preset_segment()
            repolish(self.preset_badge, badge="warn")
            self.status_label.setText("当前为自定义映射，保存后覆盖默认预设")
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
