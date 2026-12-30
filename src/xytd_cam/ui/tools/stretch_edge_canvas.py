"""Stretch edge canvas."""

from __future__ import annotations

from typing import Callable, Dict, Optional, Sequence, Tuple
from PyQt5.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QPushButton, QSizePolicy, QWidget
from ..theme.tokens import COLORS, MOTION, RADII
from ..widgets.window_utils import is_reduced_motion_enabled, motion_duration

from .stretch_edge_paint import _fmt_mm, _StretchEdgePaint

_EDGE_KEYS: Tuple[str, ...] = ("top", "bottom", "left", "right")


class _StretchEdgeCanvas(_StretchEdgePaint, QWidget):
    """自绘拉边方位交互画布：空间映射四边点选、自动贴边容差感知带与等宽公式摘要。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_toggle_edge: Optional[Callable[[str], None]] = None,
        on_toggle_all: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._mode = "auto_near"
        self._ref_type = "profile"
        self._ref_layer = ""
        self._direction = "out"
        self._offset_mm = 0.3
        self._threshold_mm = 1.0
        self._selected_edges: Tuple[str, ...] = ("left",)
        self._profile_available = True
        self._mutex_hint = ""
        self._interactive = True
        self._hovered_edge: Optional[str] = None
        self._on_toggle_edge = on_toggle_edge
        self._on_toggle_all = on_toggle_all

        # 手动模式右上角「全选 / 清空」切换胶囊（支持 TabFocus 键盘流）
        self.select_all_btn = QPushButton("全选", self)
        self.select_all_btn.setProperty("variant", "inlineChip")
        self.select_all_btn.setAutoDefault(False)
        self.select_all_btn.setFocusPolicy(Qt.TabFocus)
        self.select_all_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.select_all_btn.clicked.connect(self._on_select_all_clicked)
        self.select_all_btn.setVisible(False)

        # 方向切换平滑插值（0.0 = out 向外扩, 1.0 = in 向内缩）
        self._dir_t: float = 0.0
        self._dir_anim = QVariantAnimation(self)
        self._dir_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._dir_anim.valueChanged.connect(self._on_dir_step)

        # 手动四边悬停高亮平滑强度
        self._edge_hover_t: Dict[str, float] = {k: 0.0 for k in _EDGE_KEYS}
        self._hover_anims: Dict[str, QVariantAnimation] = {}
        for key in _EDGE_KEYS:
            anim = QVariantAnimation(self)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.valueChanged.connect(lambda val, edge=key: self._on_hover_step(edge, val))
            self._hover_anims[key] = anim

        self.setMouseTracking(True)
        self.setMinimumSize(290, 260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def _on_dir_step(self, value: object) -> None:
        self._dir_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_hover_step(self, edge: str, value: object) -> None:
        self._edge_hover_t[edge] = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_direction(self, target: float) -> None:
        target = max(0.0, min(1.0, float(target)))
        diff = abs(target - self._dir_t)
        if diff <= 1e-4 and self._dir_anim.state() != QVariantAnimation.Running:
            self._dir_t = target
            return
        self._dir_anim.stop()
        if not self.isVisible() or is_reduced_motion_enabled():
            self._dir_t = target
            return
        dur = motion_duration(MOTION.normal, ratio=0.85 * max(0.25, diff))
        if dur <= 0:
            self._dir_t = target
            return
        self._dir_anim.setDuration(dur)
        self._dir_anim.setStartValue(self._dir_t)
        self._dir_anim.setEndValue(target)
        self._dir_anim.start()

    def _set_hovered_edge(self, edge: Optional[str]) -> None:
        if edge == self._hovered_edge:
            return
        self._hovered_edge = edge
        animate = self.isVisible() and not is_reduced_motion_enabled()
        for key in _EDGE_KEYS:
            target = 1.0 if key == edge else 0.0
            cur = self._edge_hover_t[key]
            anim = self._hover_anims[key]
            if abs(target - cur) <= 1e-4 and anim.state() != QVariantAnimation.Running:
                self._edge_hover_t[key] = target
                continue
            anim.stop()
            dur = motion_duration(MOTION.micro, ratio=max(0.3, abs(target - cur))) if animate else 0
            if dur <= 0:
                self._edge_hover_t[key] = target
            else:
                anim.setDuration(dur)
                anim.setStartValue(cur)
                anim.setEndValue(target)
                anim.start()
        self.update()

    def hideEvent(self, event) -> None:
        self._dir_anim.stop()
        self._dir_t = 0.0 if self._direction == "out" else 1.0
        for key, anim in self._hover_anims.items():
            anim.stop()
            self._edge_hover_t[key] = 0.0
        self._hovered_edge = None
        super().hideEvent(event)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = bool(enabled)
        self.select_all_btn.setEnabled(self._interactive)
        if not self._interactive:
            self._set_hovered_edge(None)
            self.setCursor(Qt.ArrowCursor)
        self.update()

    def _on_select_all_clicked(self) -> None:
        if self._interactive and self._mode == "manual_edges" and self._on_toggle_all is not None:
            self._on_toggle_all()

    def _position_select_all_btn(self) -> None:
        hint = self.select_all_btn.sizeHint()
        btn_w = max(48, hint.width())
        btn_h = max(22, min(26, hint.height()))
        self.select_all_btn.setGeometry(max(8, self.width() - btn_w - 8), 4, btn_w, btn_h)

    def _sync_select_all_btn(self) -> None:
        is_manual = self._mode == "manual_edges"
        all_selected = len(self._selected_edges) >= len(_EDGE_KEYS)
        self.select_all_btn.setText("清空" if all_selected else "全选")
        self.select_all_btn.setToolTip(
            "清空已选目标边" if all_selected else "一键选中上 / 下 / 左 / 右全部 4 条边"
        )
        self.select_all_btn.setEnabled(self._interactive)
        self.select_all_btn.setVisible(is_manual)
        self._position_select_all_btn()

    def _right_action_reserve(self) -> float:
        if self._mode == "manual_edges":
            return float(max(48, self.select_all_btn.width()) + 16)
        return 12.0

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_select_all_btn()

    def mutex_hint(self) -> str:
        return self._mutex_hint

    def set_state(
        self,
        *,
        mode: str,
        ref_type: str,
        ref_layer: str,
        direction: str,
        offset_mm: float,
        threshold_mm: float,
        selected_edges: Sequence[str],
        profile_available: Optional[bool],
        mutex_hint: str = "",
    ) -> None:
        self._mode = mode
        self._ref_type = ref_type
        self._ref_layer = (ref_layer or "").strip()
        self._direction = direction
        self._offset_mm = float(offset_mm)
        self._threshold_mm = float(threshold_mm)
        self._selected_edges = tuple(selected_edges)
        self._profile_available = profile_available
        self._mutex_hint = (mutex_hint or "").strip()
        if self._mode != "manual_edges":
            self._set_hovered_edge(None)
            self.setCursor(Qt.ArrowCursor)
        self._sync_select_all_btn()
        self._animate_direction(0.0 if direction == "out" else 1.0)
        tip = self.formula_text()
        if self._mutex_hint:
            tip = f"{tip}\n{self._mutex_hint}"
        self.setToolTip(tip)
        self.update()

    def formula_text(self) -> str:
        val = _fmt_mm(self._offset_mm)
        if self._ref_type == "none":
            verb = "向外扩" if self._direction == "out" else "向内缩"
            return f"目标：固定增量{verb} {val} mm"
        if self._ref_type == "layer":
            ref_name = self._ref_layer or "参考层"
        else:
            ref_name = "Profile"
        if self._is_flush_offset():
            return f"目标：与 {ref_name} 边齐平 0.000 mm"
        verb = "向外" if self._direction == "out" else "向内"
        return f"目标：相对 {ref_name} 边{verb} {val} mm"

    def _layout_geometry(self) -> Tuple[QRectF, QRectF, QRectF, QRectF, Dict[str, QRectF]]:
        w = float(self.width())
        h = float(self.height())
        outer = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))
        formula_h = 52.0 if self._mutex_hint else 32.0
        legend_h = 30.0
        formula_rect = QRectF(1.0, max(1.0, h - formula_h), max(1.0, w - 2.0), formula_h - 1.0)

        stage = QRectF(
            14.0,
            legend_h + 6.0,
            max(80.0, w - 28.0),
            max(80.0, h - formula_h - legend_h - 14.0),
        )
        margin_x = 34.0
        margin_y = 26.0
        avail_w = max(92.0, stage.width() - margin_x * 2.0)
        avail_h = max(76.0, stage.height() - margin_y * 2.0)
        rect_w = min(avail_w, avail_h * 1.32)
        rect_h = min(avail_h, rect_w / 1.15)
        cx, cy = stage.center().x(), stage.center().y()
        ref_rect = QRectF(cx - rect_w / 2.0, cy - rect_h / 2.0, rect_w, rect_h)

        inset = max(18.0, min(rect_w, rect_h) * 0.21)
        box_rect = ref_rect.adjusted(inset, inset, -inset, -inset)

        # 四边热区严格分离，确保四角零重叠
        horiz_w = max(44.0, box_rect.width() - 28.0)
        vert_h = max(36.0, box_rect.height() - 24.0)
        edge_rects = {
            "top": QRectF(cx - horiz_w / 2.0, box_rect.top() - 13.0, horiz_w, 26.0),
            "bottom": QRectF(cx - horiz_w / 2.0, box_rect.bottom() - 13.0, horiz_w, 26.0),
            "left": QRectF(box_rect.left() - 14.0, cy - vert_h / 2.0, 28.0, vert_h),
            "right": QRectF(box_rect.right() - 14.0, cy - vert_h / 2.0, 28.0, vert_h),
        }
        return outer, formula_rect, ref_rect, box_rect, edge_rects

    def _hit_edge(self, pos: QPointF) -> Optional[str]:
        if self._mode != "manual_edges" or not self._interactive:
            return None
        _outer, _formula, _ref, _box, edge_rects = self._layout_geometry()
        for key, rect in edge_rects.items():
            if rect.contains(pos):
                return key
        return None

    def mouseMoveEvent(self, event) -> None:
        hit = self._hit_edge(QPointF(event.pos()))
        self._set_hovered_edge(hit)
        self.setCursor(Qt.PointingHandCursor if hit is not None else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hovered_edge(None)
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._mode == "manual_edges" and self._interactive:
            hit = self._hit_edge(QPointF(event.pos()))
            if hit is not None and self._on_toggle_edge is not None:
                self._on_toggle_edge(hit)
                event.accept()
                return
        super().mousePressEvent(event)


    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer, formula_rect, ref_rect, box_rect, edge_rects = self._layout_geometry()

        # 1. 同心圆角底框与工程网格
        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.setBrush(QColor(COLORS.bg_canvas))
        painter.drawRoundedRect(outer, float(RADII.control), float(RADII.control))

        clip = QPainterPath()
        clip.addRoundedRect(
            outer.adjusted(1.0, 1.0, -1.0, -1.0),
            float(RADII.control - 1),
            float(RADII.control - 1),
        )
        painter.setClipPath(clip)

        grid_color = QColor(COLORS.brand_fg)
        grid_color.setAlpha(18)
        painter.setPen(QPen(grid_color, 1.0))
        step = 18
        w_int, h_int = self.width(), int(formula_rect.top())
        for x in range(step, w_int, step):
            painter.drawLine(QPointF(float(x), 0.0), QPointF(float(x), float(h_int)))
        for y in range(step, h_int, step):
            painter.drawLine(QPointF(0.0, float(y)), QPointF(float(w_int), float(y)))

        # 2. 图例、外层参考边界、核心模式图形与底部公式
        self._draw_legend(painter, float(self.width()))
        self._draw_reference_frame(painter, ref_rect)
        if self._mode == "auto_near":
            self._draw_auto_mode(painter, ref_rect, box_rect)
        else:
            self._draw_manual_mode(painter, ref_rect, box_rect, edge_rects)
        self._draw_formula_bar(painter, formula_rect)
        painter.end()
