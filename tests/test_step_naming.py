from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import step_naming
from xytd_cam.core.step_naming import (
    PRESET_CUSTOM, PRESET_NET_PCS, PRESET_ORIG_EDIT, ROLE_EDIT, ROLE_ORIG, ROLE_PNL, ROLE_SET,
    STEP_ROLES, StepNamingConfig, dock_prefs_path, is_step_role, load_step_naming_config,
    normalize_preset_name, parse_alias_text, primary_step_name, resolve_step_by_role,
    save_step_naming_config,
)
from tests.temp_paths import temp_dir


class StepNamingConfigTests(unittest.TestCase):
    def test_builtin_presets_round_trip(self):
        for preset, expected in (
            (PRESET_ORIG_EDIT, ("orig", "edit", "set", "pnl")),
            (PRESET_NET_PCS, ("net", "pcs", "set", "pnl")),
        ):
            with self.subTest(preset=preset):
                config = StepNamingConfig.from_preset(preset)
                self.assertEqual(tuple(config.primary_name(role) for role in STEP_ROLES), expected)
                self.assertEqual(StepNamingConfig.from_dict(config.to_dict()), config)
        self.assertEqual(StepNamingConfig.from_preset("unknown"), StepNamingConfig())
        for invalid in (PRESET_CUSTOM, {}, None):
            self.assertEqual(normalize_preset_name(invalid), PRESET_ORIG_EDIT)

    def test_custom_aliases_are_normalized_and_empty_roles_get_defaults(self):
        config = StepNamingConfig.from_dict({
            "preset": PRESET_CUSTOM,
            "orig": [" Source ", "SOURCE", None, 7, " ", "RAW"],
            "edit": [],
            "set": "Array、strip，ARRAY",
            "pnl": {"invalid": True},
        }, fallback_preset=PRESET_NET_PCS)
        self.assertEqual(config.to_dict(), {
            "preset": PRESET_CUSTOM, "orig": ["source", "raw"], "edit": ["pcs"],
            "set": ["array", "strip"], "pnl": ["pnl"],
        })
        self.assertEqual(config.candidates_for(ROLE_ORIG), ("source", "raw", "orig", "net"))
        self.assertEqual(StepNamingConfig.from_dict(config.to_dict()), config)
        self.assertEqual(StepNamingConfig.from_dict(None, PRESET_NET_PCS), StepNamingConfig.from_preset(PRESET_NET_PCS))
        self.assertEqual(StepNamingConfig(preset=PRESET_NET_PCS, edit=("",)).aliases_for(ROLE_EDIT), ("pcs",))

    def test_alias_text_accepts_all_separators(self):
        self.assertEqual(parse_alias_text(" ORIG, raw、NET，orig; net\tcopy\n RAW "), ("orig", "raw", "net", "copy"))
        self.assertEqual(parse_alias_text(",、，; \t"), ())


class StepNamingPreferenceTests(unittest.TestCase):
    def setUp(self):
        directory = temp_dir()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.prefs = self.root / "prefs" / "dock_prefs.json"
        self.prefs.parent.mkdir()
        environment = patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.prefs)})
        environment.start()
        self.addCleanup(environment.stop)
        self.install_config = self.root / "install_config.json"

    def write_json(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def test_preference_path_precedence(self):
        with patch.dict(os.environ, {"APPDATA": str(self.root)}):
            self.assertEqual(dock_prefs_path(), self.prefs)
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": " "}):
                self.assertEqual(dock_prefs_path(), self.root / "XYTD_CAM" / "dock_prefs.json")
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", return_value=self.root):
            self.assertEqual(dock_prefs_path(), self.root / ".xytd_cam_dock.json")

    def test_preference_overrides_install_and_save_preserves_other_keys(self):
        self.assertEqual(load_step_naming_config(self.root).preset, PRESET_ORIG_EDIT)
        self.write_json(self.install_config, {"step_naming_preset": PRESET_NET_PCS})
        self.write_json(self.prefs, {"theme": "dark", "dock_side": "left", "other": {"active": True}})
        self.assertEqual(load_step_naming_config(self.root).preset, PRESET_NET_PCS)

        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "pnl": ["board"]})
        save_step_naming_config(config)
        self.assertEqual(json.loads(self.prefs.read_text(encoding="utf-8")), {
            "theme": "dark", "dock_side": "left", "other": {"active": True}, "step_naming": config.to_dict(),
        })
        self.assertEqual(load_step_naming_config(self.root), config)

    def test_cache_reuses_unchanged_file_and_reloads_after_external_edit(self):
        self.write_json(self.prefs, {"step_naming": {"preset": PRESET_NET_PCS, "edit": ["one"]}})
        stat = self.prefs.stat()
        with patch.object(step_naming, "_read_dock_prefs", wraps=step_naming._read_dock_prefs) as read:
            self.assertEqual(primary_step_name(ROLE_EDIT), "one")
            self.assertEqual(primary_step_name(ROLE_EDIT), "one")
            read.assert_called_once_with(self.prefs)
            self.write_json(self.prefs, {"step_naming": {"preset": PRESET_NET_PCS, "edit": ["two"]}})
            os.utime(self.prefs, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            self.assertEqual(self.prefs.stat().st_size, stat.st_size)
            self.assertEqual(primary_step_name(ROLE_EDIT), "two")
            self.assertEqual(read.call_count, 2)

    def test_unreadable_preference_falls_back_to_install_preset(self):
        self.write_json(self.install_config, {"step_naming_preset": PRESET_NET_PCS})
        self.prefs.write_text("{", encoding="utf-8")
        self.assertEqual(load_step_naming_config(self.root).preset, PRESET_NET_PCS)
        self.write_json(self.install_config, {"step_naming_preset": "invalid"})
        self.assertEqual(load_step_naming_config(self.root).preset, PRESET_ORIG_EDIT)

    def test_missing_home_directory_falls_back_to_install_preset(self):
        self.write_json(self.install_config, {"step_naming_preset": PRESET_NET_PCS})
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", side_effect=RuntimeError):
            self.assertEqual(load_step_naming_config(self.root).preset, PRESET_NET_PCS)

    def test_invalid_shared_preferences_are_not_replaced_by_any_writer(self):
        from xytd_cam.ui.theme.liquid_theme import save_dock_prefs, save_persisted_theme_spec
        from xytd_cam.ui.theme.tokens import ThemeSpec
        for raw in (b'{"theme": "dark",', b"[]", b"\xff", b'{"step_naming":{}, "step_naming":{}}',
                    b'{"unknown":1e500}', b'{"unknown":NaN}'):
            with self.subTest(raw=raw):
                self.prefs.write_bytes(raw)
                save_persisted_theme_spec(ThemeSpec(mode="dark"))
                save_dock_prefs({"dock_side": "left"})
                with self.assertRaises(ValueError):
                    save_step_naming_config(StepNamingConfig.from_preset(PRESET_NET_PCS))
                self.assertEqual(self.prefs.read_bytes(), raw)

    def test_bom_theme_and_dock_updates_preserve_step_mapping_and_unknown_keys(self):
        from xytd_cam.ui.theme.liquid_theme import save_dock_prefs, save_persisted_theme_spec
        from xytd_cam.ui.theme.tokens import ThemeSpec
        original = {"step_naming": {"edit": "board1"}, "future_field": 123}
        self.prefs.write_text(json.dumps(original), encoding="utf-8-sig")
        self.assertEqual(load_step_naming_config().edit, ("board1",))
        spec = ThemeSpec(mode="dark")
        save_persisted_theme_spec(spec)
        save_dock_prefs({"dock_side": "left"})
        self.assertEqual(json.loads(self.prefs.read_text(encoding="utf-8-sig")),
                         dict(original, theme="dark", theme_preset=spec.preset, theme_accent=spec.accent,
                              theme_surface=spec.surface, dock_side="left"))
        self.assertEqual(load_step_naming_config().edit, ("board1",))
        saved = self.prefs.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("locked")):
            save_persisted_theme_spec(ThemeSpec(mode="light"))
        self.assertEqual(self.prefs.read_bytes(), saved)
        self.assertEqual(list(self.prefs.parent.iterdir()), [self.prefs])

    def test_duplicate_explicit_alias_is_not_saved(self):
        with self.assertRaisesRegex(ValueError, "pcs"):
            save_step_naming_config(StepNamingConfig(PRESET_CUSTOM, orig=("pcs",), edit=("PCS",)))
        self.assertFalse(self.prefs.exists())

    def test_failed_replace_preserves_preferences_and_cleans_up_temp_file(self):
        self.write_json(self.prefs, {"theme": "dark"})
        with patch.object(Path, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                save_step_naming_config(StepNamingConfig())
        self.assertEqual(json.loads(self.prefs.read_text(encoding="utf-8")), {"theme": "dark"})
        self.assertEqual(list(self.prefs.parent.iterdir()), [self.prefs])


class StepRoleTests(unittest.TestCase):
    def test_preset_alias_order_takes_priority_over_step_order(self):
        steps = ("PCS", "edit", "NET", "orig")
        default = StepNamingConfig.from_preset(PRESET_ORIG_EDIT)
        self.assertEqual(resolve_step_by_role(steps, ROLE_ORIG, default), "orig")
        self.assertEqual(resolve_step_by_role(steps, ROLE_EDIT, default), "edit")
        alternate = StepNamingConfig.from_preset(PRESET_NET_PCS)
        self.assertEqual(resolve_step_by_role(steps[::-1], ROLE_ORIG, alternate), "NET")
        self.assertEqual(resolve_step_by_role(steps[::-1], ROLE_EDIT, alternate), "PCS")

    def test_exact_compatibility_alias_precedes_variant_of_personal_alias(self):
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "edit": ["unit", "single"]})
        self.assertEqual(resolve_step_by_role(("unit_2", "single-1", "pcs"), ROLE_EDIT, config), "pcs")
        self.assertEqual(resolve_step_by_role(("pcs1", "single-1", "UNIT_2"), ROLE_EDIT, config), "UNIT_2")
        self.assertEqual(resolve_step_by_role(("pcs", "single", "unit"), ROLE_EDIT, config), "unit")
        self.assertEqual(resolve_step_by_role(("pcs", "single"), ROLE_EDIT, config), "single")

    def test_explicit_alias_reserves_exact_name_and_variants_from_builtin_fallback(self):
        config = StepNamingConfig(PRESET_CUSTOM, orig=("pcs",), edit=("unit",))
        for name in ("PCS", "pcs-2", "pcs_2", "pcs3"):
            self.assertEqual(resolve_step_by_role((name, "pnl"), ROLE_ORIG, config), name)
            self.assertIsNone(resolve_step_by_role((name, "pnl"), ROLE_EDIT, config))
        self.assertEqual(resolve_step_by_role(("pcs", "edit"), ROLE_EDIT, config), "edit")
        self.assertEqual(resolve_step_by_role(("pcs", "unit"), ROLE_EDIT, config), "unit")

    def test_most_specific_alias_owns_nested_variant(self):
        for orig, edit, actual, role in (("base", "base-2", "base-2-90", ROLE_EDIT),
                                         ("pcs-2", "unit", "pcs-2_1", ROLE_ORIG),
                                         ("edit1", "unit", "edit12", ROLE_ORIG)):
            config = StepNamingConfig(PRESET_CUSTOM, orig=(orig,), edit=(edit,))
            with self.subTest(step=actual):
                self.assertEqual([r for r in STEP_ROLES if is_step_role(actual, r, config)], [role])

    def test_safe_variants_and_false_positives(self):
        config = StepNamingConfig()
        for role, accepted, rejected in (
            (ROLE_PNL, ("pnl1", "pnl-2", "pnl_a", "panel1"), ("panelize", "pnlx", "xpnl")),
            (ROLE_EDIT, ("PCS1", "pcs_a"), ("pcstest",)),
            (ROLE_SET, ("set-2", "set2"), ("offset", "reset", "setting")),
            (ROLE_ORIG, ("net_1",), ("netlist", "network")),
        ):
            for step in accepted + rejected:
                with self.subTest(role=role, step=step):
                    self.assertEqual(is_step_role(step, role, config), step in accepted)

    def test_another_roles_exact_alias_blocks_variant_match(self):
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "set": ["pcs_1"]})
        self.assertTrue(is_step_role("PCS_1", ROLE_SET, config))
        self.assertFalse(is_step_role("PCS_1", ROLE_EDIT, config))
        self.assertEqual(resolve_step_by_role(("PCS_1", "pcs_2"), ROLE_EDIT, config), "pcs_2")
        shared = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "set": ["pcs_1"], "edit": ["pcs_1"]})
        self.assertTrue(is_step_role("PCS_1", ROLE_EDIT, shared))


class StepNamingDialogUiTests(unittest.TestCase):
    def test_header_status_and_custom_clear_selection(self):
        from xytd_cam.ui.widgets.dialog_layout import _ElidedStatusLabel, _HeaderCard
        from xytd_cam.ui.widgets.step_naming_dialog import StepNamingDialog

        dlg = StepNamingDialog(config=StepNamingConfig.from_preset(PRESET_ORIG_EDIT))
        self.addCleanup(dlg.close)
        self.assertIsInstance(dlg._header_card, _HeaderCard)
        self.assertIsInstance(dlg.status_label, _ElidedStatusLabel)
        self.assertEqual(dlg.preset_segment.currentData(), PRESET_ORIG_EDIT)
        dlg._role_inputs[ROLE_ORIG].setText("custom_orig, net")
        self.assertEqual(dlg.preset_segment.currentIndex(), -1)
        self.assertIn("自定义", dlg.status_label.text())
        self.assertFalse(dlg.grab().isNull())
