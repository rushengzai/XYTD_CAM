"""单体图共用排版与生产入口回归。"""

import unittest
from unittest.mock import patch

from test_makedwg import FakeGenesis, bounds
from xytd_cam.core import makedwg_layout as layout
from xytd_cam.core.makedwg_rules import default_rules, resolve_units
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.ui.contracts import LayerMeta, MakeDwgRequest


class MakeDwgLayoutTests(unittest.TestCase):
    def test_only_automatic_label_height_is_scaled(self):
        layers = {"gtl": LayerMeta("gtl")}
        units = resolve_units(layers.values(), default_rules())
        self.assertEqual(layout.AUTO_LABEL_HEIGHT_SCALE, 1.5)
        for manual, ratio, expected in ((0, None, 3.9), (2, None, 2), (2, 0.99, 2)):
            with self.subTest(manual=manual, ratio=ratio):
                request = MakeDwgRequest("JobX", "edit", ("gtl",), label_height_mm=manual)
                _, labels = layout.drawing_plan(units, layers, {"gtl": (100, 40)}, request, 2,
                                                col_gap_mm=0, row_gap_mm=0, max_cols=1, a4_ratio=ratio)
                self.assertAlmostEqual(labels[0].height, expected)

    def test_preview_and_generation_each_classify_once_and_move_to_same_offsets(self):
        cam = FakeGenesis()
        names = ("steel", "l4", "gbl", "gtl", "l3", "l2", "gbs", "gts", "tape")
        cam.set_layers(names)
        # 预览读取各源层，生成再读取变换后的临时单元。
        cam.cells = [bounds(100, 40)] * (2 * len(names))
        service = MakeDwgService(cam, "JobX", "edit", 42)
        req = MakeDwgRequest("JobX", "edit", names, False, col_gap_mm=10, row_gap_mm=20, max_cols=4)
        with patch.object(layout, "classify_makedwg_layer", wraps=layout.classify_makedwg_layer) as classify:
            preview = service.preview_layout(req)
            self.assertTrue(preview.ok, preview.message)
            self.assertCountEqual([call.args[0].name for call in classify.call_args_list], names)
            classify.reset_mock()
            result = service.run(req)
            self.assertTrue(result.ok, result.message)
            self.assertCountEqual([call.args[0].name for call in classify.call_args_list], names)

        # 五层线路折行，尾部的 gbl 与两层阻焊能同行，辅料组完整换行。
        expected = [
            ("gtl", 0, 0), ("l2", 110, 0), ("l3", 220, 0), ("l4", 330, 0),
            ("gbl", 0, 60), ("gts", 110, 60), ("gbs", 220, 60),
            ("steel", 0, 120), ("tape", 110, 120),
        ]
        self.assertEqual([(cell.name, cell.x, cell.y) for cell in preview.cells], expected)
        self.assertEqual(result.processed_layers, tuple(name for name, _, _ in expected))
        self.assertEqual([(move["dx"], move["dy"]) for move in cam.params("sel_move_other")],
                         [(x, -y) for _, x, y in expected])

    def test_variable_size_layout_aligns_columns_and_preserves_group_titles(self):
        layers = [LayerMeta(name) for name in ("steel", "gbl", "gtl", "ct", "tape")]
        sizes = {"gtl": (100, 20), "gbl": (90, 30), "ct": (40, 40),
                 "steel": (120, 10), "tape": (100, 60)}
        preview = layout.build_layout_preview(layers, sizes, col_gap_mm=10, max_cols=3)
        self.assertEqual((preview.columns, preview.rows, preview.width, preview.height), (3, 2, 280, 125))
        self.assertEqual([(c.name, c.x, c.y, c.group) for c in preview.cells], [
            ("gtl", 0, 0, "线路层"), ("gbl", 130, 0, "线路层"), ("ct", 240, 0, "阻焊（覆盖膜）"),
            ("steel", 0, 65, "其他 / 辅料"), ("tape", 130, 65, "其他 / 辅料"),
        ])

    def test_empty_selection_and_equal_rank_keep_all_matrix_entries(self):
        self.assertEqual(layout.build_layout_preview([], {}).cells, ())
        self.assertEqual(layout.build_adaptive_layout_plan([], 100, 40), ())
        layers = [LayerMeta("tape", context="board"), LayerMeta("top"),
                  LayerMeta("gtl"), LayerMeta("tape", context="misc")]
        self.assertEqual(layout.sort_layers_for_makedwg(layers), (layers[1], layers[2], layers[0], layers[3]))

    def test_invalid_sizes_are_rejected_before_scoring(self):
        layers = [LayerMeta("gtl")]
        with patch.object(layout, "_best_plan") as score:
            for sizes in ({}, {"gtl": (1, None)}, {"gtl": (1, float("nan"))}, {"gtl": (0, 1)},
                          {"gtl": (-1, 2)}, {"gtl": (float("inf"), 10)}):
                with self.subTest(sizes=sizes), self.assertRaisesRegex(ValueError, "gtl.*尺寸"):
                    layout.build_layout_preview(layers, sizes)
            score.assert_not_called()

    def test_smt_groups_merge_and_preview_left_half_frame(self):
        layers = [
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("GW-GBO", "misc", "silk_screen", "none"),
            LayerMeta("gw-gtp", "misc", "solder_paste", "top"),
            LayerMeta("GW-GTO", "misc", "silk_screen", "none"),
            LayerMeta("gw-gbp", "misc", "solder_paste", "none"),
        ]
        filtered = layout.filter_smt_layers(layers)
        self.assertEqual([m.name for m in filtered], ["gw-gtp", "GW-GTO", "gw-gbp", "GW-GBO"])
        self.assertEqual(
            layout.smt_cell_groups([m.name for m in filtered]),
            (("gw-gtp", ("gw-gtp", "GW-GTO")), ("gw-gbp", ("gw-gbp", "GW-GBO"))),
        )
        sizes = {"gw-gtp": (100, 40), "GW-GTO": (120, 35), "gw-gbp": (90, 50), "GW-GBO": (95, 45)}
        preview = layout.build_layout_preview(filtered, sizes, add_frame=True, variant="smt")
        self.assertEqual(len(preview.cells), 2)
        self.assertEqual([(c.name, c.width, c.height, c.mirrored, c.group) for c in preview.cells], [
            ("gw-gtp + GW-GTO", 120.0, 40.0, False, "顶层贴片"),
            ("gw-gbp + GW-GBO", 95.0, 50.0, True, "底层贴片"),
        ])
        self.assertTrue(preview.frame_applied)
