from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

import xytd_cam.modules.line_check.service as lc
from xytd_cam.core.rpc_codec import decode_value, encode_value
from xytd_cam.modules.line_check.geometry import build_layer
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.modules.line_check.service import LineCheckService, build_params, line_layers, symbol_size_mil
from xytd_cam.contracts import (
    LayerMeta, LineCheckLocateRequest, LineCheckPlace, LineCheckRequest, LineCheckResult)
from tests.temp_paths import temp_dir

if __package__:
    from .fakes import FakeGenesisClient
    from .line_check_fake import FakeGenesis, SEAM_PADS, _SIGNAL
    from .line_locate_cases import _LineLocateCases
    from .line_measurement_cases import _LineMeasurementCases
    from .line_source_cases import _LineSourceCases
    from .line_viewer_cases import _LineViewerCases
else:
    from fakes import FakeGenesisClient
    from line_check_fake import FakeGenesis, SEAM_PADS, _SIGNAL
    from line_locate_cases import _LineLocateCases
    from line_measurement_cases import _LineMeasurementCases
    from line_source_cases import _LineSourceCases
    from line_viewer_cases import _LineViewerCases


class LineLayerFilterTests(unittest.TestCase):
    def test_keeps_board_signal_layers_in_matrix_order(self):
        layers = (
            LayerMeta("L12", "board", _SIGNAL, "inner"),
            LayerMeta("gbl", "board", _SIGNAL, "bottom"),
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("GKO", "board", "document", "none"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("L2", "board", _SIGNAL, "inner"),
            LayerMeta("GTL", "board", _SIGNAL, "top"),
        )
        self.assertEqual(line_layers(layers), ("L12", "gbl", "L2", "GTL"))

    def test_matrix_type_and_context_take_precedence_over_layer_names(self):
        layers = (LayerMeta("art01-top.art", "board", "signal", "top"),
                  LayerMeta("custom", "board", "mixed", "inner"),
                  LayerMeta("gbl", "misc", "signal", "bottom"),
                  LayerMeta("gtl+++", "board", "signal", "top"),
                  LayerMeta("xytd_df_58ad", "board", "signal", "top"))
        self.assertEqual(line_layers(layers), ("art01-top.art", "custom"))

    def test_non_signal_layer_with_standard_name_is_skipped(self):
        layers = (LayerMeta("GTL", "board", "document", "none"),)
        self.assertEqual(line_layers(layers), ())


class PlaceTests(unittest.TestCase):
    def test_annular_contract_round_trip_and_legacy_defaults(self):
        place = LineCheckPlace("PTH (Comp) Annular ring", "gtl", "1", "2", 3, "job", "edit", "0.030000000")
        pth2c = LineCheckPlace("PTH to Copper", "gtl", "4", "5", 1, "job", "edit", "0.195100000")
        report = LineCheckResult(
            True, "edit", min_annular="0.030", min_annular_count=2, annular_place=place,
            min_pth2c="0.195", pth2c_place=pth2c,
        )
        self.assertEqual(tuple(report.__dataclass_fields__)[-6:],
                         ("min_annular", "min_annular_count", "annular_place", "min_pth2c", "pth2c_place", "spacing_limit_mm"))
        payload = encode_value(report)
        self.assertEqual(decode_value(payload), report)
        for name in ("min_annular", "min_annular_count", "annular_place", "min_pth2c", "pth2c_place"):
            del payload["fields"][name]
        legacy = decode_value(payload)
        self.assertEqual((legacy.min_annular, legacy.min_annular_count, legacy.annular_place,
                          legacy.min_pth2c, legacy.pth2c_place),
                         ("", 0, LineCheckPlace(), "", LineCheckPlace()))

    def test_place_text_and_readiness(self):
        place = LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389")
        self.assertTrue(place.ready)
        self.assertEqual(place.text, "gtl  (7.5498, 16.3389) mm")
        self.assertFalse(LineCheckPlace().ready)
        self.assertEqual(LineCheckPlace().text, "未取到位置")


class SeamTests(unittest.TestCase):
    pads = SEAM_PADS
    point = LineCheckPlace("Pad to pad", "gtl", "20.3200", "4.8265")

    def test_round_end_and_real_gap(self):
        def gaps(text):
            board = build_layer("gtl", text)
            items, errors = analyze_spacing({"gtl": board}, ("gtl",), {}, [])
            self.assertFalse(errors)
            return [f.value for f in items if f.kind == "spacing"]
        self.assertEqual(gaps(self.pads), [])
        self.assertAlmostEqual(min(gaps(self.pads.replace("0.8 ", "0.81004 "))), 0.001016, places=5)


class LocateTests(_LineLocateCases, unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.report_dir = Path(scratch.name).resolve()
        probe = patch.object(lc, "PROBE_DIR", self.report_dir)
        probe.start()
        self.addCleanup(probe.stop)
        self.genesis = FakeGenesis(self.report_dir)
        self.service = LineCheckService(self.genesis)
        self.place = LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", 4,
                                    job="JobX", step="EDIT", size_mm="0.064", span_mm="0.064")

    def test_close_results_continues_after_communication_and_status_errors(self):
        original = self.genesis.com

        def send(command, **params):
            original(command, **params)
            if command == "chklist_res_close":
                raise OSError("管道中断")
            return "58001", ""

        with patch.object(self.genesis, "com", side_effect=send), self.assertLogs(lc.logger, "DEBUG") as logs:
            self.assertIsNone(self.service.close_results())
        self.assertIn("通信失败", logs.output[0])
        self.assertIn("状态码 58001", logs.output[1])
        self.assertEqual([name for name, _ in self.genesis.commands],
                         ["VOF", "chklist_res_close", "chklist_close", "clear_highlight", "sel_clear_feat", "VON"])

    def test_close_results_attempts_von_even_if_vof_fails(self):
        with patch.object(self.genesis, "vof", side_effect=OSError), self.assertLogs(lc.logger, "WARNING"):
            self.assertIsNone(self.service.close_results())
        self.assertEqual(self.genesis.commands, [("VON", {})])


class ParamsTests(unittest.TestCase):
    def test_params_use_semicolon_layer_list_and_double_outer_parens(self):
        params = build_params(("GTL", "GBL", "L2"))
        self.assertTrue(params.startswith("((pp_layer=GTL;GBL;L2)"), params)
        self.assertTrue(params.endswith("))"), params)
        self.assertIn("(pp_spacing=254)", params)
        self.assertIn("(pp_tests=Spacing;Drill;Rout;Size;Sliver;Stubs;Center;SMD;"
                      "Bottleneck;Pad Connection Check)", params)
        self.assertEqual(params.count("pp_layer="), 1)


class HistogramTests(unittest.TestCase):
    def test_mixed_symbols_and_unrecognized_symbols(self):
        client = FakeGenesisClient(info={
            "FEAT_HIST": {"gFEAT_HISTtotal": "3", "gFEAT_HISTline": "2", "gFEAT_HISTarc": "1"},
            "SYMS_HIST": {"gSYMS_HISTsymbol": ["custom", "r2.0", "r2"],
                          "gSYMS_HISTline": ["1", "1", "0"], "gSYMS_HISTarc": ["0", "0", "1"]},
        })
        summary = lc._histogram(client, "j/s/l")
        self.assertEqual(summary.min_symbol, "r2.0")
        self.assertEqual((summary.min_mm_text, summary.min_count), ("0.051", 1))
        client.info["SYMS_HIST"]["gSYMS_HISTsymbol"] = ["custom"] * 3
        with self.assertRaises(ValueError):
            lc._histogram(client, "j/s/l")

    def test_malformed_histogram_falls_back_to_live_geometry(self):
        with patch.object(lc, "_histogram", side_effect=ValueError):
            service = lc.LineCheckService(None)
            with patch.object(service, "_query_layer_features", return_value="#L 0 1 2 3 r4 P 0"):
                self.assertFalse(service._empty_layer("j", "s", "gtl"))


class SymbolTests(unittest.TestCase):
    def test_circle_square_and_rect_sizes(self):
        self.assertEqual(symbol_size_mil("r2.36"), 2.36)
        self.assertEqual(symbol_size_mil("s3.94"), 3.94)
        self.assertEqual(symbol_size_mil("rect11.81x27.56"), 11.81, "矩形取短边")
        self.assertEqual(symbol_size_mil("oval4x8"), 4.0)

    def test_vendor_symbol_without_size_is_ignored(self):
        self.assertIsNone(symbol_size_mil("i274x.rotatedrectd15.d15"))
        self.assertIsNone(symbol_size_mil(""))
        self.assertIsNone(symbol_size_mil("construct+1_inc_0.394"), "construct 不是线宽符号")

class LineCheckServiceTests(_LineSourceCases, _LineViewerCases, _LineMeasurementCases, unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.report_dir = Path(scratch.name).resolve()
        self.genesis = FakeGenesis(self.report_dir)
        self.patch_probe = patch.object(lc, "PROBE_DIR", self.report_dir)
        self.patch_probe.start()
        self.addCleanup(self.patch_probe.stop)
        self.service = LineCheckService(self.genesis)
        self.request = LineCheckRequest("JobX", "edit", ("GTL", "GBL"))

    def _names(self):
        return [name for name, _ in self.genesis.commands]

    def _disk_feature_reads(self, text, layer="gtl"):
        path = self.report_dir / f"fw/jobs/jobx/steps/edit/layers/{layer}/features"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.enterContext(patch.object(lc, "genesis_roots", return_value=(self.report_dir,)))
        read = Path.read_text
        reads = []

        def track_read(file, *args, **kwargs):
            if file.name == "features":
                reads.append(file)
            return read(file, *args, **kwargs)

        self.enterContext(patch.object(Path, "read_text", track_read))
        return reads

    def _clear_spacing_and_width_counts(self):
        for key, screen in (*lc.SPACING_CATEGORY_KEYS, lc.WIDTH_CATEGORY_KEY):
            self.genesis.categories[key] = (screen, 0, "")

    def test_custom_pad_does_not_pass_with_conflicting_native_snapshot(self):
        data = {"GTL": "#P 0 0 bigpad P 0 ;.net_name=A\n#P .8015706 .0024592 bigpad P 0 ;.net_name=B",
                "bigpad": "### Symbol - bigpad features data ###\n#P 0 0 r800 P 0"}
        reply = self.genesis.reply

        def snapshot(command, params):
            if command == "chklist_res_snapshot":
                stem = Path(params["dir_path"])
                stem.mkdir()
                (stem / f"{stem.name}.txt").write_text(
                    f"valor_analysis_signal 1 valor_analysis_signal p2p gtl 10.1800422 .0000616 {native} R 200")
                return "0", ""
            return reply(command, params)

        self.genesis.reply = snapshot
        for native in ("39.989", "40.085"):
            for result in self._scan_both_steps(data, native_um=native):
                gap, = result.findings
                self.assertEqual((gap.kind, gap.category, gap.place.layer), ("review", "p2p", "GTL"))
                self.assertIn("原生 0.0399890" if native == "39.989" else "临界值", gap.note)

    def test_invalid_spacing_limits(self):
        for limit in (0, -.04, float("nan"), float("inf"), 10.1, True, "bad"):
            with self.subTest(limit=limit):
                result = self.service.run(lc.replace(self.request, spacing_limit_mm=limit))
                self.assertFalse(result.ok)
                self.assertEqual(result.message, "线距门禁须为大于 0 且不超过 10 mm 的有效数值。")
        self.assertNotIn("chklist_single", self._names())

    def test_custom_spacing_search_ceiling_and_retest(self):
        self.genesis.layer_features = {"GTL": "#L 0 0 1 1 r98.43 P", "GBL": "", "L2": ""}
        for limit, expected in ((.300, ["300", "508"]), (.8, ["508"]), (10, ["508"])):
            with self.subTest(limit=limit):
                self.genesis.commands.clear()
                self._clear_spacing_and_width_counts()
                result = self.service.run(lc.replace(self.request, spacing_limit_mm=limit))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.spacing_limit_mm, limit)
                params = [p["params"] for name, p in self.genesis.commands if name == "chklist_cupd"]
                self.assertEqual(params, [build_params(self.request.layers, v) for v in expected])
                self.assertEqual(self._names().count("chklist_run"), len(expected))

    def test_run_never_uses_conductor_width_without_features(self):
        """无 Line 数据时不能用导体宽度冒充线宽。"""
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_width, result.min_width_count), ("", 0))
        self.assertFalse(result.width_place.ready)

    def test_run_reports_no_width_without_any_source(self):
        self.genesis.drop_width_category = True
        result = self.service.run(self.request)
        self.assertEqual(result.min_width, "")
        self.assertIn("实时图元不可用", result.message)

    def test_run_falls_back_to_known_categories_without_catalog(self):
        """分类清单导不出时，用内置分类名继续读，不能整轮作废。"""
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_report_cat":
                return "58001", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        selected = [dict(params)["category"] for name, params in self.genesis.commands
                    if name == "chklist_res_sel_category"]
        self.assertEqual(
            selected,
            [screen for _key, screen in lc.SPACING_CATEGORY_KEYS],
        )
        self.assertTrue(any(f.place.size_mm == "0.095000000" for f in result.findings))
        self.assertIn("检查不完整", result.states)

    def test_pth2c_reads_first_selected_minimum_falls_back_and_locates(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        request = LineCheckRequest("JobX", "edit", ("GTL",))
        baseline = self.service.run(request)
        self.assertEqual((baseline.min_pth2c, baseline.pth2c_place), ("", LineCheckPlace()))

        with self._annular_viewer(
            ["gbl 1 2 180 R", "gtl 3 4 195.1 R", "gtl 5 6 220 R"],
            key="pth2c", screen="PTH to Copper",
        ):
            self.genesis.commands.clear()
            result = self.service.run(request)
            self.assertEqual(result.min_pth2c, "0.195")
            self.assertEqual(result.pth2c_place, LineCheckPlace(
                "PTH to Copper", "GTL", "3.0000000", "4.0000000", 2, "JobX", "edit",
                "0.195100000", "0.0000000"))
            self.assertEqual((result.states, result.warning_level), (baseline.states, baseline.warning_level))
            self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "hide")
            self.assertEqual(self._names().count("chklist_res_snapshot"), 2)
            located = self.service.locate(LineCheckLocateRequest("pth2c", result.pth2c_place))
            self.assertIn("DFM 原生箭标高亮PTH to Copper", located.message)

        with self._annular_viewer(
            ["gtl 7 8 235 Y", "gbl 2 3 150 R"],
            key="pth2c", screen="PTH to Copper",
        ):
            self.genesis.commands.clear()
            result = self.service.run(request)
            self.assertEqual(result.min_pth2c, "0.235")
            self.assertEqual(result.pth2c_place.index, 1)
            located = self.service.locate(LineCheckLocateRequest("pth2c", result.pth2c_place))
            self.assertIn("原生箭标高亮PTH to Copper", located.message)

        with self._annular_viewer(
            ["gbl 1 2 180 R", "gtl 3 4 195.1 R"],
            key="pth2c", screen="PTH to Copper", fail="chklist_res_snapshot",
        ):
            self.genesis.commands.clear()
            result = self.service.run(request)
            self.assertIn("PTH to Copper 读取未完成", result.notes)
            self.assertEqual((result.min_pth2c, result.pth2c_place), ("", LineCheckPlace()))
            self.assertEqual((result.states, result.warning_level), (baseline.states, baseline.warning_level))

    def test_annular_reads_and_locates_with_global_index_offset(self):
        """模拟真实 Genesis 全局 Index 偏移（如起始 Index=737、共 276 处）下的孔环读取与定位。"""
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        request = LineCheckRequest("JobX", "edit", ("GTL",))
        rows = ["gbl 1 2 90.00 R", "gtl 10 20 99.36 R", "gtl 11 21 99.36 R", "gtl 12 22 100.00 R"]
        rows.extend(f"gtl {i} 1 126.17 R" for i in range(200))
        rows.extend(f"gtl {i} 2 206.85 Y" for i in range(72))
        with self._annular_viewer(rows, start_index=737):
            result = self.service.run(request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual((result.min_annular, result.min_annular_count), ("0.099", 2))
            self.assertEqual(result.annular_place, LineCheckPlace(
                "PTH (Comp) Annular ring", "GTL", "10.0000000", "20.0000000", 2, "JobX", "edit",
                "0.099360000", "0.0000000"))
            self.assertEqual(self._names().count("chklist_res_goto_measure"), 1)
            self.assertEqual(self._names().count("chklist_next_meas"), 3)
            self.assertNotIn("最小孔环尺寸读取未完成", result.notes)
            located = self.service.locate(LineCheckLocateRequest("annular", result.annular_place))
            self.assertTrue(located.ok, located.message)
            self.assertIn("DFM 原生箭标高亮最小孔环尺寸", located.message)
            self.assertFalse(list(self.report_dir.iterdir()))

    def test_annular_all_unselected_beyond_limit_reports_incomplete(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        with self._annular_viewer([f"gbl 1 {i} 30 R" for i in range(129)]):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertIn("最小孔环尺寸读取未完成", result.notes)
        self.assertEqual((result.min_annular, result.min_annular_count, result.annular_place),
                         ("", 0, LineCheckPlace()))


if __name__ == "__main__":
    unittest.main()
