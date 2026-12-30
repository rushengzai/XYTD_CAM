"""在工作区临时目录中验证 UI 静态门禁，无需启动 Qt。"""

from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import release_ui_guardrails as guards
from scripts.check_release import check_ui_structure
from tests.temp_paths import temp_dir


class UiGuardrailsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir()))
        self.ui = self.root / "src/xytd_cam/ui"
        self.write("__init__.py")

    def write(self, name, source=""):
        path = self.ui / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def packages(self, omit=None):
        for name in ("theme", "widgets", "dock", "tools", "apps", "previews"):
            if name != omit:
                self.write(f"{name}/__init__.py", "from __future__ import annotations\n")

    def test_reset_and_definition_do_not_consume_budget(self):
        self.write("widgets/button.py", """
def setStyleSheet(style): pass
w.setStyleSheet("")
w.setStyleSheet(" ; ; ")
w.setStyleSheet("Background : TRANSPARENT; border: NONE ; Padding: 0;")
w.setStyleSheet("background-color: transparent; padding: 0px")
""")
        self.assertEqual([], guards.ui_inline_qss_failures(self.root, max_exemptions=0))

    def test_visual_dynamic_and_nonstandard_calls_require_exemption(self):
        for args in ('"color: red"', '"border: none; padding: 1px"', 'f"background: {color}"',
                     'style=""', '"" , ""', 'None', 'style', 'b""', '"border"'):
            with self.subTest(args=args):
                self.write("widgets/button.py", f"w.setStyleSheet({args})")
                failures = guards.ui_inline_qss_failures(self.root)
                self.assertEqual(1, len(failures))
                self.assertIn("widgets/button.py:1", failures[0])

    def test_real_comments_only_and_multiline_start(self):
        self.write("view.py", '''
w.setStyleSheet("color: red; # qss-exempt: fake")
w.setStyleSheet(style)  # qss-exempt:
# qss-exempt: 不在同行
w.setStyleSheet(
    style
)  # qss-exempt: 普通调用闭合行无效
w.setStyleSheet(  # qss-exempt: 动态主题
    style
)
''')
        failures = guards.ui_inline_qss_failures(self.root)
        self.assertEqual(3, len(failures))
        for line in (2, 3, 5):
            self.assertIn(f"view.py:{line} ", "\n".join(failures))

    def test_budget_counts_calls_across_files(self):
        self.write("a.py", "x.setStyleSheet(qss)  # qss-exempt: 主题")
        self.write("tools/b.py", "y.setStyleSheet(qss)  # qss-exempt: 字体")
        self.assertEqual([], guards.ui_inline_qss_failures(self.root, max_exemptions=2))
        failures = guards.ui_inline_qss_failures(self.root, max_exemptions=1)
        self.assertEqual(1, len(failures))
        self.assertIn("豁免数量 2 超过上限 1", failures[0])

    def test_theme_mount_is_specific_to_file_and_receiver(self):
        self.write("theme/window_presentation.py", "app.setStyleSheet(theme)")
        self.assertEqual([], guards.ui_inline_qss_failures(self.root, max_exemptions=0))
        self.write("theme/window_presentation.py", "self.app.setStyleSheet(theme)")
        self.write("window.py", "app.setStyleSheet(theme)")
        self.assertEqual(2, len(guards.ui_inline_qss_failures(self.root)))

    def test_recursive_colors_and_physical_lines(self):
        self.write("tools/view.py", '''
# color: #aaa
a = f"{label} #AbCd01"
b = """#123
#456"""  # token-exempt: 仅本行
c = "#1234 #12345678 #123_"
d = "#abc # token-exempt: fake"
''')
        expected = [{"file": "tools/view.py", "line": n, "color": color}
                    for n, color in [(3, "#AbCd01"), (4, "#123"), (7, "#abc")]]
        self.assertEqual(expected, guards.token_warnings(self.ui))
        failures = guards.ui_hardcoded_colors_failures(self.root)
        self.assertEqual(3, len(failures))
        for item, failure in zip(expected, failures):
            self.assertIn(f"src/xytd_cam/ui/tools/view.py:{item['line']}", failure)
            self.assertIn(item["color"], failure)

    def test_palette_basenames_and_same_line_exemption(self):
        for name in ("tokens.py", "theme_palette.py", "liquid_theme.py", "vector_icons.py", "icon_paint.py"):
            self.write(f"theme/{name}", 'a = "#abc"')
        self.write("tokens.py", 'a = "#abcdef"')
        self.write("view.py", 'a = "#123456"  # token-exempt: 外部格式')
        self.assertEqual([], guards.ui_hardcoded_colors_failures(self.root))

    def test_registered_packages_and_root_files(self):
        self.packages()
        self.write("tools/view.py", "from ..widgets import button")
        self.write("previews/run.py", "import xytd_cam.ui.tools")
        self.assertEqual([], guards.ui_structure_failures(self.root))
        self.assertTrue(check_ui_structure(self.root).ok)
        self.write("legacy.py")
        result = check_ui_structure(self.root)
        self.assertFalse(result.ok)
        self.assertIn("legacy.py", result.detail)
        self.write("other.txt")
        errors = "\n".join(guards.ui_structure_failures(self.root))
        for name in ("legacy.py", "other.txt"):
            self.assertIn(name, errors)

    def test_missing_package_and_missing_init(self):
        self.packages(omit="dock")
        self.assertIn("dock", "\n".join(guards.ui_structure_failures(self.root)))
        self.write("dock/view.py")
        self.assertIn("__init__.py", "\n".join(guards.ui_structure_failures(self.root)))

    def test_unregistered_directory(self):
        self.packages()
        self.write("random/__init__.py")
        self.assertIn("random", "\n".join(guards.ui_structure_failures(self.root)))

    def test_cache_only_allows_regular_bytecode(self):
        self.packages()
        self.write("__pycache__/module.pyc")
        self.assertEqual([], guards.ui_structure_failures(self.root))
        self.write("__pycache__/hidden.py")
        (self.ui / "__pycache__/nested.pyc").mkdir()
        errors = "\n".join(guards.ui_structure_failures(self.root))
        self.assertIn("hidden.py", errors)
        self.assertIn("nested.pyc", errors)

    def test_links_and_junctions_without_windows_link_privileges(self):
        self.packages()
        self.write("__pycache__/module.pyc")
        self.assertEqual([], guards.ui_structure_failures(self.root))
        for method, name in (("is_symlink", "__init__.py"), ("is_symlink", "__pycache__/module.pyc"),
                             ("is_junction", "tools")):
            with self.subTest(method=method, name=name):
                target = self.ui / name
                with patch.object(Path, method, lambda path: path == target):
                    self.assertIn(f"ui/{name} ", "\n".join(guards.ui_structure_failures(self.root)))

    def test_init_rejects_nested_and_regular_imports(self):
        self.packages()
        for statement in ("import os", "from . import api", "def load():\n    import PyQt5"):
            with self.subTest(statement=statement):
                self.write("apps/__init__.py", statement)
                self.assertIn("apps/__init__.py", "\n".join(guards.ui_structure_failures(self.root)))

    def test_theme_and_widgets_check_all_import_paths(self):
        self.packages()
        for layer in ("theme", "widgets"):
            targets = ["dock", "tools", "apps", "previews"]
            if layer == "theme":
                targets.append("widgets")
            for target in targets:
                with self.subTest(layer=layer, target=target):
                    self.write(f"{layer}/view.py", "from typing import TYPE_CHECKING\n"
                               f"if TYPE_CHECKING:\n    from .. import {target}\n"
                               f"def load():\n    import xytd_cam.ui.{target}.page")
                    self.assertEqual(2, len(guards.ui_structure_failures(self.root)))
            self.write(f"{layer}/view.py")

    def test_preview_imports_only_outside_production(self):
        self.packages()
        for layer in ("dock", "tools", "apps"):
            with self.subTest(layer=layer):
                name = f"{layer}/view.py"
                self.write(name, "def load():\n    from ..previews import window")
                self.assertIn(name, "\n".join(guards.ui_structure_failures(self.root)))
                self.write(name, """
import typing as t
if t.TYPE_CHECKING:
    from ..previews import window
if __name__ == "__main__":
    import xytd_cam.ui.previews
""")
                self.assertEqual([], guards.ui_structure_failures(self.root))
