"""工作台加载完成后，短屏下含窗框的工具窗口、正文和底栏都应可达。"""

import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QRect
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QScrollArea, QWidget

from xytd_cam.ui.widgets.compact_tool_body import _ToolFrameGuard
from xytd_cam.ui.dock.dock_ball import BALL_DIAMETER
from xytd_cam.ui.dock.dock_window import _default_window_factory
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import MOTION, SPACING
from xytd_cam.ui.dock.tool_skeleton_dialog import align_dialog_to_skeleton
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class CompactToolWindowTests(unittest.TestCase):
    compact = QRect(0, 0, 960, 520)
    normal = QRect(0, 0, 1920, 1040)
    controls = {
        "output_gerber": ("prefix_input", "netlist_cur_combo"),
        "output_drl": ("machine_input", "opt_mirror"),
        "add_mark_smt": ("edge_x_spin", "gko_frame_toggle"),
        "endhole": ("x_spin", "dir_combo"),
        "makedwg": ("search_input", "btn_frame_settings"),
        "makedwg_smt": ("btn_preview", "btn_frame_settings"),
        "gold_area": ("step_combo", "btn_copy"),
    }

    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    @contextmanager
    def _opened(self, tool, area, *, primary=None, minimum=None):
        screen = SimpleNamespace(availableGeometry=lambda: QRect(area), devicePixelRatio=lambda: 1.0)
        main = screen if primary is None else SimpleNamespace(
            availableGeometry=lambda: QRect(primary), devicePixelRatio=lambda: 1.0,
        )
        ball = QRect(area.left(), area.top(), BALL_DIAMETER, BALL_DIAMETER)
        dock = SimpleNamespace(
            isVisible=lambda: False, _target_screen=lambda: screen,
            floating_ball=SimpleNamespace(isVisible=lambda: True, frameGeometry=lambda: QRect(ball)),
        )
        anchor = area.bottomRight() - QPoint(300, 200)
        skeleton = SimpleNamespace(
            tool_id=tool, isVisible=lambda: True, pos=lambda: QPoint(anchor),
            frameGeometry=lambda: QRect(anchor.x(), anchor.y(), 280, 180),
        )
        service = _PreviewDockService().create_tool_service(tool)
        with (patch.object(QApplication, "primaryScreen", return_value=main),
              patch.object(QApplication, "screenAt", side_effect=lambda p: screen if area.contains(p) else main),
              patch("xytd_cam.ui.widgets.base_dialog.bring_to_front")):
            window = _default_window_factory(tool)(service, service.load_context())
            try:
                window.open_modeless()
                if minimum is not None:
                    window.setMinimumSize(minimum)
                original = window.size()
                # 与真实启动一致，首次 show 后立即对齐，随后布局通知可能抬高最小高度。
                align_dialog_to_skeleton(window, skeleton, dock)
                QTest.qWait(25)
                yield window, original
            finally:
                window.close()
                self.app.processEvents()

    def _visible(self, widget, area):
        self.assertTrue(widget.isVisible() and not widget.size().isEmpty())
        self.assertTrue(widget.visibleRegion().boundingRect().contains(widget.rect()), widget)
        rect = QRect(widget.mapToGlobal(QPoint()), widget.size())
        self.assertTrue(area.contains(rect), (area, rect))
        self.assertFalse(QRect(area.x(), area.y(), BALL_DIAMETER, BALL_DIAMETER).intersects(rect), rect)

    def _footer(self, window, area):
        self.assertTrue(area.contains(window.frameGeometry()), (area, window.frameGeometry()))
        self._visible(window.btn_ok, area)
        self._visible(window.btn_cancel, area)
        self.assertFalse(window.btn_cancel.geometry().intersects(window.btn_ok.geometry()))

    def _reach(self, widget, area):
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget, 0, 0)
                self.app.processEvents()
            parent = parent.parentWidget()
        self._visible(widget, area)

    def test_dxf_oversized_minimum_is_limited_to_scaled_work_area(self):
        for area in (QRect(0, 0, 1280, 680), QRect(0, 0, 1097, 594), self.compact):
            with self.subTest(area=area), self._opened(
                "output_dxf", area, minimum=self.normal.size(),
            ) as (window, _):
                borders = window.frameGeometry().size() - window.size()
                self.assertLessEqual(window.minimumWidth() + borders.width(), area.width())
                self.assertLessEqual(window.minimumHeight() + borders.height(), area.height())
                self._footer(window, area)

    def test_growth_clamps_all_edges_but_move_and_shrink_preserve_position(self):
        area = QRect(0, 0, 960, 520)
        screen = SimpleNamespace(availableGeometry=lambda: QRect(area))
        safe = area.adjusted(SPACING.xs, SPACING.xs, -SPACING.xs, -SPACING.xs)
        window = QWidget()
        self.addCleanup(window.close)
        window.resize(200, 150)
        window.show()
        guard = _ToolFrameGuard(window)
        with patch.object(QApplication, "screenAt", return_value=screen):
            for parked, growth in ((QPoint(-10, -12), (220, 140)), (QPoint(800, 400), (180, 170))):
                with self.subTest(parked=parked):
                    window.move(parked)
                    window.resize(180, 140)
                    self.assertEqual(window.frameGeometry().topLeft(), parked)
                    window.resize(*growth)
                    self.assertTrue(safe.contains(window.frameGeometry()), window.frameGeometry())
                    self.assertFalse(guard.adjusting)

    def test_compact_body_controls_and_footer_after_layout(self):
        for tool, names in self.controls.items():
            with self.subTest(tool=tool), self._opened(tool, self.compact) as (window, _):
                self._footer(window, self.compact)
                for name in names:
                    self._reach(getattr(window, name), self.compact)
                    self._footer(window, self.compact)

    def test_gerber_result_expansion_keeps_footer_and_scrolling(self):
        with self._opened("output_gerber", self.compact) as (window, _):
            window.show_result_banner("已生成图层。\n请核对输出目录内的文件。", "")
            QTest.qWait(MOTION.normal + 100)
            self._footer(window, self.compact)
            self._reach(window.result_text, self.compact)
            scrolls = [s for s in window.findChildren(QScrollArea)
                       if s.isVisible() and s.verticalScrollBar().maximum() > 0]
            self.assertTrue(scrolls, "两行结果展开后，超出可用高度的正文应可滚动")
            for scroll in scrolls:
                bar = scroll.verticalScrollBar()
                for end in (bar.maximum(), bar.minimum()):
                    bar.setValue(end)
                    self.app.processEvents()
                    self.assertEqual(bar.value(), end)
                    self._footer(window, self.compact)
            for widget in (window.prefix_input, window.netlist_cur_combo, window.result_text):
                self._reach(widget, self.compact)
                self._footer(window, self.compact)

    def test_tall_primary_does_not_determine_footer_on_short_secondary(self):
        secondary = QRect(-960, -110, 960, 520)
        for tool in ("makedwg", "output_drl"):
            with self.subTest(tool=tool), self._opened(tool, secondary, primary=self.normal) as (window, _):
                self._footer(window, secondary)
                self._reach(getattr(window, self.controls[tool][-1]), secondary)
                self._footer(window, secondary)

    def test_tgz_near_bottom_can_move_up_for_warning_or_result(self):
        for area in (self.compact, self.normal):
            for stage in ("warning", "result"):
                with self.subTest(area=area, stage=stage), self._opened("output_tgz", area) as (window, _):
                    self._footer(window, area)
                    # 允许初开时预留空间，也允许提示出现后再向上移动，不固定最终坐标。
                    if stage == "warning":
                        with patch.object(window.dir_card, "output_dir", return_value=""):
                            window._on_export()
                        label = window.validation_banner.label
                        self.assertIn("TGZ 输出目录", label.text())
                    else:
                        window.show_result_banner("导出成功：example.tgz", "")
                        label = window.result_text
                        self.assertIn("example.tgz", label.text())
                    QTest.qWait(MOTION.normal + 100)
                    self._visible(label, area)
                    self._footer(window, area)

    def test_mark_receipt_leaves_room_for_vertical_scrollbar(self):
        with self._opened("add_mark_smt", self.compact) as (window, _):
            message = "MARK 和 SMT 孔已添加。\n请核对目标图层及字符标注。"
            window._set_success(message)
            QTest.qWait(MOTION.normal + 100)
            self.assertEqual(window.status_banner.label.text(), message)
            self._visible(window.status_banner.label, self.compact)
            self._footer(window, self.compact)
            for scroll in window.findChildren(QScrollArea):
                if scroll.isVisible() and scroll.isAncestorOf(window.gko_frame_toggle):
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0,
                                     "收球后可用宽度足够，竖滚动条不应挤出横向滚动")
            self._reach(window.gko_frame_toggle, self.compact)
            self._reach(window.btn_reset, self.compact)
            self._footer(window, self.compact)

    def test_roomy_screen_and_short_dialog_keep_original_size(self):
        for tool, area in (("output_gerber", self.normal), ("gold_area", self.compact)):
            with self.subTest(tool=tool), self._opened(tool, area) as (window, original):
                self._footer(window, area)
                self.assertEqual(window.size(), original)
                self.assertFalse(any(s.verticalScrollBar().maximum() for s in window.findChildren(QScrollArea)
                                     if s.isVisible() and s.isAncestorOf(window.btn_refresh)))
