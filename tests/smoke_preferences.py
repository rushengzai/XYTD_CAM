"""Smoke preferences."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest import mock
from unittest.mock import patch
from xytd_cam.core.step_naming import (
    load_step_naming_config, PRESET_CUSTOM, PRESET_NET_PCS, PRESET_ORIG_EDIT, StepNamingConfig,
)
from xytd_cam.ui.base_dialog import LayerSelectCard
from xytd_cam.ui.contracts import (
    GoldAreaContext, InstallerContext, LayerMeta, NetlistCompareContext, OutputGerberContext,
)
from xytd_cam.ui.dock_window import DockWindow, StepNamingDialog
from PyQt5.QtWidgets import QMessageBox
from xytd_cam.ui.gold_area_window import GoldAreaWindow
from xytd_cam.ui.netlist_compare_window import NetlistCompareWindow
from xytd_cam.ui.installer_window import InstallerWindow
from xytd_cam.ui.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.preview import (
    _PreviewDockService, _PreviewGoldAreaService, _PreviewInstallerService,
    _PreviewNetlistCompareService, _PreviewOutputGerberService,
)
from xytd_cam.ui.tokens import build_app_stylesheet, _build_app_stylesheet_cached
from xytd_cam.ui.window_utils import (
    _cached_logo_pixmap, _cached_vector_icon, _cached_vector_pixmap, ensure_qss_arrow_icons,
    load_logo_pixmap, make_vector_icon, render_vector_pixmap, single_instance_guard,
)


class _SmokePreferences:
    def test_ui_caches_hit_for_stylesheet_vector_icons_and_logo(self):
        _build_app_stylesheet_cached.cache_clear()
        _cached_vector_pixmap.cache_clear()
        _cached_vector_icon.cache_clear()
        _cached_logo_pixmap.cache_clear()

        arrows = ensure_qss_arrow_icons("light")
        css1 = build_app_stylesheet(1.0, arrows=arrows, theme="light")
        css2 = build_app_stylesheet(1.0, arrows=arrows, theme="light")
        self.assertEqual(css1, css2)
        self.assertEqual(_build_app_stylesheet_cached.cache_info().hits, 1)

        p1 = render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2, dpr=1.0)
        p2 = render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2, dpr=1.0)
        self.assertFalse(p1.isNull())
        self.assertEqual(p1.size(), p2.size())
        self.assertGreaterEqual(_cached_vector_pixmap.cache_info().hits, 1)

        i1 = make_vector_icon("pin", 15, color="#1F6E43", active_color="#175835")
        i2 = make_vector_icon("pin", 15, color="#1F6E43", active_color="#175835")
        self.assertFalse(i1.isNull())
        self.assertFalse(i2.isNull())
        self.assertGreaterEqual(_cached_vector_icon.cache_info().hits, 1)

        l1 = load_logo_pixmap(28)
        l2 = load_logo_pixmap(28)
        self.assertIsNotNone(l1)
        self.assertIsNotNone(l2)
        self.assertGreaterEqual(_cached_logo_pixmap.cache_info().hits, 1)

    def test_layer_select_card_without_search_and_single_instance_guard_non_win32(self):
        card = LayerSelectCard(None, "无搜索选层卡", empty="暂无层")
        self.assertIsNone(card.search)
        rows = card.populate(("f01", "pth"), lambda name: QMessageBox(card))
        self.assertEqual(set(rows.keys()), {"f01", "pth"})
        card.set_enabled(False)
        self.assertFalse(card.layers.isEnabled())
        card.close()

        with mock.patch("xytd_cam.ui.window_utils.sys.platform", "linux"):
            with single_instance_guard("Local\\XYTD_TEST_MUTEX", "TEST") as first:
                self.assertTrue(first)

    def test_step_naming_dialog_rejects_explicit_role_collision_without_saving(self):
        dlg = self._track(StepNamingDialog())
        dlg._role_inputs["orig"].setText("PCS")
        dlg._role_inputs["edit"].setText("unit, pcs")
        with mock.patch.object(dlg, "show_error") as error:
            dlg._on_save()
        self.assertIn("pcs", error.call_args.args[1])
        self.assertIsNone(dlg.saved_config)
        self.assertFalse(Path(os.environ["XYTD_THEME_PREFS_PATH"]).exists())

    def test_step_naming_dialog_preset_custom_save_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "dock_prefs.json"
            prefs.write_text(json.dumps({"theme": "dark", "dock_side": "left"}), encoding="utf-8")
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(prefs)}):
                dlg = self._track(StepNamingDialog())
                self.assertEqual(dlg.preset_badge.text(), "ORIG / EDIT / SET / PNL")

                dlg._apply_preset(PRESET_NET_PCS)
                self.assertEqual(dlg.preset_badge.text(), "NET / PCS / SET / PNL")
                self.assertEqual(dlg._role_inputs["orig"].text(), "net")
                self.assertEqual(dlg._role_inputs["edit"].text(), "pcs")

                dlg._role_inputs["orig"].setText("kh_orig, net")
                self.assertEqual(dlg.preset_badge.text(), "自定义映射")
                dlg._on_save()
                self.assertIsNotNone(dlg.saved_config)
                self.assertEqual(dlg.saved_config.preset, PRESET_CUSTOM)
                self.assertEqual(dlg.saved_config.orig, ("kh_orig", "net"))

                raw = json.loads(prefs.read_text(encoding="utf-8"))
                self.assertEqual(raw["theme"], "dark")
                self.assertEqual(raw["dock_side"], "left")
                loaded = load_step_naming_config()
                self.assertEqual(loaded.orig, ("kh_orig", "net"))
                self.assertEqual(loaded.edit, ("pcs",))

                dlg.btn_reset.click()
                self.assertEqual(dlg.preset_badge.text(), "ORIG / EDIT / SET / PNL")
                self.assertEqual(dlg.current_config().preset, PRESET_ORIG_EDIT)

                dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
                saved = StepNamingConfig.from_preset(PRESET_NET_PCS)
                with patch("xytd_cam.ui.dock_window.StepNamingDialog") as fake_cls:
                    fake_dlg = fake_cls.return_value
                    fake_dlg.show_modal.return_value = True
                    fake_dlg.saved_config = saved
                    dock._open_step_naming_dialog()
                self.assertIn("NET / PCS / SET / PNL", dock.feedback_label.text())
                self.assertFalse(dock._feedback_is_error)

    def test_installer_window_step_naming_preset_selection(self):
        ctx = InstallerContext(
            app_name="鑫盈通达 CAM 套件",
            version="V2.6",
            default_install_dir="D:/XYTD_CAM",
            detected_genesis_dir="C:/genesis",
            detected_genesis_dirs=("C:/genesis",),
            already_installed=True,
            step_naming_preset=PRESET_NET_PCS,
        )
        inst = self._track(InstallerWindow(_PreviewInstallerService(), context=ctx))
        self.assertTrue(inst.radio_preset_net.isChecked())
        self.assertEqual(inst._selected_step_naming_preset(), PRESET_NET_PCS)
        inst.radio_preset_orig.setChecked(True)
        self.assertEqual(inst._selected_step_naming_preset(), PRESET_ORIG_EDIT)

        # 首次安装口令为空时使用内联错误横幅拦截（无 QMessageBox），安装告警通过 warning_banner 展示
        inst.install_dir_input.setText("D:/NON_EXISTENT_XYTD_CAM_TEST_DIR")
        inst.password_input.setText("")
        self.assertFalse(inst._is_upgrade)
        self.assertFalse(inst.password_input.isHidden())
        inst._on_install()
        self.assertFalse(inst.warning_banner.isHidden())
        self.assertIn("口令", inst.warning_banner.label.text())

        from xytd_cam.ui.contracts import InstallResult
        inst._on_finished(
            InstallResult(True, "D:/XYTD_CAM", "C:/genesis", message="安装完成", warning="缺少 scr_start.csh"),
            uninstall=False,
        )
        self.assertFalse(inst.warning_banner.isHidden())
        self.assertIn("scr_start.csh", inst.warning_banner.label.text())

        # 卸载确认改用内联确认卡（零 QMessageBox）
        inst._on_uninstall()
        self.assertFalse(inst.uninstall_confirm_card.isHidden())
        inst._hide_uninstall_confirm()
        self.assertTrue(inst.uninstall_confirm_card.isHidden())

    def test_netlist_compare_window_net_pcs_badges_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "dock_prefs.json"
            prefs.write_text(
                json.dumps({"step_naming": StepNamingConfig.from_preset(PRESET_NET_PCS).to_dict()}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(prefs)}):
                ok_ctx = NetlistCompareContext(
                    "2P43217A0", "pcs", ("net", "pcs", "set", "pnl"), orig_step="net", edit_step="pcs",
                )
                win = self._track(NetlistCompareWindow(_PreviewNetlistCompareService(), context=ok_ctx))
                self.assertEqual(win.orig_badge.text(), "net · 就绪")
                self.assertEqual(win.edit_badge.text(), "pcs · 就绪")
                self.assertIn("net 与 pcs 已就绪", win.state_label.text())
                self.assertTrue(win.btn_ok.isEnabled())

                miss_ctx = NetlistCompareContext(
                    "2P43217A0", "pcs", ("pcs", "pnl"), missing_steps=("net",), orig_step="", edit_step="pcs",
                )
                win_miss = self._track(NetlistCompareWindow(_PreviewNetlistCompareService(), context=miss_ctx))
                self.assertEqual(win_miss.orig_badge.text(), "net · 缺失")
                self.assertEqual(win_miss.edit_badge.text(), "pcs · 就绪")
                self.assertIn("缺少对比 Step：net", win_miss.state_label.text())
                self.assertFalse(win_miss.btn_ok.isEnabled())

    def test_gerber_and_gold_area_windows_with_net_pcs_and_panel(self):
        gbr_ctx = OutputGerberContext(
            job="2s43556a0",
            step="panel",
            steps=("net", "pcs", "set", "panel"),
            layers=(LayerMeta("gtl", "board", "signal", "top"),),
            default_output_dir="D:/job/2S43556A0/",
            default_prefix="2S43556A0-",
        )
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService(), context=gbr_ctx))
        self.assertEqual(gbr.netlist_ref_combo.currentText(), "net")
        self.assertEqual(gbr.netlist_cur_combo.currentText(), "pcs")
        self.assertTrue(gbr.netlist_hint_label.isHidden())
        gbr._on_step_changed("pcs")
        self.assertEqual(gbr.prefix_input.text(), "")
        gbr._on_step_changed("panel")
        self.assertEqual(gbr.prefix_input.text(), "2S43556A0-")

        gold_ctx = GoldAreaContext(
            job="2s43556a0",
            step="panel",
            steps=("net", "pcs", "panel"),
            layers=(LayerMeta("gtl", "board", "signal", "top"), LayerMeta("ct", "board", "solder_mask", "top")),
            pnl_available=True,
            active_sides=(("gtl", "ct"),),
        )
        gold = self._track(GoldAreaWindow(_PreviewGoldAreaService(), context=gold_ctx))
        self.assertTrue(gold.wait_for_idle())
        self.assertIn("PANEL", gold.step_hint_label.text())
        self.assertNotIn("可切换至拼板", gold.step_hint_label.text())
        gold.step_combo.setCurrentText("pcs")
        self.assertTrue(gold.wait_for_idle())
        gold._refresh_hint()
        self.assertIn("可切换至拼板", gold.step_hint_label.text())
