"""在独立解释器验证通用控件、主题和错误框的依赖方向与兼容导出。"""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class UiImportTests(unittest.TestCase):
    def probe(self, code):
        with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "TMP": scratch, "TEMP": scratch,
                   "XYTD_THEME_PREFS_PATH": str(Path(scratch) / "dock_prefs.json")}
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", "-c", "import sys\nsys.path.insert(0, 'src')\n" + code],
                cwd=ROOT, env=env, encoding="utf-8", capture_output=True, timeout=20,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_output_card_only_loads_switch_when_needed(self):
        self.probe("""
from PyQt5.QtWidgets import QApplication
from xytd_cam.ui.export_widgets import OutputDirCard
app = QApplication([])
plain = OutputDirCard("")
assert plain.auto_sort_switch is None and "xytd_cam.ui.choice_controls" not in sys.modules
card = OutputDirCard("", enable_auto_sort=True)
from xytd_cam.ui.choice_controls import AnimatedSwitch
assert isinstance(card.auto_sort_switch, AnimatedSwitch)
assert "xytd_cam.ui.base_dialog" not in sys.modules
""")

    def test_theme_and_error_dialog_do_not_require_app_bootstrap(self):
        self.probe("""
from PyQt5.QtWidgets import QApplication
from xytd_cam.ui.liquid_theme import get_theme_manager
app = QApplication([])
get_theme_manager().init_app_theme(app)
assert app.styleSheet()
from xytd_cam.ui.base_dialog import build_error_dialog
box = build_error_dialog(None, "Title", "Message")
assert box.windowTitle() == "Title"
assert "xytd_cam.ui.window_utils" not in sys.modules
box.close()
""")

    def test_refresh_and_theme_compatibility_exports(self):
        self.probe("""
from xytd_cam.ui import window_effects as effects
assert "xytd_cam.ui.vector_icons" not in sys.modules
from xytd_cam.ui import vector_icons, window_utils, window_presentation
assert "xytd_cam.ui.base_dialog" not in sys.modules
assert "xytd_cam.ui.liquid_theme" not in sys.modules
assert "xytd_cam.core.genesis_client" not in sys.modules
for name in ("_RefreshSpinController", "install_refresh_spin"):
    assert getattr(effects, name) is getattr(vector_icons, name) is getattr(window_utils, name)
for name in ("apply_app_theme_stylesheet", "apply_win10_window_chrome", "bring_to_front", "load_logo_pixmap"):
    assert getattr(window_utils, name) is getattr(window_presentation, name)
""")

    def test_startup_error_dialog_loads_on_demand_and_keeps_focus_request(self):
        self.probe("""
from unittest.mock import patch
from PyQt5.QtWidgets import QDialog
from xytd_cam.ui import window_utils
app = window_utils.ensure_qt_app()
assert "xytd_cam.ui.base_dialog" not in sys.modules
with patch.object(window_utils, "bring_to_front") as focus, patch.object(QDialog, "exec_", return_value=0) as modal:
    window_utils.show_error_dialog("Title", "Message")
    modal.assert_called_once()
    box = focus.call_args.args[0]
    focus.assert_called_once_with(box, keep_on_top=True)
    assert box.windowTitle() == "Title" and box.isVisible()
    box.close()
""")
