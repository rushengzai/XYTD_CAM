"""单体图 DXF 自适应标注样式（XYTD_DIM）与贴片图隔离测试。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.drawing_fake import FakeGenesis
from tests.frame_fixture import _pairs, _section, _table, genesis_dxf
from xytd_cam.modules.makedwg.frame_geometry import A4_FRAME_HEIGHT, A4_FRAME_WIDTH, compute_dim_scale, compute_frame_placement
from xytd_cam.modules.makedwg.layout import DEFAULT_FRAME_CONFIG, inject_native_dxf_frame, inspect_makedwg_dxf
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.contracts import MakeDwgExportRequest
from tests.temp_paths import temp_dir


class MakeDwgDimStyleTests(unittest.TestCase):
    def test_compute_dim_scale_adapts_small_large_and_unframed_drawings(self):
        small_bounds = (-0.5, -45.8, 94.4, 9.6)
        small_place = compute_frame_placement(small_bounds)
        small_scale = compute_dim_scale(small_bounds, small_place)
        outer_w = small_place.outer_bounds[2] - small_place.outer_bounds[0]
        self.assertAlmostEqual(small_scale, round(outer_w / A4_FRAME_WIDTH, 4))
        self.assertLess(small_scale, 0.5)

        large_bounds = (0.0, 0.0, 600.0, 320.0)
        large_place = compute_frame_placement(large_bounds)
        large_scale = compute_dim_scale(large_bounds, large_place)
        self.assertAlmostEqual(large_scale, round((large_place.outer_bounds[2] - large_place.outer_bounds[0]) / A4_FRAME_WIDTH, 4))
        self.assertGreater(large_scale, 2.0)

        self.assertEqual(compute_dim_scale((0.0, 0.0, 95.0, 55.0)), round(95.0 / A4_FRAME_WIDTH, 4))
        self.assertEqual(compute_dim_scale((0.0, 0.0, 50.0, 120.0)), round(120.0 / A4_FRAME_HEIGHT, 4))
        self.assertEqual(compute_dim_scale((10.0, 10.0, 10.0, 10.0)), 0.01)

        for bad in ((float("nan"), 0.0, 1.0, 1.0), (5.0, 0.0, 1.0, 1.0)):
            with self.assertRaises(ValueError):
                compute_dim_scale(bad)

    def test_inject_dimstyle_writes_ac1015_table_record_and_header_vars(self):
        with temp_dir() as scratch:
            path = Path(scratch) / "dwg.dxf"
            path.write_bytes(genesis_dxf(seed="200"))
            placement = compute_frame_placement((-0.5, -45.8, 94.4, 9.6))
            dim_scale = compute_dim_scale((-0.5, -45.8, 94.4, 9.6), placement)

            inject_native_dxf_frame(path, job="2S43790A0", config=DEFAULT_FRAME_CONFIG,
                                    placement=placement, dim_scale=dim_scale)
            raw = path.read_bytes()
            index = inspect_makedwg_dxf(raw)
            self.assertTrue(index.eof)

            pairs = _pairs(raw)
            header = _section(pairs, "HEADER")
            header_map = {header[i][1]: header[i + 1] for i in range(len(header) - 1) if header[i][0] == 9}
            self.assertEqual(header_map["$DIMSTYLE"], (2, "XYTD_DIM"))
            self.assertEqual(header_map["$DIMSCALE"], (40, str(dim_scale)))
            self.assertEqual(header_map["$DIMTXT"], (40, "2.5"))
            self.assertEqual(header_map["$DIMASZ"], (40, "2.5"))
            self.assertEqual(header_map["$DIMDEC"], (70, "2"))
            self.assertEqual(header_map["$DIMADEC"], (70, "2"))
            self.assertEqual(header_map["$DIMZIN"], (70, "0"))
            self.assertEqual(header_map["$DIMDSEP"], (70, "46"))
            self.assertEqual(header_map["$DIMTAD"], (70, "1"))

            dim_table = _table(pairs, "DIMSTYLE")
            self.assertIn((70, "2"), dim_table[0])
            xytd_dim = [rec for rec in dim_table[1:] if (2, "XYTD_DIM") in rec]
            self.assertEqual(len(xytd_dim), 1)
            rec = dict(xytd_dim[0])
            self.assertIn(105, rec)
            self.assertNotIn(5, rec)
            self.assertGreaterEqual(int(rec[105], 16), 0x200)
            self.assertEqual(rec[40], str(dim_scale))
            self.assertEqual(rec[41], "2.5")
            self.assertEqual(rec[140], "2.5")
            self.assertEqual(rec[271], "2")
            self.assertEqual(rec[179], "2")
            self.assertEqual(rec[78], "0")
            self.assertEqual(rec[278], "46")

    def test_unframed_dimstyle_does_not_add_frame_layers_or_text_style(self):
        with temp_dir() as scratch:
            path = Path(scratch) / "unframed.dxf"
            path.write_bytes(genesis_dxf(seed="200"))
            inject_native_dxf_frame(path, job="JobX", config=None, placement=None, dim_scale=0.3316)
            raw = path.read_bytes()
            self.assertTrue(inspect_makedwg_dxf(raw).eof)
            pairs = _pairs(raw)
            self.assertEqual(len(_table(pairs, "DIMSTYLE")) - 1, 2)
            self.assertEqual(len(_table(pairs, "LAYER")) - 1, 1)
            self.assertEqual(len(_table(pairs, "STYLE")) - 1, 1)

    def test_missing_dimstyle_table_and_invalid_dim_scale_fail_safely(self):
        with temp_dir() as scratch:
            path = Path(scratch) / "bad.dxf"
            original = genesis_dxf().replace(b"\r\nDIMSTYLE\r\n", b"\r\nOTHER\r\n")
            path.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "DIMSTYLE"):
                inject_native_dxf_frame(path, job="JobX", config=None, placement=None, dim_scale=0.5)
            self.assertEqual(path.read_bytes(), original)

            path.write_bytes(genesis_dxf())
            for bad in (0, -1.0, float("nan"), True):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "标注比例"):
                    inject_native_dxf_frame(path, job="JobX", config=None, placement=None, dim_scale=bad)

    def test_smt_export_does_not_inject_dwg_dimstyle(self):
        cam = FakeGenesis()
        layers = ("edit-smt-silk", "edit-smt-paste")
        cam.special_layers.update(layers)
        cam.export_names = ("edit-smt-silk.dxf",)
        original = genesis_dxf(layers=layers)
        cam.export_data = {"edit-smt-silk.dxf": original}
        service = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        with temp_dir() as scratch, patch.dict(os.environ, TEMP=scratch):
            unframed = service.export_dwg(MakeDwgExportRequest(
                "JobX", "edit", layers[0], scratch, auto_sort=False, add_frame=False,
                frame_variant="smt", output_layers=layers,
            ))
            self.assertTrue(unframed.ok, unframed.message)
            self.assertEqual(Path(unframed.exported_file).read_bytes(), original)

            framed = service.export_dwg(MakeDwgExportRequest(
                "JobX", "edit", layers[0], scratch, auto_sort=False, add_frame=True,
                frame_variant="smt", output_layers=layers,
            ))
            self.assertTrue(framed.ok, framed.message)
            self.assertNotIn(b"XYTD_DIM", Path(framed.exported_file).read_bytes())
            self.assertNotIn(b"$DIMSTYLE", Path(framed.exported_file).read_bytes())
