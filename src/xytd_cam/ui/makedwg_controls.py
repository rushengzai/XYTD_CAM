"""Makedwg controls."""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)
from xytd_cam.core.makedwg_frame import (
    DEFAULT_FRAME_CONFIG, load_makedwg_frame_config, save_makedwg_frame_config,
)
from .base_dialog import BaseToolDialog, LayerSelectRow, make_layer_type_badge
from .contracts import LayerMeta, MakeDwgFrameConfig
from .tokens import SPACING
from .window_utils import ensure_qt_app


class MakeDwgFrameDialog(BaseToolDialog):
    """单体图标准图框字段设置弹窗：修改签核姓名与版本并持久保存。"""

    _FIELDS = (
        ("drawer", "绘图", "默认：冯威"),
        ("reviewer", "审核", "默认：刘红军（联动右上角审批）"),
        ("qae", "QAE", "默认：易娟娟"),
        ("approver", "批准", "默认：郭辰升"),
        ("revision", "版本", "默认：A0（联动更改标记）"),
        ("change_note", "更改说明", "默认：首次打样"),
    )

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        job: str = "",
        config: Optional[MakeDwgFrameConfig] = None,
        title_suffix: str = "单体图",
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__("图框信息设置", parent)
        self._initial = config if config is not None else load_makedwg_frame_config()
        self.saved_config: Optional[MakeDwgFrameConfig] = None
        self._inputs: Dict[str, QLineEdit] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header = QFrame(self)
        header.setProperty("headerCard", True)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        h_layout.setSpacing(SPACING.sm)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("图框信息设置", header)
        title.setProperty("role", "pageTitle")
        sub = QLabel("保存后永久沿用 · 产品号与日期自动生成", header)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        h_layout.addLayout(col, 1)
        root.addWidget(header)

        card = QFrame(self)
        card.setProperty("card", True)
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        c_layout.setSpacing(SPACING.sm)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SPACING.md)
        form.setVerticalSpacing(SPACING.sm)
        for key, label_text, placeholder in self._FIELDS:
            lbl = QLabel(label_text, card)
            lbl.setProperty("role", "secondary")
            edit = QLineEdit(card)
            edit.setPlaceholderText(placeholder)
            self._inputs[key] = edit
            form.addRow(lbl, edit)
        c_layout.addLayout(form)

        product_preview = f"{job.strip().upper()}-{title_suffix}" if job.strip() else f"<当前料号>-{title_suffix}"
        hint = QLabel(f"产品号自动填入「{product_preview}」，日期自动填入生成当天。", card)
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        c_layout.addWidget(hint)
        root.addWidget(card)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._on_reset)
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

        self._load_values(self._initial)
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self.reject)
        self.finalize_window(460, min_w=420, auto_height=True)

    def _load_values(self, config: MakeDwgFrameConfig) -> None:
        for key, _label, _placeholder in self._FIELDS:
            self._inputs[key].setText(str(getattr(config, key, "")))

    def _on_reset(self) -> None:
        self._load_values(DEFAULT_FRAME_CONFIG)

    def _on_save(self) -> None:
        draft = replace(
            self._initial,
            drawer=self._inputs["drawer"].text(),
            reviewer=self._inputs["reviewer"].text(),
            qae=self._inputs["qae"].text(),
            approver=self._inputs["approver"].text(),
            revision=self._inputs["revision"].text(),
            change_note=self._inputs["change_note"].text(),
        )
        try:
            self.saved_config = save_makedwg_frame_config(draft, preserve_ratio=True)
        except OSError as exc:
            self.show_error("保存失败", f"无法保存图框配置：{exc}")
            return
        self.accept()


class _LayerRowWidget(LayerSelectRow):
    """单行图层勾选控件（含左侧松绿选中/悬停激活竖条）。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
        *,
        force_mirror: bool = False,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "layerRow")
        row = self.layout()

        if layer.context.lower() == "board":
            b = QLabel("板层", self)
            b.setProperty("badge", "board")
            row.addWidget(b)
        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)
        if force_mirror or layer.side.lower() == "bottom":
            m = QLabel("镜像", self)
            m.setProperty("badge", "mirror")
            row.addWidget(m)
