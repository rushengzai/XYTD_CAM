"""安装向导确认只能授权一次、且只适用于提示出现时的目标。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QSignalBlocker, Qt
from PyQt5.QtTest import QTest

from xytd_cam.ui.apps import installer_window
from xytd_cam.ui.previews.preview import _PreviewInstallerService
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class InstallerActionTests(unittest.TestCase):
    install_dir = "Z:/FAKE_A/XYTD_CAM"
    genesis_dir = "Z:/FAKE_GEN_A"

    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        service = _PreviewInstallerService()
        context = replace(service.load_context(), default_install_dir=self.install_dir,
                          detected_genesis_dir=self.genesis_dir, detected_genesis_dirs=(self.genesis_dir,),
                          already_installed=True)
        self.enterContext(patch.object(installer_window, "is_verified_upgrade", return_value=True))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"))
        self.enterContext(patch("xytd_cam.ui.widgets.dialog_prompts.is_reduced_motion_enabled", return_value=True))
        self.worker = self.enterContext(patch.object(installer_window, "_InstallWorker"))
        self.start = self.enterContext(patch.object(installer_window.InstallerWindow, "_start_worker"))
        self.win = installer_window.InstallerWindow(service, context=context)
        self.addCleanup(self._close)
        self.win.show()
        self.win.activateWindow()
        QTest.qWait(30)
        self.assertIs(self.app.activeWindow(), self.win)
        self.assertTrue(self.win.btn_ok.isEnabled())
        self.assertEqual(self.win.btn_ok.text(), "覆盖升级")

    def _close(self):
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.worker.assert_not_called()

    def _prompt(self):
        self.win.btn_uninstall.click()
        self.app.processEvents()
        self.assertTrue(self.win.btn_confirm_uninstall.isVisible())
        self.start.assert_not_called()

    def test_prompt_blocks_both_shortcuts_and_install_button(self):
        self._prompt()
        for key in (Qt.Key_Return, Qt.Key_Enter):
            QTest.keyClick(self.win, key, Qt.ControlModifier)
        self.win.btn_ok.click()
        self.start.assert_not_called()
        self.assertFalse(self.win.btn_ok.isEnabled())
        self.assertTrue(self.win.confirm_bar.isVisible())

    def test_cancel_and_escape_restore_upgrade(self):
        for key in (Qt.Key_Return, Qt.Key_Enter, None):
            with self.subTest(key=key):
                self.start.reset_mock()
                self._prompt()
                if key == Qt.Key_Enter:
                    QTest.keyClick(self.win, Qt.Key_Escape)
                else:
                    self.win.btn_cancel_uninstall.click()
                self.assertTrue(self.win.isVisible())
                self.assertFalse(self.win.confirm_bar.isVisible())
                self.assertTrue(self.win.btn_ok.isEnabled())
                self.start.assert_not_called()
                if key is None:
                    self.win.btn_ok.click()
                else:
                    QTest.keyClick(self.win, key, Qt.ControlModifier)
                self.start.assert_called_once_with(uninstall=False)

    def test_target_change_invalidates_prompt_even_if_changed_back(self):
        for field, new_value, original in (
            (self.win.install_dir_input, "Z:/FAKE_B/XYTD_CAM", self.install_dir),
            (self.win.genesis_dir_input, "Z:/FAKE_GEN_B", self.genesis_dir),
        ):
            with self.subTest(target=new_value):
                self.start.reset_mock()
                self._prompt()
                field.setText(new_value)
                still_visible = self.win.confirm_bar.isVisible()
                field.setText(original)
                self.win.btn_confirm_uninstall.click()
                self.start.assert_not_called()
                self.assertFalse(still_visible)

    def test_confirm_rechecks_target_when_text_signal_was_blocked(self):
        for field, new_value in ((self.win.install_dir_input, "Z:/FAKE_B/XYTD_CAM"),
                                 (self.win.genesis_dir_input, "Z:/FAKE_GEN_B")):
            with self.subTest(target=new_value):
                self.start.reset_mock()
                self._prompt()
                with QSignalBlocker(field):
                    field.setText(new_value)
                self.win.btn_confirm_uninstall.click()
                self.start.assert_not_called()
                self.assertFalse(self.win.confirm_bar.isVisible())

    def test_hidden_or_cancelled_confirm_cannot_start_uninstall(self):
        with self.subTest(stage="initial"):
            self.win.btn_confirm_uninstall.click()
            self.start.assert_not_called()
        self.start.reset_mock()
        self._prompt()
        self.win.btn_cancel_uninstall.click()
        self.win.btn_confirm_uninstall.click()
        self.start.assert_not_called()

    def test_explicit_confirmation_is_consumed_once(self):
        self._prompt()
        self.win.btn_confirm_uninstall.click()
        self.assertFalse(self.win.confirm_bar.isVisible())
        self.win.btn_confirm_uninstall.click()
        self.start.assert_called_once_with(uninstall=True)

    def test_close_and_reopen_discards_confirmation(self):
        self._prompt()
        self.win.close()
        self.assertFalse(self.win.isVisible())
        self.win.show()
        self.app.processEvents()
        self.assertFalse(self.win.confirm_bar.isVisible())
        self.assertTrue(self.win.btn_ok.isEnabled())
        self.win.btn_confirm_uninstall.click()
        self.start.assert_not_called()
