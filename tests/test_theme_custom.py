"""档位 2 自定义换肤引擎、外观弹窗、方案 B 侧栏与 HUD 悬浮栏单元测试。"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QLabel

from xytd_cam.ui.widgets.base_dialog import _ErrorDialog
from xytd_cam.ui.tools.char_controls import _SAVED_BAR_POS, _SelectionBar
from xytd_cam.ui.tools.char_edit_window import CharEditWindow
from xytd_cam.ui.widgets.choice_controls import AnimatedSwitch
from xytd_cam.ui.tools.copper_script_window import CopperScriptWindow
from xytd_cam.ui.widgets.dialog_prompts import ConfirmDialog
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.widgets.layer_controls import LayerSelectRow
from xytd_cam.ui.theme.liquid_theme import (
    get_theme_manager,
    load_persisted_theme_spec,
    save_persisted_theme_spec,
)
from xytd_cam.ui.previews.preview import _PreviewCharEditService, _PreviewCopperScriptService, _PreviewDockService
from xytd_cam.ui.widgets.theme_dialog import ThemeSettingsDialog
from xytd_cam.ui.theme.theme_palette import (
    DEFAULT_ACCENT,
    PRESET_CUSTOM,
    PRESET_PINE,
    PRESET_TITANIUM,
    SURFACE_NEUTRAL,
    SURFACE_OLED,
    SURFACE_TINTED,
    SURFACE_TONE_LABELS,
    SURFACE_WARM,
    THEME_DARK,
    THEME_LIGHT,
    THEME_PRESETS,
    ThemeSpec,
    contrast_ratio,
    normalize_theme_spec,
)
from xytd_cam.ui.theme.tokens import RADII, Colors, build_app_stylesheet, build_colors_for_spec
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class ThemeCustomAndPlanBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._widgets = []
        self._mgr = get_theme_manager()
        self._orig_spec = self._mgr.current_spec
        if self._orig_spec != ThemeSpec():
            self._mgr.apply_theme_spec(ThemeSpec(), persist=False)

    def tearDown(self) -> None:
        for w in self._widgets:
            try:
                w.close()
                w.deleteLater()
            except RuntimeError:
                pass
        self._app.processEvents()
        if self._mgr.current_spec != self._orig_spec:
            self._mgr.apply_theme_spec(self._orig_spec, persist=False)
        _SAVED_BAR_POS.clear()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_plan_b_radii_and_palette_contrast_guardrails(self) -> None:
        self.assertEqual((RADII.card, RADII.control, RADII.badge), (10, 6, 4))
        test_accents = [item.accent for item in THEME_PRESETS] + ["#FFFF00", "#00FFFF", "#080808", "#E11D48"]
        for mode in (THEME_LIGHT, THEME_DARK):
            for surface, _label in SURFACE_TONE_LABELS:
                for accent in test_accents:
                    spec = normalize_theme_spec(mode, preset=PRESET_CUSTOM, accent=accent, surface=surface)
                    pal = build_colors_for_spec(spec)
                    with self.subTest(spec=spec):
                        for background in ("bg_surface", "bg_canvas", "bg_subtle"):
                            bg = getattr(pal, background)
                            for role in ("text_primary", "text_secondary", "text_muted"):
                                ratio = contrast_ratio(getattr(pal, role), bg)
                                self.assertGreaterEqual(
                                    ratio, 7.5 if role == "text_secondary" else 4.5, f"{role} / {background}",
                                )
                        primary = contrast_ratio(pal.text_primary, pal.bg_surface)
                        secondary = contrast_ratio(pal.text_secondary, pal.bg_surface)
                        muted = contrast_ratio(pal.text_muted, pal.bg_surface)
                        self.assertGreater(primary, secondary)
                        self.assertGreaterEqual(secondary - muted, 1.5)
                    self.assertGreaterEqual(
                        contrast_ratio(pal.brand_fg, pal.bg_surface),
                        4.5,
                        msg=f"fg contrast failed for {spec}",
                    )
                    self.assertGreaterEqual(
                        contrast_ratio(pal.brand_on_primary, pal.brand_primary),
                        4.5,
                        msg=f"button contrast failed for {spec}",
                    )
                    # 语义危险红保持稳定锁定，不随自定义主色跑偏
                    expected_danger = "#B42318" if mode == THEME_LIGHT else "#F89B95"
                    self.assertEqual(pal.status_danger_fg, expected_danger)

        # 极暗深黑模式画布足够暗以贴合 Genesis 2000 纯黑画布
        oled_dark = build_colors_for_spec(ThemeSpec(mode=THEME_DARK, preset=PRESET_TITANIUM, accent="#2563EB", surface=SURFACE_OLED))
        self.assertEqual(oled_dark.bg_canvas, "#090B0A")

        # 不同自定义主色生成不同样式表（缓存键不碰撞）
        qss_pine = build_app_stylesheet(1.0, spec=ThemeSpec(mode=THEME_DARK, preset=PRESET_PINE))
        qss_blue = build_app_stylesheet(1.0, spec=ThemeSpec(mode=THEME_DARK, preset=PRESET_TITANIUM, accent="#2563EB"))
        self.assertNotEqual(qss_pine, qss_blue)

    def test_engineering_labels_use_secondary_text_in_both_modes(self) -> None:
        defaults = Colors()
        pine = build_colors_for_spec(ThemeSpec())
        for name in ("text_primary", "text_secondary", "text_muted"):
            self.assertEqual(getattr(defaults, name), getattr(pine, name))
        for mode in (THEME_LIGHT, THEME_DARK):
            spec = ThemeSpec(mode=mode)
            self._mgr.apply_theme_spec(spec, persist=False)
            for role in ("monoSmall", "secondary", "metaInline"):
                with self.subTest(mode=mode, role=role):
                    label = self._track(QLabel("X 0.125"))
                    label.setProperty("role", role)
                    label.ensurePolished()
                    color = label.palette().color(label.foregroundRole())
                    self.assertEqual(color.name().upper(), build_colors_for_spec(spec).text_secondary)

    def test_theme_spec_persistence_and_legacy_compat(self) -> None:
        with temp_dir() as tmp:
            prefs_path = Path(tmp) / "dock_prefs.json"
            prefs_path.write_text('{"theme": "dark", "dock_side": "left"}', encoding="utf-8")
            with mock.patch("xytd_cam.core.step_naming.dock_prefs_path", return_value=prefs_path):
                legacy = load_persisted_theme_spec()
                self.assertEqual(legacy.mode, THEME_DARK)
                self.assertEqual(legacy.preset, PRESET_PINE)
                self.assertEqual(legacy.surface, SURFACE_TINTED)

                custom = ThemeSpec(mode=THEME_DARK, preset=PRESET_CUSTOM, accent="#0F766E", surface=SURFACE_OLED)
                save_persisted_theme_spec(custom)
                restored = load_persisted_theme_spec()
                self.assertEqual(restored, custom)
                raw = json.loads(prefs_path.read_text(encoding="utf-8"))
                self.assertEqual(raw["dock_side"], "left")
                self.assertEqual(raw["theme_accent"], "#0F766E")
                self.assertEqual(raw["theme_surface"], SURFACE_OLED)

    def test_theme_dialog_live_preview_cancel_and_save(self) -> None:
        with temp_dir() as tmp:
            prefs_path = Path(tmp) / "dock_prefs.json"
            with mock.patch("xytd_cam.core.step_naming.dock_prefs_path", return_value=prefs_path):
                dlg = self._track(ThemeSettingsDialog())
                dlg._on_select_preset(PRESET_TITANIUM)
                dlg._on_surface_changed(SURFACE_WARM)
                self.assertEqual(self._mgr.current_spec.preset, PRESET_TITANIUM)
                self.assertEqual(self._mgr.current_spec.surface, SURFACE_WARM)

                # 取消必须无损恢复打开前的皮肤
                dlg._on_cancel_restore()
                self.assertEqual(self._mgr.current_spec, ThemeSpec())
                self.assertIsNone(dlg.saved_spec)

                # 再次打开修改并保存持久化
                dlg2 = self._track(ThemeSettingsDialog())
                dlg2._on_mode_changed(THEME_DARK)
                dlg2._on_hex_edited("#8B5CF6")
                dlg2._on_surface_changed(SURFACE_NEUTRAL)
                dlg2._on_save()
                self.assertIsNotNone(dlg2.saved_spec)
                self.assertEqual(self._mgr.current_spec.mode, THEME_DARK)
                self.assertEqual(self._mgr.current_spec.accent, "#8B5CF6")
                self.assertEqual(load_persisted_theme_spec().surface, SURFACE_NEUTRAL)

    def test_base_widgets_live_retheme_without_error(self) -> None:
        sw = self._track(AnimatedSwitch(checked=True))
        row = self._track(LayerSelectRow(None, "gtl", True, lambda _n: None, "rowTest"))
        confirm = self._track(ConfirmDialog(None, "确认", "测试", tone="danger"))
        err = self._track(_ErrorDialog(None, "失败", "详情"))
        for w in (sw, row, confirm, err):
            w.show()
        self._mgr.apply_theme_spec(
            ThemeSpec(mode=THEME_DARK, preset=PRESET_CUSTOM, accent="#2563EB", surface=SURFACE_OLED),
            persist=False,
        )
        self._app.processEvents()
        self.assertEqual(self._mgr.current_theme, THEME_DARK)

    def test_dock_plan_b_tabs_recent_context_and_palette(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        self.assertTrue(hasattr(dock, "btn_palette"))
        self.assertTrue(hasattr(dock, "view_tabs"))

        # 记录常用工具后「常用」分段仅显示该工具
        dock._record_recent_tool("line_check")
        dock.view_tabs.setCurrentData("recent", animate=False)
        self._app.processEvents()
        visible = [tid for tid, btn in dock._tool_buttons.items() if not btn.isHidden()]
        self.assertEqual(visible, ["line_check"])

        # 「已开」分段空态提示，打开后显示对应工具
        dock.view_tabs.setCurrentData("open", animate=False)
        self._app.processEvents()
        self.assertTrue(dock.empty_label.isVisible())
        dock._open_windows["line_check"] = type("_StubWin", (), {"close": lambda self: None})()
        dock._sync_tool_button_state("line_check")
        self._app.processEvents()
        visible_open = [tid for tid, btn in dock._tool_buttons.items() if not btn.isHidden()]
        self.assertEqual(visible_open, ["line_check"])

        # 活跃上下文条自动显示 JOB/STEP
        class _Ctx:
            job = "x260418a"
            step = "edit"

        dock._update_active_context_strip(_Ctx())
        self.assertTrue(dock.context_strip.isVisible())
        self.assertEqual(dock.ctx_summary.text(), "X260418A · EDIT")
        self.assertIn("X260418A · EDIT", dock.context_strip.toolTip())

        # Ctrl+K 聚焦函数
        dock._focus_search()
        self.assertEqual(dock.search_input.placeholderText(), "搜索功能…  (Ctrl+K)")

    def test_selection_bar_hud_presets_and_shortcuts(self) -> None:
        win = self._track(CharEditWindow(_PreviewCharEditService()))
        win._on_select()
        bar = win._selection_bar
        self.assertIsInstance(bar, _SelectionBar)
        assert bar is not None
        self._track(bar)

        # 点击字高快捷预设胶囊同步主窗微调框与摘要
        self.assertEqual(len(bar._preset_buttons), 3)
        bar._preset_buttons[0][1].click()
        self.assertAlmostEqual(win.height_spin.value(), 0.6, places=3)
        self.assertIn("0.600", bar.summary_label.text())

        # Esc 快捷键触发完成退出
        bar._trigger_cancel_shortcut()
        self.assertIsNone(win._selection_bar)

        # 铜皮转网格悬浮栏显示真实线宽/步距
        copper_win = self._track(CopperScriptWindow(_PreviewCopperScriptService("copper_to_mesh"), tool_id="copper_to_mesh"))
        copper_win._on_partial_select()
        cbar = copper_win._selection_bar
        assert cbar is not None
        self._track(cbar)
        self.assertIn("线宽", cbar.summary_label.text())
        self.assertIn("步距", cbar.summary_label.text())


if __name__ == "__main__":
    unittest.main()
