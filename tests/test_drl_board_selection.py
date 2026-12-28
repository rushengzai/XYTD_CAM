"""选本步板层仅排除双重确认的空副钻。清孔前必须能复现相同的排除依据。"""

from dataclasses import replace
from unittest.mock import patch

from xytd_cam.core.drl_selection import board_drill_names, is_empty_drill_layer
from xytd_cam.ui.contracts import LayerMeta

if __package__:
    from .test_output_drl import OutputDrlCase
else:
    from test_output_drl import OutputDrlCase


_HEAD = "### Layer - fr4-f01 features data ###\n"
_EMPTY = "".join(f"set gTOOL{k} = ( )\n" for k in (
    "num", "count", "shape", "type", "type2", "min_tol", "max_tol", "finish_size",
    "drill_size", "bit", "slot_len", "user_des",
))


class DrillBoardSelectionTests(OutputDrlCase):
    def setUp(self):
        super().setUp()
        self.board = ("f01", "fr4-f01")
        self.probe = replace(self.request, layers=self.board)
        self.auto = replace(self.request, board_layers=self.board)
        self.genesis.layers = {"ref", *self.board}
        self.attrs = {"f01": "board", "fr4-f01": "board", "ref": "misc"}
        self.features, self.tools = _HEAD, _EMPTY
        self.queries = []
        info = self.genesis.do_info
        raw = self.genesis.do_info_text

        def metadata(args, units="mm"):
            data = info(args, units)
            if "gROWname" in data:
                data["gROWcontext"] = [self.attrs.get(n, "misc") for n in data["gROWname"]]
                data["gROWside"] = ["none"] * len(data["gROWname"])
            return data

        def read(args, units="mm"):
            if "/fr4-f01 " in args:
                self.queries.append((args, units))
                return self.tools if " -d TOOL " in args else self.features
            return raw(args, units)

        self.enterContext(patch.object(self.genesis, "do_info", side_effect=metadata))
        self.enterContext(patch.object(self.genesis, "do_info_text", side_effect=read))

    def test_proof_needs_matching_layer_and_complete_explicit_empty_arrays(self):
        self.assertTrue(is_empty_drill_layer("fr4-f01", _HEAD, _EMPTY))
        for features, tools in (
            ("", _EMPTY), (_HEAD.replace("fr4-", ""), _EMPTY), (_HEAD + "#P 0 1 r200 P 1 0 N", _EMPTY),
            (_HEAD, ""), (_HEAD, _EMPTY.split("\n", 1)[1]), (_HEAD, _EMPTY + "set gTOOLnum = ()"),
            (_HEAD, _EMPTY.replace("( )", "( '1' )", 1)), (_HEAD, _EMPTY + "unexpected"),
        ):
            with self.subTest(features=features, tools=tools):
                self.assertFalse(is_empty_drill_layer("fr4-f01", features, tools))

    def test_matrix_order_and_context_are_exact(self):
        layers = [LayerMeta("f02", "BOARD", "DRILL"), LayerMeta("f01", "board", "drill"),
                  LayerMeta("aux", "misc", "drill"), LayerMeta("mask", "board", "solder_mask")]
        self.assertEqual(board_drill_names(layers), ("f02", "f01"))
        for layers in (("f01",), self.board[::-1], (*self.board, "ref")):
            with self.assertRaisesRegex(RuntimeError, "归属"):
                self.service.empty_drill_layers(replace(self.probe, layers=layers))
        self.assertFalse(self.queries)
        self.assertFalse(self.genesis.drill_events())

    def test_query_reads_only_secondary_once_then_export_rechecks_before_cleaning(self):
        self.assertEqual(self.service.empty_drill_layers(self.probe), ("fr4-f01",))
        expected = [(f"-t layer -e JobX/pnl/fr4-f01 -d {kind} -o break_sr", "mm")
                    for kind in ("TOOL", "FEATURES")]
        self.assertEqual(self.queries, expected)
        self.genesis.calls.com.assert_not_called()
        result = self.service.run(self.auto)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.queries, expected * 2)
        self.assertEqual(result.exported_files, ("JOBX F01_.DRL",))
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)), ("chklist_run", "JobX", "pnl", ("f01",)),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_changed_secondary_or_metadata_cannot_be_omitted_at_submit(self):
        self.assertEqual(self.service.empty_drill_layers(self.probe), ("fr4-f01",))
        for features, tools, context in (
            (_HEAD + "#P 1 2 r300 P 0 0 N\n", _EMPTY, "board"),
            (_HEAD, _EMPTY[:-6], "board"), (_HEAD, _EMPTY, "misc"),
        ):
            self.features, self.tools, self.attrs["fr4-f01"] = features, tools, context
            result = self.service.run(self.auto)
            self.assertFalse(result.ok)
            self.assertFalse(result.requires_refresh)
            self.assertIn("重新选层", result.message)
            self.assertEqual(result.exported_files, ())
            self.assertFalse(self.genesis.drill_events())

    def test_do_not_omit_primary_or_hidden_manual_auxiliary(self):
        result = self.service.run(replace(self.auto, layers=("fr4-f01",)))
        self.assertFalse(result.ok)
        self.assertIn("pnl/f01", result.message)
        self.assertEqual(self.queries, [])
        result = self.service.run(self.probe)
        self.assertFalse(result.ok)
        self.assertIn("fr4-f01", result.message)
        self.assertIn("未执行删除重孔", result.message)
        self.assertFalse(self.genesis.drill_events())

    def test_adding_misc_still_rechecks_the_automatically_excluded_layer(self):
        self.assertEqual(self.service.empty_drill_layers(self.probe), ("fr4-f01",))
        self.features += "#P 0 1 r300 P 1 0 N\n"
        result = self.service.run(replace(self.auto, layers=("f01", "ref")))
        self.assertFalse(result.ok)
        self.assertIn("无法确认 pnl/fr4-f01 可排除", result.message)
        self.assertFalse(self.genesis.drill_events())

    def test_main_action_does_not_need_empty_auxiliary_but_rechecks_board_context(self):
        self.features += "#P 0 1 r300 P 1 0 N\n"
        main = replace(self.auto, manual_omissions=("fr4-f01",))
        self.attrs["f01"] = "misc"
        result = self.service.run(main)
        self.assertFalse(result.ok)
        self.assertIn("归属", result.message)
        self.assertFalse(self.genesis.drill_events())
        self.attrs["f01"] = "board"
        result = self.service.run(main)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.queries)

    def test_load_preserves_blank_context_and_rejects_truncated_metadata(self):
        self.attrs["ref"] = ""
        self.assertEqual(self.service.load_context().layers[-1].context, "")
        info = self.genesis.do_info

        def truncated(args, units="mm"):
            data = info(args, units)
            if "gROWcontext" in data:
                data["gROWcontext"].pop()
            return data

        with patch.object(self.genesis, "do_info", side_effect=truncated), self.assertRaisesRegex(RuntimeError, "gROWcontext"):
            self.service.load_context()
        self.assertFalse(self.genesis.drill_events())

    def test_pending_dependent_sync_never_uses_the_old_empty_layer(self):
        self.genesis.steps.add("edit_rot45")
        self.genesis.sr_steps["pnl"] = ("edit_rot45",)
        self.genesis.rotated_steps["edit_rot45"] = "edit"
        self.assertEqual(self.service.empty_drill_layers(self.probe), ())
        result = self.service.run(self.auto)
        self.assertFalse(result.ok)
        self.assertIn("pnl/fr4-f01", result.message)
        self.assertFalse(self.queries)
        self.assertFalse(self.genesis.drill_events())

    def test_query_rechecks_page_and_stops_on_invalid_target(self):
        for changed in ({"step": "absent"}, {"job": "other"}, {"layers": ("f01", "a,b")}):
            with self.assertRaises((ValueError, RuntimeError)):
                self.service.empty_drill_layers(replace(self.probe, **changed))
        self.assertFalse(self.queries)
        with patch.object(self.genesis, "get_active_context", side_effect=[("JobX", "edit"), ("JobX", "pnl")]):
            with self.assertRaisesRegex(RuntimeError, "当前编辑页"):
                self.service.empty_drill_layers(self.probe)
        self.assertFalse(self.genesis.drill_events())
