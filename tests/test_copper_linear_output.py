"""线性铜皮只允许以完整、稳定、可核实的产出作回删参考。"""

import unittest

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_separate import run_separate_action
from xytd_cam.ui.contracts import CopperRequest


class TestLinearOutput(unittest.TestCase):
    def _run(self, client, layers=("gtl", "gbl")):
        req = CopperRequest("JobX", "edit", "linear_separate", layers=layers, suffix="_cu")
        return run_separate_action(client, req.job, req.step, req.action, req.layers, req, [], [])

    def _assert_stopped(self, client, references=0):
        original = [item.copy() for item in client.features["gtl"]]
        count, attempted, failure = self._run(client)
        self.assertEqual((count, attempted), (0, True))
        self.assertIn("gtl_cu", failure)
        self.assertEqual(client.features["gtl"], original)
        self.assertIn("gtl_cu", client.features)
        self.assertNotIn("gbl_cu", client.features)
        commands = [cmd for cmd, _ in client.commands]
        self.assertEqual(commands.count("chklist_run"), 1)
        self.assertEqual(commands.count("chklist_close"), 1)
        self.assertEqual(commands.count("sel_ref_feat"), references)
        self.assertFalse({"sel_delete", "delete_layer"} & set(commands))
        return failure

    def test_expected_layer_with_32_lines_and_extra_feature_blocks_reference(self):
        for kind in ("pad", "text"):
            with self.subTest(kind=kind):
                client = CopperGenesisFake()

                def generate(_):
                    client._ensure_layer("gtl_cu", context="board", layer_type="signal")
                    client._ensure_layer("gtl+++")
                    lines = [{"type": "line", "tag": str(i)} for i in range(31)]
                    lines.append(client.features["gtl"][1].copy())
                    client.features["gtl_cu"] = [*lines, {"type": kind, "tag": "independent"}]
                    return "0", ""

                client.fail_on["chklist_run"] = generate
                self.assertIn("32/33", self._assert_stopped(client))
                self.assertEqual(len(client.features["gtl_cu"]), 33)
                self.assertIn("gtl+++", client.features)

    def test_replacement_with_same_type_and_count_blocks_reference_or_delete(self):
        for event in ("chklist_close", "sel_multi_feat", "sel_ref_feat"):
            with self.subTest(event=event):
                client = CopperGenesisFake()

                def replace(_):
                    client.features["gtl_cu"][0]["tag"] = "foreign"

                client.fail_on[event] = replace
                self.assertIn("图元已变化", self._assert_stopped(client, int(event == "sel_ref_feat")))
                self.assertEqual(client.features["gtl_cu"][0]["tag"], "foreign")

    def test_other_step_blocks_nonempty_reference_even_after_selection(self):
        for event in ("chklist_close", "sel_ref_feat"):
            with self.subTest(event=event):
                client = CopperGenesisFake()

                def occupy(_):
                    client.other_step_counts["pnl", "gtl_cu"] = "1"

                client.fail_on[event] = occupy
                self.assertIn("pnl", self._assert_stopped(client, int(event == "sel_ref_feat")))

    def test_inconsistent_or_missing_histogram_and_selection_stop(self):
        for field in ("surf", "total", "pad", "selection"):
            with self.subTest(field=field):
                client = CopperGenesisFake()
                read = client.do_info

                def inconsistent(args, units="mm"):
                    data = read(args, units)
                    if args.endswith("/edit/gtl_cu -d FEAT_HIST"):
                        if field == "pad":
                            del data["gFEAT_HISTpad"]
                        elif field != "selection":
                            data["gFEAT_HIST" + field] = "2"
                    return data

                client.do_info = inconsistent
                if field == "selection":
                    client.fail_on["get_select_count"] = lambda _: ("0", "2")
                self._assert_stopped(client)

    def test_page_switch_during_final_snapshot_blocks_delete(self):
        client = CopperGenesisFake()
        read = client.do_info_text

        def switch(args, units="mm"):
            data = read(args, units)
            if "/gtl_cu -d FEATURES" in args and any(c == "sel_ref_feat" for c, _ in client.commands):
                client.active_step = "orig"
            return data

        client.do_info_text = switch
        self.assertIn("orig", self._assert_stopped(client, references=1))

    def test_lines_only_output_keeps_unrelated_trace_and_pad(self):
        client = CopperGenesisFake()

        def generate(_):
            client._ensure_layer("gtl_cu", context="board", layer_type="mixed")
            client.features["gtl_cu"] = [client.features["gtl"][2].copy()]
            return "0", ""

        client.fail_on["chklist_run"] = generate
        self.assertEqual(self._run(client, ("gtl",)), (1, True, ""))
        self.assertEqual([item["tag"] for item in client.features["gtl"]], ["gtl_surf", "gtl_trace", "gtl_pad"])
        self.assertEqual([cmd for cmd, _ in client.commands].count("sel_delete"), 1)
