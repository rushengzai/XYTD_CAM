"""在独立解释器验证窗口工厂、离线预览与通用控件的依赖方向和兼容导出。"""

from pathlib import Path
import os
import subprocess
import sys
import unittest
from tests.temp_paths import temp_dir


ROOT = Path(__file__).resolve().parents[1]


class UiImportTests(unittest.TestCase):
    def probe(self, code):
        with temp_dir() as scratch:
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "TMP": scratch, "TEMP": scratch,
                   "XYTD_THEME_PREFS_PATH": str(Path(scratch) / "dock_prefs.json")}
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", "-c", "import sys\nsys.path.insert(0, 'src')\n" + code],
                cwd=ROOT, env=env, encoding="utf-8", capture_output=True, timeout=20,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_contracts_do_not_load_ui_qt_or_services(self):
        self.probe("""
from xytd_cam.contracts import TOOL_SPECS
assert TOOL_SPECS
blocked = {"xytd_cam.ui", "xytd_cam.modules", "PyQt5", "PyQt6", "PySide2", "PySide6"}
loaded = blocked.intersection(sys.modules)
assert not loaded, loaded
""")

    def test_resolving_window_factories_does_not_load_services_or_genesis_client(self):
        self.probe("""
from xytd_cam.contracts import TOOL_SPECS
from xytd_cam.ui.dock.dock_window import _default_window_factory, _WINDOW_FACTORY_SPECS
assert set(_WINDOW_FACTORY_SPECS) == set(TOOL_SPECS) - {"select_pad"}
assert _default_window_factory("select_pad") is None
services = {spec.module for spec in TOOL_SPECS.values()} | {"xytd_cam.core.genesis_client"}
for tool, (_, expected) in _WINDOW_FACTORY_SPECS.items():
    factory = _default_window_factory(tool)
    assert callable(factory) and factory.__name__ == expected, tool
    loaded = services.intersection(sys.modules)
    assert not loaded, (tool, loaded)
""")

    def test_preview_helpers_do_not_load_windows_qt_or_host_services(self):
        self.probe("""
from xytd_cam.ui.previews import preview
from xytd_cam.contracts import TOOL_SPECS, CharEditRequest
ctx = preview._PreviewCopperScriptService("copper_to_mesh").load_context()
assert ctx.work_layer == "gtl" and "gbl" in ctx.copper_layers
result = preview._PreviewCharEditService().run(CharEditRequest("job", "edit"))
assert result.ok and result.symbol == "r120"
blocked = {spec.module for spec in TOOL_SPECS.values()} | {"xytd_cam.core.genesis_client", "PyQt5"}
loaded = blocked.intersection(sys.modules)
loaded.update(n for n in sys.modules if n.startswith("xytd_cam.ui.") and n.endswith("_window"))
assert not loaded, loaded
""")

    def test_output_card_only_loads_switch_when_needed(self):
        self.probe("""
from PyQt5.QtWidgets import QApplication
from xytd_cam.ui.widgets.export_widgets import OutputDirCard
app = QApplication([])
plain = OutputDirCard("")
assert plain.auto_sort_switch is None and "xytd_cam.ui.widgets.choice_controls" not in sys.modules
card = OutputDirCard("", enable_auto_sort=True)
from xytd_cam.ui.widgets.choice_controls import AnimatedSwitch
assert isinstance(card.auto_sort_switch, AnimatedSwitch)
assert "xytd_cam.ui.widgets.base_dialog" not in sys.modules
""")

    def test_theme_and_error_dialog_do_not_require_app_bootstrap(self):
        self.probe("""
from PyQt5.QtWidgets import QApplication
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
app = QApplication([])
get_theme_manager().init_app_theme(app)
assert app.styleSheet()
from xytd_cam.ui.widgets.base_dialog import build_error_dialog
box = build_error_dialog(None, "Title", "Message")
assert box.windowTitle() == "Title"
assert "xytd_cam.ui.widgets.window_utils" not in sys.modules
box.close()
""")

    def test_refresh_and_theme_compatibility_exports(self):
        self.probe("""
from xytd_cam.ui.theme import window_effects as effects
assert "xytd_cam.ui.theme.vector_icons" not in sys.modules
from xytd_cam.ui.theme import vector_icons, window_presentation
from xytd_cam.ui.widgets import window_utils
assert "xytd_cam.ui.widgets.base_dialog" not in sys.modules
assert "xytd_cam.ui.theme.liquid_theme" not in sys.modules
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
from xytd_cam.ui.widgets import window_utils
app = window_utils.ensure_qt_app()
assert "xytd_cam.ui.widgets.base_dialog" not in sys.modules
with patch.object(window_utils, "bring_to_front") as focus, patch.object(QDialog, "exec_", return_value=0) as modal:
    window_utils.show_error_dialog("Title", "Message")
    modal.assert_called_once()
    box = focus.call_args.args[0]
    focus.assert_called_once_with(box, keep_on_top=True)
    assert box.windowTitle() == "Title" and box.isVisible()
    box.close()
""")
