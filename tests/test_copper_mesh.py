"""网格互转组（mesh_to_copper / copper_to_mesh）单元测试。"""

from __future__ import annotations

import copy
import unittest

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper.common import MODE_PARTIAL, MODE_WHOLE
from xytd_cam.modules.copper.mesh_smooth import (
    FILL_GRID,
    GRID_SPACING_MAX,
    GRID_WIDTH_MAX,
    HOLE_THRESHOLD_MAX,
    run_mesh_action,
)
from xytd_cam.contracts import CopperRequest, LayerMeta

if __package__:
    from .copper_mesh_cases import _CopperMeshCases, _make_request
else:
    from copper_mesh_cases import _CopperMeshCases, _make_request


class CopperMeshTests(_CopperMeshCases, unittest.TestCase):
    def test_constants_and_unknown_action(self) -> None:
        self.assertEqual(HOLE_THRESHOLD_MAX, 50000.0)
        self.assertEqual(GRID_WIDTH_MAX, 10000.0)
        self.assertEqual(GRID_SPACING_MAX, 50000.0)
        self.assertEqual(FILL_GRID["type"], "standard")
        self.assertEqual(FILL_GRID["std_type"], "cross")
        self.assertEqual(FILL_GRID["std_angle"], "45")
        self.assertEqual(FILL_GRID["outline_draw"], "yes")

        client = CopperGenesisFake()
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "unknown_mesh", ("gtl",), MODE_WHOLE,
            _make_request("unknown_mesh"), notes, errors,
        )
        self.assertEqual((count, attempted), (0, False))
        self.assertIn("不支持", failure)

    # ---- 局部模式通用防呆 ----

    def test_partial_mode_rejects_multiple_layers_for_both_actions(self) -> None:
        for action in ("mesh_to_copper", "copper_to_mesh"):
            with self.subTest(action=action):
                client = CopperGenesisFake(work_layer="gtl")
                before = copy.deepcopy(client.features)
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", action, ("gtl", "gbl"), MODE_PARTIAL,
                    _make_request(action, mode=MODE_PARTIAL, layers=("gtl", "gbl")), notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertEqual(
                    failure, "局部模式仅支持单选当前激活工作层，请取消多余勾选或改用整板模式。",
                )
                self.assertEqual(client.features, before)

    def test_partial_mode_rejects_mismatched_or_empty_live_work_layer(self) -> None:
        for action in ("mesh_to_copper", "copper_to_mesh"):
            for live_work in ("gbl", ""):
                with self.subTest(action=action, live_work=live_work):
                    client = CopperGenesisFake(work_layer=live_work)
                    before = copy.deepcopy(client.features)
                    notes, errors = [], []
                    count, attempted, failure = run_mesh_action(
                        client, "JobX", "edit", action, ("gtl",), MODE_PARTIAL,
                        _make_request(action, mode=MODE_PARTIAL), notes, errors,
                    )
                    self.assertEqual((count, attempted), (0, False))
                    self.assertIn("工作层", failure)
                    self.assertEqual(client.features, before)

    def test_partial_mode_rejects_zero_selection_for_both_actions(self) -> None:
        expectations = (
            ("mesh_to_copper", "局部模式请先在 Genesis 选中要转换的网格图元。"),
            ("copper_to_mesh", "局部模式请先在 Genesis 选中要转换的铜皮图元。"),
        )
        for action, expected_msg in expectations:
            with self.subTest(action=action):
                client = CopperGenesisFake(work_layer="gtl")
                before = copy.deepcopy(client.features)
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", action, ("gtl",), MODE_PARTIAL,
                    _make_request(action, mode=MODE_PARTIAL), notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertEqual(failure, expected_msg)
                self.assertEqual(client.features, before)
                self.assertEqual(client.zero_selection_destructive_ops, [])

    # ---- mesh_to_copper（网格转铜皮） ----

    def test_failed_first_copy_only_cleans_its_own_attempted_temp(self) -> None:
        for action, prefix in (("mesh_to_copper", "xytd_m2c_tmp_"), ("copper_to_mesh", "xytd_c2m_tmp_")):
            with self.subTest(action=action):
                client = CopperGenesisFake()
                before = copy.deepcopy(client.features)
                other = prefix + "gbl"

                def fail_copy(params):
                    client._ensure_layer(params["target_layer"])
                    client._ensure_layer(other)
                    client.features[other].append({"tag": "other"})
                    return "1", "copy failed"

                client.fail_on["sel_copy_other"] = fail_copy
                layers = ("gtl", "gbl")
                _, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", action, layers, MODE_WHOLE,
                    _make_request(action, layers=layers), [], [],
                )
                self.assertFalse(attempted)
                self.assertIn("copy failed", failure)
                self.assertEqual(client.features, {**before, other: [{"tag": "other"}]})
                self.assertEqual([p["layer"] for cmd, p in client.commands if cmd == "delete_layer"],
                                 [prefix + "gtl"])

    def test_multi_layer_whole_isolation_zero_multi_layer_ops(self) -> None:
        for action in ("mesh_to_copper", "copper_to_mesh"):
            with self.subTest(action=action):
                client = CopperGenesisFake(
                    features={
                        "gtl": [
                            {"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"},
                            {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace"},
                        ],
                        "gbl": [
                            {"type": "surface", "symbol": "", "selected": False, "tag": "gbl_surf"},
                            {"type": "pad", "symbol": "r600", "selected": False, "tag": "gbl_pad"},
                        ],
                        "gts": [
                            {"type": "line", "symbol": "r100", "selected": False, "tag": "gts_line_only"},
                        ],
                    },
                )
                notes, errors = [], []
                count, attempted, failure = run_mesh_action(
                    client, "JobX", "edit", action, ("gtl", "gbl", "gts"), MODE_WHOLE,
                    _make_request(action, layers=("gtl", "gbl", "gts")), notes, errors,
                )
                self.assertEqual(failure, "")
                self.assertTrue(attempted)
                self.assertEqual(errors, [])
                self.assertEqual(client.multi_layer_sel_ops, [])
                self.assertEqual(client.zero_selection_destructive_ops, [])
                self.assertFalse(any(l.name.startswith("xytd_") for l in client.layers))
                if action == "copper_to_mesh":
                    # gts 无 surface 应被跳过且原图元不动
                    self.assertEqual(count, 2)
                    self.assertEqual(client.features["gts"][0]["tag"], "gts_line_only")
                    self.assertTrue(any("gts" in note and "跳过" in note for note in notes))
                else:
                    self.assertEqual(count, 5)

    def test_copper_to_mesh_second_layer_failure_reports_attempted_and_cleans_all(self) -> None:
        client = CopperGenesisFake(
            features={
                "gtl": [{"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"}],
                "gbl": [{"type": "surface", "symbol": "", "selected": False, "tag": "gbl_surf"}],
            },
        )
        gbl_before = copy.deepcopy(client.features["gbl"])
        calls = {"n": 0}

        def fail_second_fill(params):
            calls["n"] += 1
            if calls["n"] == 2:
                return "7001", "second layer fill failed"
            return None

        client.fail_on["sel_fill"] = fail_second_fill
        notes, errors = [], []
        count, attempted, failure = run_mesh_action(
            client, "JobX", "edit", "copper_to_mesh", ("gtl", "gbl"), MODE_WHOLE,
            _make_request("copper_to_mesh", layers=("gtl", "gbl")), notes, errors,
        )
        self.assertEqual(count, 2)
        self.assertTrue(attempted)
        self.assertIn("sel_fill", failure)
        self.assertEqual(client.features["gbl"], gbl_before)
        self.assertFalse(any(l.name.startswith("xytd_c2m_") for l in client.layers))


class CopperMeshWritebackTests(unittest.TestCase):
    actions = ("mesh_to_copper", "copper_to_mesh")
    modes = (MODE_PARTIAL, MODE_WHOLE)
    backup = "xytd_cu_bak_gtl"

    def _run(self, client, action, mode, layers=("gtl",)):
        notes, errors = [], []
        _, attempted, failure = run_mesh_action(
            client, "JobX", "edit", action, layers, mode,
            _make_request(action, mode=mode, layers=layers), notes, errors,
        )
        return attempted, failure, notes, errors

    def test_uncreated_mirror_is_not_owned_when_first_copy_fails_or_succeeds(self):
        mirror = "xytd_sel_ref_gtl"
        for action in self.actions:
            for denied in (True, False):
                with self.subTest(action=action, denied=denied):
                    client = CopperGenesisFake()
                    client.features["gtl"][0]["selected"] = True

                    def occupy(_):
                        client._ensure_layer(mirror)
                        client.features[mirror].append({"tag": "foreign"})
                        if denied:
                            return "91", "copy denied"

                    client.fail_on["sel_copy_other"] = occupy
                    attempted, failure, _, _ = self._run(client, action, MODE_PARTIAL)
                    self.assertFalse(attempted)
                    self.assertIn("copy denied" if denied else mirror, failure)
                    self.assertEqual([f["tag"] for f in client.features[mirror]], ["foreign"])
                    self.assertFalse(any(p.get("dest_layer") == mirror or p.get("layer") == mirror
                                         for _, p in client.commands))

    def test_whole_surface_filter_cannot_substitute_pad_at_capture_and_delete(self) -> None:
        client = CopperGenesisFake()
        before = copy.deepcopy(client.features["gtl"])

        def select_pad(params):
            if client.work_layer == "gtl" and params["feat_types"] == "surface":
                client.features["gtl"][3]["selected"] = True
                return "0", ""

        client.fail_on["sel_multi_feat"] = select_pad
        attempted, failure, _, _ = self._run(client, "copper_to_mesh", MODE_WHOLE)
        self.assertFalse(attempted)
        self.assertTrue(failure)
        self.assertEqual(client.features["gtl"], before)

    def test_unselected_extra_pad_in_mesh_aborts_before_original_delete(self) -> None:
        for mode in self.modes:
            with self.subTest(mode=mode):
                client = CopperGenesisFake()
                client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                before = copy.deepcopy(client.features["gtl"])

                def add_pad(params):
                    if client.work_layer == "xytd_c2m_tmp_gtl" and params["feat_types"] == "line;arc;surface":
                        client.features[client.work_layer].append({"type": "pad", "tag": "extra"})

                client.fail_on["sel_multi_feat"] = add_pad
                attempted, failure, _, _ = self._run(client, "copper_to_mesh", mode)
                self.assertFalse(attempted)
                self.assertTrue(failure)
                self.assertEqual(
                    [dict(item, selected=False) for item in client.features["gtl"]],
                    [dict(item, selected=False) for item in before],
                )

    def test_changed_editor_before_clearing_old_outline_blocks_delete(self) -> None:
        for change in ("affected", "job"):
            with self.subTest(change=change):
                client = CopperGenesisFake()
                before = copy.deepcopy(client.features)

                def switch_editor(_params):
                    if client.work_layer == "xytd_c2m_tmp_gtl" and any(c == "sel_fill" for c, _ in client.commands):
                        del client.fail_on["get_select_count"]
                        if change == "affected":
                            client.affected_layers = ["gbl"]
                            client.features["gbl"][2]["selected"] = True
                        else:
                            client.active_job = "JobY"

                client.fail_on["get_select_count"] = switch_editor
                attempted, failure, _, _ = self._run(client, "copper_to_mesh", MODE_WHOLE)
                self.assertFalse(attempted)
                self.assertTrue(failure)
                self.assertNotIn("sel_delete", [cmd for cmd, _ in client.commands])
                self.assertEqual(client.features["gtl"], before["gtl"])
                self.assertEqual([dict(item, selected=False) for item in client.features["gbl"]], before["gbl"])

    def test_restore_once_from_mirror_and_ignore_existing_mirror_in_whole_mode(self):
        mirror = "xytd_sel_ref_gtl"
        for action in self.actions:
            client = CopperGenesisFake()
            client.features["gtl"][0]["selected"] = True

            def lose_once(params):
                if self.backup in client.features and client.work_layer == "gtl":
                    client.features["gtl"][0]["selected"] = False
                    del client.fail_on["get_affect_layer"]

            client.fail_on["get_affect_layer"] = lose_once
            attempted, failure, _, errors = self._run(client, action, MODE_PARTIAL)
            self.assertTrue(attempted, failure)
            self.assertFalse(failure or errors)
            self.assertIn(("filter", "cover", mirror), [
                (p["use"], p["mode"], p["layers"]) for c, p in client.commands if c == "sel_ref_feat"])
            self.assertNotIn(mirror, client.features)
            client = CopperGenesisFake()
            client.layers.append(LayerMeta(mirror, "misc", "signal", "none"))
            attempted, failure, _, errors = self._run(client, action, MODE_WHOLE)
            self.assertTrue(attempted, failure)
            self.assertFalse(failure or errors)
            self.assertNotIn(mirror, str(client.commands))

    def test_selection_lost_at_last_scope_check_never_triggers_empty_delete(self) -> None:
        for action in self.actions:
            with self.subTest(action=action):
                client = CopperGenesisFake()
                client.features["gtl"][0]["selected"] = True
                before = copy.deepcopy(client.features["gtl"])

                def lose_selection(_params):
                    if self.backup in client.features and client.work_layer == "gtl":
                        client.features["gtl"][0]["selected"] = False

                client.fail_on["get_affect_layer"] = lose_selection
                attempted, failure, _, _ = self._run(client, action, MODE_PARTIAL)
                self.assertFalse(attempted)
                self.assertTrue(failure)
                self.assertFalse(client.zero_selection_destructive_ops)
                before[0]["selected"] = False
                self.assertEqual(client.features["gtl"], before)

    def test_missing_shrink_copy_must_not_be_interpreted_as_no_large_holes(self) -> None:
        client = CopperGenesisFake()
        before = copy.deepcopy(client.features)

        def drop_shrink_copy(params):
            if params["target_layer"] == "xytd_m2c_shr_gtl":
                return "0", ""

        client.fail_on["sel_copy_other"] = drop_shrink_copy
        attempted, failure, _, _ = self._run(client, "mesh_to_copper", MODE_WHOLE)
        self.assertFalse(attempted)
        self.assertTrue(failure)
        self.assertEqual(client.features, before)

    def test_same_count_different_selection_aborts_before_delete(self) -> None:
        for action in self.actions:
            with self.subTest(action=action):
                client = CopperGenesisFake()
                original = copy.deepcopy(client.features["gtl"])
                client.features["gtl"][0]["selected"] = True

                def swap_selection(_params):
                    client.features["gtl"][0]["selected"] = False
                    client.features["gtl"][3]["selected"] = True

                client.fail_on["sel_contourize"] = swap_selection
                attempted, failure, _, _ = self._run(client, action, MODE_PARTIAL)
                self.assertFalse(attempted)
                self.assertTrue(failure)
                original[3]["selected"] = True
                self.assertEqual(client.features["gtl"], original)

    def test_source_content_or_removal_during_conversion_blocks_writeback(self) -> None:
        for action in self.actions:
            for mode in self.modes:
                for change in ("content", "removed"):
                    with self.subTest(action=action, mode=mode, change=change):
                        client = CopperGenesisFake()
                        client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                        before = copy.deepcopy(client.features["gtl"])

                        def change_source(_params):
                            if change == "content":
                                client.features["gtl"][3]["symbol"] = "r999"
                            else:
                                client.layers = [l for l in client.layers if l.name != "gtl"]

                        client.fail_on["sel_contourize"] = change_source
                        attempted, failure, _, _ = self._run(client, action, mode)
                        self.assertFalse(attempted)
                        self.assertTrue(failure)
                        if change == "content":
                            before[3]["symbol"] = "r999"
                        else:
                            self.assertFalse(any(l.name == "gtl" for l in client.layers))
                        self.assertEqual(
                            [dict(item, selected=False) for item in client.features["gtl"]],
                            [dict(item, selected=False) for item in before],
                        )

    def test_failed_or_unconfirmed_writeback_keeps_entire_original_layer(self) -> None:
        for action in self.actions:
            for mode in self.modes:
                for fault in ("failure", "no_write", "wrong_feature"):
                    with self.subTest(action=action, mode=mode, fault=fault):
                        client = CopperGenesisFake()
                        client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                        before = copy.deepcopy(client.features["gtl"])
                        writes = []

                        def faulty_write(params):
                            if params.get("dest_layer", params.get("target_layer")) == "gtl":
                                writes.append(params)
                                if fault == "failure":
                                    return "1", "write failed"
                                if fault == "wrong_feature":
                                    # 单图元产物被错误替换，写回后的总数仍然正确。
                                    if params.get("mode") == "replace":
                                        client.features["gtl"].clear()
                                    client.features["gtl"].append({"type": "pad", "tag": "wrong"})
                                return "0", ""

                        client.fail_on["sel_copy_other"] = faulty_write
                        client.fail_on["copy_layer"] = faulty_write
                        attempted, failure, notes, _ = self._run(client, action, mode)
                        self.assertTrue(attempted)
                        self.assertTrue(failure)
                        self.assertEqual(len(writes), 1)
                        self.assertIn(self.backup, "\n".join(notes))
                        self.assertIn(self.backup, {layer.name for layer in client.layers})
                        # 选中标记是编辑器状态，恢复副本须保留全部图元及其原有属性。
                        self.assertEqual([dict(item, selected=False) for item in client.features[self.backup]],
                                         [dict(item, selected=False) for item in before])

    def test_confirmed_writeback_releases_backup_in_both_modes(self) -> None:
        for action in self.actions:
            for mode in self.modes:
                with self.subTest(action=action, mode=mode):
                    client = CopperGenesisFake()
                    client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                    attempted, failure, _, errors = self._run(client, action, mode)
                    self.assertEqual((attempted, failure, errors), (True, "", []))
                    self.assertIn(self.backup, [p["layer"] for c, p in client.commands if c == "delete_layer"])
                    self.assertFalse(any(layer.name.startswith("xytd_") for layer in client.layers))

    def test_existing_backup_on_second_layer_blocks_entire_batch(self) -> None:
        for action in self.actions:
            with self.subTest(action=action):
                client = CopperGenesisFake()
                client._ensure_layer("XYTD_CU_BAK_GBL")
                client.features["XYTD_CU_BAK_GBL"].append({"tag": "old"})
                before = copy.deepcopy(client.features)
                attempted, failure, _, _ = self._run(client, action, MODE_WHOLE, ("gtl", "gbl"))
                self.assertFalse(attempted)
                self.assertIn("已存在", failure)
                self.assertEqual(client.features, before)
                self.assertFalse(any(c in ("sel_copy_other", "copy_layer", "delete_layer")
                                     for c, _ in client.commands))

    def test_missing_or_wrong_backup_blocks_original_write_even_with_success_status(self) -> None:
        for action in self.actions:
            for mode in self.modes:
                for create_corrupt in (False, True):
                    with self.subTest(action=action, mode=mode, create_corrupt=create_corrupt):
                        client = CopperGenesisFake()
                        client.features["gtl"][0]["selected"] = mode == MODE_PARTIAL
                        before = copy.deepcopy(client.features["gtl"])

                        def corrupt_backup(params):
                            if params["dest_layer"] == self.backup:
                                if create_corrupt:
                                    client._ensure_layer(self.backup)
                                    client.features[self.backup] = copy.deepcopy(before)
                                    client.features[self.backup][3]["symbol"] = "r999"
                                return "0", ""

                        client.fail_on["copy_layer"] = corrupt_backup
                        attempted, failure, _, _ = self._run(client, action, mode)
                        self.assertFalse(attempted)
                        self.assertTrue(failure)
                        self.assertTrue(any(c == "copy_layer" and p["dest_layer"] == self.backup
                                            for c, p in client.commands))
                        self.assertEqual(
                            [dict(item, selected=False) for item in client.features["gtl"]],
                            [dict(item, selected=False) for item in before],
                        )

    def test_first_layer_cleanup_error_stops_before_next_layer(self) -> None:
        for action in self.actions:
            for command in ("clear_layers", "delete_layer"):
                with self.subTest(action=action, command=command):
                    client = CopperGenesisFake()
                    before = copy.deepcopy(client.features)
                    client.fail_on[command] = lambda _: ("1", "cleanup failed")
                    attempted, failure, _, errors = self._run(client, action, MODE_WHOLE, ("gtl", "gbl"))
                    self.assertTrue(failure or errors)
                    self.assertEqual(client.features["gbl"], before["gbl"])
                    self.assertFalse(any(c == "work_layer" and p["name"] == "gbl" for c, p in client.commands))
                    if command == "clear_layers":
                        self.assertFalse(attempted)
                        self.assertEqual(client.features["gtl"], before["gtl"])
                    else:
                        self.assertTrue(attempted)
                        self.assertNotEqual(client.features["gtl"], before["gtl"])


if __name__ == "__main__":
    unittest.main()
