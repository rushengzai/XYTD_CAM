"""钻带前置清孔的只读拦截与部分写入保护。"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import call, patch
from zipfile import ZipFile

from xytd_cam.core.diagnostics import export_report
from xytd_cam.core.genesis_client import parse_csh_info
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig

if __package__:
    from . import test_output_drl as drl
    from .drl_write_checks import _DrlWriteChecks
else:
    import test_output_drl as drl
    from drl_write_checks import _DrlWriteChecks


class OutputDrlPreflightTests(_DrlWriteChecks, drl.OutputDrlCase):
    def setUp(self):
        super().setUp()
        self.target.mkdir()
        self.previous = self.target / "JOBX F01_.DRL"
        self.previous.write_bytes(drl._OLD_DRL)
        self.genesis.steps.add("rotated")
        self.genesis.sr_steps["pnl"] = ("rotated",)
        self.genesis.rotated_steps["rotated"] = "edit"

    def _assert_stopped(self, result):
        self._assert_no_delivery(result, self.request, self.previous)
        self.assertEqual(list(self.target.parent.glob("xytd_export_*")), [])

    def _assert_read_only(self):
        result = self.service.run(self.request)
        self._assert_stopped(result)
        self.genesis.calls.com.assert_not_called()
        self.assertNotIn("可能已修改工单", result.message)
        return result.message

    def _assert_structure_stopped(self, layer):
        with patch("xytd_cam.modules.drl.service.DeleteDupHoleService.run") as clean, \
                patch("xytd_cam.modules.drl.service.deliver_drl_batch") as deliver:
            message = self._assert_read_only()
        clean.assert_not_called()
        deliver.assert_not_called()
        self.assertIn(f"导出前预检未通过（未执行删除重孔，工单未修改）：图层 {layer}，", message)
        return message

    def test_bad_source_stops_before_any_write(self):
        self.genesis.sr_steps.clear()
        tools = self.genesis.source_tools
        for features, report, reason in (
            ("#P 1 2 oval1480.52x501.88 P 5 45 N", tools, "FEATURES 第 2 行，符号 'oval1480.52x501.88'"),
            (drl._FEATURES, tools.replace("plated plated", "plated laser"), "TOOL 第 2 行，钻孔类型（gTOOLtype）暂不支持：'laser'"),
            ("#T 1 2 custom P 0 N", tools, "FEATURES 第 2 行，未核实的钻孔文字"),
            ("", "", "无加工记录"), (drl._FEATURES, "", "TOOL 刀表为空"),
        ):
            with self.subTest(reason=reason):
                self.genesis.source_features = features
                self.genesis.source_tools = report
                self.assertIn(reason, self._assert_structure_stopped("f01"))

    def test_second_layer_read_failure_keeps_entire_batch_untouched(self):
        self.genesis.sr_steps.clear()
        self.request = replace(self.request, layers=("f01", "f02"))
        read = self.genesis.do_info_text

        def fail_second(args, units):
            if args.endswith("/f02 -d FEATURES -o break_sr"):
                raise OSError("读取中断")
            return read(args, units)

        with patch.object(self.genesis, "do_info_text", side_effect=fail_second) as info:
            self.assertIn("读取中断", self._assert_structure_stopped("f02"))
        self.assertEqual(info.call_args_list, [
            call(f"-t layer -e JobX/pnl/{layer} -d {field} -o break_sr", units="mm")
            for layer in ("f01", "f02") for field in ("TOOL", "FEATURES")
        ])

    def test_sync_skips_stale_expansion_but_still_verifies_nc_and_exports_field_error(self):
        self.genesis.source_features = "#S"
        self.genesis.table = drl._TABLE.replace("Plate Plate", "Plate Laser")
        result = self.service.run(self.request)
        self._assert_stopped(result)
        self.assertIn("删除重孔可能已修改工单，未回滚", result.message)
        self.assertFalse(any("-o break_sr" in item.args[0] for item in self.genesis.calls.do_info_text.call_args_list))
        path = self.target.parent / "failure.zip"
        export_report(dict(id="test", repeats=1, tool="output_drl", title="导出失败", time="", version="",
                           category="", exception="", code="", result="", message="JobX " + result.message,
                           context={"job": "JobX"}, calls=[], recent=[], environment={}, stack=[], commands=[],
                           events=[]), path)
        with ZipFile(path) as archive:
            summary = archive.read("故障摘要.txt").decode("utf-8")
        self.assertIn("NC 刀表镀别（ncrepTYPE）暂不支持：'Laser'。", summary)
        self.assertNotIn("JobX", summary)

    @contextmanager
    def _step_attrs(self, step, names, values):
        read = self.genesis.do_info

        def step_attrs(args, units="mm"):
            if args.endswith(f"/{step} -d ATTR"):
                return parse_csh_info(f"set gATTRname = ({names})\nset gATTRval = ({values})")
            return read(args, units=units)

        with patch.object(self.genesis, "do_info", side_effect=step_attrs):
            yield

    def test_panel_with_only_blank_source_values_follows_its_own_sr(self):
        self.genesis.steps.add("pcs-2")
        self.genesis.rotated_steps["rotated"] = "pcs-2"
        for names, values in ((".rotated_of", "''"), (".flipped_of", "' '"),
                              (".rotated_of other .flipped_of", "'' edit ''")):
            with self.subTest(names=names), self._step_attrs("pnl", names, values):
                self.genesis.calls.reset_mock()
                result = self.service.run(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "pcs-2", ("f01",)),
                    ("chklist_run", "JobX", "pnl", ("f01",)),
                    ("update_dependent_step", "JobX", "rotated"),
                    ("flatten_layer", "JobX", "pnl", "f01"),
                ])

    def test_panel_with_incomplete_or_conflicting_sources_stops_before_writing(self):
        for names, values in ((".rotated_of .flipped_of", "''"),
                              (".rotated_of .rotated_of", "'' ''"),
                              (".rotated_of .flipped_of", "'' edit"),
                              (".rotated_of .flipped_of", "edit rotated")):
            with self.subTest(names=names, values=values), self._step_attrs("pnl", names, values):
                message = self._assert_read_only()
                self.assertIn("pnl", message)
                if values == "'' edit":
                    self.assertIn("角色冲突", message)

    def test_panel_follows_blank_source_set_to_related_pieces_without_cleaning_set(self):
        self.genesis.steps.update(("set", "pcs-2", "pcs-3"))
        self.genesis.sr_steps = {"pnl": ("set", "set"), "set": ("rotated", "pcs-3")}
        self.genesis.rotated_steps["rotated"] = "pcs-2"
        self.genesis.rotated_steps["pnl"] = ""
        with self._step_attrs("set", ".rotated_of other .flipped_of", "'' edit ' '"):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pcs-3", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "rotated"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_direct_blank_source_set_alias_keeps_export_cleanup_order(self):
        config = StepNamingConfig(preset=PRESET_CUSTOM, set=("array",))
        self.genesis.steps.update(("ARRAY", "pcs-2"))
        self.genesis.sr_steps["ARRAY"] = ("pcs-2",)
        self.genesis.flipped_steps["ARRAY"] = " "
        with patch("xytd_cam.modules.drl.service.load_step_naming_config", return_value=config):
            result = self.service.run(replace(self.request, step="ARRAY"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("chklist_run", "JobX", "ARRAY", ("f01",)),
            ("flatten_layer", "JobX", "ARRAY", "f01"),
        ])

    def test_set_with_ambiguous_sources_stops_before_writing(self):
        self.genesis.steps.add("set")
        for step, names, values in (("set", ".rotated_of .flipped_of", "''"),
                                    ("set", ".rotated_of .rotated_of", "'' ''"),
                                    ("set", ".rotated_of .flipped_of", "'' edit"),
                                    ("set", ".rotated_of .flipped_of", "edit rotated")):
            self.genesis.sr_steps["pnl"] = (step,)
            with self.subTest(step=step, names=names, values=values), self._step_attrs(step, names, values):
                message = self._assert_read_only()
                self.assertIn(step, message)
                if values == "'' edit":
                    self.assertIn("角色冲突", message)

    def test_set_with_real_source_ignores_stale_children_and_syncs(self):
        self.genesis.steps.update(("set", "set-2", "pcs-2"))
        self.genesis.sr_steps = {"pnl": ("set",), "set": ("edit",), "set-2": ("pcs-2",)}
        self.genesis.flipped_steps["set"] = "set-2"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "set"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_blank_source_pieces_under_set_follow_sr_and_clean_each_real_piece_once(self):
        config = StepNamingConfig(preset=PRESET_CUSTOM, edit=("piece", "unit"))
        self.genesis.steps.update(("set", "pcs", "UNIT", "piece", "edit-90"))
        self.genesis.sr_steps = {"pnl": ("set",), "set": ("edit", "pcs", "UNIT", "edit-90")}
        self.genesis.rotated_steps = {"pnl": "", "set": "", "edit-90": "edit", "pcs": " "}
        self.genesis.flipped_steps["UNIT"] = ""
        with patch("xytd_cam.modules.drl.service.load_step_naming_config", return_value=config), \
                self._step_attrs("edit", ".rotated_of .flipped_of", "'' ' '"):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pcs", ("f01",)),
            ("chklist_run", "JobX", "UNIT", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "edit-90"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_direct_blank_source_piece_keeps_export_order(self):
        self.genesis.steps.add("pcs")
        self.genesis.flipped_steps["pcs"] = ""
        result = self.service.run(replace(self.request, step="pcs"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("flatten_layer", "JobX", "pcs", "f01"),
        ])

    def test_single_distinct_source_under_set_cleans_real_piece_and_syncs_dependent(self):
        self.genesis.steps.update(("set", "edit-90", "pcs", "pcs-2"))
        self.genesis.rotated_steps["set"] = ""
        self.genesis.flipped_steps["edit"] = ""
        for step, values in (("edit-90", "edit ''"), ("edit-90", "' ' EDIT"),
                             ("edit-90", "edit EDIT"), ("pcs", "'' edit"), ("rotated", "' ' edit")):
            self.genesis.sr_steps = {"pnl": ("set",), "set": (step,), step: ("pcs-2",)}
            with self.subTest(step=step, values=values), self._step_attrs(step, ".rotated_of .flipped_of", values):
                self.genesis.calls.reset_mock()
                result = self.service.run(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "edit", ("f01",)),
                    ("chklist_run", "JobX", "pnl", ("f01",)),
                    ("update_dependent_step", "JobX", step),
                    ("flatten_layer", "JobX", "pnl", "f01"),
                ])

    def test_single_distinct_source_still_requires_a_valid_reference(self):
        self.genesis.steps.update(("edit-90", "orig", "pcs"))
        self.genesis.sr_steps["pnl"] = ("edit-90",)
        for values, reason in (("missing ''", "缺少引用"), ("'' orig", "原稿"),
                               ("edit-90 ''", "循环"), ("edit pcs", "冲突")):
            with self.subTest(values=values), self._step_attrs("edit-90", ".rotated_of .flipped_of", values):
                self.assertIn(reason, self._assert_read_only())

    def test_unsafe_piece_sources_still_stop_before_writing(self):
        self.genesis.steps.add("pcs")
        for step, names, values in (("edit", ".rotated_of .flipped_of", "''"),
                                    ("edit", ".flipped_of .flipped_of", "'' ''"),
                                    ("pcs", ".rotated_of .rotated_of", "'' edit"),
                                    ("pcs", ".rotated_of .flipped_of", "edit"),
                                    ("edit", ".rotated_of .flipped_of", "pcs rotated")):
            self.genesis.sr_steps["pnl"] = (step,)
            with self.subTest(step=step, names=names, values=values), self._step_attrs(step, names, values):
                self.assertIn(step, self._assert_read_only())

    def test_blank_source_allows_custom_step_without_unrelated_fallback(self):
        self.genesis.steps.add("dwg")
        self.genesis.sr_steps.clear()
        for names, values in ((".rotated_of", "''"), (".flipped_of", "' '"),
                              (".rotated_of .flipped_of", "'' ' '")):
            with self.subTest(names=names), self._step_attrs("dwg", names, values):
                self.genesis.calls.reset_mock()
                result = self.service.run(replace(self.request, step="dwg"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "dwg", ("f01",)),
                    ("flatten_layer", "JobX", "dwg", "f01"),
                ])

    def test_custom_step_cleans_related_children_and_syncs_dependents(self):
        self.genesis.steps.update(("dwg", "sub_a", "rot_sub", "mid_sub"))
        self.genesis.rotated_steps = {"dwg": "", "sub_a": "", "mid_sub": "", "rot_sub": "sub_a"}
        cases = (
            ("standard_piece", {"dwg": ("edit",)}, [
                ("chklist_run", "JobX", "edit", ("f01",)),
                ("chklist_run", "JobX", "dwg", ("f01",)),
                ("flatten_layer", "JobX", "dwg", "f01"),
            ]),
            ("custom_leaf", {"dwg": ("sub_a",)}, [
                ("chklist_run", "JobX", "sub_a", ("f01",)),
                ("chklist_run", "JobX", "dwg", ("f01",)),
                ("flatten_layer", "JobX", "dwg", "f01"),
            ]),
            ("nested_custom_leaf", {"dwg": ("mid_sub",), "mid_sub": ("sub_a",)}, [
                ("chklist_run", "JobX", "sub_a", ("f01",)),
                ("chklist_run", "JobX", "dwg", ("f01",)),
                ("flatten_layer", "JobX", "dwg", "f01"),
            ]),
            ("dependent_child", {"dwg": ("rot_sub",)}, [
                ("chklist_run", "JobX", "sub_a", ("f01",)),
                ("chklist_run", "JobX", "dwg", ("f01",)),
                ("update_dependent_step", "JobX", "rot_sub"),
                ("flatten_layer", "JobX", "dwg", "f01"),
            ]),
        )
        for label, sr_map, expected in cases:
            with self.subTest(label=label):
                self.genesis.calls.reset_mock()
                self.genesis.sr_steps = dict(sr_map)
                result = self.service.run(replace(self.request, step="dwg"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), expected)

    def test_blank_source_allows_role_variants_and_named_fallback_targets(self):
        self.genesis.steps.update(("pnl-90", "set-90", "edit-90", "pcs_1"))
        self.genesis.sr_steps.clear()
        self.genesis.rotated_steps = {"pnl-90": "", "edit": "", "set-90": "", "edit-90": "", "pcs_1": ""}
        result = self.service.run(replace(self.request, step="pnl-90"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("chklist_run", "JobX", "pnl-90", ("f01",)),
            ("flatten_layer", "JobX", "pnl-90", "f01"),
        ])
        self.genesis.calls.reset_mock()
        self.genesis.sr_steps = {"pnl": ("set-90",), "set-90": ("edit-90", "pcs_1")}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit-90", ("f01",)),
            ("chklist_run", "JobX", "pcs_1", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_blank_source_still_blocks_original_step_direct_and_sr(self):
        self.genesis.steps.update(("dwg", "orig"))
        self.genesis.rotated_steps = {"dwg": "", "orig": ""}
        self.genesis.sr_steps.clear()
        self.request = replace(self.request, step="orig")
        self.assertIn("orig", self._assert_read_only())
        self.request = replace(self.request, step="dwg")
        self.genesis.sr_steps["dwg"] = ("orig",)
        self.assertIn("orig", self._assert_read_only())

    def test_dependent_attribute_without_value_is_not_an_empty_table(self):
        read = self.genesis.do_info
        for attrs in ({"gATTRname": [".rotated_of"], "gATTRval": []},
                      {"gATTRname": ".flipped_of"},
                      {"gATTRname": [" "], "gATTRval": ["edit"]},
                      {"gATTRname": [".rotated_of", ".flipped_of"], "gATTRval": ["edit", "pnl"]}):
            def invalid_attrs(args, units="mm"):
                return attrs if args.endswith("/rotated -d ATTR") else read(args, units=units)

            with self.subTest(attrs=attrs), patch.object(self.genesis, "do_info", side_effect=invalid_attrs):
                self.assertIn("rotated", self._assert_read_only())

    def test_unreadable_step_tables_cannot_redirect_dedup_to_unrelated_edit(self):
        self.genesis.steps.add("pcs-2")
        self.genesis.rotated_steps["rotated"] = "pcs-2"
        read = self.genesis.do_info
        for step, field, reply in (
            ("pnl", "SR", ""), ("pnl", "SR", "set gSRnx = ()"),
            ("rotated", "SR", ""), ("rotated", "ATTR", "unexpected data"),
            ("rotated", "ATTR", "set gATTRname = ()"),
            ("rotated", "ATTR", "set gATTRval = ()"),
            ("rotated", "ATTR", "set gATTRname = (.rotated_of\nset gATTRval = (pcs-2)"),
            ("pcs-2", "SR", ""), ("pcs-2", "ATTR", ""),
        ):
            def damaged(args, units="mm"):
                if args.endswith(f"/{step} -d {field}"):
                    return parse_csh_info(reply)
                return read(args, units=units)

            with self.subTest(step=step, field=field, reply=reply), patch.object(
                    self.genesis, "do_info", side_effect=damaged):
                self.assertIn(step, self._assert_read_only())

    def test_explicit_empty_step_tables_allow_named_fallback(self):
        read = self.genesis.do_info

        def empty_tables(args, units="mm"):
            if args.endswith(" -d SR"):
                return parse_csh_info("set gSRstep = ()")
            if args.endswith(" -d ATTR"):
                return parse_csh_info("set gATTRname = ()\nset gATTRval = ()")
            return read(args, units=units)

        with patch.object(self.genesis, "do_info", side_effect=empty_tables):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_source_missing_from_job_must_not_fall_back_to_edit(self):
        self.genesis.rotated_steps["rotated"] = "pcs-missing"
        self.assertIn("pcs-missing", self._assert_read_only())

    def test_dependent_cycle_stops_before_opening_any_step(self):
        self.genesis.rotated_steps["edit"] = "rotated"
        self.assertIn("rotated", self._assert_read_only())

    def test_original_and_conflicting_roles_are_not_writable_sources(self):
        self.genesis.steps.update(("edit-90", "orig", "net", "part"))
        self.genesis.sr_steps["pnl"] = ("part", "edit-90")
        for source in ("orig", "net", "edit"):
            self.genesis.rotated_steps["edit-90"] = source
            config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "orig": ["edit"], "edit": ["part"]})
            with self.subTest(source=source), patch("xytd_cam.modules.drl.service.load_step_naming_config",
                                                    return_value=config):
                self.assertIn(source, self._assert_read_only())

    def test_fallback_must_not_follow_edit_into_an_original(self):
        self.genesis.steps.add("orig")
        self.genesis.sr_steps.clear()
        self.genesis.rotated_steps["edit"] = "orig"
        self.assertIn("orig", self._assert_read_only())

    def test_incomplete_sr_cannot_trigger_whole_job_fallback(self):
        read = self.genesis.do_info
        for rows in ({"gSRnx": ["1"]}, {"gSRstep": [" "], "gSRny": ["1"]},
                     {"gSRstep": ["edit"], "gSRnx": ["1", "1"]}):
            def broken_sr(args, units="mm"):
                return rows if args.endswith("/pnl -d SR") else read(args, units=units)

            with self.subTest(rows=rows), patch.object(self.genesis, "do_info", side_effect=broken_sr):
                self.assertIn("pnl", self._assert_read_only())
