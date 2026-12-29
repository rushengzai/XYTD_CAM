"""取整窗口的图层行、刀具选择框和预览行。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional, Tuple

from PyQt5.QtCore import QEasingCurve, QEvent, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QWidget



def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name in ("compensated_size", "needs_compensation"):
        from xytd_cam.modules.drill import resize
        return getattr(resize, name)
    if name in ("format_mm",):
        from xytd_cam.modules.drill import table
        return getattr(table, name)
    raise AttributeError(name)


def parse_target_um(raw: str) -> Tuple[Optional[int], str]:
    """校验毫米目标孔径文本（正数、最多 3 位小数），返回 (微米值, 错误说明)。"""
    text = (raw or "").strip()
    if not text:
        return None, ""
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None, "请输入以 mm 为单位的正数（最多 3 位小数）"
    if not value.is_finite() or value <= 0:
        return None, "请输入以 mm 为单位的正数（最多 3 位小数）"
    scaled = value * 1000
    if scaled != scaled.to_integral_value():
        return None, "孔径最多 3 位小数（步进 0.001 mm）"
    return int(scaled), ""

from .base_dialog import repolish
from xytd_cam.contracts import DrillAnalysisRequest, DrillResizeLayerInfo, SlotTool
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .layer_controls import paint_animated_checkbox
from .tokens import COLORS, MOTION, RADII, SPACING
from .window_effects import motion_duration


class _ResizeCheckBox(DrillLayerCheckBox):
    tooltip = "勾选后选中该层全部需要补偿的刀"


class _ResizeLayerRow(DrillLayerRow):
    row_name = "resizeLayerRow"
    check_type = _ResizeCheckBox

    def __init__(self, info: DrillResizeLayerInfo, need_count: int, valid_count: int, checked: bool,
                 previewing: bool, unread: bool, on_toggle, on_preview, parent: Optional[QWidget] = None,
                 *, read_only: bool = False) -> None:
        super().__init__(info, checked, previewing, on_toggle, on_preview, parent)
        self._read_only, self._need_count, self._valid_count, self._unread = read_only, int(need_count), int(valid_count), bool(unread)
        row = self.layout()
        self.need_badge = QLabel("", self)
        self.total_badge = QLabel("", self)
        self.total_badge.setProperty("badge", "monoNeutral")
        row.addWidget(self.need_badge)
        row.addWidget(self.total_badge)
        self._apply_badges()

    def _apply_badges(self) -> None:
        if self._unread:
            self.need_badge.setText("读取失败"); repolish(self.need_badge, badge="danger")
            self.need_badge.setToolTip("该层刀具表读取失败，请刷新重试")
            self.total_badge.setText("请刷新"); self.setToolTip("该层刀具表读取失败，无法勾选补偿")
        elif self._read_only:
            self.need_badge.setText("只读"); repolish(self.need_badge, badge="warn")
            self.total_badge.setText(f"{self._valid_count} 把刀")
        elif self._need_count:
            self.need_badge.setText(f"需补偿 {self._need_count}"); repolish(self.need_badge, badge="brand")
            self.need_badge.setToolTip("该层有非 0.05 mm 整数倍的钻孔刀需要就近取整")
            self.total_badge.setText(f"{self._valid_count} 把刀"); self.setToolTip("")
        else:
            self.need_badge.setText("无需补偿"); repolish(self.need_badge, badge="monoNeutral")
            self.need_badge.setToolTip("该层没有可安全取整的圆孔刀")
            self.total_badge.setText(f"{self._valid_count} 把刀" if self._valid_count else "无钻刀")
            self.setToolTip("该层没有可安全取整的圆孔刀，点击行查看各刀状态")
        self.check_box.setEnabled(self.isEnabled() and self._can_check())

    def set_metrics(self, info: DrillResizeLayerInfo, need_count: int, valid_count: int, unread: bool = False) -> None:
        self.info, self._need_count, self._valid_count, self._unread = info, int(need_count), int(valid_count), bool(unread)
        self._apply_badges()
        self.refresh_visuals()

    def _can_check(self) -> bool:
        return not self._read_only and not self._unread and self._need_count > 0


class _ToolCheckBox(QWidget):
    """单刀勾选自绘复选框：复用 paint_animated_checkbox，统一渐绘与按压手感。"""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = self._pressed = False
        self._check_progress = 1.0 if self._checked else 0.0
        self._pop_t = 0.0
        self.setFixedSize(28, 28)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._check_anim_obj: Optional[QVariantAnimation] = None

    def _ensure_check_anim(self) -> QVariantAnimation:
        if self._check_anim_obj is None:
            anim = QVariantAnimation(self)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.valueChanged.connect(self._on_check_step)
            self._check_anim_obj = anim
        return self._check_anim_obj

    @property
    def _check_anim(self) -> QVariantAnimation:
        return self._ensure_check_anim()

    def _on_check_step(self, value: object) -> None:
        self._check_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        target = bool(checked)
        if self._checked == target:
            return
        self._checked = target
        end_v = 1.0 if target else 0.0
        if self._check_anim_obj is not None:
            self._check_anim_obj.stop()
        dur = motion_duration(MOTION.normal, ratio=abs(end_v - self._check_progress), min_ms=65) if self.isVisible() else 0
        if dur > 0:
            anim = self._ensure_check_anim()
            anim.setDuration(dur)
            anim.setStartValue(self._check_progress)
            anim.setEndValue(end_v)
            anim.start()
        else:
            self._check_progress = end_v
            self.update()
        self.toggled.emit(self._checked)

    is_checked = isChecked
    set_checked = setChecked

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self._sync_enabled_visuals()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.EnabledChange:
            self._sync_enabled_visuals()
        super().changeEvent(event)

    def _sync_enabled_visuals(self) -> None:
        if not self.isEnabled():
            self._hovered = self._pressed = False
        self.setCursor(QCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor))
        self.update()

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered or self._pressed:
            self._hovered = self._pressed = False
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False
            self.update()
            if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self.setChecked(not self._checked)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        paint_animated_checkbox(
            painter, float(self.width()) / 2.0, float(self.height()) / 2.0,
            progress=self._check_progress, pop_t=self._pop_t,
            press_t=1.0 if (self._pressed and self.isEnabled()) else 0.0,
            hovered=self._hovered and self.isEnabled(), enabled=self.isEnabled(),
            check_color=COLORS.brand_on_primary,
        )
        painter.end()


class _ResizePreviewRow(QFrame):
    """右侧刀具预览行：刀号 + 形状 + 补偿前孔径 → 目标孔径编辑 + 单刀勾选。"""

    def __init__(self, layer: str, tool: SlotTool, checked: bool, on_toggle, parent: Optional[QWidget] = None,
                 *, editable: bool = False, target_um: Optional[int] = None, raw_text: Optional[str] = None,
                 on_target=None, read_only: bool = False, col_widths: Tuple[int, int] = (34, 46)) -> None:
        from xytd_cam.modules.drill.resize import compensated_size, needs_compensation
        from xytd_cam.modules.drill.table import format_mm

        super().__init__(parent)
        self.layer = layer
        self.tool = tool
        self._read_only = read_only
        self._editable = bool(editable and not read_only and tool.shape == "hole")
        self._on_toggle, self._on_target = on_toggle, on_target
        default_target = compensated_size(tool.drill_size_um) if needs_compensation(tool.drill_size_um) else tool.drill_size_um
        self._target_um = int(target_um) if (self._editable and target_um is not None) else default_target
        self._has_change = self._needs = self._editable and self._target_um != tool.drill_size_um
        self._reason_text = ""
        self.setObjectName("resizePreviewRow")
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm + 2, SPACING.xs + 2, SPACING.sm + 2, SPACING.xs + 2)
        self.setMinimumHeight(SPACING.lg * 2 + SPACING.sm)
        row.setSpacing(SPACING.sm)

        num_w, shape_w = col_widths
        self.number_label = QLabel(f"#{tool.number}", self)
        self.number_label.setProperty("role", "monoSmall")
        self.number_label.setFixedWidth(num_w)
        row.addWidget(self.number_label)

        self.shape_label = QLabel("槽孔" if tool.shape == "slot" else "圆孔", self)
        self.shape_label.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
        self.shape_label.setAlignment(Qt.AlignCenter)
        self.shape_label.setFixedWidth(shape_w)
        row.addWidget(self.shape_label)

        self.before_label = QLabel(format_mm(tool.drill_size_um), self)
        self.before_label.setProperty("role", "mono")
        self.before_label.setMinimumWidth(52)
        self.before_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.before_label, 0, Qt.AlignVCenter)

        if self._editable:
            arrow = QLabel("→", self); arrow.setProperty("role", "secondary")
            row.addWidget(arrow, 0, Qt.AlignVCenter)
            shown = raw_text if raw_text is not None else format_mm(self._target_um)
            self.target_edit = QLineEdit(shown, self)
            self.target_edit.setObjectName("resizeTargetEdit")
            self.target_edit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.target_edit.setFixedWidth(90); self.target_edit.setMaxLength(10)
            self.target_edit.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.target_edit.textChanged.connect(self._on_target_text_changed)
            self.target_edit.editingFinished.connect(self._on_target_finished)
            row.addWidget(self.target_edit, 0, Qt.AlignVCenter)
            unit = QLabel("mm", self)
            unit.setProperty("role", "secondary")
            row.addWidget(unit, 0, Qt.AlignVCenter)
            self.after_label, self.skip_badge = self.target_edit, None
            self._on_target_text_changed(shown)
        else:
            self.target_edit = None
            skip = "只读" if read_only else ("槽孔不改" if tool.shape == "slot" else (
                "目标为零" if compensated_size(tool.drill_size_um) == 0 else "整档"))
            self.skip_badge = QLabel(skip, self); self.skip_badge.setProperty("badge", "monoNeutral")
            self.skip_badge.setToolTip(skip + "，保持原值")
            row.addWidget(self.skip_badge, 0, Qt.AlignVCenter)
            self.after_label = self.skip_badge

        row.addStretch(1)
        self.reason = QLabel(self); self.reason.setProperty("badge", "warn")
        self.reason.setMaximumWidth(156); self.reason.hide()
        row.addWidget(self.reason)
        self.check_box = _ToolCheckBox(bool(checked) and self._has_change, self)
        self.check_box.setEnabled(self._has_change)
        self.check_box.setToolTip("勾选该刀按目标孔径写入" if self._has_change else "目标孔径与当前一致，修改数值后可参与写入")
        self.check_box.setVisible(self._has_change)
        self.check_box.toggled.connect(self._on_toggled)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)
        self._sync_tooltip(); self.apply_theme_style()

    def apply_theme_style(self) -> None:
        self.update()
        self.check_box.update()

    def paintEvent(self, _event) -> None:
        if self._reason_text:
            bg, accent = COLORS.status_warn_bg, COLORS.status_warn_border
        elif self.check_box.isChecked() and self._has_change:
            bg, accent = COLORS.bg_selected, COLORS.brand_primary
        else:
            bg, accent = COLORS.bg_canvas, ""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        path = QPainterPath()
        path.addRoundedRect(rect, float(RADII.badge), float(RADII.badge))
        painter.fillPath(path, QColor(bg))
        if accent:
            painter.setClipPath(path)
            painter.fillRect(QRectF(0.0, 0.0, 3.0, rect.height()), QColor(accent))
        painter.end()

    def _sync_tooltip(self, reason: str = "") -> None:
        self.setToolTip(reason)
        if self.target_edit is not None:
            delta = self._target_um - self.tool.drill_size_um
            tip = f"可编辑目标孔径（mm），变化 {delta:+g} µm" if delta else "可编辑目标孔径（mm），当前保持原孔径"
            self.target_edit.setToolTip(reason or tip)

    def set_target(self, target_um: float) -> None:
        """外部回写格式化后的目标孔径（µm），不触发提交回调。"""
        from xytd_cam.modules.drill.table import format_mm

        if self.target_edit is None:
            return
        self._target_um = target_um
        self._has_change = self._editable and target_um != self.tool.drill_size_um
        self._needs = self._has_change
        self.target_edit.blockSignals(True)
        self.target_edit.setText(format_mm(target_um))
        self.target_edit.blockSignals(False)
        self.check_box.setToolTip("勾选该刀按目标孔径写入" if self._has_change else "目标孔径与当前一致，修改数值后可参与写入")
        self._sync_tooltip()

    def _on_target_text_changed(self, text: str) -> None:
        if self.target_edit is None:
            return
        _um, err = parse_target_um(text)
        repolish(self.target_edit, invalid="true" if err else "false")
        if err:
            self.target_edit.setToolTip(err)
        else:
            self._sync_tooltip(self._reason_text)

    def _on_target_finished(self) -> None:
        if self._on_target is not None and self.target_edit is not None:
            self._on_target(self.layer, self.tool.number, self.target_edit.text().strip())

    def set_reason(self, reason: str) -> None:
        self._reason_text = reason or ""
        short = reason.split(" · ")[0] if reason else ""
        if short and len(short) > 14:
            short = short.split("（")[0].strip()
        self.reason.setText(short)
        self.reason.setVisible(bool(reason))
        self.reason.setToolTip(reason)
        allow = self._has_change and not reason
        self.check_box.setEnabled(allow)
        self.check_box.setVisible(allow)
        self._sync_tooltip(reason)
        self.apply_theme_style()

    def _on_toggled(self, checked: bool) -> None:
        self.apply_theme_style()
        self._on_toggle(self.layer, self.tool.number, bool(checked))

    def set_checked(self, checked: bool) -> None:
        target = bool(checked) and self.needs_compensation
        if self.is_checked() != target:
            self.check_box.blockSignals(True)
            self.check_box.setChecked(target)
            self.check_box.blockSignals(False)
        self.apply_theme_style()

    def is_checked(self) -> bool:
        return self.check_box.isChecked()

    @property
    def needs_compensation(self) -> bool:
        return self._needs


class _DrillResizeInteractionMixin:
    """目标孔径即时编辑与最小孔距虚拟标尺定位/清除交互。"""

    def _on_reset_targets(self) -> None:
        if self._busy or self._needs_refresh:
            return
        if not self._custom_targets and not self._custom_errors and not self._custom_inputs:
            return
        self._custom_targets.clear()
        self._custom_errors.clear()
        self._custom_inputs.clear()
        self._cancel_confirm()
        self._reset_selection()
        if self._preview_layer:
            self._render_preview(self._preview_layer, self._tools_of(self._preview_layer))
        self._recalculate()

    def _on_target_changed(self, layer: str, number: int, text: str) -> None:
        if self._busy or self._needs_refresh:
            return
        key = (layer, number)
        raw = (text or "").strip()
        tool = next((item for item in self._tools_of(layer) if item.number == number), None)
        if tool is None or key not in self._tool_index.editable_holes:
            self._custom_targets.pop(key, None)
            self._custom_errors[key] = "该刀具不支持修改目标孔径"
            self._custom_inputs[key] = raw
            self._cancel_confirm()
            self._recalculate()
            return
        target, err = parse_target_um(raw)
        if err:
            self._custom_targets.pop(key, None)
            self._custom_errors[key] = err
            self._custom_inputs[key] = raw
            self._wanted.add(key)
            self._cancel_confirm()
            self._recalculate()
            return
        self._custom_errors.pop(key, None)
        self._custom_inputs.pop(key, None)
        if target is None or target == tool.drill_size_um:
            self._custom_targets.pop(key, None)
            self._wanted.discard(key)
            shown = tool.drill_size_um
        else:
            self._custom_targets[key] = target
            self._wanted.add(key)
            shown = target
        for row in self._preview_rows:
            if row.layer == layer and row.tool.number == number:
                row.set_target(shown)
                break
        self._cancel_confirm()
        self._recalculate()

    def _commit_pending_targets(self) -> None:
        from xytd_cam.modules.drill.table import format_mm

        for row in self._preview_rows:
            if row.target_edit is None:
                continue
            key = (row.layer, row.tool.number)
            text = row.target_edit.text().strip()
            if text != format_mm(row._target_um) or key in self._custom_errors:
                self._on_target_changed(row.layer, row.tool.number, text)

    def _projected_size(self, layer: str, number: int, current_um: float) -> float:
        from xytd_cam.modules.drill.resize import compensated_size

        target = self._custom_targets.get((layer, number))
        return target if target is not None else compensated_size(current_um)

    def _clear_active_ruler_quietly(self) -> None:
        ruler, clear_fn = self._ruler_layer, getattr(self._service, "clear_ruler", None)
        if not ruler or not callable(clear_fn):
            return
        self._ruler_layer = ""
        try:
            clear_fn(self._context.job, self._context.step, ruler)
        except Exception:
            pass
        self._update_locate_state()

    def _on_locate(self) -> None:
        loc = getattr(self, "_analysis_loc", None)
        if self._busy or (self._needs_refresh and self._context.ready) or loc is None:
            return
        req = DrillAnalysisRequest(**{**loc.__dict__, "ruler_layer": self._ruler_layer})
        self._set_busy(True, "正在定位最小孔距位置…", stale_diameters=False)

        def _on_ok(result) -> None:
            self._ruler_layer = (getattr(result, "ruler_layer", "") or "").strip()
            msg = (result.message or "定位完成").strip()
            self._set_busy(False, msg, stale_diameters=False)
            self.feedback_banner.set_banner("info" if result.ok else "warn", "" if result.ok else msg)
            self._set_status(msg.splitlines()[0], msg)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, "定位失败", stale_diameters=False)
            self.feedback_banner.set_banner("danger", detail)
            self._set_status(detail.splitlines()[0], detail)

        self.run_async(lambda: self._service.locate(req), on_success=_on_ok, on_error=_on_err)

    def _on_clear_ruler(self) -> None:
        if self._busy or not self._ruler_layer:
            return
        ruler = self._ruler_layer
        self._set_busy(True, "正在清除虚拟标尺…", stale_diameters=False)

        def _on_ok(result) -> None:
            self._ruler_layer = (getattr(result, "ruler_layer", "") or "").strip()
            self._set_busy(False, (result.message or "已清除虚拟标尺").strip(), stale_diameters=False)
            if not result.ok:
                self.feedback_banner.set_banner("warn", (result.message or "已清除虚拟标尺").strip())

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "清除标尺失败", stale_diameters=False)
            self.feedback_banner.set_banner("danger", str(exc).strip() or exc.__class__.__name__)

        self.run_async(lambda: self._service.clear_ruler(self._context.job, self._current_step(), ruler), on_success=_on_ok, on_error=_on_err)
