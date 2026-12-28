"""钻带快捷选层的离屏回归，使用模拟服务，不连接 Genesis。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from xytd_cam.ui.contracts import LayerMeta, OutputDrlContext, OutputDrlResult
from xytd_cam.ui.output_drl_window import OutputDrlWindow
from xytd_cam.ui.window_utils import ensure_qt_app


_LAYERS = (
    LayerMeta("old", "misc", "drill"),
    LayerMeta("aux", "board", "drill"),
    LayerMeta("gko", "board", "rout"),
    LayerMeta("unknown", "", "drill"),
    LayerMeta("F01", "BOARD", "DRILL"),
    LayerMeta("f01-bak", "board", "drill"),
)
_BOARD = ("aux", "F01", "f01-bak")


class DrillSelectionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(TemporaryDirectory(dir="."))).resolve()
        cls.enterClassContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                         XYTD_THEME_PREFS_PATH=str(cls.root / "prefs.json"),
                                         XYTD_EXPORT_STATE_PATH=str(cls.root / "export.json"),
                                         XYTD_LOG_DIR=str(cls.root)))
        cls.app = ensure_qt_app()

    def window(self, layers=_LAYERS):
        ctx = OutputDrlContext("job", "pnl", ("pnl", "edit"), layers, str(self.root))
        service = self.service = Mock(drill_step_conflict=None)
        service.load_context.return_value = ctx
        service.empty_drill_layers.return_value = ("aux",)
        window = OutputDrlWindow(service, ctx)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        self.addCleanup(window.wait_for_idle)
        window.show()
        window.dir_card.path_input.setText(str(self.root))
        return window

    def test_group_by_context_only_and_keep_matrix_order_for_manual_choices(self):
        box = self.window()
        self.assertEqual(box.get_selected_layers(), ())
        self.assertEqual(tuple(box._rows), (*_BOARD, "old", "unknown"))
        self.assertEqual([button.text() for button in box._layer_card.buttons], ["选主钻", "选本步板层", "清空"])
        for width in (840, 720):
            box.resize(width, 500)
            self.app.processEvents()
            for button in box._layer_card.buttons:
                self.assertTrue(button.visibleRegion().boundingRect().contains(button.rect()))
                self.assertGreaterEqual(button.width(), button.sizeHint().width())
        box._toggle_select("unknown")
        box._toggle_select("old")
        self.assertIn("资料层", box.status_label.text())
        self.assertEqual(box.get_selected_layers(), ("old", "unknown"))
        box.search_input.setText("old")
        box._layer_card.buttons[0].click()
        self.assertEqual(box.search_input.text(), "")
        self.assertEqual(box.get_selected_layers(), ("F01",))
        self.assertEqual(box._export_request().board_layers, _BOARD)
        self.assertEqual(box._export_request().manual_omissions, ("aux", "f01-bak"))
        box._layer_card.buttons[2].click()
        self.assertEqual(box.get_selected_layers(), ())
        self.service.empty_drill_layers.assert_not_called()

    def test_no_guess_when_f01_is_missing_non_board_or_ambiguous(self):
        for layers in ((*_LAYERS, LayerMeta("f01", "board", "drill")),
                       (*_LAYERS[:4], _LAYERS[-1], LayerMeta("f01", "misc", "drill"))):
            with self.subTest(layers=layers):
                box = self.window(layers)
                box._toggle_select("old")
                box._select_main_drill()
                self.assertFalse(box.btn_ok.isEnabled())
                self.assertEqual(box.get_selected_layers(), ())
                self.assertIn("唯一", box.status_label.text())
                self.service.empty_drill_layers.assert_not_called()

    def test_board_action_keeps_unconfirmed_layers_and_tracks_manual_omissions(self):
        box = self.window()
        box._toggle_select("old")
        box._layer_card.buttons[1].click()
        self.assertTrue(box.wait_for_idle())
        query, = self.service.empty_drill_layers.call_args.args
        self.assertEqual((query.job, query.step, query.layers, query.board_layers), ("job", "pnl", _BOARD, ()))
        self.assertEqual(box.get_selected_layers(), _BOARD[1:])
        self.assertEqual(box._export_request().board_layers, _BOARD)
        self.assertIn("无加工", box.layer_list.model().record_at(0).badge_text)
        self.assertIn("aux", box.status_label.toolTip())
        self.service.run.assert_not_called()
        box._toggle_select("aux")
        self.assertEqual(box._export_request().board_layers, _BOARD)
        self.assertEqual(box._export_request().manual_omissions, ())
        self.assertIn("可取消", box.status_label.text())
        self.service.run.return_value = OutputDrlResult(False, message="预检未通过，aux 无加工")
        with patch.object(box, "show_error") as error:
            box.btn_ok.click()
            self.assertTrue(box.wait_for_idle())
            error.assert_called_once()
        self.assertEqual(self.service.run.call_args.args[0].layers, _BOARD)
        self.assertEqual(box.get_selected_layers(), _BOARD)
        box._toggle_select("aux")
        self.assertEqual(box.get_selected_layers(), _BOARD[1:])
        self.assertEqual(box._export_request().board_layers, _BOARD)
        self.assertEqual(box._export_request().manual_omissions, ("aux",))

    def test_adding_misc_does_not_cancel_automatic_exclusions_and_stale_badges_are_cleared(self):
        box = self.window()
        box._select_drill_layers()
        self.assertTrue(box.wait_for_idle())
        box._toggle_select("old")
        req = box._export_request()
        self.assertEqual(req.layers, ("old", "F01", "f01-bak"))
        self.assertEqual(req.board_layers, _BOARD)
        self.assertEqual(req.manual_omissions, ())
        self.service.run.return_value = OutputDrlResult(False, message="无法确认 pnl/aux 可排除，请刷新后重新选层。")
        with patch.object(box, "show_error"):
            box.btn_ok.click()
            self.assertTrue(box.wait_for_idle())
        self.assertFalse(box._empty_drill_layers)
        self.assertNotIn("无加工", box.layer_list.model().record_at(0).badge_text)
        self.assertEqual(box.get_selected_layers(), ("old",))
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertTrue(box.btn_refresh.isEnabled())

    def test_step_and_refresh_remove_shortcuts_and_badges_only(self):
        box = self.window()
        box._select_drill_layers()
        self.assertTrue(box.wait_for_idle())
        box.step_combo.activated.emit(box.step_combo.currentIndex())
        self.assertEqual(box._export_request().board_layers, _BOARD)
        box._toggle_select("old")
        box.step_combo.setCurrentText("edit")
        self.assertEqual(box.get_selected_layers(), ("old",))
        self.assertNotIn("无加工", box.layer_list.model().record_at(0).badge_text)
        box._select_drill_layers()
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(self.service.empty_drill_layers.call_args.args[0].step, "edit")
        box.btn_refresh.click()
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(box.get_selected_layers(), ())
        self.assertEqual(box._export_request().board_layers, ())
        self.assertFalse(box._empty_drill_layers)
        box._select_main_drill()
        box.step_combo.setCurrentText("pnl")
        self.assertEqual(box.get_selected_layers(), ())

    def test_only_main_never_excluded_and_success_shows_cleanup_receipt(self):
        box = self.window((_LAYERS[4],))
        box._select_drill_layers()
        self.service.empty_drill_layers.assert_not_called()
        self.assertEqual(box._export_request().board_layers, ("F01",))
        message = "【核验通过】\n清孔结果 已删除 2 孔\n其他依据"
        self.service.run.return_value = OutputDrlResult(True, exported_files=("F01.DRL",), message=message)
        box.btn_ok.click()
        self.assertTrue(box.wait_for_idle())
        self.assertIn("【核验通过】成功导出 1 个钻带文件", box.result_text.text())
        self.assertEqual(box.status_label.text(), "清孔结果 已删除 2 孔")
        self.assertEqual(box.status_label.toolTip(), message)
        self.assertEqual(box.result_text.toolTip(), message)
        box.x_scale_spin.setValue(1.0002)
        self.assertEqual(box.status_label.text(), "")
        self.assertEqual(box.status_label.toolTip(), "")

    def test_all_empty_secondaries_are_visible_and_remain_manually_selectable(self):
        box = self.window((_LAYERS[1],))
        box._select_drill_layers()
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(box.get_selected_layers(), ())
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertIn("均无加工", box.status_label.text())
        box._toggle_select("aux")
        self.assertEqual(box.get_selected_layers(), ("aux",))
        self.assertEqual(box._export_request().board_layers, ())
        self.assertTrue(box.btn_ok.isEnabled())

    def test_invalid_or_failed_query_never_reuses_previous_automatic_choices(self):
        for result in (("F01",), ("old",), ("aux", "aux"), None, RuntimeError("现场已变化")):
            with self.subTest(result=result):
                box = self.window()
                box._select_main_drill()
                self.service.empty_drill_layers.side_effect = [result]
                box._select_drill_layers()
                self.assertTrue(box.wait_for_idle())
                self.assertFalse(box.btn_ok.isEnabled())
                self.assertEqual(box.get_selected_layers(), ())
                self.assertEqual(box._export_request().board_layers, ())
                box._on_export()
                self.service.run.assert_not_called()
                self.assertTrue(box.btn_refresh.isEnabled())

    def test_busy_query_prevents_reentry_and_rejects_stale_context(self):
        for change in ("step", "conflict", "close"):
            with self.subTest(change=change):
                box = self.window()
                gate = Event()
                self.addCleanup(gate.set)
                self.service.empty_drill_layers.side_effect = lambda req: ("aux",) if gate.wait(5) else ()
                box._select_drill_layers()
                self.assertFalse(box.btn_ok.isEnabled())
                self.assertFalse(box.btn_refresh.isEnabled())
                box._select_main_drill()
                box._select_drill_layers()
                box._on_refresh()
                box._on_export()
                if change == "step":
                    box.step_combo.setCurrentText("edit")
                elif change == "conflict":
                    self.service.drill_step_conflict = ("edit", "pnl")
                else:
                    box._cleanup_on_close()
                gate.set()
                self.assertTrue(box.wait_for_idle())
                self.service.empty_drill_layers.assert_called_once()
                self.service.load_context.assert_not_called()
                self.service.run.assert_not_called()
                self.service.run_confirmed_drill.assert_not_called()
                self.assertEqual(box.get_selected_layers(), ())
                self.assertFalse(box._empty_drill_layers)
