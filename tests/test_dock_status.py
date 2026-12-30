"""以 Windows 字体度量核对工作台底栏，避免 offscreen 的占位字体改变字宽。"""

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

if __package__:
    from .temp_paths import temp_dir
else:
    from temp_paths import temp_dir


_ROOT = Path(__file__).resolve().parents[1]


class DockStatusTests(unittest.TestCase):
    def test_status_at_normal_and_scaled_dpi(self):
        scratch = _ROOT / "build" / "s01_status_test"
        scratch.mkdir(parents=True, exist_ok=True)
        for scale in ("1", "1.5", "2"):
            with self.subTest(scale=scale), temp_dir(dir=scratch) as tmp:
                env = dict(os.environ, QT_QPA_PLATFORM="windows", QT_SCALE_FACTOR=scale,
                           PYTHONPATH=str(_ROOT / "src"), PYTHONUTF8="1",
                           XYTD_THEME_PREFS_PATH=str(Path(tmp) / "theme.json"),
                           TEMP=tmp, TMP=tmp, TMPDIR=tmp)
                proc = subprocess.run([sys.executable, "-B", __file__, "--check-status"],
                                      cwd=_ROOT, env=env, capture_output=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))


def _check_target_strip(check, dock, painted):
    from xytd_cam.ui.theme.tokens import COLORS, FONTS

    def strip_color(x):
        image = dock.context_strip.grab().toImage()
        return image.pixelColor(round(x * image.devicePixelRatioF()), image.height() // 2).name()

    check.assertTrue(dock.context_strip.isVisible())
    check.assertEqual(dock.context_strip.height(), 26)
    check.assertEqual(painted(dock.ctx_summary), "自动跟随活动页")
    check.assertEqual(strip_color(3), COLORS.bg_subtle.lower())
    check.assertTrue(dock.ctx_arrow.isVisible())
    check.assertFalse(dock.btn_unlock.isVisible())
    dock._update_active_context_strip(mock.Mock(job="demo_job", step="set"))
    check.assertEqual(painted(dock.ctx_summary), "DEMO_JOB · SET")
    dock._locked_target = ("demo_job", "pnl")
    dock._refresh_target_strip()
    dock._update_active_context_strip(mock.Mock(job="changed", step="edit"))
    check.assertEqual(painted(dock.ctx_summary), "DEMO_JOB · PNL")
    check.assertTrue(dock.ctx_summary.font().bold())
    check.assertEqual(dock.ctx_summary.font().family(), FONTS.mono)
    check.assertEqual(dock.ctx_summary.font().pixelSize(), FONTS.small_size)
    check.assertEqual(strip_color(3), COLORS.bg_selected.lower())
    check.assertEqual(strip_color(0), COLORS.border_brand.lower())
    check.assertFalse(dock.ctx_mode.pixmap().isNull())
    check.assertTrue(dock.btn_unlock.isVisible())
    check.assertEqual((dock.btn_unlock.width(), dock.btn_unlock.height()), (20, 20))
    check.assertFalse(dock.ctx_arrow.isVisible())
    check.assertNotIn("_locked_target", dock._build_prefs_payload())
    dock.btn_unlock.click()
    check.assertIsNone(dock._locked_target)
    check.assertEqual(painted(dock.ctx_summary), "DEMO_JOB · SET")
    dock._update_active_context_strip(mock.Mock(job="LONG_JOB" * 12, step="pnl"))
    check.assertIn("…", painted(dock.ctx_summary))
    check.assertIn("LONG_JOB" * 12 + " · PNL", dock.context_strip.toolTip())


def _check_status():
    from PyQt5.QtCore import QRect, Qt
    from PyQt5.QtWidgets import QApplication, QLabel

    from xytd_cam.contracts import GenesisConnectionStatus
    from xytd_cam.ui.dock.dock_status import _EXPANDED_WIDTH
    from xytd_cam.ui.dock.dock_window import DockWindow
    from xytd_cam.ui.theme.liquid_theme import get_theme_manager
    from xytd_cam.ui.previews.preview import _PreviewDockService
    from xytd_cam.ui.theme.tokens import APP_VERSION, THEME_DARK, THEME_LIGHT
    from xytd_cam.ui.widgets.window_utils import ensure_qt_app

    check = unittest.TestCase()
    # 统一以 1920×1040 可用区换算逻辑尺寸，同时覆盖字号选择与初次布局。
    scale = float(os.environ["QT_SCALE_FACTOR"])
    screen = mock.Mock()
    screen.name.return_value = "Preview"
    screen.availableGeometry.return_value = QRect(0, 0, round(1920 / scale), round(1040 / scale))
    screen.devicePixelRatio.return_value = scale
    with (
        mock.patch.object(QApplication, "primaryScreen", return_value=screen),
        mock.patch.object(DockWindow, "_target_screen", return_value=screen),
        mock.patch.object(DockWindow, "_refresh_connection_async"),
        mock.patch("xytd_cam.ui.dock.dock_window.bring_to_front"),
    ):
        app = ensure_qt_app()
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        dock.setAttribute(Qt.WA_DontShowOnScreen)
        dock.show()
        label = dock.status_text

        def painted(label=label):
            app.processEvents()
            with mock.patch("xytd_cam.ui.widgets.dialog_layout.QPainter") as painter:
                label.paintEvent(None)
                return painter.return_value.drawText.call_args.args[-1]

        try:
            app.processEvents()
            if scale == 2:
                check.assertEqual((dock.width(), dock.height()), (308, 500))
            for theme in (THEME_LIGHT, THEME_DARK):
                get_theme_manager().apply_theme(theme, persist=False)
                _check_target_strip(check, dock, painted)
                for message in ("已连接", "Genesis 已连接"):
                    dock._apply_connection_status(GenesisConnectionStatus(True, "1@HOST", message))
                    check.assertEqual(painted(), message)
                    check.assertGreaterEqual(label.contentsRect().width(), label.fontMetrics().horizontalAdvance(message))
                    check.assertIn("1@HOST", label.toolTip())
                for button in (dock.btn_diagnostics, dock.btn_settings, dock.btn_refresh):
                    check.assertTrue(button.isVisible())
                    check.assertGreaterEqual(button.width(), 28)
                    check.assertTrue(dock.status_card.rect().contains(button.geometry()))
                badge, = [w for w in dock.status_card.findChildren(QLabel) if w.text() == APP_VERSION]
                check.assertTrue(badge.isVisible())
                check.assertTrue(dock.status_card.rect().contains(badge.geometry()))
                check.assertGreaterEqual(badge.contentsRect().width(), badge.fontMetrics().horizontalAdvance(APP_VERSION))

                # 窄窗及恢复原宽时不重新发送连接状态，确保重布局后按实际可绘宽度省略。
                dock.setFixedWidth(_EXPANDED_WIDTH - 40)
                check.assertTrue(painted().endswith("…"))
                check.assertIn("Genesis 已连接", label.toolTip())
                dock.setFixedWidth(_EXPANDED_WIDTH)
                check.assertEqual(painted(), "Genesis 已连接")

                error = "Gateway 不可用：未检测到运行中的 Genesis"
                dock._apply_connection_status(GenesisConnectionStatus(False, message=error))
                check.assertEqual(painted(dock.ctx_summary), "自动跟随活动页")
                visible = painted()
                check.assertTrue(visible.endswith("…"))
                check.assertEqual(visible, label.fontMetrics().elidedText(error, Qt.ElideRight, label.contentsRect().width()))
                check.assertEqual(label.toolTip(), error)
                check.assertEqual(dock.width(), 308)
        finally:
            dock.close()
            app.processEvents()


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-status"]:
        _check_status()
    else:
        unittest.main()
