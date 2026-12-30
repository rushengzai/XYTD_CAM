"""线宽线距虚拟标尺几何规划、Genesis 临时标尺层与窗口交互测试。"""

from __future__ import annotations

import math
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.core.rpc_codec import decode_value, encode_value
from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.service import LineCheckService
from xytd_cam.modules.line_check.service import (
    GENESIS_TEXT_UNIT_MM,
    clear_ruler_layer,
    format_ruler_text,
    is_ruler_layer,
    plan_ruler,
    ruler_endpoints,
)
from xytd_cam.contracts import (
    LayerMeta,
    LineCheckContext,
    LineCheckLocateRequest,
    LineCheckLocateResult,
    LineCheckPlace,
    LineCheckResult,
)
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir

if __package__:
    from .line_check_fake import FakeGenesis
else:
    from line_check_fake import FakeGenesis


class RulerGeometryTests(unittest.TestCase):
    def test_plan_ruler_builds_outer_arrows_for_narrow_gap_and_inner_arrows_for_wide_gap(self):
        narrow = plan_ruler(1.0, 2.0, 1.0497, 2.0, size_mm=0.0497)
        self.assertIsNotNone(narrow)
        # 窄距：主线(1) + 端帽(2) + 外伸引线(2) + 外箭头翼(4) = 9 条线
        self.assertEqual(len(narrow.segments), 9)
        self.assertEqual(narrow.label.text, "0.0497mm")
        self.assertTrue(narrow.segments[0].symbol.startswith("r"))
        self.assertGreater(narrow.label.y, 2.0)

        wide = plan_ruler(0.0, 0.0, 0.400, 0.0, size_mm=0.400)
        self.assertIsNotNone(wide)
        # 宽距：主线(1) + 端帽(2) + 内箭头翼(4) = 7 条线
        self.assertEqual(len(wide.segments), 7)
        self.assertEqual(wide.label.text, "0.400mm")

    def test_plan_ruler_w_factor_uses_genesis_12mil_unit_for_crisp_text(self):
        for dist, span in ((0.035, 0.0), (0.050, 0.0), (0.100, 0.0), (0.200, 0.0), (1.000, 0.0), (0.050, 2.0)):
            with self.subTest(dist=dist, span=span):
                plan = plan_ruler(0.0, 0.0, dist, 0.0, size_mm=dist, span_mm=span)
                self.assertIsNotNone(plan)
                lbl = plan.label
                stroke_mm = lbl.w_factor * GENESIS_TEXT_UNIT_MM
                line_mm = int(plan.segments[0].symbol[1:]) / 1000.0
                self.assertGreaterEqual(lbl.w_factor, 0.004)
                self.assertGreaterEqual(stroke_mm, line_mm - 1e-9)
                self.assertLessEqual(stroke_mm, lbl.x_size * 0.16 + 1e-9)
                self.assertLessEqual(stroke_mm, lbl.y_size * 0.12 + 1e-9)

    def test_ruler_validation_and_rpc_round_trip(self):
        self.assertTrue(is_ruler_layer("xytd_lr_a1b2c3d4"))
        self.assertFalse(is_ruler_layer("gtl"))
        self.assertFalse(is_ruler_layer("xytd_lr_short"))
        self.assertEqual(format_ruler_text(0.05), "0.050mm")
        self.assertEqual(format_ruler_text(0.04972), "0.0497mm")

        place = LineCheckPlace("l2l", "gtl", "1.025", "2.0", 0, "job", "edit", "0.050", "0.2",
                               "1.000", "2.000", "1.050", "2.000")
        self.assertTrue(place.has_ruler)
        self.assertEqual(ruler_endpoints(place), (1.0, 2.0, 1.05, 2.0))
        coincident = LineCheckPlace("l2l", "gtl", "1", "2", 0, "job", "edit", "0", "0", "1", "2", "1", "2")
        self.assertIsNone(ruler_endpoints(coincident))

        req = LineCheckLocateRequest("spacing", place, 0, "job", "edit", ruler_layer="xytd_lr_12345678")
        self.assertEqual(decode_value(encode_value(req)), req)
        res = LineCheckLocateResult(True, "ok", ruler_layer="xytd_lr_12345678")
        self.assertEqual(decode_value(encode_value(res)), res)

    def test_geometry_analysis_populates_exact_p1_p2_for_width_and_spacing(self):
        # 两条带端焊盘的水平 4 mil 有效走线（宽 0.1016 mm），中心距 0.1516 mm → 走线净距 0.0500 mm
        # 6 mil 焊盘直径超过中心距，改用 5 mil 以保持两网分离。
        y_top = 0.1516 / 25.4
        text = (
            "#P 0 0 r5 P 0 ;.net_name=A\n"
            "#P 0.08 0 r5 P 0 ;.net_name=A\n"
            "#L 0 0 0.08 0 r4 P 0 ;.net_name=A\n"
            f"#P 0 {y_top:.10f} r5 P 0 ;.net_name=B\n"
            f"#P 0.08 {y_top:.10f} r5 P 0 ;.net_name=B\n"
            f"#L 0 {y_top:.10f} 0.08 {y_top:.10f} r4 P 0 ;.net_name=B"
        )
        run = Inspection("job", "edit", ("gtl",))
        run.raw["gtl"] = text
        run.boards["gtl"] = run._build("gtl")
        run.calculate([])
        report = run.result({"l2l": "Line to Line", "p2p": "Pad to pad"}, "0.254")
        self.assertTrue(report.width_place.has_ruler)
        wx1, wy1, wx2, wy2 = ruler_endpoints(report.width_place)
        self.assertAlmostEqual(math.hypot(wx2 - wx1, wy2 - wy1), 0.1016, places=4)
        l2l = next(f for f in report.findings if f.kind == "spacing" and f.category == "l2l")
        self.assertTrue(l2l.place.has_ruler)
        sx1, sy1, sx2, sy2 = ruler_endpoints(l2l.place)
        self.assertAlmostEqual(math.hypot(sx2 - sx1, sy2 - sy1), 0.05, places=4)


class RulerGenesisServiceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = temp_dir()
        self.addCleanup(self._tmp.cleanup)
        self.genesis = FakeGenesis(Path(self._tmp.name))
        self.genesis.active_job = "JobX"
        self.genesis.active_step = "edit"
        self.service = LineCheckService(self.genesis, "JobX", "edit")
        orig_com = self.genesis.com

        def extended_com(command, **params):
            if command == "create_layer":
                self.genesis.layers.append(
                    LayerMeta(params["layer"], params.get("context", "misc"), params.get("type", "signal"))
                )
            elif command == "get_select_count":
                self.genesis.commands.append((command, params))
                return "0", "3"
            return orig_com(command, **params)

        self.genesis.com = extended_com

    def test_locate_draws_reuses_clears_and_protects_target_layer(self):
        place = LineCheckPlace("Line to Line", "GTL", "1.0250", "2.0000", 0, "JobX", "edit", "0.0500", "0.2",
                               "1.0000000", "2.0000000", "1.0500000", "2.0000000")
        first = self.service.locate(LineCheckLocateRequest("spacing", place, 0, "JobX", "edit"))
        self.assertTrue(first.ok, first.message)
        self.assertTrue(is_ruler_layer(first.ruler_layer))
        self.assertIn("绘制虚拟标尺", first.message)
        self.assertIn("0.050mm", first.message)
        names = [cmd for cmd, _ in self.genesis.commands]
        self.assertEqual(names.count("create_layer"), 1)
        self.assertGreaterEqual(names.count("add_line"), 7)
        self.assertEqual(names.count("add_text"), 1)
        # 绘制结束后目标线路层必须是第 1 层且为工作层，标尺层为第 2 叠层
        displays = [p for c, p in self.genesis.commands if c == "display_layer"][-2:]
        self.assertEqual(displays[0], {"name": "GTL", "display": "yes", "number": "1"})
        self.assertEqual(displays[1], {"name": first.ruler_layer, "display": "yes", "number": "2"})
        works = [p["name"] for c, p in self.genesis.commands if c == "work_layer"]
        self.assertEqual(works[-1], "GTL")

        # 第二次定位同工单同 Step 应复用同一标尺层并先清空旧标尺图元
        second = self.service.locate(
            LineCheckLocateRequest("spacing", place, 0, "JobX", "edit", ruler_layer=first.ruler_layer)
        )
        self.assertTrue(second.ok, second.message)
        self.assertEqual(second.ruler_layer, first.ruler_layer)
        names2 = [cmd for cmd, _ in self.genesis.commands]
        self.assertEqual(names2.count("create_layer"), 1)
        self.assertIn("sel_delete", names2)

        # 手动清除标尺层
        cleared = self.service.clear_ruler("JobX", "edit", first.ruler_layer)
        self.assertTrue(cleared.ok, cleared.message)
        self.assertIn(first.ruler_layer, self.genesis.deleted)

    def test_clear_ruler_rejects_user_layer_and_switches_step_safely(self):
        self.assertEqual(clear_ruler_layer(self.genesis, "JobX", "edit", "GTL"), [])
        self.assertEqual(self.genesis.deleted, [])
        self.genesis.layers.append(LayerMeta("xytd_lr_abcdef12", "misc", "signal"))
        self.genesis.get_active_context = lambda *, live=False: ("JobX", "pnl")
        with self.assertRaises(RuntimeError):
            clear_ruler_layer(self.genesis, "JobX", "edit", "xytd_lr_abcdef12")
        self.assertEqual(self.genesis.deleted, [])

    def test_close_results_cleans_active_ruler_layer(self):
        place = LineCheckPlace("r2.754", "GTL", "1.0", "2.0", 0, "JobX", "edit", "0.070", "1.0",
                               "1.0", "1.965", "1.0", "2.035")
        located = self.service.locate(LineCheckLocateRequest("width", place, 0, "JobX", "edit"))
        self.assertTrue(located.ok)
        self.service.close_results("JobX", "edit", ruler_layer=located.ruler_layer)
        self.assertIn(located.ruler_layer, self.genesis.deleted)


class RulerWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def test_clear_ruler_button_shows_after_ruler_locate_and_clears_on_click(self):
        service = MagicMock()
        ctx = LineCheckContext("job", "edit", ("edit",), ("gtl",))
        place = LineCheckPlace("c2c", "gtl", "5.0", "6.0", 0, "job", "edit", "0.050", "0.2",
                               "4.975", "6.0", "5.025", "6.0")
        service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.050", 1, "0.070", 1,
            spacing_place=place, states=("检查通过",), warning_banner="检查通过", warning_level="success",
        )
        service.locate.return_value = LineCheckLocateResult(
            True, "已绘制虚拟标尺", ruler_layer="xytd_lr_a1b2c3d4"
        )
        service.clear_ruler.return_value = LineCheckLocateResult(True, "已清除虚拟标尺层 xytd_lr_a1b2c3d4")

        dlg = LineCheckWindow(service, ctx)
        self.addCleanup(dlg.close)
        self.assertFalse(dlg.btn_clear_ruler.isVisible())
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.btn_clear_ruler.isVisibleTo(dlg))
        self.assertTrue(dlg.btn_clear_ruler.isEnabled())
        dlg._on_clear_ruler()
        self.assertTrue(dlg.wait_for_idle())
        service.clear_ruler.assert_called_once_with("job", "edit", "xytd_lr_a1b2c3d4")
        self.assertFalse(dlg.btn_clear_ruler.isVisible())


if __name__ == "__main__":
    unittest.main()
