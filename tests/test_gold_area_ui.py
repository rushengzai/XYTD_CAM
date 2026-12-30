"""计算金面积前端精修单测：切 Step 重检、缺层禁用、顶部横幅归口与主数值点击复制。"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import unittest

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication

from xytd_cam.contracts import GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta
from xytd_cam.ui.tools.gold_area_window import GoldAreaWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app

_ROOT = Path(__file__).resolve().parents[1]
_UI_TARGETS = (
    "src/xytd_cam/ui/tools/endhole_window.py",
    "src/xytd_cam/ui/tools/endhole_diagram.py",
    "src/xytd_cam/ui/tools/gold_area_window.py",
)
_FULL_LAYERS = (
    LayerMeta("gtl", "board", "signal", "top"),
    LayerMeta("gbl", "board", "signal", "bottom"),
    LayerMeta("ct", "board", "solder_mask", "top"),
    LayerMeta("cb", "board", "solder_mask", "none"),
)


class _StepAwareGoldAreaService:
    def __init__(self, contexts_by_step, area_by_step=None) -> None:
        self.contexts_by_step = dict(contexts_by_step)
        self.area_by_step = dict(area_by_step or {})
        self.loaded_steps = []
        self.compute_calls = []

    def load_context(self, step=None) -> GoldAreaContext:
        self.loaded_steps.append(step)
        key = (step or "pnl").lower()
        return self.contexts_by_step[key]

    def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
        self.compute_calls.append((request.job, request.step))
        area = self.area_by_step.get(request.step.lower(), 12845.62)
        return GoldAreaResult(
            True,
            request.step,
            area,
            round(area / 10000.0, 6),
            "mm2",
            f"Exposed area = {area:g} mm2",
            message=f"{request.step} 裸露铜面积计算完成",
        )


class GoldAreaUiRefinementTests(unittest.TestCase):
    def setUp(self) -> None:
        self._app = ensure_qt_app()
        self._windows = []

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            win.close()
            win.deleteLater()
        self._app.processEvents()

    def _track(self, win: GoldAreaWindow) -> GoldAreaWindow:
        self._windows.append(win)
        return win

    def test_gold_window_factory_does_not_load_service_or_genesis(self) -> None:
        code = """
import sys
sys.path.insert(0, 'src')
from xytd_cam.ui.dock.dock_window import _default_window_factory
window = _default_window_factory('gold_area')
if not callable(window):
    raise RuntimeError('missing gold area window')
forbidden = {'xytd_cam.modules.gold_area', 'xytd_cam.modules.gold_area_backup', 'xytd_cam.core.genesis_client'}
if loaded := forbidden.intersection(sys.modules):
    raise RuntimeError(sorted(loaded))
"""
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], cwd=_ROOT,
                              capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_preview_message_display_and_copy_agree(self) -> None:
        from xytd_cam.ui.previews.preview import _PreviewGoldAreaService

        service = _PreviewGoldAreaService()
        context = service.load_context()
        result = service.compute(GoldAreaRequest(context.job, context.step))
        self.assertEqual(result.message, "pnl 裸露铜面积 1.2846 dm²（12,845.62 mm²）")
        dlg = self._track(GoldAreaWindow(service, context=context))
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.status_label.text(), result.message)
        self.assertEqual(dlg.area_value_label.text(), "1.2846")
        self.assertEqual(dlg.area_sub_label.text(), "= 12,845.62 mm²")
        dlg.btn_copy.click()
        self.assertEqual(QApplication.clipboard().text(), f"{context.job.upper()} pnl 沉镀金面积 1.2846 dm²（12,845.62 mm²）")

    def test_step_switch_reloads_context_and_resets_stale_result_when_missing_layers(self) -> None:
        svc = _StepAwareGoldAreaService(
            {
                "pnl": GoldAreaContext(
                    "JOB_A", "pnl", ("edit", "pnl"), _FULL_LAYERS, True, (),
                    active_sides=(("gtl", "ct"), ("gbl", "cb")),
                ),
                "edit": GoldAreaContext(
                    "JOB_A", "edit", ("edit", "pnl"), (), True, ("ct", "cb"),
                ),
            },
            area_by_step={"pnl": 12845.62},
        )
        dlg = self._track(GoldAreaWindow(svc))
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.area_value_label.text(), "1.2846")
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertTrue(dlg.status_banner.isHidden())

        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(svc.loaded_steps[-1], "edit")
        self.assertEqual(dlg.area_value_label.text(), "—")
        self.assertFalse(dlg.btn_copy.isEnabled())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("缺少必需层", dlg.btn_ok.toolTip())
        self.assertFalse(dlg.status_banner.isHidden())
        self.assertEqual(dlg.status_banner.level, "danger")
        self.assertIn("缺少必需层", dlg.status_banner.label.text())
        self.assertEqual(svc.compute_calls, [("JOB_A", "pnl")])

        # 未就绪时快捷键/直接调用 _on_compute 也不应下发计算
        dlg._on_compute()
        self.assertEqual(svc.compute_calls, [("JOB_A", "pnl")])

    def test_no_pnl_warning_routes_to_top_status_banner(self) -> None:
        svc = _StepAwareGoldAreaService(
            {
                "pnl": GoldAreaContext(
                    "JOB_B", "edit", ("edit",), _FULL_LAYERS, False, (),
                    active_sides=(("gtl", "ct"), ("gbl", "cb")),
                ),
            },
            area_by_step={"edit": 2500.0},
        )
        dlg = self._track(GoldAreaWindow(svc))
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.status_banner.isHidden())
        self.assertEqual(dlg.status_banner.level, "warn")
        self.assertIn("未找到拼板 Step", dlg.status_banner.label.text())
        self.assertTrue(dlg.btn_ok.isEnabled())

    def test_clicking_area_value_copies_plain_number_with_feedback(self) -> None:
        svc = _StepAwareGoldAreaService(
            {
                "pnl": GoldAreaContext(
                    "JOB_C", "pnl", ("edit", "pnl"), _FULL_LAYERS, True, (),
                    active_sides=(("gtl", "ct"), ("gbl", "cb")),
                ),
            },
            area_by_step={"pnl": 12845.62},
        )
        dlg = self._track(GoldAreaWindow(svc))
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.area_value_label.text(), "1.2846")

        pos = QPoint(4, 4)
        event = QMouseEvent(
            QMouseEvent.MouseButtonRelease, pos, pos, Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
        )
        dlg.area_value_label.mouseReleaseEvent(event)
        self.assertEqual(QApplication.clipboard().text(), "1.2846")
        self.assertFalse(dlg.copy_toast_badge.isHidden())
        self.assertEqual(dlg.copy_toast_badge.text(), "已复制")
        self.assertIn("已复制", dlg.status_label.text())

        # 右上角复制结果按钮仍复制完整摘要文本
        dlg.btn_copy.click()
        self.assertIn("沉镀金面积 1.2846 dm²", QApplication.clipboard().text())

    def test_no_inline_font_size_or_char_icons_in_target_files(self) -> None:
        forbidden_icons = ("▾", "▴", "●", "○", "✓")
        for rel_path in _UI_TARGETS:
            text = (_ROOT / rel_path).read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"font-size\s*:", text),
                f"{rel_path} 不应包含内联 font-size",
            )
            for ch in forbidden_icons:
                self.assertNotIn(ch, text, f"{rel_path} 不应包含字符图标 {ch!r}")


if __name__ == "__main__":
    unittest.main()
