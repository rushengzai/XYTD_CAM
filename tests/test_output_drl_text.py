"""普通导出只在二级临时层处理钻字，模拟剪切、打散和转孔后的真实回读。"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from unittest.mock import patch

if __package__:
    from . import test_output_drl as drl
else:
    import test_output_drl as drl


_ATTR = ".canned_text,.drill=non_plated"
_TEXT = ("#T 0 1 canned_57 P 0 N 3.0226 4.2164 1.31234 '$$job $$layer -FK' "
         "1;.canned_text,.nomenclature,.drill=non_plated")
_DOT = "#L 0 1 0 1 r350 P 0;.canned_text"
_SLOT = "#L 1 2 3 2 r400 P 0;.drill=non_plated"
_PAD = "#P 0 1 r400 P 0 0 N;" + _ATTR
_EDIT = {"sel_move_other", "sel_change_txt", "sel_break", "sel_line2pad", "sel_change_sym", "sel_change_atr"}


class _TextGenesis(drl.FakeGenesis):
    def __init__(self, source, fault=""):
        super().__init__()
        self.work_layer = "f01"
        self.source_features = self.features = source + "\n" + _SLOT + "\n"
        if fault == "mixed_case":
            self.features = self.features.replace("$$layer", "$$LaYeR")
        elif fault == "comma":
            self.features = self.features.replace(" -FK", ", -FK")
        self.source_tools = self.source_tools.replace("201 201", "350 400").replace("plated", "non_plated")
        self.table = drl._TABLE.replace("201 201", "400 400").replace("Plate", "Nplate")
        self.output = drl._DRL.replace(b"0.201", b"0.400")
        self.text_rows = []
        self.fault = fault
        self.attrs = []
        self.edits = []

    def do_info_text(self, args, units="mm"):
        if "/f01_txt_ " in args:
            assert units == "mm" and args.endswith(" -d FEATURES") and "f01_txt_" in self.layers
            self.calls.do_info_text(args, units=units)
            return "### Layer - f01_txt_ features data ###\n" + "\n".join(self.text_rows)
        return super().do_info_text(args, units)

    def com(self, command, **params):
        if command in _EDIT:
            assert self.units == "mm" and self.affected == {self.work_layer}
            assert self.work_layer == ("f01_" if params.get("target_layer") == "f01_txt_" else "f01_txt_")
            self.edits.append((command, params))
        if command == "sel_change_sym":
            flat = self.features
            self.features = "\n".join(self.text_rows)
            try:
                return super().com(command, **params)
            finally:
                self.text_rows = self.features.splitlines()
                self.features = flat
        answer = super().com(command, **params)
        if answer[0] != "0":
            return answer
        if command == "filter_area_end":
            self._select()
        elif command == "cur_atr_reset":
            self.attrs.clear()
        elif command == "cur_atr_set":
            self.attrs.append(params["attribute"] + ("=" + params["option"] if params.get("option") else ""))
        elif command in _EDIT:
            self._edit(command, params)
            self._selected_lines.clear()
        return answer

    def _select(self):
        rows = self.text_rows if self.work_layer == "f01_txt_" else self.features.splitlines()
        self._selected_lines = []
        for i, row in enumerate(rows):
            kind = {"#P": "pad", "#L": "line", "#T": "text"}[row[:2]]
            if self._filter_types and kind not in self._filter_types:
                continue
            if not set(self._filter_attrs).issubset(row.partition(";")[2].split(",")):
                continue
            self._selected_lines.append(i)

    def _edit(self, command, params):
        if command == "sel_move_other":
            if params["target_layer"] == "f01_txt_":
                rows = self.features.splitlines()
                self.text_rows.extend(rows[i] for i in self._selected_lines)
                self.features = "".join(row + "\n" for i, row in enumerate(rows) if i not in self._selected_lines)
            else:
                assert params["target_layer"] == "f01_"
                self.features += "".join(self.text_rows[i] + "\n" for i in self._selected_lines)
                self.text_rows = [row for i, row in enumerate(self.text_rows) if i not in self._selected_lines]
            return
        assert self._selected_lines == [0]
        row = self.text_rows[0]
        if command == "sel_change_txt":
            self.text_rows[0] = row.replace(row.split("'")[1], params["text"])
        elif command == "sel_break" and self.fault != "text":
            self.text_rows[0] = _DOT.replace("0 1 0 1", "0 1 1 1") if self.fault == "vector" else _DOT
        elif command == "sel_line2pad":
            if self.fault == "empty":
                self.text_rows.clear()
            elif self.fault != "line":
                self.text_rows[0] = "#P 0 1 r350 P 0 0 N" + (";" + _ATTR if self.fault == "preserve" else "")
        elif command == "sel_change_atr" and self.fault != "attrs":
            self.text_rows[0] = row.partition(";")[0] + ";" + ",".join(self.attrs)


class TextExportTests(drl.OutputDrlCase):
    def _run(self, source=_TEXT, fault="", *, failure="", mismatch=False):
        self.genesis = host = _TextGenesis(source, fault)
        host.failure = failure
        if mismatch:
            host.select_count_override = 2
        result = drl.OutputDrlService(host).run(self.request)
        self.assertEqual(host.source_features, source + "\n" + _SLOT + "\n")
        self.assertEqual(host.layers, {"f01", "f02"})
        self.assertEqual(host.units, "inch")
        self.assertEqual(host.work_layer, "f01")
        self.assertFalse(host._filter_types)
        self.assertFalse(host._filter_attrs)
        self.commands = [(c.args[0], c.kwargs) for c in host.calls.com.call_args_list]
        self.names = [name for name, _ in self.commands]
        if not result.ok:
            self.assertNotIn("ncd_auto_all", self.names)
            self.assertFalse(any(self.target.rglob("*.DRL")))
        return result

    def test_drill_text_replaced_broken_and_repaired_before_nc(self):
        result = self._run()
        self.assertTrue(result.ok, result.message)
        host = self.genesis
        self.assertEqual(host.features.splitlines(), [_SLOT, _PAD])
        self.assertEqual([name for name, _ in host.edits], [
            "sel_move_other", "sel_change_txt", "sel_break", "sel_line2pad",
            "sel_change_sym", "sel_change_atr", "sel_move_other",
        ])
        change = host.edits[1][1]
        self.assertEqual(change["text"], "$$job F01 -FK")
        self.assertEqual([float(change[k]) for k in ("x_size", "y_size", "w_factor", "angle", "x_space")],
                         [3.0226, 4.2164, 1.31234, 0, 0])
        self.assertEqual((change["fontname"], change["mirror"], change["polarity"]), ("canned_57", "no", "positive"))
        self.assertEqual(host.edits[4][1], {"symbol": "r400", "reset_angle": "no"})
        create = next(p for n, p in self.commands if n == "create_layer" and p["layer"] == "f01_txt_")
        self.assertEqual((create["type"], create["context"], create["polarity"]), ("signal", "misc", "positive"))
        self.assertTrue(any(n == "matrix_layer_type" and p["layer"] == "f01_txt_" and p["type"] == "drill"
                            for n, p in self.commands))
        self.assertEqual([p["layer"] for n, p in self.commands if n == "delete_layer"], ["f01_txt_", "f01_"])
        self.assertLess(self.names.index("delete_layer"), self.names.index("ncd_auto_all"))
        events = host.calls.mock_calls
        deleted = next(i for i, c in enumerate(events) if c[0] == "com" and c.args[0] == "delete_layer")
        baseline = next(i for i, c in enumerate(events) if i > deleted and c[0] == "do_info_text"
                        and "/f01_ -d FEATURES" in c.args[0] and c.kwargs["units"] == "mm")
        imperial = next(i for i, c in enumerate(events) if c[0] == "do_info_text"
                        and "/f01_ -d FEATURES" in c.args[0] and c.kwargs["units"] == "inch")
        self.assertLess(baseline, imperial)
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), host.output)

    def test_zero_length_marked_line_only_and_existing_attributes_preserved(self):
        result = self._run(_DOT, "preserve")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.features.splitlines(), [_SLOT, _PAD])
        self.assertEqual([n for n, _ in self.genesis.edits],
                         ["sel_move_other", "sel_line2pad", "sel_change_sym", "sel_move_other"])
        self.assertIn(("filter_atr_set", dict(filter_name="popup", condition="yes", attribute=".canned_text")),
                      self.commands[:self.names.index("sel_move_other")])

    def test_flattened_variable_case_and_command_separator(self):
        rejected = self._run(fault="comma")
        self.assertFalse(rejected.ok)
        self.assertIn("sel_move_other", self.names)
        self.assertNotIn("sel_change_txt", self.names)
        result = self._run(fault="mixed_case")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.edits[1][1]["text"], "$$job F01 -FK")

    def test_nonzero_marked_line_rejected(self):
        result = self._run(_DOT.replace("0 1 0 1", "0 1 1 1"))
        self.assertFalse(result.ok)
        self.assertFalse(self.genesis.edits)

    def test_wrong_selection_count_never_moves_a_slot(self):
        result = self._run(_DOT, mismatch=True)
        self.assertFalse(result.ok)
        self.assertIn("create_layer", self.names)
        self.assertFalse(self.genesis.edits)

    def test_unconfirmed_conversion_and_failed_command_abort_and_delete_both_temps(self):
        for fault, command in (("text", "sel_break"), ("vector", "sel_break"),
                               ("line", "sel_line2pad"), ("empty", "sel_line2pad"),
                               ("attrs", "sel_change_atr"), ("", "sel_change_txt")):
            with self.subTest(fault=fault):
                result = self._run(fault=fault, failure="" if fault else command)
                self.assertFalse(result.ok)
                self.assertIn(command, self.names)
                self.assertEqual([p["layer"] for n, p in self.commands if n == "delete_layer"], ["f01_txt_", "f01_"])
                self.assertNotIn(("sel_move_other", "f01_"),
                                 [(n, p.get("target_layer")) for n, p in self.genesis.edits])

    def test_existing_scratch_name_blocks_before_cleanup_but_deployment_ignores_it(self):
        self.genesis.layers.add("F01_TXT_")
        rejected = self.service.run(self.request)
        self.assertFalse(rejected.ok)
        self.assertIn("F01_TXT_", rejected.message)
        self.assertNotIn("chklist_run", [c.args[0] for c in self.genesis.calls.com.call_args_list])
        self.assertIn("F01_TXT_", self.genesis.layers)
        self.genesis.calls.reset_mock()
        service = drl.OutputDrlService(self.genesis, "JobX", "pnl", deployment=self.target.parent / "trusted.json")
        request = replace(self.request, machine=drl.PROTOTYPE_MACHINE)
        ref = {"options": {"xscale": "1.0000", "yscale": "1.0000", "mirror": "no", "angle": "0"},
               "drl_sha256": hashlib.sha256(drl._DRL).hexdigest()}
        with patch("xytd_cam.modules.drl.service.check_drl_dependencies", return_value={"JobX": {"ref": ref}}):
            result = service.run(request)
        self.assertTrue(result.ok, result.message)
        self.genesis.calls.do_info_text.assert_not_called()
        calls = self.genesis.calls.com.call_args_list
        self.assertEqual([c.kwargs["layer"] for c in calls if c.args[0] == "create_layer"], ["f01_"])
        self.assertFalse(_EDIT.intersection(c.args[0] for c in calls))
