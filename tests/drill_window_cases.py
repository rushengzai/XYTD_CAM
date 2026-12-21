"""钻孔窗口的双主题、选择、写回与复核交互。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules import drill_analysis as da
from xytd_cam.modules.drill_analysis import DrillAnalysisService
from xytd_cam.modules.drill_clearance import clearances
from xytd_cam.ui.contracts import (
    DrillAnalysisContext, DrillAnalysisResult, DrillBigSmallContext, DrillBigSmallResult,
    DrillClearance, DrillResizeContext, DrillResizeLayerInfo, DrillResizePick, DrillResizeResult,
    DrillSpacingFinding, SlotTool,
)

if __package__:
    from .drill_fakes import FakeDrillGenesis, ROOT
    from .drill_resize_cases import ClearanceTests
else:
    from drill_fakes import FakeDrillGenesis, ROOT
    from drill_resize_cases import ClearanceTests


class DrillWindowsUiTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self._tracked = []

    def tearDown(self):
        for widget in reversed(self._tracked):
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass

    def _track(self, win):
        self._tracked.append(win)
        return win

    def test_no_qmessagebox_or_hardcoded_white_in_drill_windows(self):
        for rel in (
            "src/xytd_cam/ui/drill_big_small_window.py",
            "src/xytd_cam/ui/drill_widgets.py",
            "src/xytd_cam/ui/drill_resize_window.py",
            "src/xytd_cam/ui/drill_resize_layout.py",
            "src/xytd_cam/ui/drill_resize_rows.py",
            "src/xytd_cam/ui/drill_analysis_window.py",
        ):
            source = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("QMessageBox", source, rel)
            self.assertNotIn("#FFFFFF", source, rel)

    def test_drill_layer_mouse_targets_separate_preview_from_selection(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService, _PreviewSlotAddOneService
        from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow

        for dialog, name, initial in (
            (self._track(SlotAddOneWindow(_PreviewSlotAddOneService())), "pth", ("f01",)),
            (self._track(DrillResizeWindow(_PreviewDrillResizeService())), "1.txt", ()),
        ):
            with self.subTest(window=type(dialog).__name__):
                self.assertTrue(dialog.wait_for_idle())
                if isinstance(dialog, DrillResizeWindow):
                    dialog._clear_selection()
                row = dialog._rows[name]
                self.assertEqual(dialog._selected_layers(), initial)
                QTest.mouseClick(row, Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertEqual(dialog._preview_layer, name)
                self.assertTrue(row.is_previewing())
                self.assertFalse(dialog._rows["f01"].is_previewing())
                self.assertEqual(dialog._selected_layers(), initial)
                QTest.mouseClick(row.check_box, Qt.RightButton)
                self.assertFalse(row.is_checked())
                QTest.mouseClick(row.check_box, Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertEqual(dialog._selected_layers(), initial + (name,))
                self.assertTrue(row.is_checked())
                self.assertTrue(row.check_box.is_checked())
                QTest.mouseClick(dialog._rows["f01"], Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertFalse(row.is_previewing())
                self.assertEqual(dialog._selected_layers(), initial + (name,))

    def test_drill_layer_badges_and_enablement_survive_busy_state(self):
        from xytd_cam.ui.contracts import SlotLayerInfo
        from xytd_cam.ui.drill_resize_window import _ResizeLayerRow
        from xytd_cam.ui.slot_add_one_window import _SlotLayerRow
        from xytd_cam.ui.window_utils import ensure_qt_app

        app = ensure_qt_app()
        slot = self._track(_SlotLayerRow(SlotLayerInfo("pth", 2, 0), False, False, None, None))
        info = DrillResizeLayerInfo("pth", 2, 2)
        resize = self._track(_ResizeLayerRow(info, 0, 2, False, False, False, None, None))
        for row in (slot, resize):
            row.setEnabled(False)
            self.assertFalse(row.check_box.isEnabled())
            row.setEnabled(True)
        self.assertEqual(slot.slot_badge.text(), "无槽孔刀")
        self.assertTrue(slot.check_box.isEnabled())
        self.assertEqual(resize.need_badge.text(), "无需补偿")
        self.assertFalse(resize.check_box.isEnabled())
        resize.set_metrics(info, 1, 2, unread=True)
        self.assertEqual(resize.need_badge.text(), "读取失败")
        self.assertFalse(resize.check_box.isEnabled())
        resize.set_metrics(info, 1, 2)
        self.assertEqual(resize.need_badge.text(), "需补偿 1")
        self.assertTrue(resize.check_box.isEnabled())
        app.processEvents()

    def test_drill_big_small_window_handles_success_and_partial_failure(self):
        from xytd_cam.ui.drill_big_small_window import DrillBigSmallWindow
        from xytd_cam.ui.preview import _PreviewDrillBigSmallService

        win = self._track(DrillBigSmallWindow(_PreviewDrillBigSmallService()))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.max_value_label.text(), "2.000")
        self.assertEqual(win.min_value_label.text(), "0.200")
        self.assertEqual(win.result_badge.property("badge"), "countActive")
        win.on_theme_changed("dark")

        class _PartialFailSvc:
            def load_context(self, step=None):
                return DrillBigSmallContext("JobX", "edit", ("edit",), ("f01", "1.txt"))

            def run(self, _req):
                return DrillBigSmallResult(
                    False, "edit", ("f01",), details=("1.txt：读取刀具表失败",),
                    failed_layers=("1.txt",), message="edit：部分钻孔层读取失败（1.txt）",
                )

        fail_win = self._track(DrillBigSmallWindow(_PartialFailSvc()))
        self.assertTrue(fail_win.wait_for_idle())
        self.assertEqual(fail_win.result_badge.property("badge"), "danger")
        self.assertFalse(fail_win.alert_banner.isHidden())
        self.assertEqual(fail_win.max_value_label.text(), "—")

    def test_diameter_projection_recomputes_extremes_and_browsing_preserves_picks(self):
        from dataclasses import replace
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        ctx = ClearanceTests()._context((135, 165), [])
        ctx = replace(ctx, diameters=ctx.diameters + (("aux", ((7, 140), (9, 160))), ("empty", ())))
        win = self._track(DrillResizeWindow(object(), ctx))
        (low, high), (local_low, local_high) = win.diameter_labels
        self.assertIn("0.135 → 0.140", low.text())
        self.assertIn("f01 #1 → aux #7", low.text())
        self.assertIn("0.165 → 0.160", high.text())
        self.assertIn("f01 #2 → aux #9", high.text())
        self.assertIn("0.135 → 0.150", local_low.text())
        self.assertIn("0.165 → 0.150", local_high.text())
        win.diameter_layer.setCurrentText("aux")
        self.assertIn("0.140", local_low.text())
        self.assertEqual(win._picked, {("f01", 1), ("f01", 2)})
        win.diameter_layer.setCurrentText("empty")
        self.assertIn("无在用刀具", local_high.text())
        win._on_preview_layer("f01")
        self.assertEqual(win.diameter_layer.currentText(), "f01")
        win._clear_selection()
        self.assertIn("0.135", low.text())
        self.assertIn("0.165", high.text())
        self.assertNotIn("→", high.text())
        win._display_context(replace(ctx, diameters=ctx.diameters + (("failed", None),)))
        self.assertEqual(low.text(), "—")
        self.assertIn("failed", win.diameter_scope.toolTip())
        self.assertIn("0.135", local_low.text())
        self.assertTrue(win.btn_ok.isEnabled())
        win._lock_after_failure("写后结果未知", "请刷新")
        self.assertEqual(local_low.text(), "—")
        self.assertFalse(win.diameter_layer.isEnabled())

    def test_resize_diameter_browsing_available_with_failed_spacing(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        ctx = DrillResizeContext("JobX", "edit", ("edit",), error_message="检查不完整",
                                 analysis=DrillAnalysisResult(False, "edit", incomplete=True),
                                 diameters=(("f01", ((7, 100),)), ("aux", ((25, 1600),))))
        win = self._track(DrillResizeWindow(object(), ctx))
        self.assertIn("检查未通过", win.empty_label.text())
        self.assertEqual(win.empty_label.text(), win.preview_empty.text())
        self.assertTrue(win.diameter_layer.isEnabled())
        win.diameter_layer.setCurrentText("aux")
        self.assertIn("1.600", win.diameter_labels[1][1].text())
        self.assertIn("0.100", win.diameter_labels[0][0].text())
        self.assertFalse(win.btn_ok.isEnabled())
        self.assertFalse(win._picked)

    def test_fractional_tool_has_visible_delta_and_only_locks_on_failed_inspection(self):
        from dataclasses import replace
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        ctx = DrillResizeContext("JobX", "edit", ("edit",), (DrillResizeLayerInfo("f01", 1, 1),),
                                 (("f01", (SlotTool(1, "hole", 250.14, 250.14),)),),
                                 snapshot="checked", analysis=DrillAnalysisResult(True, "edit"),
                                 diameters=(("f01", ((1, 250.14),)),))
        win = self._track(DrillResizeWindow(object(), ctx))
        self.assertTrue(win.btn_ok.isEnabled())
        self.assertIn("0.25014 → 0.250", win.diameter_labels[0][0].text())
        self.assertEqual(win._preview_rows[0].before_label.text(), "0.25014")
        self.assertEqual(win._preview_rows[0].after_label.text(), "→ 0.250 mm")
        self.assertIn("-0.14", win._preview_rows[0].after_label.toolTip())
        win._display_context(replace(ctx, snapshot="", error_message="图元未读全"))
        self.assertEqual(win._rows["f01"].need_badge.text(), "只读")
        self.assertIn("只读", win.preview_badge.text())
        self.assertIn("禁止写入", win.analysis_label.text())
        self.assertEqual(win._preview_rows[0].before_label.text(), "0.25014")
        self.assertFalse(win.btn_ok.isEnabled())

    def test_resize_index_reuses_context_and_preserves_matrix_and_numeric_order(self):
        from xytd_cam.ui import drill_resize_window as resize

        layers = (DrillResizeLayerInfo("b", 3, 3), DrillResizeLayerInfo("a", 1, 1))
        tools = tuple(SlotTool(n, "hole", 200, size) for n, size in ((25, 201), (9, 200), (3, 245)))
        context = DrillResizeContext("J", "edit", ("edit",), layers, (("a", tools[:1]), ("b", tools)),
                                     analysis=DrillAnalysisResult(True, "edit"), snapshot="preview")
        win = self._track(resize.DrillResizeWindow(object(), context))
        win._select_all()
        with patch.object(resize, "_need_numbers", wraps=resize._need_numbers) as scan:
            for _ in range(3):
                win._refresh_summary()
                self.assertEqual(win._picked_picks(), (DrillResizePick("b", 3), DrillResizePick("b", 25),
                                                       DrillResizePick("a", 25)))
            self.assertEqual(scan.call_count, 0)
        win._display_context(DrillResizeContext("J", "edit", ("edit",), layers,
                                               (("b", tools[1:2]), ("a", ())),
                                               analysis=DrillAnalysisResult(True, "edit"), snapshot="fresh"))
        win._select_all()
        self.assertEqual(win._picked_picks(), ())
        self.assertFalse(win.btn_ok.isEnabled())
        self.assertFalse(win._is_unread("a"))
        self.assertEqual(win._tools_of("b"), tools[1:2])

    def test_resize_partial_read_requires_full_recheck_before_write(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService

        service = _PreviewDrillResizeService()
        ctx = service.load_context()
        partial = DrillResizeContext(ctx.job, ctx.step, ctx.steps, ctx.layers,
                                     ctx.tools_by_layer[:1], "未读全", unread_layers=("1.txt",))
        win = self._track(DrillResizeWindow(service, partial))
        self.assertTrue(win._is_unread("1.txt"))
        self.assertFalse(win.btn_ok.isEnabled())
        with patch.object(service, "load_context", wraps=service.load_context) as rpc:
            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            self.assertFalse(win._is_unread("1.txt"))
            self.assertEqual(win._need_numbers("1.txt"), (1,))
            win._on_preview_layer("f01")
            self.assertEqual(win._need_numbers("f01"), (1,))
            win._on_preview_layer("1.txt")
            self.assertTrue(win.wait_for_idle())
            rpc.assert_called_once()

    def test_drill_resize_window_inline_confirm_failure_lock_and_step_reset(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService

        svc = _PreviewDrillResizeService()
        win = self._track(DrillResizeWindow(svc))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(win._picked_picks()), 2)
        self.assertIn("0.125 → 0.150", win.diameter_labels[0][0].text())
        self.assertTrue(win.btn_ok.isEnabled())
        win._clear_selection()
        self.assertFalse(win.btn_ok.isEnabled())

        # 全选可补偿 -> 首次点执行进入内联确认态（不直接写入）
        win._select_all()
        self.assertEqual(len(win._picked_picks()), 2)
        self.assertTrue(win.btn_ok.isEnabled())
        win._on_apply()
        self.assertTrue(win._confirming)
        self.assertFalse(win.confirm_bar.isHidden())
        self.assertEqual(win.btn_ok.text(), "确认写入")

        # 取消确认恢复
        win._cancel_confirm()
        self.assertFalse(win._confirming)
        self.assertTrue(win.confirm_bar.isHidden())
        self.assertEqual(win.btn_ok.text(), "执行补偿")

        # 再次点执行 -> 点确认写入 -> 完成写后刷新复核闭环
        win._on_apply()
        win._on_apply()
        self.assertTrue(win.wait_for_idle())
        self.assertFalse(win._needs_refresh)
        self.assertEqual(win.feedback_banner.level, "success")
        self.assertEqual(len(win._picked_picks()), 0)
        self.assertIn("0.150", win.diameter_labels[0][0].text())
        self.assertNotIn("0.125", win.diameter_labels[0][0].text())
        self.assertEqual(win._need_numbers("f01"), ())
        self.assertEqual(win._need_numbers("1.txt"), ())
        self.assertEqual([tool.drill_size_um for tool in win._tools_of("f01")], [200, 2000, 270])
        win.on_theme_changed("dark")

        # 写入失败后必须锁定按钮与勾选，直到用户点击刷新解锁
        class _FailApplySvc:
            def __init__(self):
                self.reloads = 0

            def load_context(self, step=None):
                self.reloads += 1
                tables = (("f01", (SlotTool(1, "hole", 220, 220),)),)
                return DrillResizeContext(
                    "JobX", step or "edit", ("edit", "pnl"),
                    (DrillResizeLayerInfo("f01", 1, 1),), tables,
                    analysis=DrillAnalysisResult(True, step or "edit"), snapshot="test",
                )

            def apply(self, _req, *, preview=None):
                return DrillResizeResult(False, "edit", ("f01",), 0, (), (), "写后复核失败，不要重复执行")

        fail_svc = _FailApplySvc()
        lock_win = self._track(DrillResizeWindow(fail_svc))
        lock_win._select_all()
        lock_win._on_apply()
        lock_win._on_apply()
        self.assertTrue(lock_win.wait_for_idle())
        self.assertTrue(lock_win._needs_refresh)
        self.assertFalse(lock_win.btn_ok.isEnabled())
        self.assertEqual(lock_win.feedback_banner.level, "danger")

        # 点刷新后解锁并重新自动勾选
        lock_win._on_refresh()
        self.assertTrue(lock_win.wait_for_idle())
        self.assertFalse(lock_win._needs_refresh)
        self.assertEqual(lock_win._picked, {("f01", 1)})

        # TypeError 也可能在写入之后抛出，禁止去掉预览快照再次写入。
        with patch.object(fail_svc, "apply", side_effect=TypeError("写入后异常")) as apply:
            lock_win._select_all()
            lock_win._on_apply()
            lock_win._on_apply()
            self.assertTrue(lock_win.wait_for_idle())
            apply.assert_called_once()
            self.assertIn("preview", apply.call_args.kwargs)
            self.assertTrue(lock_win._needs_refresh)
            self.assertFalse(lock_win.btn_ok.isEnabled())
        lock_win._on_refresh()
        self.assertTrue(lock_win.wait_for_idle())

        # 切 Step 后重新检查与勾选
        lock_win._select_all()
        self.assertEqual(len(lock_win._picked), 1)
        lock_win.step_combo.setCurrentText("pnl")
        self.assertTrue(lock_win.wait_for_idle())
        self.assertEqual(lock_win._picked, {("f01", 1)})

    def test_post_write_spacing_regression_locks_window(self):
        from dataclasses import replace
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService
        service = _PreviewDrillResizeService()
        win = self._track(DrillResizeWindow(service))
        read = service.load_context

        def drift(step):
            edge = DrillClearance(("f01", 1), ("f01", 2), 99.99, "f01")
            return replace(read(step), clearances=(edge,))

        with patch.object(service, "load_context", side_effect=drift):
            win._on_apply()
            win._on_apply()
            self.assertTrue(win.wait_for_idle())
            self.assertTrue(win._needs_refresh)
            self.assertIn("写后孔距不足", win.feedback_banner.label.text())

    def test_cancel_shrink_rechecks_neighbors_and_cancels_confirmation(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.tokens import get_active_theme, set_active_theme
        from PyQt5.QtWidgets import QApplication
        ctx = ClearanceTests()._context((135, 165), [(1, 2, 100)])
        win = self._track(DrillResizeWindow(object(), ctx))
        win.show()
        self.assertEqual(len(win._picked), 2)
        win._on_apply()
        win._on_toggle_tool("f01", 2, False)
        self.assertFalse(win._confirming)
        self.assertFalse(win._picked)
        self.assertFalse(win.btn_ok.isEnabled())
        row = win._preview_rows[0]
        self.assertIn("92.5000", row.toolTip())
        self.assertNotIn("→", win.diameter_labels[0][0].text())
        self.assertIn("0.135", win.diameter_labels[0][0].text())
        self.assertFalse(row.check_box.isEnabled())
        self.addCleanup(set_active_theme, get_active_theme())
        for theme in ("light", "dark"):
            set_active_theme(theme)
            win.on_theme_changed(theme)
            win.resize(win.minimumWidth(), win.minimumHeight())
            QApplication.processEvents()
            self.assertGreaterEqual(row.width(), row.minimumSizeHint().width())
            self.assertTrue(row.reason.isVisible())
        win._on_toggle_tool("f01", 2, True)
        self.assertEqual(len(win._picked), 2)
        self.assertTrue(row.check_box.isEnabled())
        win.close()
        win.deleteLater()
        self._tracked.remove(win)
        from PyQt5.QtCore import QEvent
        QApplication.sendPostedEvents(win, QEvent.DeferredDelete)

    def test_drill_analysis_window_incomplete_warning_and_repolish(self):
        from xytd_cam.ui.drill_analysis_window import DrillAnalysisWindow

        class _IncompleteSvc:
            def load_context(self, step=None):
                return DrillAnalysisContext("JobX", "edit", ("edit",), ("f01",))

            def run(self, _req):
                finding = DrillSpacingFinding("via2via", "Via to Via", "f01", "1.0000", "2.0000", 260, 1)
                return DrillAnalysisResult(
                    False, "edit", 260, "via2via", "Via to Via", "f01", "1.0000", "2.0000",
                    1, (finding,), "raw", ("Via to Via 共 90 处，超过单类上限 64 处，已截断",),
                    True, "edit：结果不完整",
                )

        win = self._track(DrillAnalysisWindow(_IncompleteSvc()))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.result_badge.text(), "结果不完整")
        self.assertEqual(win.result_badge.property("badge"), "warn")
        self.assertEqual(win.alert_banner.level, "warn")
        self.assertFalse(win.alert_banner.isHidden())
        self.assertEqual(win.distance_value_label.text(), "0.260")
        win.on_theme_changed("dark")

    def test_drill_window_replaces_stale_distance_after_catalog_damage_and_recovers(self):
        from xytd_cam.ui.drill_analysis_window import DrillAnalysisWindow

        genesis = FakeDrillGenesis()
        genesis.categories = {"via2via": ("Via to Via", 1)}
        genesis.snapshots[("via2via", 1)] = ("f01", 1, 2, 180)
        context = DrillAnalysisContext("JobX", "edit", ("edit",), ("f01",))
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)):
            win = self._track(DrillAnalysisWindow(DrillAnalysisService(genesis), context))
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.distance_value_label.text(), "0.180")
            genesis.categories["via2via"] = ("Via to Via", "BAD")
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.result_badge.text(), "结果不完整")
            self.assertEqual(win.distance_value_label.text(), "—")
            self.assertEqual(win.alert_banner.level, "warn")
            self.assertIn("via2via", win.alert_banner.label.text())
            genesis.categories["pth2pth"] = ("PTH to PTH", 1)
            genesis.snapshots[("pth2pth", 1)] = ("f01", 3, 4, 300)
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.distance_value_label.text(), "0.300")
            self.assertIn("局部参考", win.distance_detail_label.text())
            self.assertEqual(win.result_badge.property("badge"), "warn")
            genesis.categories = {"via2via": ("Via to Via", 0)}
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.result_badge.text(), "未检出")
            self.assertEqual(win.distance_value_label.text(), "—")
            self.assertTrue(win.alert_banner.isHidden())
            self.assertEqual(list(Path(tmp).iterdir()), [])
