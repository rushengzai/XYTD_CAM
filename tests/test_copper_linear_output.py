"""线性铜皮只允许以完整、稳定、可核实的产出作回删参考。"""

import unittest

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_separate import _changed_linear_symbol, run_separate_action
from xytd_cam.modules.origin_snapshots import layer_snapshot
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

    def _assert_interrupted(self, client, expected_source, *, deletes=0):
        count, attempted, failure = self._run(client)
        commands = [cmd for cmd, _ in client.commands]
        self.assertEqual(commands.count("sel_delete"), deletes)
        self.assertNotIn("delete_layer", commands)
        self.assertEqual(client.features["gtl"], expected_source)
        self.assertIn("gtl_cu", client.features)
        self.assertNotIn("gbl_cu", client.features)
        self.assertEqual(commands.count("chklist_run"), 1)
        self.assertEqual(commands.count("chklist_close"), 1)
        self.assertEqual((count, attempted), (0, True))
        self.assertIn("gtl", failure)

    def test_same_count_selection_swap_during_reference_recheck_stops_delete(self):
        for replacement in ("gtl_pad", "gtl_trace"):
            with self.subTest(replacement=replacement):
                client = CopperGenesisFake()
                original = [item.copy() for item in client.features["gtl"]]
                read = client.do_info_text
                swaps = []

                def swap(args, units="mm"):
                    data = read(args, units)
                    if (not swaps and args.endswith("/gtl_cu -d FEATURES")
                            and any(cmd == "sel_ref_feat" for cmd, _ in client.commands)):
                        source = client.features["gtl"]
                        swaps.extend(item["tag"] for item in source if item["selected"])
                        for item in source:
                            item["selected"] = item["tag"] == replacement
                    return data

                client.do_info_text = swap
                self._assert_interrupted(client, original)
                self.assertEqual(swaps, ["gtl_outline"])

    def test_reference_selecting_non_line_or_arc_is_never_deleted(self):
        for tag in ("gtl_surf", "gtl_pad"):
            with self.subTest(tag=tag):
                client = CopperGenesisFake()
                original = [item.copy() for item in client.features["gtl"]]

                def wrong_selection(_):
                    for item in client.features["gtl"]:
                        item["selected"] = item["tag"] == tag
                    return "0", ""

                client.fail_on["sel_ref_feat"] = wrong_selection
                self._assert_interrupted(client, original)
                self.assertEqual([cmd for cmd, _ in client.commands].count("sel_ref_feat"), 1)

    def test_source_replacement_with_same_count_stops_before_delete(self):
        for event in ("chklist_run", "sel_ref_feat"):
            with self.subTest(event=event):
                client = CopperGenesisFake()
                expected = [item.copy() for item in client.features["gtl"]]
                expected[1]["tag"] = "foreign_trace"

                def replace(_):
                    client.features["gtl"][1]["tag"] = "foreign_trace"

                client.fail_on[event] = replace
                self._assert_interrupted(client, expected)

    def test_checklist_close_replacement_preserves_output_and_backup(self):
        for layer in ("gtl", "gtl_cu"):
            with self.subTest(layer=layer):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)
                req = CopperRequest("JobX", "edit", "linear_separate", layers=("gtl", "gbl"), suffix="_cu")
                errors = []

                def replace(_):
                    client.features[layer][0]["tag"] = "foreign"

                client.fail_on["chklist_close"] = replace
                count, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], errors,
                )
                self.assertEqual((count, attempted), (0, True))
                self.assertTrue(failure)
                self.assertTrue(any("gtl+++" in err and "图元已变化" in err for err in errors), errors)
                self.assertEqual(client.features[layer][0]["tag"], "foreign")
                self.assertIn("gtl+++", client.features)
                self.assertIn("gtl_cu", client.features)
                self.assertNotIn("gbl_cu", client.features)
                self.assertFalse({"sel_delete", "delete_layer"} & {cmd for cmd, _ in client.commands})

    def test_context_change_during_last_selection_read_blocks_delete(self):
        for change in ("step", "matrix"):
            with self.subTest(change=change):
                client = CopperGenesisFake()
                original = [item.copy() for item in client.features["gtl"]]
                read = client.do_info_text
                reads = []

                def switch(args, units="mm"):
                    data = read(args, units)
                    if args.endswith("/gtl -d FEATURES -o select"):
                        reads.append(data)
                        if len(reads) == 2:
                            if change == "step":
                                client.active_step = "orig"
                            else:
                                client._ensure_layer("external")
                    return data

                client.do_info_text = switch
                self._assert_interrupted(client, original)
                self.assertGreaterEqual(len(reads), 2)

    def test_selected_feature_read_must_be_complete_and_belong_to_original(self):
        for record in ("", "#L 2 2 8 2 r200 P 0 "):
            with self.subTest(record=record):
                client = CopperGenesisFake()
                original = [item.copy() for item in client.features["gtl"]]
                read = client.do_info_text

                def incomplete(args, units="mm"):
                    if args.endswith("/gtl -d FEATURES -o select"):
                        return f"### Layer - gtl features data ###\r\n{record}\r\n"
                    return read(args, units)

                client.do_info_text = incomplete
                self._assert_interrupted(client, original)

    def test_native_line_selection_preserves_position_symbol_and_polarity(self):
        line = "#L 2 2 8 2 r200 P 0 "
        for selected in (line, line.replace("r200", "r200.66"), line.replace("P", "N"),
                         line.replace("8 2", "8.001 2")):
            with self.subTest(selected=selected):
                client = CopperGenesisFake()
                client.features["gtl"].pop(0)
                original = [item.copy() for item in client.features["gtl"]]
                read = client.do_info_text

                def native(args, units="mm"):
                    header = "### Layer - gtl features data ###\r\n"
                    if args.endswith("/gtl -d FEATURES -o select"):
                        return header + selected + "\r\n"
                    if args.endswith("/gtl -d FEATURES"):
                        rows = {"gtl_trace": "#L 11 2 17 2 r125 P 0 ", "gtl_outline": line,
                                "gtl_pad": "#P 15 9 r600 P 0 0 N"}
                        return header + "".join(rows[f["tag"]] + "\r\n" for f in client.features["gtl"])
                    return read(args, units)

                client.do_info_text = native
                if selected == line:
                    self.assertEqual(self._run(client, ("gtl",)), (1, True, ""))
                    self.assertEqual(client.features["gtl"], [original[0], original[2]])
                else:
                    self._assert_interrupted(client, original)

    def test_delete_success_reply_requires_actual_remainder_and_unchanged_output(self):
        for error in ("no_change", "wrong_line", "output_changed"):
            with self.subTest(error=error):
                client = CopperGenesisFake()
                expected = [item.copy() for item in client.features["gtl"]]
                if error != "no_change":
                    expected.pop(1 if error == "wrong_line" else 2)

                def inaccurate_delete(_):
                    if error == "no_change":
                        return "0", ""
                    if error == "wrong_line":
                        client.features["gtl"].pop(1)
                        return "0", ""
                    client.features["gtl_cu"][0]["tag"] = "foreign_output"

                client.fail_on["sel_delete"] = inaccurate_delete
                self._assert_interrupted(client, expected, deletes=1)
                if error == "output_changed":
                    self.assertEqual(client.features["gtl_cu"][0]["tag"], "foreign_output")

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

    def test_framed_dense_lines_do_not_authorize_resized_output(self):
        # 现场 31 条密集线和 2 条侧边。特意模拟合法层名与层型，排除命名保护的干扰。
        lines = [f"#L 2 {i / 10:g} 8 {i / 10:g} r200 P 0 " for i in range(20, 51)]
        lines += ["#L 2 2 2 5 r200 P 0 ", "#L 8 2 8 5 r200 P 0 "]
        for symbol in ("r200.66", "r200"):
            with self.subTest(symbol=symbol):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)
                client.features["gtl"] = [
                    dict(type="line", symbol="r200", selected=False, tag=str(i)) for i in range(len(lines))
                ]
                original = [item.copy() for item in client.features["gtl"]]
                read = client.do_info_text

                def generate(_):
                    client._ensure_layer("gtl+++")
                    client._ensure_layer("gtl_cu", context="board", layer_type="signal")
                    client.features["gtl_cu"] = [dict(item, symbol=symbol) for item in original]
                    return "0", ""

                def native(args, units="mm"):
                    for layer in ("gtl", "gtl_cu"):
                        if f"/{layer} -d FEATURES" in args:
                            rows = [f"### Layer - {layer} features data ###"]
                            for item in client.features[layer]:
                                if not args.endswith("-o select") or item["selected"]:
                                    rows.append(lines[int(item["tag"])].replace("r200", item["symbol"]))
                            return "\r\n".join(rows) + "\r\n"
                    return read(args, units)

                def cover(_):
                    for item in client.features["gtl"]:
                        item["selected"] = True
                    return "0", ""

                client.do_info_text = native
                client.fail_on.update(chklist_run=generate, sel_ref_feat=cover)
                if symbol == "r200":
                    self.assertEqual(self._run(client, ("gtl",)), (33, True, ""))
                    self.assertEqual(client.features["gtl"], [])
                    self.assertEqual(len(client.features["gtl_cu"]), 33)
                else:
                    failure = self._assert_stopped(client)
                    self.assertIn("r200", failure)
                    self.assertIn("r200.66", failure)
                    self.assertIn("gtl+++", client.features)
                    self.assertEqual(client.features["gtl_cu"], [dict(item, symbol=symbol) for item in original])

    def test_resized_arc_requires_exact_centerline_polarity_and_correct_reverse_direction(self):
        arc = "#A 1 0 0 1 0 0 r200 P 0 N ;.net=1"
        original = layer_snapshot(arc, "gtl")
        reversed_arc = "#A 0 1 1 0 0 0 r200.66 P 0 Y ;.net=1"
        for changed in (arc.replace("r200", "r200.66"), reversed_arc, reversed_arc.replace("net=1", "net=2")):
            with self.subTest(changed=changed):
                self.assertEqual(_changed_linear_symbol(original, layer_snapshot(changed, "gtl_cu")),
                                 ("r200", "r200.66"))
        for other in (reversed_arc.replace(" Y ", " N "), reversed_arc.replace(" P ", " N "),
                      reversed_arc.replace("0 0 r200", "1 1 r200"), reversed_arc.replace("0 1 1", "0 1.001 1"),
                      reversed_arc.replace("r200.66", "r200")):
            with self.subTest(other=other):
                self.assertIsNone(_changed_linear_symbol(original, layer_snapshot(other, "gtl_cu")))
        with self.assertRaisesRegex(RuntimeError, "方向"):
            _changed_linear_symbol(original, layer_snapshot(reversed_arc.replace(" Y ", " ? "), "gtl_cu"))

    def test_resized_line_matches_multiplicity_and_attribute_assignments(self):
        a = "#L 2 2 8 2 r200 P 0 ;.net=a"
        b = "#L 2 2 8 2 r300 P 0 ;.net=b"
        c = "#L 2 3 8 3 r400 P 0 ;.net=c"

        def compare(source, output):
            return _changed_linear_symbol(layer_snapshot("\n".join(source), "gtl"),
                                          layer_snapshot("\n".join(output), "gtl_cu"))

        self.assertIsNone(compare([a, b, c], [c, a, b]))
        self.assertIsNone(compare([a, a, c], [a, c, c]))
        self.assertIsNone(compare([a, b, c], [a, b, c.replace(".net=c", ".net=d")]))
        self.assertEqual(compare([a, a, c], [a, c, b]), ("r200", "r300"))
        self.assertEqual(compare([a, b], [a.replace("r200", "r300"), b.replace("r300", "r200")]),
                         ("r200", "r300"))
        self.assertEqual(compare([a, b, c], [a.replace("r200", "r300"), b.replace("r300", "r200"),
                                             c.replace(".net=c", ".net=d")]), ("r200", "r300"))
        self.assertEqual(compare([a, c], [c, a.replace("2 2 8 2 r200", "8 2 2 2 r200.66")]),
                         ("r200", "r200.66"))

    def test_actual_alias_reports_observed_metadata_without_claiming_conversion_status(self):
        for name in ("gtl__cu", "GTL__CU"):
            with self.subTest(name=name):
                client = CopperGenesisFake()

                def generate(_):
                    client._ensure_layer(name, context="misc", layer_type="signal")
                    client._ensure_layer("gtl+++")
                    client.features[name].append({"type": "line", "symbol": "r200.66"})
                    return "0", ""

                client.fail_on["chklist_run"] = generate
                original = [item.copy() for item in client.features["gtl"]]
                count, attempted, failure = self._run(client)
                self.assertEqual((count, attempted), (0, True))
                for detail in ("gtl_cu", name, "misc/signal", "DFM", "核对"):
                    self.assertIn(detail, failure)
                self.assertNotIn("not_transformed", failure)
                self.assertNotIn("未转换", failure)
                self.assertEqual(client.features["gtl"], original)
                self.assertIn("gtl+++", client.features)
                self.assertEqual(client.features[name], [{"type": "line", "symbol": "r200.66"}])
                self.assertNotIn("gbl_cu", client.features)
                commands = [cmd for cmd, _ in client.commands]
                self.assertEqual(commands.count("chklist_close"), 1)
                self.assertFalse({"sel_ref_feat", "sel_delete", "delete_layer", "chklist_report_cat"} & set(commands))

    def test_unverified_cutouts_preserve_source_output_and_backup(self):
        # 实测正面在 x=4 的上边到 2.70028，已进入原负 PAD 的范围。
        island = ("#S P 0\n#OB 2 2.49967 I\n#OC 2 2.70033 2 2.6 Y\n#OS 3.994525 2.70033\n"
                  "#OC 4 2.70028 4 3 N\n#OC 4.005475 2.70033 4 3 N\n#OS 8 2.70033\n"
                  "#OC 8 2.49967 8 2.6 Y\n#OS 2 2.49967\n#OE")
        hole = ("#S P 0\n#OB 2 2 I\n#OS 8 2\n#OS 8 5\n#OS 2 5\n#OS 2 2\n#OE\n"
                "#OB 3 3 H\n#OS 3 4\n#OS 4 4\n#OS 4 3\n#OS 3 3\n#OE")
        for kind, cutout in (("pad", "#P 4 3 r600 N 0 0 N"), ("surface", hole),
                             ("line", "#L 4 3 5 3 r600 N 0"), ("surface", island.replace("#S P", "#S N"))):
            with self.subTest(kind=kind, cutout=cutout):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)
                client.features["gtl"] = [
                    dict(type="line", covered=True, selected=False, raw="#L 2 2.6 8 2.6 r200 P 0"),
                    dict(type=kind, selected=False, raw=cutout),
                ]
                read = client.do_info_text

                def native(args, units="mm"):
                    if "/gtl -d FEATURES" in args:
                        return "\n".join(f["raw"] for f in client.features["gtl"]
                                         if not args.endswith("-o select") or f["selected"])
                    if args.endswith("/gtl_cu -d FEATURES"):
                        return island
                    return read(args, units)

                client.do_info_text = native
                self.assertIn("孔洞", self._assert_stopped(client))
                self.assertIn("gtl+++", client.features)
                self.assertNotIn("chklist_report_cat", [cmd for cmd, _ in client.commands])

    def test_identical_negative_geometry_and_empty_output_keep_existing_behavior(self):
        for empty in (True, False):
            with self.subTest(empty=empty):
                client = CopperGenesisFake(fill_to_outline_creates_features=False)
                client.features["gtl"] = [dict(type="line", polarity="negative", selected=False)]
                if not empty:
                    def identical(_):
                        client._ensure_layer("gtl_cu", context="board", layer_type="signal")
                        client.features["gtl_cu"] = [client.features["gtl"][0].copy()]
                        return "0", ""

                    client.fail_on["chklist_run"] = identical
                self.assertEqual(self._run(client, ("gtl",)), (int(not empty), True, ""))
                self.assertEqual("gtl_cu" in client.features, not empty)
