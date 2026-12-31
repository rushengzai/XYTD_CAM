"""验证离线巡检的边界判据、输出契约和真实预览窗口。"""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QComboBox, QLineEdit, QPushButton, QWidget

from scripts import check_ui_layout as layout


def invoke(*args):
    stream = io.StringIO()
    with redirect_stdout(stream):
        code = layout.main(["--json", *args])
    return code, json.loads(stream.getvalue())


class StaticChecks(unittest.TestCase):
    def test_wcag_ratios_and_thresholds_without_rounding(self):
        self.assertAlmostEqual(layout.contrast_ratio("#000", "#ffffff"), 21)
        self.assertAlmostEqual(layout.contrast_ratio("#ABc", "#aabbCC"), 1)
        self.assertAlmostEqual(layout.contrast_ratio("#f00", "#fff"), 3.99848, places=4)
        self.assertTrue(layout.meets_contrast("#767676", "#fff"))
        self.assertFalse(layout.meets_contrast("#777777", "#fff"))
        self.assertTrue(layout.meets_contrast("#fff", "#949494", large_text=True))
        self.assertFalse(layout.meets_contrast("#fff", "#959595", large_text=True))
        with patch.object(layout, "contrast_ratio", return_value=4.5):
            self.assertTrue(layout.meets_contrast("#000", "#fff"))
        with patch.object(layout, "contrast_ratio", return_value=3.0):
            self.assertTrue(layout.meets_contrast("#000", "#fff", large_text=True))
        for invalid in ("", "000", "#ff", "#abcd", "#000000ff", "#GGG"):
            with self.assertRaises(ValueError):
                layout.contrast_ratio(invalid, "#fff")

    def test_token_exclusions_comments_and_multiline_strings(self):
        with layout.isolated_prefs() as root:
            for name in ("tokens.py", "theme_palette.py", "liquid_theme.py", "vector_icons.py", "icon_paint.py"):
                (root / name).write_text('COLOR = "#fff"', encoding="utf-8")
            (root / "business.py").write_text(
                '# 注释 #999\n'
                'css = """color: #aBc;\nbackground: #00FfAA;"""\n'
                'x = "#fff"  # token-exempt: 示例\n'
                's = "#00000000 #aaaa #abcDEF0 #abcdname"\n'
                'y = f"{x} #112 #22B # token-exempt: 不是注释"\n',
                encoding="utf-8",
            )
            warnings = layout.token_warnings(root)
        self.assertEqual([(w["line"], w["color"]) for w in warnings],
                         [(2, "#aBc"), (3, "#00FfAA"), (6, "#112"), (6, "#22B")])
        self.assertEqual({w["file"] for w in warnings}, {"business.py"})

    def test_token_baseline_and_strict_exit_codes(self):
        warning = {"file": "x.py", "line": 1, "color": "#fff"}
        with patch.object(layout, "check_layout"), patch.object(layout, "token_warnings") as scan:
            scan.return_value = [warning]
            for args, expected in [((), 0), (("--strict-tokens",), 1)]:
                code, report = invoke(*args)
                self.assertEqual(code, expected)
                self.assertEqual(report["ok"], expected == 0)
                self.assertEqual(report["token_warnings"], [warning])
                self.assertFalse(report["violations"])
            scan.return_value = []
            self.assertEqual(invoke("--strict-tokens")[0], 0)

    def test_invalid_selections_and_failed_construction_are_not_vacuous_success(self):
        with patch.object(layout, "check_layout", side_effect=RuntimeError("构造异常")) as check:
            for args in (("--themes", "light,"), ("--themes", "purple"), ("--viewports", "0x800"),
                         ("--viewports", "1024,768"), ("--viewports", ""), ("--tools", ""),
                         ("--tools", "line_check,"), ("--tools", "unknown"), ("--tools", "all,makedwg"),
                         ("--tools", "select_pad")):
                code, report = invoke(*args)
                self.assertEqual(code, 1)
                self.assertTrue(report["violations"])
            check.assert_not_called()
            code, report = invoke()
            self.assertEqual(code, 1)
            self.assertIn("构造异常", str(report["violations"]))

    def test_isolate_and_restore_preferences_on_exception(self):
        with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": "original"}):
            os.environ.pop("QT_QPA_PLATFORM", None)
            with self.assertRaisesRegex(ValueError, "退出"):
                with layout.isolated_prefs() as root:
                    self.assertEqual(os.environ["QT_QPA_PLATFORM"], "offscreen")
                    for key in ("XYTD_THEME_PREFS_PATH", "XYTD_EXPORT_STATE_PATH"):
                        self.assertEqual(Path(os.environ[key]).parent, root)
                    raise ValueError("退出")
            self.assertFalse(root.exists())
            self.assertEqual(os.environ["XYTD_THEME_PREFS_PATH"], "original")
            self.assertNotIn("QT_QPA_PLATFORM", os.environ)


class GeometryChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = cls.enterClassContext(layout.isolated_prefs())
        from xytd_cam.ui.widgets.window_utils import ensure_qt_app

        cls.app = ensure_qt_app()

    def setUp(self):
        self.window = QWidget()
        self.window.setAttribute(Qt.WA_DontShowOnScreen)
        self.window.setGeometry(20, 20, 400, 260)
        self.addCleanup(self.window.close)
        self.area = QRect(0, 0, 640, 480)

    def errors(self):
        self.window.show()
        self.app.processEvents()
        return layout.geometry_errors(self.window, self.area)

    def test_overlap_is_strictly_above_one_quarter_of_smaller(self):
        button = QPushButton(self.window)
        button.setGeometry(0, 0, 100, 40)
        field = QLineEdit(self.window)
        field.setGeometry(90, 0, 40, 20)
        self.assertEqual(self.errors(), [])
        field.move(89, 0)
        self.assertIn("重叠", str(self.errors()))
        field.hide()
        self.assertEqual(self.errors(), [])

    def test_same_coordinates_different_parents_and_two_pixel_tolerance(self):
        parents = [QWidget(self.window), QWidget(self.window)]
        for index, parent in enumerate(parents):
            parent.setGeometry(110 * index, 0, 100, 40)
            dropdown = QComboBox(parent)
            dropdown.setGeometry(-2, 0, 104, 40)
        self.assertEqual(self.errors(), [])
        dropdown.move(-3, 0)
        self.assertIn("超出父容器", str(self.errors()))
        dropdown.setGeometry(0, 0, 0, 20)
        self.assertIn("尺寸无效", str(self.errors()))

    def test_window_frame_must_fit_and_be_shown(self):
        self.assertTrue(layout.geometry_errors(self.window, self.area))
        self.assertFalse(self.errors())
        self.window.move(350, 30)
        self.assertIn("超出可用区", str(self.errors()))

    def test_screenshot_does_not_replace_existing_evidence(self):
        path = self.root / "existing.png"
        path.write_bytes(b"preserve")
        self.assertFalse(self.errors())
        with self.assertRaisesRegex(ValueError, "截图已存在"):
            layout._save_screenshot(self.window, path)
        self.assertEqual(path.read_bytes(), b"preserve")

    def test_shrink_requires_both_conditions_on_same_dimension(self):
        self.assertFalse(layout.shrank((400, 260), (390, 240), (380, 260)))
        self.assertFalse(layout.shrank((400, 260), (350, 250), (350, 249)))
        self.assertTrue(layout.shrank((400, 260), (390, 240), (379, 260)))
        self.assertTrue(layout.shrank((400, 260), (390, 240), (400, 239)))

    def test_update_that_releases_original_minimum_is_caught(self):
        self.window.setMinimumSize(360, 240)
        self.assertFalse(self.errors())
        report = {"violations": [], "checked_windows": []}

        def collapse(window, tool):
            window.setMinimumHeight(120)
            window.resize(400, 150)

        with patch.object(layout, "_update", side_effect=collapse):
            layout._inspect(report, self.window, "test", self.area, "light", None)
        self.assertIn("异常缩水", str(report["violations"]))

    def test_real_preview_matrix_and_png_files(self):
        output = self.root / "captures"
        code, report = invoke("--themes", "dark", "--viewports", "960x520", "--dump-screenshots", str(output))
        self.assertEqual(code, 0, report["violations"])
        self.assertEqual(set(report), {"ok", "checked_windows", "proven", "skipped", "violations",
                                       "token_warnings", "screenshots"})
        self.assertEqual({row["window"] for row in report["checked_windows"]}, {
            "DockWindow", "LineCheckWindow", "ImpedanceWindow", "MakeDwgWindow", "OutputDrlWindow",
            "OutputGerberWindow", "DrillResizeWindow", "FengbianWindow",
        })
        self.assertEqual(len(set(report["screenshots"])), 8)
        for row, filename in zip(report["checked_windows"], report["screenshots"], strict=True):
            self.assertEqual((row["theme"], row["viewport"]), ("dark", "960x520"))
            self.assertLessEqual(row["after"][1], 520)
            self.assertEqual(Path(filename).parent, output)
            self.assertTrue(Path(filename).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertFalse(QImage(filename).isNull())

    def test_contrast_is_classified_before_rounding_on_each_background(self):
        from xytd_cam.ui.theme.tokens import COLORS

        def ratio(foreground, background):
            if foreground == COLORS.text_muted and background == COLORS.bg_subtle:
                return 4.499
            return 4.5

        report = {"proven": [], "violations": []}
        with patch.object(layout, "contrast_ratio", side_effect=ratio):
            layout.check_layout(report, ["light"], [], None)
        self.assertEqual(len(report["violations"]), 1)
        self.assertIn("text_muted 与 bg_subtle", report["violations"][0])
        for text in ("text_secondary", "text_muted"):
            for bg in ("bg_canvas", "bg_surface", "bg_subtle"):
                if (text, bg) != ("text_muted", "bg_subtle"):
                    self.assertIn(f"{text} 与 {bg}", str(report["proven"]))

    def test_explicit_tools_preserve_order_and_distinguish_shared_window_screenshots(self):
        code, report = invoke("--themes", "light", "--viewports", "1600x900",
                              "--tools", "fengbian_set, line_check, fengbian_pnl,fengbian_set",
                              "--dump-screenshots", str(self.root / "shared"))
        self.assertEqual(code, 0, report["violations"])
        self.assertEqual([row["window"] for row in report["checked_windows"]],
                         ["DockWindow", "FengbianWindow", "LineCheckWindow", "FengbianWindow"])
        self.assertEqual(len(set(report["screenshots"])), 4)

    def test_all_tools_cover_every_preview_window(self):
        from xytd_cam.ui.dock.dock_window import _WINDOW_FACTORY_SPECS

        with patch.object(layout, "_preview_window", wraps=layout._preview_window) as preview:
            code, report = invoke("--tools", "all", "--themes", "light", "--viewports", "1600x900")
        self.assertEqual(code, 0, report["violations"])
        self.assertCountEqual([call.args[1] for call in preview.call_args_list], _WINDOW_FACTORY_SPECS.keys())
        self.assertEqual(len(report["checked_windows"]), len(_WINDOW_FACTORY_SPECS) + 1)
