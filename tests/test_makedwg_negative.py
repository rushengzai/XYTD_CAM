"""单体图与贴片图临时层负片清除回归测试。"""

from __future__ import annotations

import unittest

from tests.drawing_fake import FakeGenesis, _feature_polarity
from xytd_cam.modules.makedwg.rules import default_rules
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.contracts import MakeDwgRequest


class MakeDwgNegativeFeatureTests(unittest.TestCase):
    def setUp(self):
        self.cam = FakeGenesis()
        self.service = MakeDwgService(self.cam, "JobX", "edit", 42)

    def test_no_negative_features_skips_neg_ref_and_contourize(self):
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(result.ok, result.message)
        self.assertNotIn("42neg", [p["layer"] for p in self.cam.params("create_layer")])
        self.assertFalse(self.cam.params("sel_contourize"))
        self.assertFalse(self.cam.params("sel_ref_feat"))
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_isolated_negative_border_deleted_without_contourize_and_outline_preserved(self):
        self.cam.contents["a"] = [
            "#P 3 4 r100 P 0 0 N",
            "#L 0 0 100 0 r300 N 0 ;.touch=edge",
        ]
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.cam.params("sel_contourize"))
        self.assertIn({"layer": "42neg"}, self.cam.params("delete_layer"))
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})
        output_rows = self.cam.contents["edit-dwg"]
        self.assertEqual(output_rows, ["#P 3 4 r100 P 0 0 N", "#L 0 0 100 0 r10 P 0"])
        self.assertTrue(all(_feature_polarity(row) == "P" for row in output_rows))
        # 源层保持原样未修改。
        self.assertEqual(len(self.cam.contents["a"]), 2)

    def test_touching_negative_flattens_only_touched_positives_and_inverts_ref_copy(self):
        self.cam.contents["a"] = [
            "#L 2 2 8 2 r120 P 0",
            "#L 0 0 10 0 r120 P 0 ;.touch=edge",
            "#L 0 0 100 0 r280 N 0 ;.touch=edge",
        ]
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.params("sel_contourize"), [{
            "accuracy": "6.35", "break_to_islands": "yes",
            "clean_hole_size": "0", "clean_hole_mode": "x_and_y",
        }])
        ref_copies = [p for p in self.cam.params("sel_copy_other") if p["target_layer"] == "42neg"]
        self.assertEqual(len(ref_copies), 1)
        self.assertEqual(ref_copies[0]["invert"], "yes")
        output_rows = self.cam.contents["edit-dwg"]
        self.assertIn("#L 2 2 8 2 r120 P 0", output_rows)
        self.assertIn("#L 0 0 10 0 r50 P 0 ;.contourized=yes", output_rows)
        self.assertIn("#L 0 0 100 0 r10 P 0", output_rows)
        self.assertTrue(all(_feature_polarity(row) == "P" for row in output_rows))
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_residual_negative_after_contourize_is_cleaned_before_outline(self):
        self.cam.keep_negative_after_contourize = True
        self.cam.contents["a"] = [
            "#L 0 0 10 0 r120 P 0 ;.touch=edge",
            "#L 0 0 100 0 r280 N 0 ;.touch=edge",
        ]
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(self.cam.params("sel_contourize")), 1)
        output_rows = self.cam.contents["edit-dwg"]
        self.assertTrue(all(_feature_polarity(row) == "P" for row in output_rows))
        self.assertIn("#L 0 0 100 0 r10 P 0", output_rows)

    def test_unremovable_negative_aborts_and_cleans_neg_ref(self):
        self.cam.sticky_negative = True
        self.cam.contents["a"] = ["#L 0 0 100 0 r300 N 0 ;.touch=edge"]
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertFalse(result.ok)
        self.assertIn("负片清除未确认", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_occupied_neg_ref_name_allocates_independent_prefix(self):
        self.cam.special_layers.add("42neg")
        self.cam.contents["42neg"] = ["#L 0 0 1 0 r10 P 0"]
        self.cam.contents["a"] = ["#P 3 4 r100 P 0 0 N", "#L 0 0 100 0 r300 N 0"]
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertTrue(result.ok, result.message)
        self.assertIn("42neg", self.cam.special_layers)
        created_neg = [p["layer"] for p in self.cam.params("create_layer") if p["layer"].endswith("neg")]
        self.assertEqual(len(created_neg), 1)
        self.assertTrue(created_neg[0].startswith("xytd_"))

    def test_smt_and_mixed_material_units_also_flatten_negatives(self):
        self.cam.matrix = {
            "gROWname": ["gw-gtp", "gw-gto", "b-pi", "b-a"],
            "gROWcontext": ["board"] * 4,
            "gROWlayer_type": ["solder_paste", "silk_screen", "solder_mask", "signal"],
            "gROWside": ["top", "top", "bottom", "bottom"],
        }
        self.cam.contents["gw-gtp"] = ["#P 1 1 r100 P 0 0 N"]
        self.cam.contents["gw-gto"] = ["#L 1 1 5 1 r120 P 0", "#L 0 0 100 0 r280 N 0"]
        self.cam.contents["b-pi"] = ["#P 2 2 r100 P 0 0 N", "#L 0 0 100 0 r280 N 0"]
        self.cam.contents["b-a"] = ["#L 2 2 6 2 r100 P 0", "#L 0 0 100 0 r300 N 0"]

        smt_service = MakeDwgService(self.cam, "JobX", "edit", 42, frame_variant="smt")
        smt_res = smt_service.run(MakeDwgRequest("JobX", "edit", ("gw-gtp", "gw-gto"), False, frame_variant="smt"))
        self.assertTrue(smt_res.ok, smt_res.message)
        self.assertEqual(smt_res.output_layers, ("edit-smt-silk", "edit-smt-paste"))
        for layer_name in smt_res.output_layers:
            self.assertTrue(self.cam.contents[layer_name])
            self.assertTrue(all(_feature_polarity(row) == "P" for row in self.cam.contents[layer_name]))

        dwg_res = self.service.run(MakeDwgRequest("JobX", "edit", ("b-pi", "b-a"), False, rules=default_rules()))
        self.assertTrue(dwg_res.ok, dwg_res.message)
        self.assertTrue(all(_feature_polarity(row) == "P" for row in self.cam.contents["edit-dwg"]))
