"""Smoke line check."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.previews.preview import _PreviewLineCheckService
from xytd_cam.ui.theme.tokens import module_version


class _SmokeLineCheck:
    def test_line_check_defaults_to_all_matrix_copper_layers(self):
        win = self._track(LineCheckWindow(_PreviewLineCheckService()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        self.assertIn(module_version("line_check"), dlg.windowTitle())
        self.assertIn("valor_analysis_signal", dlg.help_badge.toolTip())
        self.assertIn("勾选层", dlg.layer_help_badge.toolTip())
        self.assertEqual(len(dlg._context.layers), 12)
        self.assertEqual(dlg._context.layers[0], "GTL")
        # 只读检查，默认全选
        self.assertEqual(dlg._selected_layers(), dlg._context.layers)
        self.assertEqual(dlg.count_label.text(), "已选 12 / 12 层")
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg.btn_ok.text(), "开始扫描")

        # 清空后禁用，全选恢复
        dlg._clear_selection()
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("请至少勾选一个线路层", dlg.status_label.text())
        dlg._select_all()
        self.assertTrue(dlg.btn_ok.isEnabled())

        # 单层取消不影响其他层
        dlg._on_toggle_layer("GTL")
        self.assertNotIn("GTL", dlg._selected_layers())
        self.assertEqual(dlg.count_label.text(), "已选 11 / 12 层")

    def test_line_check_finding_popup_uses_theme_surface(self):
        from PyQt5.QtGui import QColor
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import COLORS, THEME_DARK, THEME_LIGHT

        dlg = self._track(LineCheckWindow(_PreviewLineCheckService())).dialog
        dlg.show()
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        combo = dlg._kind_combo
        self.assertGreater(combo.count(), 1)
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for theme in (THEME_LIGHT, THEME_DARK):
            with self.subTest(theme=theme):
                manager.apply_theme(theme, persist=False)
                combo.showPopup()
                try:
                    self._app.processEvents()
                    view = combo.view()
                    # 取未选中行右侧的空白，确认弹出层未继承滚动区的透明背景。
                    row = view.visualRect(combo.model().index(1, 0)).intersected(view.viewport().rect())
                    self.assertFalse(row.isEmpty())
                    image = view.viewport().grab().toImage()
                    scale = image.devicePixelRatioF()
                    fill = image.pixelColor(round(row.right() * 0.9 * scale), round(row.center().y() * scale))
                    self.assertEqual(fill.rgba(), QColor(COLORS.bg_surface).rgba())
                finally:
                    combo.hidePopup()

    def test_line_check_renders_min_spacing_and_width_side_by_side(self):
        service = _PreviewLineCheckService()
        seen = []
        original = service.run

        def spy(request):
            seen.append(tuple(request.layers))
            return original(request)

        service.run = spy
        win = self._track(LineCheckWindow(service))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(seen, [dlg._context.layers])
        self.assertEqual(dlg.spacing_value.text(), "0.032")
        self.assertEqual(dlg.spacing_count.text(), "最小值出现 1 处")
        self.assertEqual(dlg.width_value.text(), "0.070")
        self.assertEqual(dlg.width_count.text(), "出现 81 处")
        self.assertEqual(dlg.spacing_place.text(), "最小线距：Pad to pad · gtl")
        self.assertEqual(dlg.width_place.text(), "最小线宽：r2.754 · gtl")
        self.assertNotIn("7.1182", dlg.spacing_place.text(), "查看栏不显示坐标")
        self.assertIn("edit：GTL", dlg.detail_label.text())
        self.assertTrue(dlg.btn_copy.isEnabled())
        self.assertEqual(dlg.btn_ok.text(), "重新扫描")
        self.assertTrue(dlg.btn_view_spacing.isEnabled())
        self.assertTrue(dlg.btn_view_width.isEnabled())

        located = []
        original_locate = service.locate

        def locate_spy(request):
            located.append(request)
            return original_locate(request)

        service.locate = locate_spy
        dlg.btn_view_spacing.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(len(located), 1)
        self.assertEqual(located[0].kind, "spacing")
        self.assertEqual(located[0].place.layer, "gtl")
        self.assertIn("gtl", dlg.status_label.text())
        dlg._on_toggle_layer("GTL")
        self.assertFalse(dlg.btn_copy.isEnabled())
        self.assertFalse(dlg.btn_view_width.isEnabled())
        self.assertEqual(dlg.width_value.text(), "—")

    def test_line_check_timing_for_both_tools_and_failures(self):
        from xytd_cam.contracts import LineCheckResult

        module = "xytd_cam.ui.tools.line_check_window"
        for origin, status in ((False, "ok"), (True, "ok"), (False, "failed"), (True, "error")):
            with self.subTest(origin=origin, status=status):
                service = _PreviewLineCheckService()
                if status == "failed":
                    service.run = lambda req: LineCheckResult(False, req.step, req.layers, message="失败原文")
                elif status == "error":
                    service.run = mock.Mock(side_effect=RuntimeError("异常原文"))
                dlg = self._track(LineCheckWindow(service, origin=origin)).dialog
                # 点击、工作线程开始、服务返回、收到主线程信号、界面更新完成。
                with patch(module + ".perf_counter", side_effect=(1., 1.1, 1.6, 1.65, 1.68)), \
                        patch.object(dlg, "show_error") as error, self.assertLogs(module, "INFO") as logs:
                    dlg.btn_ok.click()
                    self.assertTrue(dlg.wait_for_idle())
                self.assertEqual(error.call_count, int(status != "ok"))
                tool = "analyze_width_spacing" if origin else "line_check"
                self.assertEqual([record.getMessage() for record in logs.records], [
                    f"线宽线距计时 tool={tool} service=_PreviewLineCheckService status={status} "
                    "layers=12 service_ms=500.000 click_to_return_ms=650.000 dispatch_ms=50.000 "
                    "ui_ms=30.000 total_ms=680.000"
                ])

    def test_line_check_finding_locations_and_reset(self):
        service = _PreviewLineCheckService("orig")
        service.locate = mock.Mock(wraps=service.locate)
        dlg = self._track(LineCheckWindow(service, origin=True)).dialog
        dlg.spacing_limit_input.setText("0.040")
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(hasattr(dlg, "alert_banner"))
        self.assertIn("待复核", dlg.status_label.text())
        self.assertEqual(dlg._limit_col_header.text(), "低于 0.040 mm")
        self.assertEqual(len(dlg._category_rows), 6)
        minimum, count, locate = dlg._category_rows["p2p"]
        self.assertEqual((minimum.text(), count.text()), ("0.032", "2 处"))
        self.assertEqual(count.property("badge"), "danger")
        pth_min, pth_cnt, pth_loc = dlg._category_rows["pth2c"]
        self.assertEqual((pth_min.text(), pth_cnt.text()), ("0.1951", "—"))
        self.assertTrue(pth_loc.isEnabled())
        pth_loc.click()
        self.assertTrue(dlg.wait_for_idle())
        pth_req = service.locate.call_args.args[0]
        self.assertEqual((pth_req.kind, pth_req.place.size_mm), ("pth2c", "0.195100000"))
        locate.click()
        self.assertTrue(dlg.wait_for_idle())
        request = service.locate.call_args.args[0]
        self.assertEqual((request.place.size_mm, request.index, request.step), ("0.032", 0, "orig"))
        dlg._next.click()
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(service.locate.call_args.args[0].place.layer, "gbl")
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("review"))
        self.assertIn("0.039999", dlg._finding_text.text())
        for removed in ("same", "same_limit", "neck", "acid"):
            self.assertNotIn(removed, dlg._groups)
            self.assertEqual(dlg._kind_combo.findData(removed), -1)
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("width"))
        self.assertIn("Surface", dlg._finding_text.text())
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(service.locate.call_args.args[0].kind, "width")
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("short"))
        self.assertIn("网络短路", dlg._kind_combo.currentText())
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        req = service.locate.call_args.args[0]
        self.assertEqual((req.kind, req.index, req.place.index), ("spacing", 0, 0))
        incomplete = replace(dlg._last_result, states=("检查不完整",),
                             notes=("GTL 铜面解析失败", "GBL 网络未知"))
        dlg._render_result(incomplete)
        self.assertIn("GTL 铜面解析失败", dlg._build_status_summary(incomplete))
        self.assertIn("GBL 网络未知", dlg.detail_label.text())
        self.assertFalse(dlg._detail_box.isHidden())
        dlg._clear_selection()
        self.assertFalse(locate.isEnabled())
        self.assertTrue(dlg._finding_bar.isHidden())
        self.assertIsNone(dlg._finding)

    def test_line_check_prominent_alerts_for_empty_and_over_threshold(self):
        from xytd_cam.contracts import LineCheckContext, LineCheckResult

        class _AlertLineCheckService:
            def __init__(self) -> None:
                self.ctx = LineCheckContext(
                    "1S43579A0", "edit", ("orig", "edit"), ("gtl", "gbl"), empty_layers=("gbl",),
                )
                self.result = LineCheckResult(
                    True, "edit", ("gtl", "gbl"),
                    min_spacing="", min_width="2.500", min_width_count=13,
                    empty_layers=("gbl",), spacing_threshold_mm="0.508",
                    warning_banner="未检出 ≤ 0.508 mm 的不同网络间距（实际间距大于 0.508 mm 或仅单网络）；空层：gbl",
                    warning_level="warn",
                    message="edit：已检查 gtl、gbl",
                )

            def load_context(self, step=None):
                return self.ctx

            def run(self, request):
                return self.result

            def locate(self, request):
                return None

        svc = _AlertLineCheckService()
        win = self._track(LineCheckWindow(svc))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        # 打开即见空层徽标与底栏提示（无顶部横幅）
        view = dlg.layer_list
        self.assertTrue(view.isVisibleTo(dlg))
        self.assertFalse(view.isRowHidden(1))
        self.assertIsNone(view.indexWidget(view.model().index(1, 0)))
        self.assertEqual(dlg._rows["gtl"].badges(), (("参与检查", "monoNeutral"),))
        empty = ("空层", "warn", "该线路层当前无任何图元")
        self.assertEqual(dlg._rows["gbl"].badges(), (empty, ("参与检查", "monoNeutral")))
        dlg._on_toggle_layer("gbl")
        self.assertEqual(dlg._rows["gbl"].badges(), (empty, ("不参与", "monoNeutral")))
        dlg._on_toggle_layer("gbl")
        self.assertFalse(hasattr(dlg, "alert_banner"))
        self.assertIn("gbl", dlg.status_label.text())

        # 超阈值未检出线距 + 内存读出 2.500 mm 线宽
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "> 0.508")
        self.assertEqual(dlg.width_value.text(), "2.500")
        self.assertEqual(dlg._spacing_tone, "warn")
        self.assertEqual(dlg._width_tone, "normal")
        self.assertIn("0.508 mm", dlg.status_label.text())

        # 全空层检查：指标卡转红色“空层”，底栏与摘要明确提示
        svc.result = LineCheckResult(
            True, "edit", ("gtl", "gbl"),
            empty_layers=("gtl", "gbl"),
            warning_banner="所选线路层均为空层（gtl、gbl），无图元可检查",
            warning_level="danger",
            message="edit：所选线路层均为空层",
        )
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "空层")
        self.assertEqual(dlg.width_value.text(), "空层")
        self.assertEqual((dlg._spacing_tone, dlg._width_tone), ("danger", "danger"))
        self.assertIn("空层", dlg.status_label.text())

        # 无直线层（Line）：线宽卡显示“无直线”琥珀态
        svc.result = LineCheckResult(
            True, "edit", ("gtl", "gbl"),
            empty_layers=("gbl",), no_trace_layers=("gtl",),
            spacing_threshold_mm="0.508",
            warning_banner="所选层无直线图元（Line），且 0.508 mm 阈值内无间距检出；空层：gbl",
            warning_level="warn",
            message="edit：已检查 gtl、gbl",
        )
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "> 0.508")
        self.assertEqual(dlg.width_value.text(), "无走线")
        self.assertEqual((dlg._spacing_tone, dlg._width_tone), ("warn", "warn"))
        dlg.on_theme_changed("dark")
        dlg.on_theme_changed("light")

    def test_line_check_locate_binds_step_and_closes_results_on_exit(self):
        import threading
        from xytd_cam.contracts import (
            LineCheckContext,
            LineCheckLocateResult,
            LineCheckPlace,
            LineCheckResult,
        )

        closed = threading.Event()
        recorded = {"locate": [], "close": []}

        class _LocateCleanupService:
            def load_context(self, step=None):
                return LineCheckContext("1S43579A0", step or "edit", ("orig", "edit", "pnl"), ("gtl", "gbl"))

            def run(self, request):
                return LineCheckResult(
                    True, request.step, tuple(request.layers),
                    min_spacing="0.064", min_spacing_count=12,
                    min_width="2.530", min_width_count=13,
                    spacing_place=LineCheckPlace(
                        "Circuit to circuit", "gtl", "10.0000", "20.0000",
                        job=request.job, step=request.step, size_mm="0.064", span_mm="0.064",
                    ),
                    width_place=LineCheckPlace(
                        "r99.611", "gtl", "12.0000", "15.0000",
                        job=request.job, step=request.step, size_mm="2.530", span_mm="10.0000",
                    ),
                    message=f"{request.step}：已检查",
                )

            def locate(self, request):
                recorded["locate"].append(request)
                return LineCheckLocateResult(True, f"已在 {request.step} / {request.place.layer} 高亮定位")

            def close_results(self, job="", step=""):
                recorded["close"].append((job, step))
                closed.set()

        win = self._track(LineCheckWindow(_LocateCleanupService()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_locate("width")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual([(req.kind, req.job, req.step) for req in recorded["locate"]], [
            ("spacing", "1S43579A0", "edit"),
            ("width", "1S43579A0", "edit"),
        ])
        dlg.close()
        self.assertTrue(closed.wait(timeout=2.0))
        self.assertEqual(recorded["close"], [("1S43579A0", "edit")])
