"""横幅收展、刷新旋钮与拉边交互画布动效单测。"""

from __future__ import annotations

import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEasingCurve, QVariantAnimation
from PyQt5.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from xytd_cam.ui.widgets.dialog_prompts import InlineConfirmBar, StatusBanner
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.tools.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.previews.preview import _PreviewLineCheckService, _PreviewOutputDxfService
from xytd_cam.ui.tools.stretch_edge_canvas import _StretchEdgeCanvas
from xytd_cam.ui.theme.window_effects import CollapsibleReveal, _RefreshSpinController, install_refresh_spin
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


def _pump_until(predicate, timeout_ms: int = 800) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QApplication.processEvents()
    return bool(predicate())


class MotionRevealCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._widgets = []

    def tearDown(self) -> None:
        for widget in reversed(self._widgets):
            if hasattr(widget, "wait_for_idle"):
                widget.wait_for_idle()
            widget.close()
        self._widgets.clear()
        QApplication.processEvents()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_collapsible_reveal_sync_visibility_interrupt_and_reduced_motion(self) -> None:
        host = self._track(QWidget())
        host.resize(320, 240)
        layout = QVBoxLayout(host)
        child = QFrame(host)
        child_layout = QVBoxLayout(child)
        child_layout.addWidget(QLabel("可收展横幅正文", child))
        reveal = CollapsibleReveal(child, host, enter_ms=140, exit_ms=100)
        layout.addWidget(reveal)
        layout.addStretch(1)

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            host.show()
            QApplication.processEvents()
            self.assertTrue(child.isHidden())
            self.assertFalse(reveal.is_revealed())

            # 展开立刻同步可见并启动动画
            reveal.set_revealed(True)
            self.assertFalse(child.isHidden())
            self.assertTrue(reveal.is_revealed())
            self.assertEqual(reveal._anim.state(), QVariantAnimation.Running)

            # 中途打断立即收起：内层立刻隐藏并切入收起动画
            reveal.set_revealed(False)
            self.assertTrue(child.isHidden())
            self.assertFalse(reveal.is_revealed())

            # 再中途打断重新展开，最终完整到位
            reveal.set_revealed(True)
            self.assertFalse(child.isHidden())
            self.assertTrue(
                _pump_until(lambda: reveal._anim.state() != QVariantAnimation.Running),
                "展开动画应在限定时间内完成",
            )
            self.assertGreater(reveal.height(), 0)
            self.assertEqual(reveal.height(), reveal._full_h)

            # 正常收起并完全隐藏外层
            reveal.set_revealed(False)
            self.assertTrue(child.isHidden())
            self.assertTrue(
                _pump_until(lambda: not reveal.isVisible() and reveal._anim.state() != QVariantAnimation.Running),
                "收起动画结束后应隐藏外层容器",
            )
            self.assertEqual(reveal.height(), 0)

        # 减动效开启：跳过动画直接到位
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            reveal.set_revealed(True)
            self.assertEqual(reveal._anim.state(), QVariantAnimation.Stopped)
            self.assertFalse(child.isHidden())
            self.assertGreater(reveal.height(), 0)

            reveal.set_revealed(False)
            self.assertEqual(reveal._anim.state(), QVariantAnimation.Stopped)
            self.assertTrue(child.isHidden())
            self.assertFalse(reveal.isVisible())

    def test_status_banner_motion_sync_visibility_and_reduced_motion(self) -> None:
        host = self._track(QWidget())
        host.resize(360, 180)
        layout = QVBoxLayout(host)
        banner = StatusBanner(host)
        layout.addWidget(banner)
        layout.addStretch(1)

        self.assertTrue(banner.isHidden())
        self.assertEqual(banner._reveal_anim.easingCurve().type(), QEasingCurve.OutCubic)

        # 父窗不可见时直接到位不启动动画
        banner.set_banner("warn", "不可见父窗提示")
        self.assertFalse(banner.isHidden())
        self.assertEqual(banner._reveal_anim.state(), QVariantAnimation.Stopped)
        self.assertAlmostEqual(banner._reveal, 1.0)
        banner.set_banner("info", "")
        self.assertTrue(banner.isHidden())

        host.show()
        QApplication.processEvents()
        with patch("xytd_cam.ui.widgets.dialog_prompts.is_reduced_motion_enabled", return_value=False), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False
        ):
            banner.set_banner("success", "已完成检查并生成结果")
            self.assertFalse(banner.isHidden())
            self.assertEqual(banner._reveal_anim.state(), QVariantAnimation.Running)
            self.assertFalse(banner.grab().isNull())
            self.assertTrue(
                _pump_until(lambda: banner._reveal_anim.state() != QVariantAnimation.Running),
                "StatusBanner 展开动画应结束",
            )
            self.assertAlmostEqual(banner._reveal, 1.0, places=3)
            banner.set_banner("info", "")
            self.assertTrue(banner.isHidden())

        with patch("xytd_cam.ui.widgets.dialog_prompts.is_reduced_motion_enabled", return_value=True), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True
        ):
            banner.set_banner("danger", "减动效告警")
            self.assertFalse(banner.isHidden())
            self.assertEqual(banner._reveal_anim.state(), QVariantAnimation.Stopped)
            self.assertAlmostEqual(banner._reveal, 1.0)

    def test_inline_confirm_bar_expands_unlocks_and_clears_immediately(self) -> None:
        host = self._track(QWidget())
        host.resize(420, 180)
        layout = QVBoxLayout(host)
        bar = InlineConfirmBar(host)
        layout.addWidget(bar)
        layout.addStretch(1)
        host.show()
        QApplication.processEvents()

        with patch("xytd_cam.ui.widgets.dialog_prompts.is_reduced_motion_enabled", return_value=False), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False
        ):
            bar.show_prompt("写入后不可撤销，请再次确认。")
            self.assertTrue(bar.isVisible())
            self.assertEqual(bar._reveal_anim.state(), QVariantAnimation.Running)
            self.assertTrue(
                _pump_until(lambda: bar._reveal_anim.state() != QVariantAnimation.Running),
                "InlineConfirmBar 展开动画应结束",
            )
            self.assertEqual(bar.maximumHeight(), 16777215)

            bar.clear_prompt()
            self.assertFalse(bar.isVisible())
            self.assertEqual(bar.maximumHeight(), 16777215)

        with patch("xytd_cam.ui.widgets.dialog_prompts.is_reduced_motion_enabled", return_value=True), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True
        ):
            bar.show_prompt("减动效确认提示")
            self.assertTrue(bar.isVisible())
            self.assertEqual(bar._reveal_anim.state(), QVariantAnimation.Stopped)
            self.assertEqual(bar.maximumHeight(), 16777215)
            bar.clear_prompt()
            self.assertFalse(bar.isVisible())

    def test_result_banner_and_line_check_detail_use_collapsible_reveal(self) -> None:
        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService())).dialog
        self.assertIsInstance(dxf._result_reveal, CollapsibleReveal)
        self.assertIs(dxf._result_reveal.child_widget, dxf.result_card)
        dxf.show()
        QApplication.processEvents()

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            dxf.show_result_banner("成功导出 2 个 DXF 文件", "D:/job/")
            self.assertFalse(dxf.result_card.isHidden())
            self.assertFalse(dxf.result_card.grab().isNull())
            self.assertTrue(_pump_until(lambda: dxf._result_reveal._anim.state() != QVariantAnimation.Running))

            dxf.hide_result_banner()
            self.assertTrue(dxf.result_card.isHidden())
            self.assertTrue(
                _pump_until(lambda: not dxf._result_reveal.isVisible()),
                "结果横幅收起动画结束后应隐藏外层",
            )

        lc = self._track(LineCheckWindow(_PreviewLineCheckService())).dialog
        self.assertIsInstance(lc._detail_reveal, CollapsibleReveal)
        self.assertIs(lc._detail_reveal.child_widget, lc._detail_box)
        self.assertTrue(lc._detail_box.isHidden())
        lc.show()
        QApplication.processEvents()

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            lc._toggle_detail()
            self.assertFalse(lc._detail_box.isHidden())
            self.assertTrue(_pump_until(lambda: lc._detail_reveal._anim.state() != QVariantAnimation.Running))
            lc._toggle_detail()
            self.assertTrue(lc._detail_box.isHidden())
            self.assertTrue(_pump_until(lambda: not lc._detail_reveal.isVisible()))

    def test_stretch_edge_canvas_direction_and_hover_motion(self) -> None:
        canvas = self._track(_StretchEdgeCanvas())
        canvas.resize(340, 280)

        # 未显示时切换方向直接到位
        canvas.set_state(
            mode="auto_near",
            ref_type="profile",
            ref_layer="",
            direction="in",
            offset_mm=0.3,
            threshold_mm=1.0,
            selected_edges=("left",),
            profile_available=True,
        )
        self.assertAlmostEqual(canvas._dir_t, 1.0)
        self.assertIn("向内", canvas.formula_text())

        canvas.show()
        QApplication.processEvents()
        with patch("xytd_cam.ui.tools.stretch_edge_canvas.is_reduced_motion_enabled", return_value=False), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False
        ):
            canvas.set_state(
                mode="manual_edges",
                ref_type="profile",
                ref_layer="",
                direction="out",
                offset_mm=0.5,
                threshold_mm=1.0,
                selected_edges=("top", "left"),
                profile_available=True,
            )
            self.assertEqual(canvas._dir_anim.state(), QVariantAnimation.Running)
            self.assertFalse(canvas.grab().isNull())
            self.assertTrue(_pump_until(lambda: canvas._dir_anim.state() != QVariantAnimation.Running))
            self.assertAlmostEqual(canvas._dir_t, 0.0, places=3)
            self.assertIn("向外", canvas.formula_text())

            canvas._set_hovered_edge("right")
            self.assertEqual(canvas._hover_anims["right"].state(), QVariantAnimation.Running)
            self.assertFalse(canvas.grab().isNull())
            self.assertTrue(_pump_until(lambda: canvas._hover_anims["right"].state() != QVariantAnimation.Running))
            self.assertAlmostEqual(canvas._edge_hover_t["right"], 1.0, places=3)

            canvas._set_hovered_edge(None)
            self.assertTrue(_pump_until(lambda: canvas._hover_anims["right"].state() != QVariantAnimation.Running))
            self.assertAlmostEqual(canvas._edge_hover_t["right"], 0.0, places=3)

        # 减动效开启：方向切换与悬停均立即直达
        with patch("xytd_cam.ui.tools.stretch_edge_canvas.is_reduced_motion_enabled", return_value=True), patch(
            "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True
        ):
            canvas.set_state(
                mode="manual_edges",
                ref_type="profile",
                ref_layer="",
                direction="in",
                offset_mm=0.5,
                threshold_mm=1.0,
                selected_edges=("top",),
                profile_available=True,
            )
            self.assertEqual(canvas._dir_anim.state(), QVariantAnimation.Stopped)
            self.assertAlmostEqual(canvas._dir_t, 1.0)
            canvas._set_hovered_edge("bottom")
            self.assertEqual(canvas._hover_anims["bottom"].state(), QVariantAnimation.Stopped)
            self.assertAlmostEqual(canvas._edge_hover_t["bottom"], 1.0)
            self.assertFalse(canvas.grab().isNull())

    def test_refresh_spin_controller_click_and_reduced_motion(self) -> None:
        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService())).dialog
        ctrl = dxf.btn_refresh.property("_xytd_refresh_spin")
        self.assertIsInstance(ctrl, _RefreshSpinController)
        # 幂等性校验
        self.assertIs(install_refresh_spin(dxf.btn_refresh, icon_name="refresh", size=13), ctrl)

        clicks = []
        btn = self._track(QPushButton("刷新"))
        btn.clicked.connect(lambda: clicks.append(1))
        spin = install_refresh_spin(btn, icon_name="refresh", size=13, duration_ms=100)
        btn.show()
        QApplication.processEvents()

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            btn.click()
            self.assertEqual(len(clicks), 1)
            self.assertEqual(spin._anim.state(), QVariantAnimation.Running)
            self.assertTrue(_pump_until(lambda: spin._anim.state() != QVariantAnimation.Running))
            self.assertAlmostEqual(spin._angle, 0.0)

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            btn.click()
            self.assertEqual(len(clicks), 2)
            self.assertEqual(spin._anim.state(), QVariantAnimation.Stopped)


if __name__ == "__main__":
    unittest.main()
