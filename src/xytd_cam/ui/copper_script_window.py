"""单只处理铜皮/DFM 八工具共享前端窗体。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.copper_common import MODE_PARTIAL, MODE_WHOLE, TOOL_DEFS, pool_label
from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    ToggleOptionRow,
    make_layer_type_badge,
    repolish,
)
from .contracts import (
    DEFAULT_CHAMFER_RADIUS,
    DEFAULT_GAP_SIZE,
    DEFAULT_GRID_SPACING,
    DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD,
    DEFAULT_SMOOTH_MODE,
    DEFAULT_SUFFIX,
    DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE,
    CopperContext,
    CopperRequest,
    CopperResult,
    LayerMeta,
)
from .tokens import FONTS, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = ["CopperScriptWindow", "COPPER_WINDOW_DEFS"]

_MODE_LABELS = {MODE_WHOLE: "整板", MODE_PARTIAL: "局部（先选图元）"}
_SMOOTH_OPTIONS = (("较小 100", "small"), ("适中 200", "medium"), ("较大 300", "large"))
_SUBTITLES = {
    "separate": "单只处理 · 铜皮分离",
    "mesh": "单只处理 · 铜皮/网格互转",
    "dfm": "单只处理 · DFM 优化",
    "smooth": "单只处理 · 铜皮优化",
}
_EMPTY_TEXT = {
    "interchange": "当前料号没有可用的非钻孔/非外形板层",
    "signal": "当前料号没有可用的信号/混合层",
}
_WINDOW_TEXT = {
    "linear_separate": {
        "list_title": "参与分离的信号层",
        "help_text": (
            "对所选信号/混合层执行 Genesis 线性铜皮分离（valor_dfm_fill_to_outline），\n"
            "按设定后缀输出分离后的铜皮层，不修改未勾选图层。"
        ),
    },
    "surface_separate": {
        "list_title": "参与分离的信号层",
        "help_text": (
            "对所选信号/混合层执行 Surface 铜皮分离并按设定后缀输出铜皮层；\n"
            "开启「铜皮外框线」时同步移出被铜皮包络的外框线与弧。"
        ),
    },
    "copper_to_mesh": {
        "list_title": "参与转换的板层",
        "help_text": (
            "将所选板层的实心铜皮按设定网格线宽与步距转换为网格。\n"
            "整板模式支持多选板层批量处理；局部模式需先在 Genesis 框选目标图元，且仅处理当前激活工作层。"
        ),
    },
    "mesh_to_copper": {
        "list_title": "参与转换的板层",
        "help_text": (
            "将所选板层的网格填充还原为整面实心铜皮，按最大填孔阈值自动填平网格小孔并保留大开窗。\n"
            "整板模式支持多选板层；局部模式需先在 Genesis 框选目标图元，且仅处理当前激活工作层。"
        ),
    },
    "fill_gap": {
        "list_title": "参与填充的信号层",
        "help_text": (
            "按设定的网络间隙（µm）对所选信号/混合层执行 DFM 网络间隙快速填充，\n"
            "自动清理临时层并保持原矩阵层序。"
        ),
    },
    "teardrop": {
        "list_title": "参与加泪滴的信号层",
        "help_text": (
            "按设定的单边参数（泪滴到铜 / 泪滴到孔，单位 µm）为所选信号/混合层添加焊盘与走线连接泪滴。"
        ),
    },
    "chamfer": {
        "list_title": "参与倒角的信号层",
        "help_text": (
            "按设定的倒角半径（µm，对应原工具「倒角角度」与 smooth_joints 参数 pp_optimal_radius）\n"
            "对所选信号/混合层执行线路转角与瓶颈优化，自动预检并清理临时层。"
        ),
    },
    "smooth_copper": {
        "list_title": "参与圆滑的信号层",
        "help_text": (
            "在隔离临时层按选定档位（较小 100 / 适中 200 / 较大 300 µm）圆滑所选信号/混合层的铜皮（surface），\n"
            "保留走线与焊盘；写回未确认时自动保留原铜皮备份层防止丢铜。"
        ),
    },
}

COPPER_WINDOW_DEFS: Dict[str, Dict[str, Any]] = {
    tool_id: {
        **_WINDOW_TEXT[tool_id],
        "title": spec["title"],
        "kind": spec["kind"],
        "modes": spec["modes"],
        "subtitle": _SUBTITLES[spec["kind"]],
        "empty_text": _EMPTY_TEXT[spec["pool"]],
    }
    for tool_id, spec in TOOL_DEFS.items()
}

COPPER_WINDOW_DEFS: Dict[str, Dict[str, Any]] = {
    tool_id: {
        **_WINDOW_TEXT[tool_id],
        "title": spec["title"],
        "kind": spec["kind"],
        "modes": spec["modes"],
        "subtitle": _SUBTITLES[spec["kind"]],
        "empty_text": _EMPTY_TEXT[spec["pool"]],
    }
    for tool_id, spec in TOOL_DEFS.items()
}

_SIDE_BADGES: Dict[str, Tuple[str, str]] = {
    "top": ("顶层", "board"),
    "bottom": ("底层", "mirror"),
    "inner": ("内层", "neutral"),
}


class _CopperLayerRow(LayerSelectRow):
    """铜皮/板层勾选行：层名 + 层类型徽章 + 面别徽章 + 参与状态。"""

    def __init__(
        self,
        name: str,
        meta: Optional[LayerMeta],
        checked: bool,
        on_click,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, name, checked, on_click, "copperLayerRow")
        row = self.layout()

        layer_type = meta.layer_type if meta is not None else ""
        type_badge = make_layer_type_badge(layer_type, self, layer_name=name)
        if type_badge is not None:
            row.addWidget(type_badge)

        side_key = (meta.side if meta is not None else "").strip().lower()
        side_info = _SIDE_BADGES.get(side_key)
        if side_info is not None:
            side_badge = QLabel(side_info[0], self)
            side_badge.setProperty("badge", side_info[1])
            row.addWidget(side_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与" if self._checked else "不参与")
        super()._refresh()


class CopperScriptWindow(BaseToolDialog):
    """单只处理铜皮/DFM 共享弹窗：左卡选层 + 右卡参数 + 底栏异步执行反馈。"""

    def __init__(
        self,
        service: Any,
        context: Optional[CopperContext] = None,
        parent: Optional[QWidget] = None,
        *,
        tool_id: str = "",
    ) -> None:
        resolved_tool_id = (tool_id or getattr(service, "action", "") or "").strip()
        if resolved_tool_id not in COPPER_WINDOW_DEFS:
            raise ValueError(f"未知的铜皮/DFM 工具标识：{resolved_tool_id!r}")

        self._app = ensure_qt_app()
        self.tool_id = resolved_tool_id
        self.action = resolved_tool_id
        self._spec = COPPER_WINDOW_DEFS[resolved_tool_id]
        self._service = service
        self._context: CopperContext = context if context is not None else service.load_context()

        super().__init__(self._spec["title"], parent, version=module_version(resolved_tool_id))

        self._selected: Set[str] = set()
        self._needs_refresh = False
        self._rows: Dict[str, _CopperLayerRow] = {}
        self._param_controls: List[QWidget] = []

        self.suffix_edit: Optional[QLineEdit] = None
        self.outline_toggle: Optional[ToggleOptionRow] = None
        self.mode_control: Optional[SegmentedControl] = None
        self.partial_hint_box: Optional[QFrame] = None
        self.partial_hint_label: Optional[QLabel] = None
        self.grid_width_edit: Optional[QLineEdit] = None
        self.grid_spacing_edit: Optional[QLineEdit] = None
        self.hole_threshold_edit: Optional[QLineEdit] = None
        self.gap_size_edit: Optional[QLineEdit] = None
        self.tear_copper_edit: Optional[QLineEdit] = None
        self.tear_hole_edit: Optional[QLineEdit] = None
        self.chamfer_radius_edit: Optional[QLineEdit] = None
        self.smooth_mode_control: Optional[SegmentedControl] = None

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(680, 460, min_w=600, min_h=400)
        self._update_partial_hint()
        self._refresh_summary()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            self._spec["title"],
            self._spec["subtitle"],
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_layer_card(), 3)
        body.addWidget(self._build_param_card(), 2)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "确定",
                cancel_text="关闭",
                on_ok=self._on_run,
                on_cancel=self._on_cancel,
            )
        )

    def _build_layer_card(self) -> LayerSelectCard:
        card = self._layer_card = LayerSelectCard(
            self,
            self._spec["list_title"],
            (("全选", self._select_all), ("清空", self._clear_selection)),
            enable_search=True,
            empty=self._spec["empty_text"],
            help_text=self._spec["help_text"],
        )
        self.help_badge = card.help_badge
        self.count_label = card.count
        self.layer_list = card.layers
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty_label = card.empty
        self._rebuild_layer_list()
        return card

    def _build_param_card(self) -> QFrame:
        card = self._param_card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(252)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        heading = QLabel("参数设置", card)
        heading.setProperty("role", "sectionTitle")
        layout.addWidget(heading)

        if self._spec["kind"] == "separate":
            self.suffix_edit = self._add_field(layout, card, "铜皮层后缀", DEFAULT_SUFFIX)
            if self.tool_id == "surface_separate":
                self.outline_toggle = ToggleOptionRow(
                    "铜皮外框线",
                    "同步移出被铜皮包络的外框线与弧",
                    checked=False,
                    parent=card,
                )
                layout.addWidget(self.outline_toggle)
                self._param_controls.append(self.outline_toggle)

        elif self._spec["kind"] == "mesh":
            mode_label = QLabel("处理范围", card)
            mode_label.setProperty("role", "secondary")
            layout.addWidget(mode_label)

            self.mode_control = SegmentedControl(
                tuple((_MODE_LABELS[mode], mode) for mode in self._spec["modes"]),
                parent=card,
            )
            self.mode_control.changed.connect(self._on_mode_changed)
            layout.addWidget(self.mode_control)
            self._param_controls.append(self.mode_control)

            hint_box = QFrame(card)
            hint_box.setProperty("ruleBox", True)
            hint_layout = QVBoxLayout(hint_box)
            hint_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            hint_layout.setSpacing(0)

            self.partial_hint_label = QLabel("", hint_box)
            self.partial_hint_label.setProperty("role", "secondary")
            self.partial_hint_label.setWordWrap(True)
            hint_layout.addWidget(self.partial_hint_label)
            self.partial_hint_box = hint_box
            layout.addWidget(hint_box)

            if self.tool_id == "copper_to_mesh":
                self.grid_width_edit = self._add_field(layout, card, "网格线宽(µm)", DEFAULT_GRID_WIDTH)
                self.grid_spacing_edit = self._add_field(layout, card, "网格步距(µm)", DEFAULT_GRID_SPACING)
            else:
                self.hole_threshold_edit = self._add_field(
                    layout, card, "最大填孔阈值(µm)", DEFAULT_HOLE_THRESHOLD
                )

        elif self.tool_id == "fill_gap":
            self.gap_size_edit = self._add_field(layout, card, "网络间隙(µm)", DEFAULT_GAP_SIZE)

        elif self.tool_id == "teardrop":
            self.tear_copper_edit = self._add_field(layout, card, "泪滴到铜-单边(µm)", DEFAULT_TEARDROP_COPPER)
            self.tear_hole_edit = self._add_field(layout, card, "泪滴到孔-单边(µm)", DEFAULT_TEARDROP_HOLE)

        elif self.tool_id == "chamfer":
            self.chamfer_radius_edit = self._add_field(
                layout,
                card,
                "倒角半径 (µm)",
                DEFAULT_CHAMFER_RADIUS,
                tooltip="对应原工具「倒角角度」与 smooth_joints 检查表参数 pp_optimal_radius（默认 300 µm）",
            )

        elif self.tool_id == "smooth_copper":
            smooth_label = QLabel("模式选择", card)
            smooth_label.setProperty("role", "secondary")
            layout.addWidget(smooth_label)

            self.smooth_mode_control = SegmentedControl(_SMOOTH_OPTIONS, parent=card)
            self.smooth_mode_control.setToolTip("选择圆滑铜皮档位：较小=100 µm、适中=200 µm、较大=300 µm")
            layout.addWidget(self.smooth_mode_control)
            self._param_controls.append(self.smooth_mode_control)

        layout.addStretch(1)
        return card

    def _add_field(
        self,
        parent_layout: QVBoxLayout,
        parent: QWidget,
        label_text: str,
        default_value: str,
        *,
        tooltip: str = "",
    ) -> QLineEdit:
        block = QVBoxLayout()
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACING.xs)

        label = QLabel(label_text, parent)
        label.setProperty("role", "secondary")
        if tooltip:
            label.setToolTip(tooltip)
        block.addWidget(label)

        edit = QLineEdit(default_value, parent)
        mono_font = QFont(FONTS.mono)
        edit.setFont(mono_font)
        if tooltip:
            edit.setToolTip(tooltip)
        block.addWidget(edit)

        parent_layout.addLayout(block)
        self._param_controls.append(edit)
        return edit

    # ---------- 图层列表与勾选 ----------

    def _layer_meta_map(self) -> Dict[str, LayerMeta]:
        return {meta.name: meta for meta in self._context.layers}

    def _rebuild_layer_list(self) -> None:
        layers = self._context.copper_layers
        meta_map = self._layer_meta_map()
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _CopperLayerRow(
                name,
                meta_map.get(name),
                name in self._selected,
                self._on_toggle_layer,
                self.layer_list,
            ),
        )
        for _key, item in self._layer_card.items:
            hint = item.sizeHint()
            item.setSizeHint(hint.__class__(0, hint.height()))

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        if name in self._selected:
            self._selected.discard(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._selected = set(self._context.copper_layers)
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _selected_layers(self) -> Tuple[str, ...]:
        """严格按矩阵原序返回已勾选图层。"""
        return tuple(name for name in self._context.copper_layers if name in self._selected)

    # ---------- 模式与状态 ----------

    def _current_mode(self) -> str:
        if self.mode_control is None:
            return MODE_WHOLE
        return str(self.mode_control.currentData() or MODE_WHOLE)

    def _on_mode_changed(self, _mode: object = None) -> None:
        self._update_partial_hint()
        self._refresh_summary()

    def _update_partial_hint(self) -> None:
        if self.partial_hint_label is None:
            return
        is_partial = self._current_mode() == MODE_PARTIAL
        work_layer = (self._context.work_layer or "").strip()
        if work_layer:
            text = f"局部模式仅处理当前激活工作层：{work_layer}（请先在 Genesis 框选目标图元）"
        else:
            text = "局部模式仅处理当前激活工作层（未检测到激活工作层，请先在 Genesis 设定工作层后刷新）"
        self.partial_hint_label.setText(text)
        self.partial_hint_label.setVisible(is_partial)
        if self.partial_hint_box is not None:
            self.partial_hint_box.setVisible(is_partial)

    def _refresh_summary(self) -> None:
        total = len(self._context.copper_layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        badge_name = "countActive" if picked > 0 else "count"
        if self.count_label.property("badge") != badge_name:
            self.count_label.setProperty("badge", badge_name)
            repolish(self.count_label)

        locked = self._busy or self._needs_refresh
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not locked and self._context.ready and picked > 0)

        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif not locked:
            if self._current_mode() == MODE_PARTIAL and picked > 1:
                self._set_status(f"局部模式仅支持单层，当前已选 {picked} 层，请仅保留 1 层")
            elif picked > 0:
                self._set_status(f"待处理 {picked} 个{pool_label(self.tool_id)}")
            else:
                self._set_status(f"请至少勾选一个{pool_label(self.tool_id)}（共 {total} 层）")

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        locked = busy or self._needs_refresh
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.set_enabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not locked)
        for ctrl in self._param_controls:
            if hasattr(ctrl, "set_enabled"):
                ctrl.set_enabled(not locked)
            else:
                ctrl.setEnabled(not locked)
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled(not locked and self._context.ready and picked > 0)
            self.btn_ok.setText("执行中…" if busy else "确定")
        self._set_status(text or ("执行中…" if busy else ""))

    # ---------- 刷新与切 Step ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or self._needs_refresh:
            return
        self._reload_context(self.current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        previous_job = self._context.job.strip().casefold()
        selected = set(self._selected)
        self._clear_selection()
        self._needs_refresh = True

        def _on_loaded(context: CopperContext) -> None:
            self._needs_refresh = False
            if context.ready and previous_job and previous_job == context.job.strip().casefold():
                self._selected = {name for name in selected if name in context.copper_layers}
            else:
                self._selected.clear()
            self._rebuild_layer_list()
            self._update_partial_hint()
            self._set_busy(False)
            self._refresh_summary()

        self.reload_step_context(step, "正在读取图层…", _on_loaded)

    # ---------- 执行 ----------

    def _build_request(self, layers: Tuple[str, ...]) -> CopperRequest:
        def value(edit: Optional[QLineEdit], default: str) -> str:
            return (edit.text().strip() if edit is not None else "") or default

        mode = self._current_mode()
        work_layer = layers[0] if (mode == MODE_PARTIAL and len(layers) == 1) else self._context.work_layer
        return CopperRequest(
            job=self._context.job,
            step=self.current_step(),
            action=self.tool_id,
            mode=mode,
            work_layer=work_layer,
            layers=layers,
            suffix=value(self.suffix_edit, DEFAULT_SUFFIX),
            outline=self.outline_toggle.is_checked() if self.outline_toggle is not None else False,
            grid_width=value(self.grid_width_edit, DEFAULT_GRID_WIDTH),
            grid_spacing=value(self.grid_spacing_edit, DEFAULT_GRID_SPACING),
            hole_threshold=value(self.hole_threshold_edit, DEFAULT_HOLE_THRESHOLD),
            teardrop_copper=value(self.tear_copper_edit, DEFAULT_TEARDROP_COPPER),
            teardrop_hole=value(self.tear_hole_edit, DEFAULT_TEARDROP_HOLE),
            gap_size=value(self.gap_size_edit, DEFAULT_GAP_SIZE),
            chamfer_radius=value(self.chamfer_radius_edit, DEFAULT_CHAMFER_RADIUS),
            smooth_mode=(
                str(self.smooth_mode_control.currentData() or DEFAULT_SMOOTH_MODE)
                if self.smooth_mode_control is not None else DEFAULT_SMOOTH_MODE
            ),
        )

    def _on_run(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            self.show_error("未选择图层", f"请至少勾选一个要处理的{pool_label(self.tool_id)}。")
            return

        mode = self._current_mode()
        if mode == MODE_PARTIAL and len(layers) > 1:
            self._set_status(f"局部模式仅支持单层，当前已选 {len(layers)} 层")
            self.show_error(
                "局部模式限制",
                f"局部模式仅支持处理单个激活工作层，当前已勾选 {len(layers)} 层：{'、'.join(layers)}。\n"
                "请仅保留 1 个图层后重试，或切换为「整板」模式。",
            )
            return

        title = self._spec["title"]
        request = self._build_request(layers)
        self._set_busy(True, f"正在执行{title}…")

        def _on_ok(result: CopperResult) -> None:
            raw_msg = (result.message or "").strip()
            if not result.ok:
                detail = raw_msg or f"{title}执行失败。"
                self._set_busy(False, detail.splitlines()[0])
                self.status_label.setToolTip(detail)
                self.show_error(f"{title}失败", detail)
                return
            summary = raw_msg.splitlines()[0] if raw_msg else f"{title}完成"
            self._set_busy(False, summary)
            self.status_label.setToolTip(raw_msg or summary)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, f"{title}失败：{detail.splitlines()[0]}")
            self.status_label.setToolTip(detail)
            self.show_error(f"{title}失败", detail)

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        if self.mode_control is not None:
            self.mode_control._sync_styles()
            self.mode_control.update()
        if self.smooth_mode_control is not None:
            self.smooth_mode_control._sync_styles()
            self.smooth_mode_control.update()
        if self.outline_toggle is not None:
            self.outline_toggle.update()
