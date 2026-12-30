"""工具启动判断不需要创建 Qt 应用、连接宿主或等待线程。"""

import unittest
from types import SimpleNamespace

from xytd_cam.contracts import (
    FengbianContext, FengbianLayerStatus, FengbianRequest, LayerMeta, OriginContext, OriginRequest, OriginResult,
)
from xytd_cam.ui.dock.dock_window import direct_launch_action, launch_progress


class DockLaunchTests(unittest.TestCase):
    def test_legacy_fengbian_runs_only_with_complete_active_pairs(self):
        pair = FengbianLayerStatus("t", "t++", "gtl", True, True)
        partial = FengbianLayerStatus("b", "b++", "gbl", True, False)
        absent = FengbianLayerStatus("b", "b++", "gbl", False, False)
        for mode in ("pnl", "set"):
            tool = f"fengbian_{mode}"
            for pairs, ready in (((pair,), True), ((pair, absent), True), ((pair, partial), False),
                                 ((partial,), False), ((absent,), False), ((), False)):
                with self.subTest(mode=mode, pairs=pairs):
                    context = FengbianContext("J", "STEP", mode, tool, pairs)
                    expected = FengbianRequest("J", "STEP", mode) if ready else None
                    self.assertEqual(direct_launch_action(tool, context), expected)
            self.assertIsNone(direct_launch_action(tool, SimpleNamespace()))

    def test_select_pad_always_requests_one_work_layer_or_returns_an_error(self):
        tool = "select_pad"
        self.assertEqual(direct_launch_action(tool, OriginContext("J", "S", work_layer="GTL")),
                         OriginRequest("J", "S", tool, layers=("GTL",)))
        self.assertEqual(direct_launch_action(tool, OriginContext("J", "S")),
                         OriginResult(False, "请先指定工作层。"))
        failed = OriginContext("J", "S", work_layer="GTL", error_message="活动页已切换")
        self.assertEqual(direct_launch_action(tool, failed), OriginResult(False, failed.error_message))

    def test_delete_only_returns_success_when_context_ready_without_exact_suffix(self):
        tool = "delete_plus_layers"
        self.assertIsNone(direct_launch_action(tool, OriginContext("", "")))
        for name, opens in (("gtl+++", True), ("gtl++++", False), ("gtl++", False), ("+++", False)):
            with self.subTest(name=name):
                context = OriginContext("J", "S", layers=(LayerMeta(name, "misc", "document", "none"),))
                expected = None if opens else OriginResult(True, "当前料号没有以三个加号结尾的图层。")
                self.assertEqual(direct_launch_action(tool, context), expected)
        self.assertIsNone(direct_launch_action("makedwg", object()))

    def test_progress_copies_keys_or_line_memory_before_worker_start(self):
        for tool in ("prepare_origin", "makedwg", "makedwg_smt"):
            entries = {("job", "edit"): object(), ("job", "set"): object()}
            snapshot = launch_progress(tool, entries)
            entries.clear()
            self.assertEqual(snapshot, ((("job", "edit"), ("job", "set")), None))
        for tool in ("line_check", "analyze_width_spacing"):
            self.assertEqual(launch_progress(tool, {}), ((), {}))
            memory = {"job": "J", "last_step": "set"}
            snapshot = launch_progress(tool, memory)
            memory.clear()
            self.assertEqual(snapshot, ((), {"job": "J", "last_step": "set"}))
        self.assertEqual(launch_progress("select_pad", {"job": "other"}), ((), None))
