"""批量拉边的临时层归属、切页、写入范围及失联后手动刷新。"""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.origin.common import find_profile_path
from xytd_cam.modules.stretch_edge import _find_profile_path, StretchEdgeService
from xytd_cam.contracts import LayerMeta, StretchEdgeRequest, StretchEdgeResult


def _box(x=0):
    return "\n".join(f"#L {x + a} {b} {x + c} {d} r100 P 0"
                     for a, b, c, d in ((0, 0, 10, 0), (10, 0, 10, 10), (10, 10, 0, 10), (0, 10, 0, 0)))


class _Editor(GenesisClient):
    def __init__(self, fault=""):
        super().__init__(Mock())
        self.fault = fault
        self.page, self.units = "edit", "inch"
        self.work = "ct"
        self.affected = ["old", "ct"]
        self.foreign = f"__xytd_prof_{os.getpid()}"
        self.rows = [LayerMeta("ct", "board", "solder_mask", "top"),
                     LayerMeta(self.foreign, "board", "rout", "none")]
        self.calls = []
        self.temp = ""
        self.selection = _box()
        self.reads = 0
        self.profile_reads = 0
        self.service = StretchEdgeService(self, "job", "edit")

    def get_active_context(self, *, live=False):
        assert live
        return "job", self.page

    def list_layers(self, job, **kwargs):
        return tuple(self.rows)

    def list_steps(self, job, **kwargs):
        return "edit", "other"

    def do_info_text(self, args, units="mm"):
        if args.endswith(" -o select"):
            self.reads += 1
            if self.reads > 1 and self.fault == "reselect":
                return _box(55)
            return self.selection
        assert f"/{self.temp} -d FEATURES" in args
        if "/other/" in args:
            return _box() if self.fault == "other_content" else f"### Layer - {self.temp} features data ###"
        self.profile_reads += 1
        return _box(12 if self.fault == "external" and self.profile_reads > 1 else 0)

    def do_info(self, args, units="mm"):
        if args.endswith("name+polarity"):
            return {"gROWname": [r.name for r in self.rows], "gROWpolarity": ["positive"] * len(self.rows)}
        if args.endswith("FEAT_HIST"):
            return {"gFEAT_HISTtotal": "0" if "/other/" in args and self.fault != "other_content" else "4"}
        if args.endswith("PROF_LIMITS"):
            return {f"gPROF_LIMITS{k}": value for k, value in
                    zip(("xmin", "ymin", "xmax", "ymax"), (0, 0, 10, 10))}
        raise AssertionError(args)

    def com(self, cmd, **kw):
        self.calls.append((cmd, self.page, kw))
        if cmd == "get_units":
            return "0", self.units
        if cmd == "units":
            if kw["type"] == "inch" and self.fault in ("restore", "double"):
                return "91", "unit restore rejected"
            self.units = kw["type"]
        if cmd == "get_work_layer":
            return "0", self.work
        if cmd == "work_layer":
            self.work = kw["name"]
        if cmd == "get_disp_layers":
            return "0", "old ct"
        if cmd == "get_affect_layer":
            return "0", " ".join(self.affected)
        if cmd == "affected_layer":
            if kw["mode"] == "all":
                self.affected.clear()
            else:
                self.affected.append(kw["name"])
        if cmd == "profile_to_rout":
            self.temp = kw["layer"]
            if self.fault in ("unknown", "unsupported"):
                return ("10004" if self.fault == "unknown" else "8"), ""
            self.rows.append(LayerMeta(self.temp, "board", "rout", "none"))
            if self.fault == "unowned":
                return "8", "external layer"
        if cmd == "delete_layer":
            if self.fault == "leak":
                return "13", "cleanup denied"
            if self.fault != "silent":
                self.rows = [r for r in self.rows if r.name != kw["layer"]]
        if cmd == "get_select_count":
            if self.fault == "switch":
                self.page = "other"
            return "0", str(len(self.selection.splitlines()))
        if cmd == "sel_delete":
            if self.fault == "noop":
                return "0", ""
            self.selection = ""
            if self.fault == "lost":
                self._communication_error = "no reply"
                raise GenesisCommunicationError("no reply")
        if cmd == "add_line":
            if self.fault == "midway":
                self.page = "other"
            if self.fault == "double" and self.count("add_line") == 2:
                return "77", "redraw rejected"
        return "0", ""

    def count(self, cmd):
        return sum(name == cmd for name, _, _ in self.calls)

    def run(self, ref="none"):
        request = StretchEdgeRequest("job", "edit", "ct", mode="manual_edges", ref_type=ref, edges=("left",))
        return self.service.run(request)


class ProbeTests(unittest.TestCase):
    def test_saved_profile_search_order_and_legacy_alias(self):
        self.assertIs(_find_profile_path, find_profile_path)
        roots = ("explicit", "jobs", "jobs/fw/jobs", "env/fw/jobs", "configured/fw/jobs",
                 "C:/genesis/fw/jobs", "D:/genesis/fw/jobs", "E:/genesis/fw/jobs")
        paths = [Path(root) / "board/steps/edit/profile" for root in roots]
        with (
            patch("xytd_cam.modules.origin.common.os") as system,
            patch("xytd_cam.modules.origin.common.configured_genesis_dir", return_value="configured") as config,
            patch.object(Path, "is_file", autospec=True) as exists,
        ):
            system.environ = {"XYTD_GENESIS_JOBS_DIR": "jobs", "GENESIS_DIR": "env"}
            for index, target in enumerate([*paths, None]):
                with self.subTest(target=target):
                    exists.reset_mock()
                    config.reset_mock()
                    exists.side_effect = lambda path, expected=target: path == expected
                    self.assertEqual(find_profile_path(Path("explicit"), "board", "edit"), target)
                    self.assertEqual([item.args[0] for item in exists.call_args_list], paths[:index + 1])
                    self.assertEqual(config.call_count, int(index >= 3))

    def test_only_new_profile_layer_is_deleted(self):
        editor = _Editor()
        before = tuple(editor.rows)
        ctx = editor.service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.profile_source, "live_profile")
        self.assertNotEqual(editor.temp, editor.foreign)
        self.assertEqual([kw["layer"] for cmd, _, kw in editor.calls if cmd == "delete_layer"], [editor.temp])
        self.assertEqual(tuple(editor.rows), before)

    def test_unknown_creation_or_unconfirmed_cleanup_disables_execution(self):
        for fault in ("unknown", "unowned", "external", "other_content", "silent", "leak"):
            with self.subTest(fault=fault):
                editor = _Editor(fault)
                ctx = editor.service.load_context()
                self.assertFalse(ctx.ready)
                self.assertFalse(ctx.profile_available)
                self.assertIn(editor.temp, ctx.error_message)
                self.assertEqual(editor.count("profile_to_rout"), 1)
                self.assertEqual(editor.count("delete_layer"), int(fault in ("leak", "silent")))
                self.assertEqual(editor.count("sel_delete"), 0)

    def test_cleanup_failure_stops_before_delete(self):
        editor = _Editor("leak")
        result = editor.run("profile")
        self.assertFalse(result.ok)
        self.assertIn(editor.temp, result.message)
        self.assertEqual(editor.count("sel_delete"), 0)
        self.assertEqual(editor.count("add_line"), 0)

    @patch("xytd_cam.modules.stretch_edge._find_profile_path", return_value=None)
    def test_unavailable_profile_with_clean_matrix_allows_limits_fallback(self, find):
        editor = _Editor("unsupported")
        ctx = editor.service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.profile_source, "prof_limits")
        self.assertIn("回退", ctx.warning_message)
        self.assertEqual(editor.count("delete_layer"), 0)
        find.assert_called_once()


class WriteTests(unittest.TestCase):
    def test_same_count_different_page_or_different_selection_blocks_delete(self):
        for fault in ("switch", "reselect"):
            with self.subTest(fault=fault):
                editor = _Editor(fault)
                result = editor.run()
                self.assertFalse(result.ok)
                self.assertIn("切换" if fault == "switch" else "内容已变化", result.message)
                self.assertEqual(editor.count("sel_delete"), 0)
                self.assertEqual(editor.count("add_line"), 0)
                self.assertFalse([c for c in editor.calls if c[1] == "other" and c[0] == "units"])

    def test_switch_during_redraw_cannot_apply_following_commands_on_other_page(self):
        editor = _Editor("midway")
        result = editor.run()
        self.assertFalse(result.ok)
        self.assertIn("重绘成功 1/4", result.message)
        self.assertEqual(editor.count("add_line"), 1)
        self.assertFalse([c for c in editor.calls if c[1] == "other" and not c[0].startswith("get_")])

    def test_delete_without_reply_has_no_retry_or_redraw(self):
        editor = _Editor("lost")
        result = editor.run()
        self.assertFalse(result.ok)
        self.assertIn("删除 4 条原线未确认", result.message)
        self.assertIn("勿重复执行", result.message)
        self.assertEqual(editor.count("sel_delete"), 1)
        self.assertEqual(editor.count("add_line"), 0)

    def test_delete_ack_with_remaining_selection_stops_redraw(self):
        editor = _Editor("noop")
        result = editor.run()
        self.assertFalse(result.ok)
        self.assertIn("未确认选区已清空", result.message)
        self.assertEqual(editor.count("sel_delete"), 1)
        self.assertEqual(editor.count("add_line"), 0)

    def test_retains_both_partial_write_and_restoration_error(self):
        editor = _Editor("double")
        result = editor.run()
        self.assertFalse(result.ok)
        self.assertEqual(editor.count("add_line"), 2)
        self.assertEqual(result.modified_boxes, 0)
        for detail in ("redraw rejected", "已删除 4", "重绘成功 1/4", "第 2 条线未确认", "unit restore rejected"):
            self.assertIn(detail, result.message)

    def test_restoration_failure_preserves_completed_box_count(self):
        editor = _Editor("restore")
        result = editor.run()
        self.assertFalse(result.ok)
        self.assertEqual((result.processed_boxes, result.modified_boxes, result.moved_edges), (1, 1, 1))
        self.assertIn("重绘成功 4/4", result.message)
        self.assertIn("恢复 Genesis 单位", result.message)


class ReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from xytd_cam.ui.widgets.window_utils import ensure_qt_app
        cls.app = ensure_qt_app()

    def test_failed_run_and_failed_refresh_require_new_context(self):
        from xytd_cam.ui.previews.preview import _PreviewStretchEdgeService
        from xytd_cam.ui.tools.stretch_edge_window import StretchEdgeWindow
        ready = _PreviewStretchEdgeService("ready").load_context()
        for failure in (StretchEdgeResult(False, message="清理失败"), RuntimeError("失联")):
            with self.subTest(failure=failure):
                service = Mock()
                service.run.side_effect = [failure]
                service.load_context.side_effect = [
                    RuntimeError("失联"), replace(ready, ready=False, step="pnl", error_message="层归属未确认"), ready,
                ]
                window = StretchEdgeWindow(service, ready)
                window.show_error = Mock()
                try:
                    self.assertTrue(window.btn_ok.isEnabled())
                    window._on_confirm()
                    self.assertTrue(window.wait_for_idle())
                    window.show_error.assert_called_once()
                    for index in (1, 2, 3):
                        self.assertFalse(window.btn_ok.isEnabled())
                        self.assertTrue(window.btn_refresh.isEnabled())
                        window._on_confirm()
                        window._on_refresh()
                        self.assertTrue(window.wait_for_idle())
                        self.assertEqual(service.load_context.call_count, index)
                    self.assertTrue(window.btn_ok.isEnabled())
                    service.run.assert_called_once()
                finally:
                    window.close()
