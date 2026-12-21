"""生成单体图前端窗体（默认 0 选中、单栏极简选层、平滑滚轮）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import os
import sys
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QSizePolicy,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.export_sorter import load_remembered_job_dir
from xytd_cam.core.makedwg_frame import (
    DEFAULT_FRAME_CONFIG,
    load_makedwg_frame_config,
    load_makedwg_layout_defaults,
    save_makedwg_frame_config,
    save_makedwg_layout_defaults,
)

from xytd_cam.core.makedwg_rules import Override, Unit, default_rules, load_rules, resolve_units
from xytd_cam.core.makedwg_layout import relabel
from .makedwg_rules_dialog import LayerRulesDialog
from .base_dialog import (
    show_confirm_dialog,
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    StatusBanner,
    ToggleOptionRow,
    make_layer_type_badge,
    progress_key,
    repolish,
    tool_progress,
)
from .contracts import (
    LayerMeta,
    MakeDwgContext,
    MakeDwgExportRequest,
    MakeDwgExportResult,
    MakeDwgFrameConfig,
    MakeDwgRequest,
    MakeDwgResult,
    MakeDwgLabel,
    SmtBom,
)
from .export_widgets import OutputDirCard
from .makedwg_preview import MakeDwgLayoutPreviewDialog, _LayoutOptions
from .tokens import APP_TITLE_MAKEDWG, COLORS, SPACING, module_version
from .window_utils import ensure_qt_app, make_vector_icon, shake_widget

__all__ = [
    "LayerMeta",
    "MakeDwgContext",
    "MakeDwgFrameConfig",
    "MakeDwgFrameDialog",
    "MakeDwgLayoutPreviewDialog",
    "MakeDwgRequest",
    "MakeDwgResult",
    "MakeDwgWindow",
]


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
            self.saved_config = save_makedwg_frame_config(draft)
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


@dataclass(frozen=True)
class _DwgProgress:
    selected: FrozenSet[str]
    output_layer: str
    generated_from: FrozenSet[str]
    output_dir: str
    auto_sort: bool
    frame_config: MakeDwgFrameConfig
    options: _LayoutOptions
    generated_options: _LayoutOptions
    canvas_digest: str
    frame_digest: str
    created_layers: Tuple[str, ...]
    bom: Optional[SmtBom] = None
    overrides: Tuple[Override, ...] = ()
    units: Tuple[Unit, ...] = ()
    labels: Tuple[MakeDwgLabel, ...] = ()


class MakeDwgWindow(BaseToolDialog):
    """生成单体图对话框：清爽单栏、默认 0 选中、快捷一键勾层。"""

    def __init__(
        self,
        service: Any,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
        *,
        progress: Optional[Dict[Tuple[str, str], _DwgProgress]] = None,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__(self._title_text(), parent, version=module_version(self._tool_id()))
        self._service = service
        self._progress = tool_progress(service, progress)
        self._context = context if context is not None else self._load_context()
        self._layers: List[LayerMeta] = list(self._context.layers)
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._generated_layer = ""
        self._generated_from: FrozenSet[str] = frozenset()
        self._exported = False
        self._blocked = False
        self._options = self._generated_options = _LayoutOptions()
        self._canvas_digest = self._frame_digest = ""
        self._created_layers: Tuple[str, ...] = ()
        self._frame_config = DEFAULT_FRAME_CONFIG
        self._bom: Optional[SmtBom] = None
        self._overrides = self._units = self._labels = ()
        self._rules = None
        self._rule_error = ""
        if self._frame_variant() == "dwg":
            try:
                self._rules = load_rules()
            except (OSError, ValueError) as exc:
                self._rules = default_rules()
                self._rule_error = f"配置读取失败，请在图层规则设置中核对并保存或恢复备份。{exc}"

        self._build_layout()
        self._set_status(self._restore_progress())
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
        self.window_closed.connect(self._save_progress)
        self.bind_standard_shortcuts(on_confirm=self._on_primary_action, on_cancel=self._on_cancel)
        self.finalize_window(640, 710, min_w=540, min_h=620)

    def _tool_id(self) -> str:
        return "makedwg"

    def _title_text(self) -> str:
        return APP_TITLE_MAKEDWG

    def _drawing_label(self) -> str:
        return "单体图"

    def _frame_variant(self) -> str:
        return "dwg"

    def _output_suffix(self) -> str:
        return "-dwg"

    def _export_dir_title(self) -> str:
        return "导出单体图 DXF（→ DWG）"

    def _enable_layer_search(self) -> bool:
        return True

    def _layer_empty_text(self) -> str:
        return "未匹配到符合条件的图层"

    def _layer_card_actions(self):
        return (
            ("线路", self._select_signal_layers),
            ("板层", self._select_board_layers),
            ("清空", self._clear_selection),
        )

    def _visible_layers(self) -> List[LayerMeta]:
        return list(self._layers)

    def _make_layer_row(self, layer: LayerMeta) -> _LayerRowWidget:
        if self._rules is not None:
            layer = replace(layer, side=self._resolved_sides.get(layer.name, layer.side))
        return _LayerRowWidget(layer, layer.name in self._selected, self._toggle_layer, self.layer_list)

    def _clear_validation(self) -> None:
        if hasattr(self, "validation_banner"):
            self.validation_banner.set_banner("info", "")

    def hide_result_banner(self) -> None:
        super().hide_result_banner()
        self._clear_validation()

    def _on_dir_changed(self) -> None:
        self.hide_result_banner()

    def _warn_missing_output_dir(self) -> None:
        text = "请先选择料号文件夹或导出目录。"
        self.validation_banner.set_banner("warn", text)
        self._set_status(text)
        self.dir_card.path_input.setFocus()
        shake_widget(self.dir_card.path_input)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        output_name = f"{self._context.step.lower()}{self._output_suffix()}"
        header, self.step_combo = self._build_header_card(
            self._title_text(),
            f"输出 {output_name}",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        if self.btn_refresh is not None:
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        root.addWidget(header)
        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)
        root.addWidget(self._build_layers_card(), 1)
        layout_row = QHBoxLayout()
        self.layout_summary = QLabel(self)
        self.layout_summary.setProperty("role", "secondary")
        self.layout_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout_row.addWidget(self.layout_summary, 1)
        if self._rules is not None:
            self.btn_rules = QPushButton("图层规则设置", self)
            self.btn_rules.setAutoDefault(False)
            self.btn_rules.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_rules.clicked.connect(self._open_rules)
            layout_row.addWidget(self.btn_rules)
        self.btn_preview = QPushButton("排版与预览", self)
        self.btn_preview.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_preview.setAutoDefault(False)
        self.btn_preview.clicked.connect(self._on_preview_layout)
        layout_row.addWidget(self.btn_preview)
        root.addLayout(layout_row)
        root.addWidget(self._build_frame_card())
        root.addWidget(self._build_export_panel())
        root.addWidget(self._build_result_banner())
        footer = self._build_footer(
            f"生成{self._drawing_label()}",
            cancel_text="关闭",
            on_ok=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.btn_restart = QPushButton("重新开始", self)
        self.btn_restart.setProperty("variant", "pill")
        self.btn_restart.setAutoDefault(False)
        self.btn_restart.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_restart.setToolTip("放弃此料号和 STEP 的进度，保留 Genesis 中的图层")
        self.btn_restart.clicked.connect(self._restart)
        footer.insertWidget(1, self.btn_restart)
        self.btn_export_dwg = QPushButton("导出为 DWG", self)
        self.btn_export_dwg.setProperty("variant", "primary")
        self.btn_export_dwg.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_export_dwg.setVisible(False)
        self.btn_export_dwg.setEnabled(False)
        self.btn_export_dwg.clicked.connect(self._on_export_dwg)
        footer.addWidget(self.btn_export_dwg)
        root.addLayout(footer)

    def _frame_summary_text(self) -> str:
        if not self._frame_config.enabled:
            return f"已关闭 · 仅按紧凑网格输出 1:1 {self._drawing_label()}"
        return f"绘图：{self._frame_config.drawer} · 版本：{self._frame_config.revision}"

    def _build_frame_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        row = QHBoxLayout(card)
        row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.frame_toggle = ToggleOptionRow(
            "添加标准图框",
            subtitle=self._frame_summary_text(),
            checked=self._frame_config.enabled,
            tooltip="生成时在 Genesis 中显示独立参考框，导出 DXF 时合成原生粗线图框与实心宋体文字（打印清晰、可编辑）；产品号与日期自动填充。",
            on_change=self._on_frame_toggled,
            parent=card,
        )
        row.addWidget(self.frame_toggle, 1)

        self.btn_frame_settings = QPushButton("图框设置", card)
        self.btn_frame_settings.setProperty("variant", "ghost")
        self.btn_frame_settings.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_frame_settings.setToolTip("修改绘图/审核/QAE/批准姓名、版本与更改说明")
        self.btn_frame_settings.setIconSize(QSize(14, 14))
        self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        self.btn_frame_settings.clicked.connect(self._on_open_frame_settings)
        row.addWidget(self.btn_frame_settings, 0, Qt.AlignVCenter)
        return card

    def _refresh_frame_summary(self) -> None:
        if getattr(self.frame_toggle, "_sub", None) is not None:
            self.frame_toggle._sub.setText(self._frame_summary_text())

    def _on_frame_toggled(self, checked: bool) -> None:
        self._frame_config = replace(self._frame_config, enabled=bool(checked))
        self._refresh_frame_summary()
        try:
            self._frame_config = save_makedwg_frame_config(self._frame_config)
        except OSError:
            pass

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _open_rules(self):
        if self._busy or self._blocked:
            return
        outputs = {f"{self._context.step}-{suffix}".casefold()
                   for suffix in ("dwg", "dwg-frame", "smt", "smt-frame")}
        dialog = LayerRulesDialog(self, self._rules, [l for l in self._layers if l.name.casefold() not in outputs])
        if dialog.show_modal():
            self._rules = dialog.rules
            self._rule_error = ""
            self._clear_validation()
            self._rebuild_layer_list()
            self._update_export_hint()
            self._save_progress()
            self._set_status("已保存图层规则，当前任务的临时修改优先")
        dialog.deleteLater()

    def _on_open_frame_settings(self) -> None:
        if self._busy:
            return
        dlg = MakeDwgFrameDialog(
            self, job=self._context.job, config=self._frame_config, title_suffix=self._drawing_label(),
        )
        if dlg.show_modal() and dlg.saved_config is not None:
            self._frame_config = dlg.saved_config
            self.frame_toggle.set_checked(self._frame_config.enabled)
            self._refresh_frame_summary()
            self._set_status(
                f"已保存图框设置：绘图 {self._frame_config.drawer} · 版本 {self._frame_config.revision}"
            )

    def _build_export_panel(self) -> QWidget:
        """生成单体图后紧凑展开的导出区：仅承载目标层徽章与导出路径卡，主按钮统一收敛至底栏。"""
        self.export_panel = QWidget(self)
        self.export_panel.setVisible(False)
        layout = QVBoxLayout(self.export_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(2, 0, 2, 0)
        meta_row.setSpacing(SPACING.sm)
        meta_lbl = QLabel("已生成目标层", self.export_panel)
        meta_lbl.setProperty("role", "secondary")
        self.export_layer_badge = QLabel("", self.export_panel)
        self.export_layer_badge.setProperty("badge", "brand")
        self.export_hint = QLabel(self.export_panel)
        self.export_hint.setProperty("role", "muted")
        meta_row.addWidget(meta_lbl, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_layer_badge, 0, Qt.AlignVCenter)
        meta_row.addWidget(self.export_hint, 1, Qt.AlignVCenter)
        self.export_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addLayout(meta_row)

        self.dir_card = OutputDirCard(
            "",
            title=self._export_dir_title(),
            parent=self.export_panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self._on_dir_changed,
        )
        layout.addWidget(self.dir_card)
        return self.export_panel

    def _build_layers_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "选择输出图层",
            self._layer_card_actions(),
            enable_search=self._enable_layer_search(),
            empty=self._layer_empty_text(),
        )
        self.count_label = card.count
        self.search_input = card.search
        self.layer_list = card.layers
        return card

    def _rebuild_layer_list(self) -> None:
        if self._rules is not None:
            self._resolved_sides = {n: u.side for u in resolve_units(self._layers, self._rules, self._overrides)
                                    for n in u.members}
        self._row_widgets = self._layer_card.populate(
            self._visible_layers(),
            self._make_layer_row,
        )
        self._update_count_state()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._row_widgets.values():
            row.update()
        if hasattr(self, "btn_frame_settings"):
            self.btn_frame_settings.setIcon(make_vector_icon("settings", 14, color=COLORS.text_secondary))
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(make_vector_icon("refresh", 13, color=COLORS.text_secondary))
        if hasattr(self, "count_label"):
            repolish(self.count_label)
        if hasattr(self, "export_layer_badge"):
            repolish(self.export_layer_badge)
        if self.btn_ok is not None:
            repolish(self.btn_ok)
        if hasattr(self, "btn_export_dwg"):
            repolish(self.btn_export_dwg)
        if hasattr(self, "dir_card") and self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        self._clear_validation()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        widget = self._row_widgets.get(name)
        if widget is not None:
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self._clear_validation()
        self._selected = {layer.name for layer in self._visible_layers() if predicate(layer)}
        for name, widget in self._row_widgets.items():
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda layer: layer.context.lower() == "board")

    def _select_signal_layers(self) -> None:
        self._apply_selection(
            lambda layer: layer.context.lower() == "board"
            and layer.layer_type.lower() in {"signal", "power_ground", "mixed"}
        )

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _layer: False)

    def _update_count_state(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._visible_layers())}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        self._update_export_hint()
        if not self._busy:
            self._sync_action_buttons()
            self._set_status("")

    def _export_labels(self):
        # 旧版服务的画布不带单元明细，沿用原有的裸图导出流程。
        if not self._units or not self._generated_layer:
            return ()
        if self._generated_from != self._selected:
            raise ValueError("选层已变，请重新生成")
        generated = self._generated_options
        if not self._options.show_labels:
            generated = replace(generated, show_labels=False, label_height_mm=self._options.label_height_mm,
                                label_gap_mm=self._options.label_gap_mm)
        if generated != self._options:
            raise ValueError("排版已变，请重新生成")
        current = resolve_units([l for l in self._layers if l.name in self._selected], self._rules, self._overrides)
        if [u.geometry for u in current] != [u.geometry for u in self._units]:
            raise ValueError("图层规则已变，请重新生成")
        return relabel(current, self._labels) if self._options.show_labels else ()

    def _update_export_hint(self) -> None:
        changed = self._generated_layer and self._generated_from != self._selected
        hint = "选层已变，仍导出现有图" if changed else "可先微调画布"
        if self._generated_layer and self._generated_options != self._options:
            hint = "排版已变，仍导出现有图"
        if self._units and self._generated_layer:
            try:
                hint = "导出时添加名称" if self._export_labels() else "可先微调画布"
            except (ValueError, RuntimeError) as exc:
                hint = str(exc)
        if self._created_layers:
            hint += "，导出成功后删除新建层"
        self.export_hint.setText(hint)
        tip = hint + ("，生成时的图层：" + "、".join(sorted(self._generated_from)) if changed else "")
        if self._created_layers:
            tip += "\n本次新建：" + "、".join(self._created_layers) + "。微调过的参考框会保留。"
        self.export_hint.setToolTip(tip)

    def _sync_action_buttons(self, action: str = "") -> None:
        ready = not self._busy and not self._blocked
        exporting = self._busy and action == "export"
        generating = self._busy and action == "generate"
        self.btn_export_dwg.setEnabled(ready and bool(self._generated_layer))
        self.btn_export_dwg.setText("导出中…" if exporting else "导出为 DWG")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(ready and bool(self._selected))
            label = "重新生成" if self._generated_layer else f"生成{self._drawing_label()}"
            self.btn_ok.setText("生成中…" if generating else label)

    def _sync_stage_ui(self) -> None:
        """同步两阶段唯一主操作重心：生成前主按钮为「生成单体图」，生成后切换为「导出为 DWG」。"""
        has_generated = bool(self._generated_layer)
        self._update_export_hint()
        self.export_panel.setVisible(has_generated)
        if has_generated:
            self.export_layer_badge.setText(self._generated_layer)
        self.btn_export_dwg.setVisible(has_generated)
        self.btn_export_dwg.setDefault(has_generated)
        self._sync_action_buttons()
        repolish(self.btn_export_dwg, variant="primary")
        if self.btn_ok is not None:
            self.btn_ok.setDefault(not has_generated)
            repolish(self.btn_ok, variant="" if has_generated else "primary")

    def _on_primary_action(self) -> None:
        if self._generated_layer:
            self._on_export_dwg()
        else:
            self._on_confirm()

    def _load_context(self) -> MakeDwgContext:
        if self._progress:
            return self._service.load_context(resume_keys=tuple(self._progress))
        return self._service.load_context()

    def _save_progress(self) -> None:
        # 切换 STEP 的信号触发时下拉框已经改变，旧进度始终使用页面原先的上下文。
        key = progress_key(self._context.job, self._context.step)
        if not all(key) or self._exported:
            return
        if not self._selected and not self._generated_layer and not self._bom:
            self._progress.pop(key, None)
            return
        self._progress[key] = _DwgProgress(
            frozenset(self._selected), self._generated_layer, self._generated_from,
            self.dir_card.output_dir(), self.dir_card.auto_sort_enabled(), self._frame_config,
            self._options, self._generated_options, self._canvas_digest, self._frame_digest,
            self._created_layers, self._bom, self._overrides, self._units, self._labels,
        )

    def _restore_progress(self) -> str:
        ctx = self._context
        saved = self._progress.get(progress_key(ctx.job, ctx.step))
        self._exported = False
        self._generated_layer = ""
        self._generated_from = frozenset()
        self._selected.clear()
        self.hide_result_banner()
        self._header_subtitle_label.setText(f"输出 {ctx.step.lower()}{self._output_suffix()}")
        # 其它料号可能改过全局图框偏好。恢复当前任务时只更新本窗体，不覆盖全局设置。
        self._options = saved.options if saved else _LayoutOptions(**load_makedwg_layout_defaults(self._frame_variant()))
        self._generated_options = saved.generated_options if saved else _LayoutOptions()
        self._canvas_digest = saved.canvas_digest if saved else ""
        self._frame_digest = saved.frame_digest if saved else ""
        self._created_layers = saved.created_layers if saved else ()
        self._overrides = saved.overrides if saved else ()
        self._units = saved.units if saved else ()
        self._labels = saved.labels if saved else ()
        self._bom = saved.bom if saved and self._frame_variant() == "smt" else None
        self._frame_config = saved.frame_config if saved else load_makedwg_frame_config()
        self._update_layout_summary()
        self.frame_toggle.set_checked(self._frame_config.enabled)
        self._refresh_frame_summary()
        self.dir_card.set_job(ctx.job)
        self.dir_card.set_auto_sort(saved.auto_sort if saved else True)
        self.dir_card.path_input.setText(saved.output_dir if saved else load_remembered_job_dir(ctx.job))
        self.dir_card.path_input.setCursorPosition(0)
        message = ""
        if saved:
            all_names = {layer.name.casefold(): layer.name for layer in self._layers}
            visible_names = {layer.name.casefold(): layer.name for layer in self._visible_layers()}
            self._selected = {visible_names[name.casefold()] for name in saved.selected if name.casefold() in visible_names}
            message = "已恢复选层，待生成" if self._selected else "原选层已失效，请重新选择"
            if self._selected and len(self._selected) != len(saved.selected):
                message = "部分原选层已失效，请核对"
            if saved.output_layer:
                # 仅认可本次工作台已生成且本次读取仍存在的目标层，避免误导出历史图层。
                target = f"{ctx.step}{self._output_suffix()}".casefold()
                if saved.output_layer.casefold() == target and target in all_names:
                    self._generated_layer = all_names[target]
                    self._generated_from = saved.generated_from
                    message = "已恢复，待导出"
                else:
                    message = "目标层已失效，请重新生成"
            self._save_progress()
        self._rebuild_layer_list()
        self._sync_stage_ui()
        self.btn_restart.setVisible(bool(self._selected or self._generated_layer or self._bom))
        return message

    def _restart(self) -> None:
        if self._busy or self._blocked:
            return
        self._progress.pop(progress_key(self._context.job, self._context.step), None)
        if self.search_input is not None:
            self.search_input.clear()
        self._restore_progress()
        self._set_status("请重新选择输出图层")

    def _on_step_changed(self, step: str) -> None:
        self._save_progress()
        step = step.strip()
        saved = self._progress.get(progress_key(self._context.job, step))
        if saved and saved.output_layer:
            # 在本窗口生成后，初始矩阵未包含新图层。切回时重新向 Genesis 核实。
            self._refresh_context(step)
            return
        self._context = replace(self._context, step=step)
        self._set_status(self._restore_progress())

    def get_selected_layers(self) -> List[str]:
        return [layer.name for layer in self._visible_layers() if layer.name in self._selected]

    def _set_busy(self, busy: bool, status_text: str = "", *, action: str = "") -> None:
        self._busy = busy
        ready = not busy and not self._blocked
        self._layer_card.set_enabled(ready)
        if self.step_combo is not None:
            self.step_combo.setEnabled(ready)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.btn_restart.setEnabled(ready)
        self.frame_toggle.set_enabled(ready)
        self.btn_frame_settings.setEnabled(ready)
        self.btn_preview.setEnabled(ready)
        if self._rules is not None:
            self.btn_rules.setEnabled(ready)
        self.dir_card.set_enabled(ready)
        self._sync_action_buttons(action)
        self._set_status(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._save_progress()
        self._refresh_context()

    def _refresh_context(self, preferred_step: str = "") -> None:
        self.hide_result_banner()
        self._set_busy(True, "正在从 Genesis 刷新工单与图层列表…")

        def _on_ok(new_ctx: MakeDwgContext) -> None:
            self._blocked = False
            if (preferred_step and new_ctx.job.casefold() == self._context.job.casefold()
                    and preferred_step in new_ctx.steps):
                new_ctx = replace(new_ctx, step=preferred_step)
            self._context = new_ctx
            self._layers = list(new_ctx.layers)
            self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            message = self._restore_progress()
            self._set_busy(False, message or f"已刷新：{new_ctx.job.upper()} / {new_ctx.step}（{len(self._layers)} 层）")

        def _on_err(exc: Exception) -> None:
            self._blocked = True
            self.sync_step_combo(self.step_combo, self._context.steps, self._context.step)
            self._set_busy(False, "请重新刷新料号")
            self.show_error("刷新失败", str(exc))

        self.run_async(self._load_context, on_success=_on_ok, on_error=_on_err)

    def _update_layout_summary(self):
        opt = self._options
        cols = f"最多 {opt.max_cols} 列" if opt.max_cols else "自动列数"
        rotation = f"{opt.rotation_deg}°" if opt.rotation_deg >= 0 else "自动旋转"
        clipping = "裁剪板外" if opt.clip_outside else "保留板外"
        mirror = "左右翻转" if opt.mirror_mode == "y_mirror" else "原方向"
        text = f"{cols} · {rotation} · {clipping} · 底层{mirror}"
        self.layout_summary.setText(text)
        self.layout_summary.setToolTip(
            f"{text}\n列间距 {opt.col_gap_mm or '自动'}，行间距 {opt.row_gap_mm or '自动'}（mm）"
            f"\n图框填充率 {self._frame_config.max_fill_ratio:.0%}"
        )

    def _build_request(self, selected):
        enabled = self.frame_toggle.is_checked()
        return MakeDwgRequest(self._context.job, self._context.step, tuple(selected), enabled,
                              replace(self._frame_config, enabled=True) if enabled else None,
                              **asdict(self._options), frame_variant=self._frame_variant(), bom=self._bom,
                              rules=self._rules, overrides=self._overrides)

    def _on_preview_layout(self):
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            self._set_status("请先勾选需要预览的图层")
            return
        request = self._build_request(selected)
        self._set_busy(True, "正在读取外形并计算排版…")

        def failed(exc):
            self._set_busy(False, "预览失败")
            self.show_error("排版预览失败", str(exc))

        def show(result):
            if not result.ok:
                failed(result.message)
                return
            self._set_busy(False)
            dialog = MakeDwgLayoutPreviewDialog(self, preview=result, request=request,
                                                preview_fn=self._service.preview_layout)
            try:
                if dialog.show_modal() != QDialog.Accepted:
                    return
                self._options = dialog.layout_options()
                if self._overrides != dialog.preview_request.overrides:
                    self._overrides = dialog.preview_request.overrides
                    self._rebuild_layer_list()
                config = dialog.preview_request.frame_config
                note = f"已应用排版参数，请生成{self._drawing_label()}"
                ratio_changed = config is not None and config.max_fill_ratio != self._frame_config.max_fill_ratio
                if ratio_changed:
                    self._frame_config = config
                try:
                    save_makedwg_layout_defaults(dialog.preview_request, save_ratio=ratio_changed)
                except (OSError, ValueError):
                    note = "参数已应用到本次任务，但未能保存到偏好"
                self._update_layout_summary()
                self._update_export_hint()
                self._save_progress()
                self._clear_validation()
                self._set_status(note)
            finally:
                dialog.deleteLater()

        self.run_async(lambda: self._service.preview_layout(request), on_success=show, on_error=failed)

    def _on_confirm(self) -> None:
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
            return
        target_step = self._current_step()
        req = self._build_request(selected)
        self._clear_validation()
        self._canvas_digest = self._frame_digest = ""
        self.hide_result_banner()
        # 旧图可能仍在，但不能把它当作本轮生成的结果导出。
        self._exported = False
        self._generated_layer = ""
        self._generated_from = frozenset()
        self._units = self._labels = ()
        self._save_progress()
        self._sync_stage_ui()
        self.btn_restart.show()
        self._set_busy(True, f"正在生成 {target_step} {self._drawing_label()}（{len(selected)} 层）…", action="generate")

        def _on_ok(result: MakeDwgResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or f"生成{self._drawing_label()}失败。")
                return
            self._generated_layer = result.output_layer or f"{target_step}{self._output_suffix()}"
            self._generated_from = frozenset(req.selected_layers)
            self._generated_options = self._options
            self._units, self._labels = result.units, result.labels
            self._canvas_digest = result.canvas_digest
            self._frame_digest = result.frame_digest
            # 同一任务重新生成时，第一次新建的图层仍属于本任务。
            self._created_layers = tuple(dict.fromkeys(self._created_layers + result.created_layers))
            self._save_progress()
            self._sync_stage_ui()
            self._set_busy(False, "已生成画布和参考框" if result.frame_applied else "已生成画布，可微调")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_export_dwg(self, checked=False, *, without_labels=False) -> None:
        if self._busy or self._blocked or not self._generated_layer or self._current_step() != self._context.step:
            return
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
            return
        try:
            labels = self._export_labels()
        except (ValueError, RuntimeError) as exc:
            self.validation_banner.set_banner("warn", str(exc))
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            self._warn_missing_output_dir()
            return
        self.dir_card.remember_current_dir()
        add_frame = self.frame_toggle.is_checked()
        frame_cfg = replace(self._frame_config, enabled=add_frame) if add_frame else None
        req = MakeDwgExportRequest(
            job=self._context.job,
            step=self._context.step,
            output_layer=self._generated_layer,
            output_dir=output_dir,
            auto_sort=self.dir_card.auto_sort_enabled(),
            add_frame=add_frame,
            frame_config=frame_cfg,
            created_layers=self._created_layers,
            canvas_digest=self._canvas_digest, frame_digest=self._frame_digest,
            frame_variant=self._frame_variant(), bom=self._bom, labels=() if without_labels else labels,
        )
        self._on_dir_changed()
        self._exported = False
        self._save_progress()
        self._set_busy(True, f"正在导出 {self._generated_layer}.dxf…", action="export")

        def _on_ok(result: MakeDwgExportResult) -> None:
            if result.ok:
                self._exported = True
                self._generated_layer = ""
                self._generated_from = frozenset()
                self._canvas_digest = self._frame_digest = ""
                self._created_layers = ()
                self._overrides = self._units = self._labels = ()
                self._bom = None
                if result.deleted_layers:
                    self._selected.difference_update(result.deleted_layers)
                    self._layers = [item for item in self._layers if item.name not in result.deleted_layers]
                    self._context = replace(self._context, layers=tuple(self._layers))
                if result.deleted_layers or self._rules is not None:
                    self._rebuild_layer_list()
                self._sync_stage_ui()
                self._progress.pop(progress_key(req.job, req.step), None)
                self.btn_restart.hide()
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                if result.labels_stale and req.labels:
                    if show_confirm_dialog(self, "名称位置需要核对", result.message,
                                           confirm_text="本次不带名称导出", cancel_text="返回检查"):
                        self._on_export_dwg(without_labels=True)
                    return
                self.show_error("导出失败", result.message or f"{self._drawing_label()} DXF 导出失败。")
                return
            if req.created_layers and not result.cleaned:
                self.show_error("DXF 已导出，请核对图层删除情况", result.message)
            target_open = result.exported_file or result.output_dir or output_dir
            self.show_result_banner(
                f"{self._drawing_label()}已导出 → {result.exported_file or result.output_dir or output_dir}",
                target_open,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.export_dwg(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewMockService

        MakeDwgWindow(_PreviewMockService()).show_modal()
