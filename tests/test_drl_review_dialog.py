"""钻带本机复核窗口与两个入口。空列表、失效编号及只读操作均不连接 Genesis。"""

import os
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import sip
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QPlainTextEdit

from xytd_cam.ui.theme import liquid_theme
from xytd_cam.ui.widgets.base_dialog import _ErrorDialog
from xytd_cam.contracts import LayerMeta, OutputDrlContext, OutputDrlResult
from xytd_cam.ui.widgets.diagnostic_center import DiagnosticCenter
from xytd_cam.ui.widgets.drl_review_dialog import DrlReviewDialog
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.theme.tokens import COLORS, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir

_OLD = "20261227-234500-abcdef012347"
_NEW = "20261228-012300-1234567890ab"
_MESSAGE = "【确认异常】图层 f01，T02 槽孔缺失\n复核编号 " + _OLD
_DIALOG = "xytd_cam.ui.widgets.drl_review_dialog."


class DrlReviewDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 前序用例的局部 QApplication 可能已被回收，只重建随之失效的 Qt 单例。
        manager = liquid_theme._THEME_MANAGER
        if manager is not None and sip.isdeleted(manager):
            liquid_theme._THEME_MANAGER = None
        cls.app = ensure_qt_app()

    def setUp(self):
        self.root = Path(self.enterContext(temp_dir())).resolve()
        self.enterContext(patch.dict(os.environ, XYTD_THEME_PREFS_PATH=str(self.root / "prefs.json"),
                                     XYTD_EXPORT_STATE_PATH=str(self.root / "export.json"),
                                     XYTD_LOG_DIR=str(self.root)))
        self.explorer = self.enterContext(patch(_DIALOG + "open_in_explorer"))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.local = SimpleNamespace(**{
            method: self.enterContext(patch("xytd_cam.modules.drl.review." + method, autospec=True))
            for method in ("list_reviews", "load_review", "review_directory")
        })
        self.local.list_reviews.return_value = (_NEW, _OLD)
        self.local.review_directory.return_value = self.root / _OLD
        self.local.load_review.return_value = self.report()

    def report(self, key=_OLD, level="error", text="原始报告 · T02 直槽 400 µm"):
        return SimpleNamespace(directory=self.root / key, level=level, text=text)

    def track(self, dialog):
        self.addCleanup(self.app.processEvents)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        self.addCleanup(dialog.wait_for_idle)
        dialog.show()
        self.assertTrue(dialog.wait_for_idle())
        return dialog

    def test_explicit_id_and_recheck_do_not_select_latest_or_open_folder(self):
        box = self.track(DrlReviewDialog(message=_MESSAGE))
        self.assertEqual(box.records.currentData(), _OLD)
        self.assertEqual(box.banner.level, "danger")
        self.assertIn("确认异常", box.banner.label.text())
        self.assertTrue(box.detail.isReadOnly())
        self.assertEqual(box.detail.toPlainText(), self.report().text)
        self.local.load_review.assert_called_once_with(_OLD, recheck=False)
        self.local.load_review.return_value = self.report(level="equivalent", text="等效 · 尾孔已核对")
        box.btn_ok.click()
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(self.local.load_review.call_args_list[-1], call(_OLD, recheck=True))
        self.assertEqual(box.banner.level, "success")
        self.assertIn("核验通过", box.banner.label.text())
        self.assertIn("不会清孔", box.banner.label.text())
        self.assertEqual(box.detail.toPlainText(), "等效 · 尾孔已核对")
        with patch.object(box.btn_copy, "copy") as copy:
            box.btn_copy.click()
            copy.assert_called_once_with("等效 · 尾孔已核对")
        self.explorer.assert_not_called()
        (self.root / _OLD).mkdir()
        box.btn_open.click()
        self.local.review_directory.assert_called_once_with(_OLD)
        self.explorer.assert_called_once_with(str(self.root / _OLD))
        self.local.review_directory.return_value = self.root
        box.btn_open.click()
        self.explorer.assert_called_once()
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertFalse(box.btn_open.isEnabled())

    def test_missing_record_refresh_and_unsupported_result_clear_prior_report(self):
        self.local.list_reviews.return_value = (_NEW,)
        box = self.track(DrlReviewDialog(message=_MESSAGE))
        self.assertIn("未找到", box.banner.label.text())
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertEqual(box.records.currentData(), "")
        self.local.load_review.assert_not_called()
        self.local.load_review.return_value = self.report(_NEW, "review", "缺少双单位证据")
        box.records.setCurrentIndex(1)
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(box.banner.level, "warn")
        self.assertIn("待人工复核", box.banner.label.text())
        self.assertTrue(box.btn_ok.isEnabled())
        self.local.load_review.return_value = self.report(_NEW, "invalid")
        box.btn_ok.click()
        self.assertTrue(box.wait_for_idle())
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertFalse(box.btn_copy.isEnabled())
        self.assertNotIn("缺少双单位证据", box.detail.toPlainText())
        self.local.list_reviews.return_value = ()
        box.btn_refresh.click()
        self.assertTrue(box.wait_for_idle())
        self.assertFalse(box.btn_open.isEnabled())
        self.assertIn("未找到", box.banner.label.text())
        box.btn_refresh.click()
        self.assertTrue(box.wait_for_idle())
        self.assertIn("暂无", box.banner.label.text())
        self.local.list_reviews.side_effect = OSError("目录不可读")
        box.btn_refresh.click()
        self.assertTrue(box.wait_for_idle())
        self.assertIn("目录不可读", box.detail.toPlainText())
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertTrue(box.btn_refresh.isEnabled())

    def test_without_an_id_requires_manual_selection_even_with_history(self):
        box = self.track(DrlReviewDialog())
        self.assertEqual(box.records.currentData(), "")
        self.assertEqual([box.records.itemData(i) for i in (1, 2)], [_NEW, _OLD])
        self.local.load_review.assert_not_called()
        self.assertFalse(box.btn_ok.isEnabled())
        box.records.setCurrentIndex(2)
        self.assertTrue(box.wait_for_idle())
        self.local.load_review.assert_called_once_with(_OLD, recheck=False)
        self.assertTrue(box.btn_ok.isEnabled())
        box.records.setCurrentIndex(0)
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertFalse(box.btn_open.isEnabled())
        self.assertFalse(box.detail.toPlainText())

    def test_recheck_is_async_blocks_reentry_and_drops_stale_result(self):
        box = self.track(DrlReviewDialog(message=_MESSAGE))
        gate = Event()
        self.addCleanup(gate.set)
        threads = []

        def slow_read(*args, **kwargs):
            threads.append(get_ident())
            gate.wait(3)
            raise ValueError("已更改，证据不完整")

        self.local.load_review.side_effect = slow_read
        box.btn_ok.click()
        for button in (box.btn_ok, box.btn_refresh, box.btn_open, box.records, box.btn_copy):
            self.assertFalse(button.isEnabled())
        box._recheck()
        self.assertEqual(box.detail.toPlainText(), "")
        self.assertFalse(box.close())
        gate.set()
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], get_ident())
        self.assertIn("证据不完整", box.detail.toPlainText())
        self.assertFalse(box.btn_open.isEnabled())
        self.assertFalse(box.btn_ok.isEnabled())
        self.explorer.assert_not_called()

    def test_long_plain_text_and_two_themes_at_minimum_width(self):
        text = ("<b>孔位差异</b> " + "12345" * 64 + "\n") * 80
        self.local.load_review.return_value = self.report(text=text)
        box = self.track(DrlReviewDialog(message=_MESSAGE))
        box.resize(box.minimumSize())
        manager = liquid_theme.get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for mode in (THEME_LIGHT, THEME_DARK):
            manager.apply_theme(mode, persist=False)
            self.app.processEvents()
            self.assertEqual(box.detail.toPlainText(), text)
            self.assertGreater(box.detail.verticalScrollBar().maximum(), 0)
            self.assertLessEqual(box.minimumSizeHint().width(), box.minimumWidth())
            self.assertLessEqual(box.minimumSizeHint().height(), box.minimumHeight())
            self.assertEqual(box.records.toolTip(), _OLD)
            for button in (box.btn_refresh, box.btn_open, box.btn_copy, box.btn_ok, box.btn_cancel):
                self.assertGreaterEqual(button.width(), button.sizeHint().width())
                self.assertTrue(box.rect().contains(button.mapTo(box, button.rect().bottomRight())))
            self.assertFalse(box.grab().isNull())
        self.local.load_review.return_value = self.report(level="review")
        box.activateWindow()
        self.app.processEvents()
        QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(box.banner.level, "warn")

    def test_diagnostic_center_also_offers_reviews_without_a_genesis_context(self):
        self.enterContext(patch("xytd_cam.ui.widgets.diagnostic_center.history", return_value=[]))
        center = self.track(DiagnosticCenter())
        center.resize(center.minimumSize())
        self.app.processEvents()
        self.assertLessEqual(center.minimumSizeHint().width(), center.minimumWidth())
        self.assertFalse(center.btn_ok.isEnabled())
        self.assertTrue(center.btn_review.isEnabled())
        with patch(_DIALOG + "show_drl_review") as show:
            center.btn_review.click()
            show.assert_called_once_with(center, "")
            center.selected = {"tool": "导出钻带", "message": _MESSAGE}
            center.btn_review.click()
            show.assert_called_with(center, _MESSAGE)
            center.selected = {"tool": "其他", "message": _MESSAGE}
            center.btn_review.click()
            show.assert_called_with(center, "")
        self.explorer.assert_not_called()

    def test_output_window_keeps_standard_error_and_drops_id_after_context_change(self):
        service = Mock()
        layers = (LayerMeta("f01", "board", "drill"),)
        ctx = OutputDrlContext("job1", "edit", ("edit",), layers, str(self.root), "lt_excellon")
        window = self.track(OutputDrlWindow(service, ctx))
        window._select_drill_layers()
        window.dir_card.path_input.setText(str(self.root))
        service.run.return_value = OutputDrlResult(False, message=_MESSAGE)
        with patch.object(window, "show_error") as error, patch(_DIALOG + "show_drl_review") as show:
            window.btn_ok.click()
            self.assertTrue(window.wait_for_idle())
            error.assert_called_once_with("导出失败", _MESSAGE)
            self.assertNotIn("\n", window.status_label.text())
            self.assertIn("确认异常", window.status_label.text())
            self.assertEqual(window.status_label.toolTip(), _MESSAGE)
            window.btn_review.click()
            show.assert_called_with(window, _MESSAGE)
            service.run.assert_called_once()
            service.load_context.assert_not_called()
            service.load_context.return_value = OutputDrlContext(
                "job2", "pnl", ("pnl",), layers, str(self.root), "lt_excellon",
            )
            window.btn_refresh.click()
            self.assertTrue(window.wait_for_idle())
            self.assertEqual(window.get_selected_layers(), ())
            window.btn_review.click()
            show.assert_called_with(window, "")
            service.run.assert_called_once()
            service.load_context.assert_called_once_with()
        self.explorer.assert_not_called()

    def test_graded_dialog_keeps_diagnostics_and_full_text_on_short_screen(self):
        screen = QRect(0, 0, 960, 520)
        target = SimpleNamespace(availableGeometry=lambda: screen, devicePixelRatio=lambda: 1.0)
        self.enterContext(patch.object(QApplication, "primaryScreen", return_value=target))
        layers = (LayerMeta("f01", "board", "drill"),)
        ctx = OutputDrlContext("job", "edit", ("edit",), layers, str(self.root), "lt_excellon")
        service = Mock()
        service.load_context.return_value = ctx
        window = self.track(OutputDrlWindow(service, ctx))
        window._toggle_select("f01")  # 本例需要明确手选，便于刷新后复测回执。
        window.dir_card.path_input.setText(str(self.root))
        report = {"saved": True, "id": "DRL-001"}
        diagnostic = self.enterContext(patch("xytd_cam.ui.widgets.diagnostic_center.dialog_report", return_value=report))
        execute = Mock(return_value=1)
        self.enterContext(patch.object(_ErrorDialog, "exec_", lambda dialog: execute(dialog)))
        show = self.enterContext(patch(_DIALOG + "show_drl_review"))
        manager = liquid_theme.get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        notes = "\n".join(f"图层 f{i:03} 已执行删除重孔，请核对工单。" for i in range(150))
        for grade in ("【待人工复核】", "【确认异常】"):
            text = f"{grade}图层 f01，T02\n{notes}\n复核编号 {_OLD}"
            service.run.return_value = OutputDrlResult(False, message=text)
            window.btn_ok.click()
            self.assertTrue(window.wait_for_idle())
            diagnostic.assert_called_with(window, "导出失败", text)
            self.assertEqual(window.status_label.toolTip(), text)
            self.assertLess(len(window.status_label.text()), 40)
            dialog, = execute.call_args.args
            dialog.move(screen.center() - dialog.rect().center())
            dialog.show()
            detail = dialog.findChild(QPlainTextEdit)
            self.assertTrue(detail.isReadOnly())
            self.assertEqual(detail.toPlainText(), text)
            for theme in (THEME_LIGHT, THEME_DARK):
                manager.apply_theme(theme, persist=False)
                if theme == THEME_DARK:
                    dialog.resize(dialog.minimumWidth(), dialog.height())
                self.app.processEvents()
                color = COLORS.status_warn_fg if grade == "【待人工复核】" else COLORS.status_danger_fg
                self.assertEqual(dialog._head_lbl.palette().windowText().color().name(), color.lower())
                self.assertTrue(screen.contains(dialog.frameGeometry()))
                self.assertGreater(detail.verticalScrollBar().maximum(), 0)
                self.assertEqual(len(dialog.buttons()), 5)
                for button in dialog.buttons():
                    self.assertTrue(button.isVisible() and button.isEnabled())
                    self.assertTrue(button.visibleRegion().boundingRect().contains(button.rect()))
                    self.assertGreaterEqual(button.width(), button.sizeHint().width())
            with patch.object(dialog.btn_copy, "copy") as copy:
                show.reset_mock()
                dialog.btn_action.click()
                show.assert_called_once_with(dialog, text)
                dialog.btn_copy.click()
                copy.assert_called_once_with("导出失败\n" + text)
            with patch("xytd_cam.ui.widgets.diagnostic_center.export_feedback", return_value=("", None)) as export:
                dialog.btn_export.click()
                export.assert_called_once_with(dialog, report)
            self.assertTrue(dialog.isVisible())
            dialog.btn_close.click()
            self.assertFalse(window.btn_ok.isEnabled())
            self.assertTrue(window.btn_refresh.isEnabled())
            window.btn_refresh.click()
            self.assertTrue(window.wait_for_idle())
            self.assertTrue(window.btn_ok.isEnabled())
        for message in ("旧回执", "【待人工复核】存档未保存", _MESSAGE + "\n复核编号 " + _NEW):
            service.run.return_value = OutputDrlResult(False, message=message)
            window.btn_ok.click()
            self.assertTrue(window.wait_for_idle())
            dialog, = execute.call_args.args
            self.assertIsNone(dialog.btn_action)
            self.assertEqual(len(dialog.buttons()), 4)
            self.assertEqual(dialog.findChild(QPlainTextEdit) is None, message == "旧回执")
        service.run.return_value = OutputDrlResult(True, str(self.root), ("f01.drl",), "【核验通过】\n" + notes)
        window.btn_ok.click()
        self.assertTrue(window.wait_for_idle())
        self.assertIn("【核验通过】", window.result_text.text())
        self.assertEqual(window.result_text.toolTip(), "【核验通过】\n" + notes)
        self.assertEqual(execute.call_count, 5)
        self.explorer.assert_not_called()
