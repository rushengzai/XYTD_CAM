"""Copper mesh cases."""

from __future__ import annotations

import copy
from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper.common import MODE_PARTIAL, MODE_WHOLE
from xytd_cam.modules.copper.mesh_smooth import run_mesh_action
from xytd_cam.contracts import CopperRequest, LayerMeta


def _make_request(action: str, *, mode: str = MODE_WHOLE, **kwargs: object) -> CopperRequest:
    params = {
        "job": "JobX",
        "step": "edit",
        "action": action,
        "mode": mode,
        "work_layer": "gtl",
        "layers": ("gtl",),
    }
    params.update(kwargs)
    return CopperRequest(**params)


class _CopperMeshCases:
    def test_mesh_to_copper_whole_filters_small_hole_and_preserves_big_window(self) -> None:
        client = CopperGenesisFake(
            features={
                "gtl": [
                    {"type": "line", "symbol": "r200", "selected": False, "tag": "mesh_a"},
                    {"type": "line", "symbol": "r200", "selected": False, "tag": "mesh_b"},
                ],
            },
        )
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper", hole_threshold="500"), notes, errors,
        )
        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 2)
        self.assertEqual(errors, [])
        self.assertEqual(len(client.features["gtl"]), 1)
        self.assertEqual(client.features["gtl"][0]["type"], "surface")
        self.assertEqual(client.features["gtl"][0]["preserved_holes"], ("big_window",))
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])
        # 所有临时层均已清理
        layer_names = {l.name for l in client.layers}
        for prefix in ("xytd_m2c_tmp_", "xytd_m2c_isl_", "xytd_m2c_hol_", "xytd_m2c_shr_"):
            self.assertNotIn(f"{prefix}gtl", layer_names)

    def test_mesh_to_copper_custom_hole_thresholds(self) -> None:
        # 阈值 1500 µm：200 µm 和 1200 µm 孔都会缩没，全部填平
        client_fill_all = CopperGenesisFake(
            features={"gtl": [{"type": "line", "symbol": "r200", "selected": False, "tag": "m1"}]},
        )
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client_fill_all, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper", hole_threshold="1500"), notes, errors,
        )
        self.assertEqual((count, attempted, failure), (1, True, ""))
        self.assertEqual(client_fill_all.features["gtl"][0].get("preserved_holes", ()), ())

        # 阈值 100 µm：200 µm 和 1200 µm 孔均大于阈值，两者都保留
        client_keep_both = CopperGenesisFake(
            features={"gtl": [{"type": "line", "symbol": "r200", "selected": False, "tag": "m1"}]},
        )
        notes2, errors2 = [], []
        count2, attempted2, failure2 = run_mesh_action(
            client_keep_both, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper", hole_threshold="100"), notes2, errors2,
        )
        self.assertEqual((count2, attempted2, failure2), (1, True, ""))
        self.assertEqual(
            client_keep_both.features["gtl"][0]["preserved_holes"], ("grid_cell", "big_window"),
        )

    def test_mesh_to_copper_partial_preserves_preselection_and_untouched_features(self) -> None:
        client = CopperGenesisFake(
            work_layer="GTL",  # 大小写不敏感匹配
            features={
                "gtl": [
                    {"type": "line", "symbol": "r200", "selected": True, "tag": "selected_mesh_1"},
                    {"type": "line", "symbol": "r200", "selected": True, "tag": "selected_mesh_2"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "keep_trace"},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "keep_pad"},
                ],
            },
        )
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_PARTIAL,
            _make_request("mesh_to_copper", mode=MODE_PARTIAL, hole_threshold="500"), notes, errors,
        )
        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 2)
        self.assertEqual(errors, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])
        self.assertEqual(client.multi_layer_sel_ops, [])

        tags = [f.get("tag") for f in client.features["gtl"]]
        self.assertIn("keep_trace", tags)
        self.assertIn("keep_pad", tags)
        self.assertNotIn("selected_mesh_1", tags)
        self.assertNotIn("selected_mesh_2", tags)
        surfaces = [f for f in client.features["gtl"] if f.get("type") == "surface"]
        self.assertEqual(len(surfaces), 1)
        self.assertEqual(surfaces[0]["preserved_holes"], ("big_window",))

    def test_mesh_to_copper_invalid_threshold_and_temp_collision(self) -> None:
        client = CopperGenesisFake()
        for bad in ("0", "-10", "abc", "50001"):
            with self.subTest(bad=bad):
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
                    _make_request("mesh_to_copper", hole_threshold=bad), notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn("最大填孔阈值", failure)

        # 临时层重名拦截且不误删已有层
        client_dup = CopperGenesisFake()
        client_dup.layers.append(LayerMeta("XYTD_M2C_TMP_GTL", "misc", "document", "none"))
        client_dup.features["XYTD_M2C_TMP_GTL"] = [{"type": "line", "symbol": "r100", "selected": False}]
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client_dup, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper"), notes, errors,
        )
        self.assertEqual((count, attempted), (0, False))
        self.assertIn("已存在", failure)
        self.assertTrue(any(l.name == "XYTD_M2C_TMP_GTL" for l in client_dup.layers))

    def test_mesh_to_copper_exception_cleans_temps_and_protects_work_layer(self) -> None:
        client = CopperGenesisFake(
            features={"gtl": [{"type": "line", "symbol": "r200", "selected": False, "tag": "orig_mesh"}]},
        )
        before = copy.deepcopy(client.features["gtl"])
        client.fail_on["sel_resize"] = lambda params: ("9001", "resize boom")
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper"), notes, errors,
        )
        self.assertEqual(count, 1)
        self.assertFalse(attempted)
        self.assertIn("sel_resize", failure)
        self.assertEqual(client.features["gtl"], before)
        remaining = {l.name for l in client.layers}
        self.assertFalse(any(name.startswith("xytd_m2c_") for name in remaining))

    def test_mesh_to_copper_empty_output_aborts_writeback(self) -> None:
        client = CopperGenesisFake(
            features={"gtl": [{"type": "line", "symbol": "r200", "selected": False, "tag": "orig_mesh"}]},
        )
        before = copy.deepcopy(client.features["gtl"])

        def empty_break(params):
            client._ensure_layer(str(params["islands_layer"]))
            client._ensure_layer(str(params["holes_layer"]))
            return "0", ""

        client.fail_on["sel_break_isl_hole"] = empty_break
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "mesh_to_copper", ("gtl",), MODE_WHOLE,
            _make_request("mesh_to_copper"), notes, errors,
        )
        self.assertEqual(count, 1)
        self.assertFalse(attempted)
        self.assertIn("未生成有效实心铜皮", failure)
        self.assertEqual(client.features["gtl"], before)
        self.assertFalse(any(l.name.startswith("xytd_m2c_") for l in client.layers))

    # ---- copper_to_mesh（铜皮转网格） ----

    def test_copper_to_mesh_whole_converts_only_surface_and_handles_both_fill_behaviors(self) -> None:
        for leaves_selected in (True, False):
            with self.subTest(fill_leaves_original_selected=leaves_selected):
                client = CopperGenesisFake(
                    fill_leaves_original_selected=leaves_selected,
                    features={
                        "gtl": [
                            {"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"},
                            {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace"},
                            {"type": "pad", "symbol": "r600", "selected": False, "tag": "gtl_pad"},
                        ],
                    },
                )
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_WHOLE,
                    _make_request("copper_to_mesh", grid_width="150", grid_spacing="350"),
                    notes, errors,
                )
                self.assertEqual(failure, "")
                self.assertTrue(attempted)
                self.assertEqual(count, 1)
                self.assertEqual(errors, [])
                self.assertEqual(client.zero_selection_destructive_ops, [])
                self.assertEqual(client.multi_layer_sel_ops, [])
                self.assertEqual(client.fill_params_state["std_line_width"], "150")
                self.assertEqual(client.fill_params_state["outline_width"], "150")
                self.assertEqual(client.fill_params_state["std_step_dist"], "350")
                self.assertEqual(client.fill_params_state["std_angle"], "45")
                self.assertEqual(client.fill_params_state["outline_draw"], "yes")

                tags = [f.get("tag") for f in client.features["gtl"]]
                self.assertIn("gtl_trace", tags)
                self.assertIn("gtl_pad", tags)
                self.assertIn("mesh_grid", tags)
                self.assertNotIn("gtl_surf", tags)
                self.assertFalse(any(l.name.startswith("xytd_c2m_") for l in client.layers))

    def test_copper_to_mesh_partial_preserves_unselected_surface_trace_and_pad(self) -> None:
        client = CopperGenesisFake(
            work_layer="gtl",
            features={
                "gtl": [
                    {"type": "surface", "symbol": "", "selected": True, "tag": "selected_surf"},
                    {"type": "surface", "symbol": "", "selected": False, "tag": "keep_surf"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "keep_trace"},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "keep_pad"},
                ],
            },
        )
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_PARTIAL,
            _make_request("copper_to_mesh", mode=MODE_PARTIAL, grid_width="200", grid_spacing="400"),
            notes, errors,
        )
        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 1)
        self.assertEqual(errors, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])
        self.assertEqual(client.multi_layer_sel_ops, [])

        tags = [f.get("tag") for f in client.features["gtl"]]
        self.assertNotIn("selected_surf", tags)
        self.assertIn("keep_surf", tags)
        self.assertIn("keep_trace", tags)
        self.assertIn("keep_pad", tags)
        self.assertIn("mesh_grid", tags)

    def test_copper_to_mesh_grid_param_validation(self) -> None:
        client = CopperGenesisFake()
        # 步距 <= 线宽被拦截
        for width, spacing in (("200", "200"), ("300", "200")):
            with self.subTest(width=width, spacing=spacing):
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_WHOLE,
                    _make_request("copper_to_mesh", grid_width=width, grid_spacing=spacing),
                    notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn("网格步距必须大于网格线宽", failure)

        # 超上限 / 非正数被拦截
        for width, spacing, label in (
            ("10001", "20000", "网格线宽"),
            ("200", "50001", "网格步距"),
            ("0", "400", "网格线宽"),
            ("200", "-10", "网格步距"),
        ):
            with self.subTest(width=width, spacing=spacing):
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_WHOLE,
                    _make_request("copper_to_mesh", grid_width=width, grid_spacing=spacing),
                    notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn(label, failure)

    def test_copper_to_mesh_empty_mesh_aborts_writeback_and_cleans_temp(self) -> None:
        client = CopperGenesisFake(
            features={
                "gtl": [
                    {"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace"},
                ],
            },
        )
        before = copy.deepcopy(client.features["gtl"])

        def empty_fill(params):
            for layer in client._active_targets():
                client.features[layer] = []
            return "0", ""

        client.fail_on["sel_fill"] = empty_fill
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_WHOLE,
            _make_request("copper_to_mesh"), notes, errors,
        )
        self.assertEqual(count, 1)
        self.assertFalse(attempted)
        self.assertEqual(failure, "临时层未生成有效网格，已中止写回以保护原层。")
        self.assertEqual(client.features["gtl"], before)
        self.assertFalse(any(l.name.startswith("xytd_c2m_") for l in client.layers))

    def test_copper_to_mesh_temp_collision_preserves_existing_layer(self) -> None:
        client = CopperGenesisFake()
        client.layers.append(LayerMeta("xytd_c2m_tmp_gtl", "misc", "document", "none"))
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_WHOLE,
            _make_request("copper_to_mesh"), notes, errors,
        )
        self.assertEqual((count, attempted), (0, False))
        self.assertIn("已存在", failure)
        self.assertTrue(any(l.name == "xytd_c2m_tmp_gtl" for l in client.layers))

    # ---- 多层整板隔离与空层跳过 ----

    def test_recheck_each_temp_immediately_before_creation(self) -> None:
        cases = (
            ("copper_to_mesh", "get_select_count", "xytd_c2m_tmp_gtl"),
            ("mesh_to_copper", "get_select_count", "xytd_m2c_tmp_gtl"),
            ("mesh_to_copper", "sel_contourize", "xytd_m2c_isl_gtl"),
            ("mesh_to_copper", "sel_contourize", "xytd_m2c_hol_gtl"),
            ("mesh_to_copper", "sel_break_isl_hole", "xytd_m2c_shr_gtl"),
        )
        for action, trigger, name in cases:
            for mode in (MODE_PARTIAL, MODE_WHOLE):
                with self.subTest(action=action, mode=mode, name=name):
                    client = CopperGenesisFake()
                    client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                    before = copy.deepcopy(client.features)

                    def occupy(_params):
                        del client.fail_on[trigger]  # 一次外来占用，后续只读复查不再插入图元。
                        client._ensure_layer(name)
                        client.features[name].append({"tag": "other"})

                    client.fail_on[trigger] = occupy
                    _, attempted, failure = run_mesh_action(
                        client, "JobX", "edit", action, ("gtl",), mode,
                        _make_request(action, mode=mode), [], [],
                    )
                    self.assertFalse(attempted)
                    self.assertIn(name, failure)
                    self.assertIn("已存在", failure)
                    expected = {layer: [dict(item, selected=False) for item in items]
                                for layer, items in before.items()}
                    expected[name] = [{"tag": "other", "selected": False}]
                    actual = {layer: [dict(item, selected=False) for item in items]
                              for layer, items in client.features.items()}
                    self.assertEqual(actual, expected)
                    if trigger == "get_select_count":
                        self.assertGreaterEqual([cmd for cmd, _ in client.commands].count(trigger), 2)
                        self.assertFalse(any(cmd in ("copy_layer", "sel_copy_other") for cmd, _ in client.commands))
                    self.assertFalse(any(cmd == "delete_layer" and p["layer"] == name
                                         for cmd, p in client.commands))

    def test_partial_mode_succeeds_in_place_on_mixed_layer_with_single_sel_copy_other(self) -> None:
        for action in ("mesh_to_copper", "copper_to_mesh"):
            with self.subTest(action=action):
                client = CopperGenesisFake(work_layer="gbl")
                client.features["gbl"][0]["selected"] = True
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", action, ("gbl",), MODE_PARTIAL,
                    _make_request(action, mode=MODE_PARTIAL, work_layer="gbl", layers=("gbl",)),
                    notes, errors,
                )
                self.assertEqual((count, attempted, failure, errors), (1, True, "", []))
                tags = [f.get("tag") for f in client.features["gbl"]]
                self.assertIn("gbl_trace", tags)
                self.assertIn("gbl_pad", tags)
                self.assertNotIn("gbl_surf", tags)
                capture_copies = [
                    p["target_layer"] for cmd, p in client.commands
                    if cmd == "sel_copy_other" and p["target_layer"] in (
                        "xytd_sel_ref_gbl", "xytd_m2c_tmp_gbl", "xytd_c2m_tmp_gbl",
                    )
                ]
                self.assertEqual(len(capture_copies), 1)
                self.assertTrue(any(
                    cmd == "copy_layer" and p["dest_layer"] == "xytd_sel_ref_gbl"
                    for cmd, p in client.commands
                ))

    def test_partial_mode_allows_misc_drill_rout_and_plus_layers_but_blocks_xytd_temp(self) -> None:
        for layer, ctx, kind in (
            ("1", "misc", "document"),
            ("drl", "board", "drill"),
            ("gko", "board", "rout"),
            ("gtl+++", "board", "signal"),
        ):
            for action in ("mesh_to_copper", "copper_to_mesh"):
                with self.subTest(layer=layer, action=action):
                    client = CopperGenesisFake(
                        work_layer=layer,
                        layers=[LayerMeta(layer, ctx, kind, "none")],
                        features={
                            layer: [
                                {"type": "surface", "symbol": "", "selected": True, "tag": "sel_item"},
                                {"type": "pad", "symbol": "r600", "selected": False, "tag": "keep_item"},
                            ],
                        },
                    )
                    notes, errors = [], []
                    count, attempted, failure = run_mesh_action(
                        client, "JobX", "edit", action, (layer,), MODE_PARTIAL,
                        _make_request(action, mode=MODE_PARTIAL, work_layer=layer, layers=(layer,)),
                        notes, errors,
                    )
                    self.assertEqual((count, attempted, failure, errors), (1, True, "", []))
                    self.assertIn("keep_item", [f.get("tag") for f in client.features[layer]])

        client = CopperGenesisFake(
            work_layer="xytd_tmp_1",
            layers=[LayerMeta("xytd_tmp_1", "misc", "document", "none")],
            features={"xytd_tmp_1": [{"type": "surface", "symbol": "", "selected": True, "tag": "s"}]},
        )
        _, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "mesh_to_copper", ("xytd_tmp_1",), MODE_PARTIAL,
            _make_request("mesh_to_copper", mode=MODE_PARTIAL, work_layer="xytd_tmp_1", layers=("xytd_tmp_1",)),
            [], [],
        )
        self.assertFalse(attempted)
        self.assertIn("有效图层", failure)

    def test_partial_ref_filter_narrows_to_selected_types_polarity_and_symbols(self) -> None:
        # 铜皮转网格：选中的正片铜皮下压着走线、焊盘、圆弧和负片铜皮，恢复选区时不能误选这些下压图元
        client = CopperGenesisFake(
            work_layer="gtl",
            features={
                "gtl": [
                    {"type": "surface", "symbol": "", "selected": True, "tag": "selected_copper"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "under_line", "covered": True},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "under_pad", "covered": True},
                    {"type": "arc", "symbol": "r100", "selected": False, "tag": "under_arc", "covered": True},
                    {
                        "type": "surface", "symbol": "", "polarity": "negative",
                        "selected": False, "tag": "under_neg_surface", "covered": True,
                    },
                ],
            },
        )
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "copper_to_mesh", ("gtl",), MODE_PARTIAL,
            _make_request("copper_to_mesh", mode=MODE_PARTIAL, work_layer="gtl", layers=("gtl",)),
            [], [],
        )
        self.assertEqual((count, attempted, failure), (1, True, ""))
        tags = [f.get("tag") for f in client.features["gtl"]]
        for kept in ("under_line", "under_pad", "under_arc", "under_neg_surface", "mesh_grid"):
            self.assertIn(kept, tags)
        self.assertNotIn("selected_copper", tags)
        ref_calls = [p for c, p in client.commands if c == "sel_ref_feat" and p["layers"] == "xytd_sel_ref_gtl"]
        self.assertEqual(len(ref_calls), 1)
        self.assertEqual(ref_calls[0]["f_types"], "surface")
        self.assertEqual(ref_calls[0]["polarity"], "positive")
        self.assertEqual(ref_calls[0]["include_syms"], "")
        filter_sets = [p for c, p in client.commands if c == "filter_set"]
        self.assertEqual(filter_sets, [{
            "filter_name": "popup", "update_popup": "no", "feat_types": "surface", "polarity": "positive",
        }])
        self.assertEqual(client.popup_filter, {})

        # 网格转铜皮：仅选中 r200 正片网格线时，同步收窄 filter_set 与 sel_ref_feat
        client_m = CopperGenesisFake(
            work_layer="gbl",
            features={
                "gbl": [
                    {"type": "line", "symbol": "r200", "selected": True, "tag": "mesh_line"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "other_trace"},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "other_pad"},
                ],
            },
        )
        count2, attempted2, failure2 = run_mesh_action(
            client_m, "JobX", "edit", "mesh_to_copper", ("gbl",), MODE_PARTIAL,
            _make_request("mesh_to_copper", mode=MODE_PARTIAL, work_layer="gbl", layers=("gbl",)),
            [], [],
        )
        self.assertEqual((count2, attempted2, failure2), (1, True, ""))
        ref_calls_m = [p for c, p in client_m.commands if c == "sel_ref_feat" and p["layers"] == "xytd_sel_ref_gbl"]
        self.assertEqual(len(ref_calls_m), 1)
        self.assertEqual(ref_calls_m[0]["f_types"], "line")
        self.assertEqual(ref_calls_m[0]["polarity"], "positive")
        self.assertEqual(ref_calls_m[0]["include_syms"], "r200")
        filter_sets_m = [p for c, p in client_m.commands if c == "filter_set"]
        self.assertEqual(filter_sets_m, [{
            "filter_name": "popup", "update_popup": "no", "feat_types": "line",
            "polarity": "positive", "include_syms": "r200",
        }])
        self.assertEqual(client_m.popup_filter, {})
