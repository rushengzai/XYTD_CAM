"""Drill canned-text pad normalization cases."""

from __future__ import annotations

from dataclasses import replace


class _DrlCannedTextCases:
    def test_canned_text_all_diameters_normalized_on_temp_layer_only(self):
        features = (
            "#P 10 20 r399.85 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 12 20 r400.64 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 14 20 r400 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 16 20 r350 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 18 20 r401.1 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 20 20 r500 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 22 20 r400.64 P 3 0 N;.canned_text,.drill=plated\n"
            "#P 24 20 r400.64 P 3 0 N;.drill=non_plated\n"
        )
        table = (
            "set ncrepTOOL=(1 2)\n"
            "set ncrepSIZE=(400 400.64)\n"
            "set ncrepHITS=(6 2)\n"
            "set ncrepSHAPE=(hole hole)\n"
            "set ncrepTYPE=(Nplate Plate)\n"
            "set ncrepFINISH_SIZE=(-1 -1)\n"
            "set ncrepSTEP=(.overlay .overlay)\n"
        )
        output = (
            b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\n"
            b"T01C0.400\r\nT02C0.401\r\n"
            b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n"
            b"T01\nX10.000Y20.000\nX12.000Y20.000\nX14.000Y20.000\n"
            b"X16.000Y20.000\nX18.000Y20.000\nX20.000Y20.000\n"
            b"T02\nX22.000Y20.000\nX24.000Y20.000\nM30\r\n"
        )
        self.genesis.units = "mm"
        self.genesis.source_features = features
        self.genesis.features = features
        self.genesis.source_tools = (
            "set gTOOLdrill_size=(399.85 400.64 400 350 401.1 500)\n"
            "set gTOOLfinish_size=(0 0 0 0 0 0)\n"
            "set gTOOLshape=(hole hole hole hole hole hole)\n"
            "set gTOOLtype=(non_plated non_plated non_plated non_plated non_plated non_plated)\n"
            "set gTOOLtype2=(standard standard standard standard standard standard)\n"
            "set gTOOLcount=(1 3 1 1 1 1)\n"
            "set gTOOLmin_tol=(0 0 0 0 0 0)\n"
            "set gTOOLmax_tol=(0 0 0 0 0 0)\n"
        )
        self.genesis.table = table
        self.genesis.output = output

        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("已将 5 个钻字孔（r350、r399.85、r400.64、r401.1、r500）规范为 r400", result.message)
        rows = self.genesis.features.splitlines()
        self.assertEqual([row.split()[3] for row in rows[:6]], ["r400"] * 6)
        self.assertEqual(rows[6:], features.splitlines()[6:])
        self.assertEqual(self.genesis.source_features, features)
        self.assertEqual(self.genesis.units, "mm")
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), output)

        cmds = [(c.args[0], c.kwargs) for c in self.genesis.calls.com.call_args_list]
        change_idx = next(i for i, (name, _) in enumerate(cmds) if name == "sel_change_sym")
        self.assertEqual(cmds[change_idx][1], {"symbol": "r400", "reset_angle": "no"})
        units_before = [p["type"] for n, p in cmds[:change_idx] if n == "units"]
        units_after = [p["type"] for n, p in cmds[change_idx + 1:] if n == "units"]
        self.assertEqual(units_before[-1], "mm")
        self.assertEqual(units_after[:2], ["inch", "mm"])

    def test_canned_text_normalize_aborts_on_select_count_mismatch(self):
        request, previous = next(self._delivery_cases())
        features = "#P 10 20 r400.64 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        self.genesis.units = "mm"
        self.genesis.source_features = features
        self.genesis.features = features
        self.genesis.select_count_override = 2

        result = self.service.run(request)
        self.assertIn("钻字孔选中数量不一致（预期 1，实际 2）", result.message)
        self._assert_no_delivery(result, request, previous)
        self.assertEqual(self.genesis.units, "mm")
        cmd_names = [c.args[0] for c in self.genesis.calls.com.call_args_list]
        self.assertNotIn("sel_change_sym", cmd_names)
        self.assertIn("sel_clear_feat", cmd_names)
        self.assertIn("filter_reset", cmd_names)

    def test_standard_layer_skips_canned_text_normalization_without_extra_commands(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        cmd_names = [c.args[0] for c in self.genesis.calls.com.call_args_list]
        self.assertNotIn("filter_atr_set", cmd_names)
        self.assertNotIn("sel_change_sym", cmd_names)

    def test_canned_text_normalize_isolates_and_restores_preexisting_affected_layers(self):
        features = "#P 10 20 r400.64 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        self.genesis.units = "mm"
        self.genesis.affected = {"f01", "f02"}
        self.genesis.displayed = ["f01"]
        self.genesis.source_features = features
        self.genesis.features = features
        self.genesis.table = (
            "set ncrepTOOL=(1)\nset ncrepSIZE=(400)\nset ncrepHITS=(1)\n"
            "set ncrepSHAPE=(hole)\nset ncrepTYPE=(Nplate)\nset ncrepFINISH_SIZE=(-1)\nset ncrepSTEP=(.overlay)\n"
        )
        self.genesis.output = (
            b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.400\r\n"
            b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\nT01\nX10.000Y20.000\nM30\r\n"
        )

        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.affected, {"f01", "f02"})
        self.assertEqual(self.genesis.source_features, features)

    def test_canned_text_normalize_handles_invalid_symbol_and_quoted_attrs(self):
        from xytd_cam.modules.output_drl_checks import _canned_text_pads_to_normalize

        quoted = (
            "### Layer - f01_ features data ###\n"
            "#P 10 20 r400.64 P 3 0 N;.comment='note .canned_text , .drill=non_plated end'\n"
        )
        self.assertEqual(_canned_text_pads_to_normalize(quoted, "f01_"), (0, ()))

        # 存在从属 Step 跳过预检时，非法圆符号应转为受控 ValueError，不得逃逸 InvalidOperation。
        self.genesis.units = "mm"
        self.genesis.steps = {"edit", "pnl", "pnl_rot"}
        self.genesis.rotated_steps = {"pnl_rot": "pnl"}
        bad_features = "#P 10 20 r1.2.3 P 3 0 N;.canned_text,.drill=non_plated\n"
        self.genesis.source_features = bad_features
        self.genesis.features = bad_features
        request = replace(self.request, step="pnl_rot")

        result = self.service.run(request)
        self.assertFalse(result.ok)
        self.assertIn("图元刀径 数值缺失或格式不明", result.message)

    def test_canned_text_normalize_restores_inch_units_when_mm_readback_fails(self):
        features = "#P 10 20 r400.64 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        self.genesis.units = "inch"
        self.genesis.source_features = features
        self.genesis.features = features
        orig_com = self.genesis.com
        seen_flatten = False

        def com_fail_mm_readback(command, **params):
            nonlocal seen_flatten
            if command == "flatten_layer":
                seen_flatten = True
            status, answer = orig_com(command, **params)
            if seen_flatten and command == "get_units" and self.genesis.units == "mm":
                return "1", "transient read error"
            return status, answer

        self.genesis.com = com_fail_mm_readback
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(self.genesis.units, "inch")

    def test_canned_text_normalize_with_sr_ambiguity_resolves_cleanly(self):
        from xytd_cam.modules.drl.registration import DrillRepeat, _axis_ticks

        mm_x, in_x = "0.256", "0.0100781"
        self.assertGreater(len(_axis_ticks(mm_x, in_x)), 1)
        child_mm = (
            "### Layer - f01 features data ###\n"
            "#P 0.2559825 1 r200 P 1 0 N\n"
            "#P 2 3 r399.85 P 2 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        child_in = (
            "### Layer - f01 features data ###\n"
            f"#P {in_x} 0.0393701 r7.874 P 1 0 N\n"
            "#P 0.0787402 0.1181102 r15.742 P 2 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        local_mm = (
            "### Layer - f01 features data ###\n"
            "#P 10 20 r400.64 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        local_in = (
            "### Layer - f01 features data ###\n"
            "#P 0.3937008 0.7874016 r15.773 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        flat_mm = (
            f"### Layer - f01_ features data ###\n#P {mm_x} 1 r200 P 1 0 N\n"
            "#P 2 3 r400 P 2 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 10 20 r400 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        flat_in = (
            f"### Layer - f01_ features data ###\n#P {in_x} 0.0393701 r7.874 P 1 0 N\n"
            "#P 0.0787402 0.1181102 r15.748 P 2 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
            "#P 0.3937008 0.7874016 r15.748 P 3 0 N;.canned_text,.nomenclature,.drill=non_plated\n"
        )
        sr = {
            "gSRstep": ["pcs"], "gSRangle": ["0"], "gSRmirror": ["no"],
            "gSRnx": ["1"], "gSRny": ["1"], "gSRxa": ["0"], "gSRya": ["0"], "gSRdx": ["0"], "gSRdy": ["0"],
        }
        # 未声明规范化源符号时必须保持严格拦截。
        with self.assertRaisesRegex(ValueError, "S&R 本层圆孔与展平层不一致"):
            DrillRepeat(sr, dict(sr), child_mm, child_in, local_mm, local_in).resolve("f01_", flat_mm, flat_in)
        # 显式传入本次规范化的源符号后，应能同时对齐子板与本层规范化钻字孔并完成 S&R 歧义复核。
        resolved = DrillRepeat(
            sr, dict(sr), child_mm, child_in, local_mm, local_in,
            normalized_canned_text=("r399.85", "r400.64"),
        ).resolve("f01_", flat_mm, flat_in)
        self.assertEqual(resolved[2], (102393, 400000))
