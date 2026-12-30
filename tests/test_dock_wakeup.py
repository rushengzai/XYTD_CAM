"""在独立的 Windows Qt 进程中核对真实的跨进程唤醒，避免套件的 offscreen 后端代替 HWND。"""

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
import uuid
from ctypes import wintypes
from unittest import mock

if __package__:
    from .temp_paths import temp_dir
else:
    from temp_paths import temp_dir


_ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "win32", "需要 Windows 原生窗口")
class DockWakeupTests(unittest.TestCase):
    def test_busy_instance_is_not_forced_visible_on_timeout(self):
        from xytd_cam.ui.widgets import window_utils

        with mock.patch.object(window_utils, "_user32") as user32:
            user32.FindWindowW.return_value = 123
            user32.SendMessageTimeoutW.return_value = 0
            window_utils._wake_existing_window("XYTD_Dock_Test_" + uuid.uuid4().hex)
            user32.SendMessageTimeoutW.assert_called_once()
            user32.ShowWindowAsync.assert_not_called()
            user32.SetForegroundWindow.assert_not_called()

    def test_second_instance_resumes_floating_and_minimized_dock(self):
        scratch = _ROOT / "build" / "s01_f10_test"
        scratch.mkdir(parents=True, exist_ok=True)
        with temp_dir(dir=scratch) as tmp:
            env = dict(os.environ, QT_QPA_PLATFORM="windows", PYTHONPATH=str(_ROOT / "src"),
                       XYTD_THEME_PREFS_PATH=str(Path(tmp) / "theme.json"))
            proc = subprocess.run([sys.executable, "-B", __file__, "--host"], cwd=_ROOT,
                                  env=env, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))


def _run_host():
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QWidget

    from xytd_cam.ui.dock.dock_window import DockWindow
    from xytd_cam.ui.previews.preview import _PreviewDockService
    from xytd_cam.ui.widgets.window_utils import ensure_qt_app, single_instance_guard

    app = ensure_qt_app()
    check = unittest.TestCase()
    check.assertEqual(app.platformName(), "windows")
    title = "XYTD_Dock_Test_" + uuid.uuid4().hex
    mutex = "Local\\" + title
    visible = ctypes.WinDLL("user32").IsWindowVisible
    visible.argtypes = [wintypes.HWND]
    visible.restype = wintypes.BOOL

    def wake(window, hwnd):
        # 在原实例继续处理消息的同时，运行与再次按 F10 相同的互斥锁分支。
        with subprocess.Popen([sys.executable, "-B", __file__, "--wake", mutex, title]) as child:
            deadline = time.monotonic() + 10
            while child.poll() is None and time.monotonic() < deadline:
                QTest.qWait(10)
            check.assertEqual(child.poll(), 0)
        QTest.qWait(100)
        check.assertEqual(int(window.winId()), hwnd)
        check.assertTrue(window.isVisible())
        check.assertTrue(visible(hwnd))
        check.assertFalse(window.isMinimized())

    def wake_dock():
        wake(dock, dock_hwnd)
        check.assertFalse(dock._collapsed)
        check.assertFalse(ball.isVisible())
        check.assertFalse(visible(int(ball.winId())))
        check.assertEqual(app.quitOnLastWindowClosed(), orig_quit)

    with single_instance_guard(mutex, title) as first:
        check.assertTrue(first)
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        ball = dock.floating_ball
        dock.setWindowTitle(title)
        ball.setWindowTitle(title + "_ball")
        orig_quit = app.quitOnLastWindowClosed()
        try:
            dock.show()
            QTest.qWait(50)
            dock_hwnd = int(dock.winId())
            dock.btn_ball.click()
            target = app.screens()[-1].availableGeometry().topLeft()
            ball.move(target)
            QTest.qWait(50)
            check.assertFalse(visible(dock_hwnd))
            check.assertTrue(visible(int(ball.winId())))
            wake_dock()
            check.assertEqual(dock.pos(), target)
            wake_dock()
            check.assertEqual(dock.pos(), target)
            dock.showMinimized()
            QTest.qWait(50)
            check.assertTrue(dock.isMinimized())
            wake_dock()
        finally:
            dock.close()
            app.processEvents()

        # 采集器共用守卫。普通窗口不处理工作台专用消息，仍应执行原生恢复。
        other = QWidget()
        title += "_other"
        other.setWindowTitle(title)
        try:
            other.showMinimized()
            QTest.qWait(50)
            check.assertTrue(other.isMinimized())
            wake(other, int(other.winId()))
        finally:
            other.close()
            app.processEvents()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--host"]:
        _run_host()
    elif sys.argv[1:2] == ["--wake"]:
        from xytd_cam.ui.widgets.window_utils import single_instance_guard

        with single_instance_guard(*sys.argv[2:]) as first:
            sys.exit(1 if first else 0)
    else:
        unittest.main()
