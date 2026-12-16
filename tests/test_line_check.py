from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .fakes import ChecklistFake
else:
    from fakes import ChecklistFake
from xytd_cam.modules import line_check as lc
from xytd_cam.modules.line_geometry import build_layer
from xytd_cam.modules.line_spacing import analyze_spacing
from xytd_cam.modules.line_check import (
    CHECKLIST,
    ERF,
    LineCheckService,
    build_params,
    line_layers,
    min_width_from_features,
    min_width_place,
    parse_features,
    parse_category_catalog,
    place_from_snapshot,
    result_categories,
    size_from_snapshot,
    symbol_size_mil,
)
from xytd_cam.ui.contracts import (
    LayerMeta, LineCheckLocateRequest, LineCheckPlace, LineCheckRequest,
)

_SIGNAL = "signal"


class FakeGenesis(ChecklistFake):
    """只实现在线宽线距检查用到的协议面：矩阵、Step 列表、检查表与报告导出。"""

    def __init__(self, report_dir: Path) -> None:
        self.units = "inch"
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = [
            LayerMeta("GTL", "board", _SIGNAL, "top"),
            LayerMeta("GBL", "board", _SIGNAL, "bottom"),
            LayerMeta("L2", "board", _SIGNAL, "inner"),
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("GKO", "board", "document", "none"),
            LayerMeta("drl", "board", "drill", "none"),
        ]
        self.report_dir = report_dir
        self.report_text = ""
        self.layer_features = {}
        # 结果窗口分类：内部名 → (屏幕名, 测量总数, 第一处 size 的 micron 值)
        # 取真实跑出来的口径：pnl 的 c2c 有 1998 处、l2l 与 p2p 是 0 处
        self.categories = {
            "p2p": ("Pad to pad", 0, ""),
            "p2c": ("Pad to circuit", 5, "120.00"),
            "c2c": ("Circuit to circuit", 1998, "149.89"),
            "l2l": ("Line to Line", 0, ""),
            "c2l": ("Circuit to Line", 3, "95.00"),
            "self_spacing": ("Same Net Spacing", 80, "136.43"),
            "conductor_width": ("Conductor width", 11684, "69.95"),
            "sliver": ("Slivers", 5978, "10.00"),
        }
        self.drop_width_category = False
        self.expanded_categories = None
        self.expanded_cupd_status = "0"
        self.selected_key = ""
        self.goto_index = 0
        # 模拟「空分类残留」：设为非空时，快照会返回这个分类（而不是目标分类）
        self.snapshot_override = ""
        self.run_status = "0"
        self.run_answer = ""
        self.result_show_status = "0"
        self.temp_layers = ()
        self.commands = []
        self.deleted = []

    # --- 读取面 ---
    def do_info(self, args, units="mm"):
        return {}

    def do_info_text(self, args, units="mm"):
        self.commands.append(("do_info_text", {"args": args, "units": units}))
        layer = args.split()[3].rsplit("/", 1)[-1]
        if layer not in self.layer_features:
            raise RuntimeError("实时图元查询不可用")
        return self.layer_features[layer]

    def vof(self):
        self.commands.append(("VOF", {}))

    def von(self):
        self.commands.append(("VON", {}))

    # --- 写入面 ---
    def reply(self, command, params):
        if command == "chklist_cupd" and "(pp_spacing=508)" in params["params"]:
            if self.expanded_cupd_status != "0":
                return self.expanded_cupd_status, "Floating parameter out of range"
            if self.expanded_categories is not None:
                self.categories = self.expanded_categories
        if command == "chklist_res_show":
            return self.result_show_status, ""
        if command == "chklist_res_exp":
            (self.report_dir / str(params["fname"])).write_text(self.report_text, encoding="utf-8")
            return "0", ""
        if command == "chklist_report_cat":
            lines = [".checklist valor_analysis_signal", ".action Signal Layer Checks"]
            for key, (screen, total, _) in self.categories.items():
                if self.drop_width_category and key == "conductor_width":
                    continue
                lines.append(f".category '{key}' '{screen}' {total} 0 0 0 0 0")
            Path(str(params["out_file"])).write_text("\n".join(lines), encoding="utf-8")
            return "0", ""
        if command == "chklist_res_sel_category":
            screen = str(params["category"])
            self.selected_key = next(
                (key for key, (name, _, _) in self.categories.items() if name == screen), "")
            return "0", ""
        if command == "chklist_res_goto_measure":
            self.goto_index = int(params["ind"])
            return "0", ""
        if command == "chklist_res_snapshot":
            # Genesis 会把 dir_path 当目录建出来，文件在目录里同名
            stem = Path(str(params["dir_path"]))
            key = self.snapshot_override or self.selected_key
            size = self.categories.get(key, ("", 0, ""))[2]
            stem.mkdir(parents=True, exist_ok=True)
            (stem / f"{stem.name}.txt").write_text(
                f"valor_analysis_signal 1 valor_analysis_signal {key} gtl 3.1466 199.1445 "
                f"{size} R 200",
                encoding="utf-8",
            )
            return "0", ""
        return "0", ""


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


class FeaturesPathTests(unittest.TestCase):
    """现场 `GENESIS_EDIR` 指向程序目录（e105），数据根是它的上一级。"""

    def _job_tree(self, root: Path) -> Path:
        layers = root / "fw/jobs/2p43217a0/steps/edit/layers"
        layers.mkdir(parents=True)
        return layers

    def test_resolves_data_root_when_edir_points_to_program_dir(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            root = Path(scratch).resolve()
            layers = self._job_tree(root)
            (layers / "gtl").mkdir()
            (layers / "gtl/features").write_text("$0 r2.754\n", encoding="utf-8")
            program = root / "e105"
            program.mkdir()
            with patch.dict(os.environ, {"GENESIS_EDIR": str(program), "GENESIS_DIR": ""}):
                self.assertEqual(lc.layer_features_path("2P43217A0", "edit", "gtl"),
                                 layers / "gtl/features")

    def test_prefixed_layer_dir_falls_back_to_newest(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            layers = self._job_tree(Path(scratch).resolve())
            old, new = layers / "1.gtl", layers / "2.gtl"
            for folder in (old, new):
                folder.mkdir()
                (folder / "features").write_text("$0 r2.36\n", encoding="utf-8")
            os.utime(old / "features", (1_600_000_000, 1_600_000_000))
            with patch.dict(os.environ, {"GENESIS_EDIR": str(layers.parents[4]), "GENESIS_DIR": ""}):
                self.assertEqual(lc.layer_features_path("2P43217A0", "edit", "gtl"),
                                 new / "features", "同名多份时取最新修改的")


class PlaceTests(unittest.TestCase):
    def test_disk_minimum_with_late_symbol_table_and_invalid_first_point(self):
        text = ("L bad 0 1 1 0 P 0\nL 1 1 3 1 1 P 0\nL 5 5 7 5 0 P 0\n"
                "$0 r2\n$1 r2\nP 1 2 0 P 0")
        result = lc._scan_disk(text, locate=True)
        self.assertEqual(result[:2], (4, 3))
        self.assertEqual(result[2:], ("0.051", "r2", 2, "50.8000", "25.4000", "50.8000"))

    """「位置查看栏」用的坐标口径：快照 mm、features inch×25.4。"""

    _SNAPSHOT = ("valor_analysis_signal 1 valor_analysis_signal c2c gtl "
                 "7.54981 16.3389425 45 R 200")

    def test_place_from_snapshot_reads_layer_and_mm_coordinates(self):
        place = place_from_snapshot(self._SNAPSHOT, "Circuit to circuit")
        self.assertEqual(place,
                         LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389"))
        self.assertTrue(place.ready)
        self.assertEqual(place.text, "gtl  (7.5498, 16.3389) mm")

    def test_place_from_snapshot_defaults_category_to_internal_name(self):
        self.assertEqual(place_from_snapshot(self._SNAPSHOT).category, "c2c")

    def test_place_from_snapshot_handles_empty_text(self):
        self.assertFalse(place_from_snapshot("").ready)
        self.assertEqual(LineCheckPlace().text, "未取到位置")

    def test_min_width_place_converts_inch_features_to_mm(self):
        text = "\n".join([
            "$0 r2.754", "$1 r4.334",
            "L 0.35496004 0.64307008 0.35996004 0.64307008 0 P 0",
            "L 0.1 0.2 0.3 0.4 1 P 1",
        ])
        size, name, count, x, y, span = min_width_place(text)
        self.assertEqual((size, name, count), ("0.070", "r2.754", 1))
        self.assertEqual((x, y, span), ("9.0795", "16.3340", "0.1270"))

    def test_min_width_place_keeps_invalid_disk_geometry_empty(self):
        self.assertEqual(min_width_place("$0 r2.754\nL 0 0 bad 1 0 P 0"),
                         ("0.070", "r2.754", 1, "", "", ""))

    def test_live_line_uses_midpoint_and_length(self):
        data = lc._parse_live_features("#L 1 2 4 6 r2.754 P 0")
        self.assertEqual((data.x_mm, data.y_mm, data.span_mm), ("63.5000", "101.6000", "127.0000"))

    def test_arc_is_not_a_line_even_when_thinner(self):
        data = lc._parse_live_features("#A 1 0 0 1 0 0 r1 P 0 N")
        self.assertEqual((data.total_features, data.line_count, data.min_mm_text), (1, 0, ""))
        data = lc._parse_live_features("#A 1 2 3 4 r1 P 0 N\n#L 1 0 r2.754 P 0")
        self.assertEqual((data.min_symbol, data.x_mm, data.y_mm), ("r2.754", "25.4000", "0.0000"))
        disk = "$0 r1\n$1 r2\nA 1 2 3 4 5 6 0 P 0 N\nL 0 0 1 1 1 P 0"
        self.assertEqual(min_width_from_features(disk), ("0.051", "r2", 1))


class SeamTests(unittest.TestCase):
    pads = "#P 0.75 0.2 rect100x20 P 0\n#P 0.8 0.20004 r20 P 0"
    point = LineCheckPlace("Pad to pad", "gtl", "20.3200", "4.8265")

    def test_round_end_and_real_gap(self):
        def gaps(text):
            board = build_layer("gtl", text)
            items, errors = analyze_spacing({"gtl": board}, ("gtl",), {}, [])
            self.assertFalse(errors)
            return [f.value for f in items if f.kind == "spacing"]
        self.assertEqual(gaps(self.pads), [])
        self.assertAlmostEqual(min(gaps(self.pads.replace("0.8 ", "0.81004 "))), 0.001016, places=5)


class LocateTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis(Path("."))
        self.service = LineCheckService(self.genesis)
        self.place = LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", 4,
                                    job="JobX", step="EDIT", size_mm="0.064", span_mm="0.064")

    def test_locate_spacing_uses_native_marker_then_zooms_and_restores_units(self):
        with patch.object(self.genesis, "get_active_context") as active_context:
            result = self.service.locate(LineCheckLocateRequest("spacing", self.place, index=0))
        active_context.assert_not_called()
        self.assertTrue(result.ok, result.message)
        names = [name for name, _ in self.genesis.commands]
        self.assertEqual(names, ["open_step", "get_units", "units", "affected_layer", "clear_layers",
                                 "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat", "VON",
                                 "VOF", "chklist_res_show", "chklist_res_sel_category", "chklist_res_goto_measure",
                                 "VON", "zoom_area", "units"])
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["open_step"], {"job": "JobX", "step": "EDIT"})
        self.assertEqual(commands["display_layer"], {"name": "gtl", "display": "yes", "number": "1"})
        self.assertEqual(commands["work_layer"], {"name": "gtl"})
        self.assertEqual(commands["chklist_res_sel_category"]["category"], "Circuit to circuit")
        self.assertEqual(commands["chklist_res_goto_measure"]["ind"], "4")
        self.assertEqual(commands["zoom_area"], {"x1": "6.0498", "y1": "14.8389",
                                                "x2": "9.0498", "y2": "17.8389"})
        self.assertEqual(self.genesis.units, "inch", "定位结束恢复原单位")
        self.assertIn("EDIT / gtl 用 DFM 原生箭标高亮最小线距", result.message)
        self.assertIn("3.0 × 3.0 mm", result.message)

    def test_locate_spacing_falls_back_to_rectangle_when_result_is_gone(self):
        self.genesis.result_show_status = "58001"
        place = LineCheckPlace("Circuit to circuit", "gtl", "10", "20", size_mm="0.200")
        result = self.service.locate(LineCheckLocateRequest("spacing", place, job="JobY", step="pnl"))
        self.assertTrue(result.ok, result.message)
        expected = [
            ("VOF", {}),
            ("chklist_res_show", {"chklist": CHECKLIST, "nact": "1", "x": 0, "y": 0, "w": 0, "h": 0}),
            ("affected_layer", {"mode": "single", "name": "gtl", "affected": "yes"}),
            ("filter_reset", {"filter_name": "popup"}),
            ("filter_area_strt", {}),
            ("filter_area_xy", {"x": "9.5000", "y": "19.5000"}),
            ("filter_area_xy", {"x": "10.5000", "y": "20.5000"}),
            ("filter_area_end", {"layer": "", "filter_name": "popup", "operation": "select",
                                 "area_type": "rectangle", "inside_area": "no", "intersect_area": "yes"}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("VON", {}),
            ("zoom_area", {"x1": "6.0000", "y1": "16.0000", "x2": "14.0000", "y2": "24.0000"}),
        ]
        self.assertEqual(self.genesis.commands[0], ("open_step", {"job": "JobY", "step": "pnl"}))
        self.assertEqual(self.genesis.commands[-12:-1], expected)
        self.assertIn("pnl / gtl 选中最小线距附近图元作局部高亮", result.message)
        self.assertIn("8.0 × 8.0 mm", result.message)

    def test_locate_width_highlights_dcode_and_zooms_for_thin_and_wide_lines(self):
        for size, length, symbol, half_span, tolerance, view in (
            ("0.070", "1", "r2.754", 1.5, "0.0500", "3.0"),
            ("2.530", "10", "r99.611", 10.12, "1.5180", "20.2"),
        ):
            with self.subTest(size=size):
                self.genesis.commands.clear()
                place = LineCheckPlace(symbol, "gbl", "10", "20", job="Original", step="orig",
                                       size_mm=size, span_mm=length)
                request = LineCheckLocateRequest("width", place, job="JobX", step="edit")
                result = self.service.locate(request)
                self.assertTrue(result.ok, result.message)
                names = [name for name, _ in self.genesis.commands]
                self.assertEqual(names, ["open_step", "get_units", "units", "affected_layer", "clear_layers",
                                         "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat",
                                         "VON", "affected_layer", "VOF", "filter_reset", "filter_set",
                                         "filter_highlight", "filter_reset", "sel_single_feat", "VON",
                                         "affected_layer", "zoom_area", "units"])
                commands = dict(self.genesis.commands)
                self.assertEqual(commands["open_step"], {"job": "JobX", "step": "edit"})
                self.assertEqual(commands["display_layer"], {"name": "gbl", "display": "yes", "number": "1"})
                self.assertEqual(commands["filter_set"], {"filter_name": "popup", "update_popup": "no",
                                                          "active": "yes", "feat_types": "line",
                                                          "include_syms": symbol})
                self.assertEqual(commands["filter_highlight"], {"layer": "gbl", "filter_name": "popup"})
                self.assertEqual(commands["sel_single_feat"], {"operation": "select", "x": "10.0000",
                                                               "y": "20.0000", "tol": tolerance, "cyclic": "no"})
                self.assertEqual(commands["affected_layer"], {"mode": "all", "affected": "no"})
                self.assertEqual(commands["zoom_area"], {"x1": f"{10 - half_span:.4f}", "y1": f"{20 - half_span:.4f}",
                                                        "x2": f"{10 + half_span:.4f}", "y2": f"{20 + half_span:.4f}"})
                self.assertIn(f"edit / gbl 高亮最小线宽（{symbol}）", result.message)
                self.assertIn(f"{view} × {view} mm", result.message)

    def test_locate_legacy_width_uses_active_context_and_minimum_view(self):
        place = LineCheckPlace("Conductor width", "gbl", "10", "20")
        result = self.service.locate(LineCheckLocateRequest("width", place))
        self.assertTrue(result.ok, result.message)
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["open_step"], {"job": "JobX", "step": "edit"})
        self.assertNotIn("filter_highlight", commands)
        self.assertIn("选中最小线宽图元", result.message)
        self.assertIn("3.0 × 3.0 mm", result.message)

    def test_locate_width_resets_affected_layers_and_zooms_when_selection_misses(self):
        original = self.genesis.com

        def miss_selection(command, **params):
            response = original(command, **params)
            return ("58001", "") if command == "sel_single_feat" else response

        place = LineCheckPlace("Conductor width", "gbl", "10", "20", size_mm="0.070")
        with patch.object(self.genesis, "com", side_effect=miss_selection):
            result = self.service.locate(LineCheckLocateRequest("width", place))
        self.assertTrue(result.ok, result.message)
        self.assertIn("定位到最小线宽位置", result.message)
        self.assertEqual(self.genesis.commands[-5:-1], [
            ("sel_single_feat", {"operation": "select", "x": "10.0000", "y": "20.0000",
                                 "tol": "0.0500", "cyclic": "no"}),
            ("VON", {}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("zoom_area", {"x1": "8.5000", "y1": "18.5000", "x2": "11.5000", "y2": "21.5000"}),
        ])

    def test_view_scales_with_feature_span_and_caps_at_maximum(self):
        self.assertEqual(lc.width_locate_half_span(0.070, 10.0), 8.0)
        self.assertEqual(lc.width_locate_half_span(2.530, 100.0), 15.0)
        self.assertEqual(lc.spacing_locate_half_span(0.508), 8.0)

    def test_locate_rejects_invalid_and_nonfinite_coordinates(self):
        for x in ("bad", "nan", "inf"):
            with self.subTest(x=x):
                place = LineCheckPlace("r2.754", "gbl", x, "20")
                result = self.service.locate(LineCheckLocateRequest("width", place))
                self.assertFalse(result.ok)
                self.assertIn("坐标无效", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_locate_without_place_does_not_touch_genesis(self):
        result = self.service.locate(LineCheckLocateRequest("spacing"))
        self.assertFalse(result.ok)
        self.assertIn("没有可用", result.message)
        self.assertNotIn("zoom_area", [name for name, _ in self.genesis.commands])

    def test_locate_rejects_unknown_kind(self):
        result = self.service.locate(LineCheckLocateRequest("other", self.place))
        self.assertFalse(result.ok)
        self.assertNotIn("zoom_area", [name for name, _ in self.genesis.commands])

    def test_locate_reports_genesis_failure_instead_of_raising(self):
        original = self.genesis.com

        def boom(command, **params):
            if command == "zoom_area":
                self.genesis.commands.append((command, params))
                return "58001", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.locate(LineCheckLocateRequest("width", self.place))
        self.assertFalse(result.ok)
        self.assertIn("定位失败", result.message)

    def test_close_results_rebinds_step_and_clears_markers_under_vof(self):
        self.assertIsNone(self.service.close_results("JobX", "EDIT"))
        self.assertEqual(self.genesis.commands, [
            ("open_step", {"job": "JobX", "step": "EDIT"}),
            ("VOF", {}),
            ("chklist_res_close", {"chklist": CHECKLIST, "nact": "1", "mode": "close"}),
            ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
            ("clear_highlight", {}),
            ("sel_clear_feat", {}),
            ("VON", {}),
        ])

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
    def test_mixed_symbols_and_short_records(self):
        from fakes import FakeGenesisClient
        client = FakeGenesisClient(info={
            "FEAT_HIST": {"gFEAT_HISTtotal": "3", "gFEAT_HISTline": "2", "gFEAT_HISTarc": "1"},
            "SYMS_HIST": {"gSYMS_HISTsymbol": ["custom", "r2.0", "r2"],
                          "gSYMS_HISTline": ["1", "1", "0"], "gSYMS_HISTarc": ["0", "0", "1"]},
        })
        summary = lc._histogram(client, "j/s/l")
        self.assertEqual(summary.min_symbol, "r2.0")
        for record in ("#L 1 2 r2.0 P 0", "#A 1 2 3 4 r2 P 0 N\n#L 0 0 1 1 r2.0 P 0"):
            with self.subTest(record=record), patch.object(lc, "_parse_live_features", side_effect=AssertionError):
                self.assertTrue(lc._locate_histogram_minimum(record, summary).x_mm)
        client.info["SYMS_HIST"]["gSYMS_HISTsymbol"] = ["custom"] * 3
        with self.assertRaises(ValueError):
            lc._histogram(client, "j/s/l")

    def test_only_minimum_layer_needs_geometry(self):
        class Client:
            def do_info(self, args, units):
                if args.endswith("FEAT_HIST"):
                    return {"gFEAT_HISTtotal": "1", "gFEAT_HISTline": "1", "gFEAT_HISTarc": "0"}
                return {"gSYMS_HISTsymbol": ["r2" if "gtl" in args else "r4"],
                        "gSYMS_HISTline": ["1"], "gSYMS_HISTarc": ["0"]}

        service = lc.LineCheckService(Client())
        with patch.object(service, "_query_layer_features", return_value="#L 0 0 1 1 r2 P 0") as query:
            data = service._measure_layers("j", "s", ("gbl", "gtl"))
        query.assert_called_once_with("j", "s", "gtl")
        self.assertEqual(data["gtl"].min_symbol, "r2")
        self.assertTrue(data["gtl"].x_mm)

    def test_missing_histogram_symbol_recomputes_from_feature_records(self):
        summary = lc._LayerFeatures(1, 1, "0.051", "r2", 1, "", "")
        data = lc._locate_histogram_minimum("#L 0 0 1 1 r3 P 0", summary)
        self.assertEqual((data.min_symbol, data.min_count), ("r3", 1))

    def test_malformed_histogram_falls_back_to_live_geometry(self):
        with patch.object(lc, "_histogram", side_effect=ValueError):
            service = lc.LineCheckService(None)
            with patch.object(service, "_query_layer_features", return_value="#L 0 1 2 3 r4 P 0"):
                self.assertEqual(service._measure_layers("j", "s", ("gtl",))["gtl"].min_symbol, "r4")


_FEATURES_SAMPLE = """#
#Feature symbol names
#
$0 r2.36
$1 r3.94
$2 rect11.81x27.56
$3 i274x.rotatedrectd15.d15

#
#Layer features
#
L 0.35496004 0.64307008 0.35996004 0.64307008 0 P 0
L 0.3317 0.63886004 0.33725 0.63331004 1 P 1
A 0.35907008 0.64292008 0.31954006 0.6004 0.36660226 0.59628248 2 P 2 N
P 0.1 0.2 3 P 3
"""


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

    def test_parse_features_reads_symbol_table_and_line_usage(self):
        symbols, used, lines = parse_features(_FEATURES_SAMPLE)
        self.assertEqual(symbols[0], "r2.36")
        self.assertEqual(symbols[2], "rect11.81x27.56")
        self.assertEqual(used, {0: 1, 1: 1, 2: 1}, "只统计线段与圆弧，pad 不计入")
        self.assertEqual(lines, {0: 1, 1: 1}, "线段单独计数，圆弧不算线段")

    def test_width_count_matches_lines_list_not_arcs(self):
        """条数按线段报（对齐特征直方图 Lines List），圆弧同符号时不计入。"""
        text = "\n".join([
            "$0 r2.754",
            "L 0 0 1 1 0 P 0", "L 0 0 2 2 0 P 0",
            "A 0 0 1 1 0.5 0.5 0 P 0 N",
        ])
        self.assertEqual(min_width_from_features(text), ("0.070", "r2.754", 2))

    def test_parse_features_uses_symbol_column_not_trailing_dcode(self):
        """行尾是孔径 D 码编号，符号索引在第 6 列；取错会算出别的线宽。"""
        text = "\n".join([
            "$0 r2.754", "$1 r4.334", "$10 rect12.204x45.669",
            "L 0.1 0.2 0.3 0.4 1 P 10",
        ])
        symbols, used, lines = parse_features(text)
        self.assertEqual(used, {1: 1})
        self.assertEqual(symbols[1], "r4.334")

    def test_min_width_takes_smallest_dcode(self):
        # 2.36 mil -> 0.060 mm
        self.assertEqual(min_width_from_features(_FEATURES_SAMPLE), ("0.060", "r2.36", 1))

    def test_min_width_empty_when_no_recognizable_symbol(self):
        text = "$0 i274x.rotatedrectd15.d15\nL 0 0 1 1 0 P 0\n"
        self.assertEqual(min_width_from_features(text), ("", "", 0))


class LineCheckServiceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.report_dir = Path(scratch.name).resolve()
        self.genesis = FakeGenesis(self.report_dir)
        self.patch_probe = patch.object(lc, "PROBE_DIR", self.report_dir)
        self.patch_probe.start()
        self.addCleanup(self.patch_probe.stop)
        path_patch = patch.object(lc, "layer_features_path", return_value=None)
        path_patch.start()
        self.addCleanup(path_patch.stop)
        self.service = LineCheckService(self.genesis)
        self.request = LineCheckRequest("JobX", "edit", ("GTL", "GBL"))

    def _names(self):
        return [name for name, _ in self.genesis.commands]

    def _features_file(self, text: str) -> Path:
        path = self.report_dir / f"feat_{len(list(self.report_dir.glob('feat_*.features')))}.features"
        path.write_text(text, encoding="utf-8")
        return path

    def _clear_spacing_and_width_counts(self):
        for key, screen in (*lc.SPACING_CATEGORY_KEYS, lc.WIDTH_CATEGORY_KEY):
            self.genesis.categories[key] = (screen, 0, "")

    def test_load_context_lists_only_copper_layers(self):
        context = self.service.load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.layers, ("GTL", "GBL", "L2"))

    def test_load_context_reports_live_empty_layers_in_matrix_order(self):
        self.genesis.layer_features = {"GTL": "", "GBL": "# #L 0 0 1 1 r10 P\n", "L2": "#P 1 2 r100 P"}
        context = self.service.load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual(context.empty_layers, ("GTL", "GBL"))

        del self.genesis.layer_features["GBL"]
        with patch.object(lc, "layer_features_path") as features_path:
            context = self.service.load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual(context.empty_layers, ())
        features_path.assert_not_called()

    def test_probe_dir_uses_genesis_root_and_honors_override(self):
        share_tmp = self.report_dir / "share" / "tmp"
        root_tmp = self.report_dir / "tmp"
        root_tmp.mkdir()
        with patch.dict(os.environ, {"GENESIS_DIR": str(self.report_dir), "GENESIS_EDIR": ""}):
            self.assertEqual(lc._resolve_probe_dir(), self.report_dir)
            with patch.object(lc, "PROBE_DIR", lc._DEFAULT_PROBE_DIR):
                self.assertEqual(lc._resolve_probe_dir(), root_tmp)
                share_tmp.mkdir(parents=True)
                self.assertEqual(lc._resolve_probe_dir(), share_tmp)
                with patch.object(lc, "genesis_roots", return_value=()):
                    self.assertEqual(lc._resolve_probe_dir(), lc._DEFAULT_PROBE_DIR)

    def test_run_cleans_only_its_own_category_and_snapshot_files(self):
        other_cat = self.report_dir / "xytd_cat_other.txt"
        other_snap = self.report_dir / "xytd_snap_other_1"
        other_cat.touch()
        other_snap.mkdir()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("chklist_report_cat", self._names())
        self.assertIn("chklist_res_snapshot", self._names())
        self.assertEqual(set(self.report_dir.iterdir()), {other_cat, other_snap})

    def test_run_uses_requested_job_and_listed_step_instead_of_active_editor(self):
        self.genesis.steps = ("ORIG", "EDIT", "PNL")
        self.assertEqual(self.service.load_context().step, "EDIT")
        self.assertEqual(self.service.load_context(step="pnl").step, "PNL")
        self.genesis.layer_features = {"GTL": "#L 0 0 0.1 0 r2.754 P 0", "GBL": "", "L2": ""}
        self.genesis.commands.clear()
        with patch.object(self.genesis, "get_active_context", return_value=("OtherJob", "pnl")) as active_context:
            result = self.service.run(self.request)
        active_context.assert_not_called()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.step, "EDIT")
        self.assertEqual(self.genesis.commands[0], ("do_info_text", {
            "args": "-t layer -e JobX/EDIT/GTL -d FEATURES", "units": "inch",
        }))
        self.assertEqual(self.genesis.commands[2], ("open_step", {"job": "JobX", "step": "EDIT"}))
        self.assertLess(self._names().index("open_step"), self._names().index("chklist_single"))
        self.assertTrue(all(i.place.step == "EDIT" and i.place.job == "JobX" for i in result.findings))
        self.assertFalse(result.width_place.ready, "孤立线段不纳入线宽")

    def test_run_only_fills_the_missing_context_field(self):
        for job, step, expected in (("JobY", "", ("JobY", "edit")), ("", "pnl", ("JobX", "pnl"))):
            with self.subTest(job=job, step=step):
                self.genesis.commands.clear()
                result = self.service.run(LineCheckRequest(job, step, ("GTL",)))
                self.assertTrue(result.ok, result.message)
                self.assertIn(("open_step", {"job": expected[0], "step": expected[1]}), self.genesis.commands)

    def test_load_context_reports_missing_copper_layers(self):
        self.genesis.layers = [LayerMeta("f01", "board", "drill", "none")]
        context = self.service.load_context()
        self.assertFalse(context.ready)
        self.assertIn("没有可检查的线路层", context.error_message)

    def test_run_command_order_matches_recording(self):
        self.genesis.report_text = "Spacing 6.0\nWidth 4.0\n"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        names = self._names()
        expected = [
            "do_info_text", "open_step", "chklist_single", "chklist_erf", "chklist_cupd", "chklist_run",
            "chklist_res_show",
            "chklist_report_cat", "chklist_res_sel_category",
            "chklist_res_goto_measure", "chklist_res_snapshot", "chklist_close",
        ]
        positions = [names.index(name) for name in expected]
        self.assertEqual(positions, sorted(positions), "检查表命令必须按录制顺序执行")
        # 结果必须先由 res_show 打开，再读分类
        self.assertLess(names.index("chklist_res_show"), names.index("chklist_report_cat"))

        single = dict(self.genesis.commands[names.index("chklist_single")][1])
        self.assertEqual((single["action"], single["show"]), (CHECKLIST, "no"))
        erf = dict(self.genesis.commands[names.index("chklist_erf")][1])
        self.assertEqual((erf["chklist"], erf["nact"], erf["erf"]), (CHECKLIST, "1", ERF))
        run = dict(self.genesis.commands[names.index("chklist_run")][1])
        self.assertEqual(run["area"], "profile")
        cat = dict(self.genesis.commands[names.index("chklist_report_cat")][1])
        self.assertIn("out_file", cat)

    def test_run_sends_selected_layers_only(self):
        self.genesis.report_text = "Spacing 6.0\n"
        self.service.run(self.request)
        params = dict(self.genesis.commands[self._names().index("chklist_cupd")][1])["params"]
        self.assertTrue(params.startswith("((pp_layer=GTL;GBL)"), params)
        self.assertNotIn("L2", params.split("(pp_spacing")[0])

    def test_unverified_dfm_minimum_is_not_a_process_result(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.min_spacing, "")
        self.assertEqual(result.spacing_threshold_mm, "0.254")
        self.assertIn("检查不完整", result.states)
        self.assertEqual(self._names().count("chklist_run"), 1)
        self.assertEqual({i.category for i in result.findings}, {"p2c", "c2c", "c2l"})
        self.assertTrue(all(i.kind == "review" for i in result.findings))
        self.assertNotIn("chklist_res_exp", self._names())

    def test_seam_advances_to_next_measure_and_preserves_index(self):
        self.genesis.categories["p2p"] = ("Pad to pad", 3, "1")
        self.genesis.layer_features = {"GTL": SeamTests.pads, "GBL": "", "L2": "", "drl": "", "f01": ""}
        original = self.genesis.com

        def measure(command, **params):
            status = original(command, **params)
            if command == "chklist_res_snapshot" and self.genesis.selected_key == "p2p":
                folder = Path(params["dir_path"])
                pos = "20.32 4.8265 1" if self.genesis.goto_index == 1 else "2 3 50"
                (folder / (folder.name + ".txt")).write_text("a 1 b p2p gtl " + pos)
            return status

        self.genesis.com = measure
        result = self.service.run(self.request)
        self.assertTrue(any(i.category == "p2p" and i.place.index == 2 for i in result.findings))
        self.assertFalse(any(i.kind == "limit" for i in result.findings))
        def fail_next(command, **params):
            if command == "chklist_res_goto_measure" and params["ind"] == "2":
                return "1", ""
            return measure(command, **params)

        self.genesis.com = fail_next
        result = self.service.run(self.request)
        self.assertIn("检查不完整", result.states)
        self.assertIn("第 2 处无法读取", result.message)
        self.genesis.com = measure
        self.genesis.layer_features["GTL"] = SeamTests.pads.replace("0.8 ", "0.81004 ")
        result = self.service.run(self.request)
        self.assertTrue(any(i.kind == "limit" and float(i.place.size_mm) < 0.002 for i in result.findings))

    def test_full_run_inch_input_no_profile_and_native_index(self):
        self.genesis.layers = self.genesis.layers[:1]
        self.genesis.do_info = lambda query, **kw: (
            {"gPROF_LENGTH": "0"} if query.endswith("PROF_LENGTH") else
            {"gROWname": ["GTL"], "gROWpolarity": ["positive"]})
        self._clear_spacing_and_width_counts()
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "50.00")
        self.genesis.layer_features = {"GTL": "\n".join(
            f"#P {x/25.4} {199.1445/25.4} s10 P 0" for x in (3.1466-.152, 3.1466+.152))}
        result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertEqual(result.states, ("检查通过",), result.message)
        self.assertEqual((result.min_spacing, result.min_spacing_count), ("0.050", 1))
        self.assertEqual(result.spacing_place.index, 1)
        self.assertIn("未建立 Profile", result.message)
        self.assertEqual(dict(self.genesis.commands)["chklist_run"]["area"], "global")
        self.assertEqual(self.genesis.units, "inch")

    def test_run_reads_only_spacing_categories_with_measures(self):
        """60+ 个分类里只读间距类，且跳过 0 处的空分类（空分类会读到别的分类数据）。"""
        self.service.run(self.request)
        selected = [dict(params)["category"] for name, params in self.genesis.commands
                    if name == "chklist_res_sel_category"]
        self.assertEqual(selected, ["Pad to circuit", "Circuit to circuit",
                                    "Circuit to Line"])
        self.assertNotIn("Pad to pad", selected, "0 处，跳过")
        self.assertNotIn("Line to Line", selected, "0 处，跳过")
        self.assertNotIn("Same Net Spacing", selected, "同网络不取")
        self.assertNotIn("Slivers", selected, "非间距类，必须过滤")
        gotos = [dict(params)["ind"] for name, params in self.genesis.commands
                 if name == "chklist_res_goto_measure"]
        self.assertEqual(set(gotos), {"1"}, "每个分类都跳到第一处（最严重）")

    def test_run_discards_snapshot_from_stale_category(self):
        """快照里的分类与目标不符时丢弃（空分类会残留上一次选择）。"""
        self.genesis.snapshot_override = "c2c"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([i.category for i in result.findings], ["c2c"])
        self.assertEqual(result.min_spacing, "")
        self.assertIn("检查不完整", result.states)

    def test_run_stops_reading_categories_when_select_fails(self):
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_res_sel_category" and params.get("category") == "Circuit to circuit":
                self.genesis.commands.append((command, params))
                return "58101", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("选择失败", result.message)
        selected = [dict(params)["category"] for name, params in self.genesis.commands
                    if name == "chklist_res_sel_category"]
        self.assertEqual(selected, ["Pad to circuit", "Circuit to circuit"])
        self.assertEqual([i.place.size_mm for i in result.findings], ["0.120000000"])

    def test_run_restores_units_and_hides_results_when_spacing_was_found(self):
        self.genesis.units = "inch"
        self.genesis.report_text = "Spacing 6.0\n"
        self.service.run(self.request)
        self.assertEqual(self.genesis.units, "inch")
        names = self._names()
        self.assertIn("chklist_close", names)
        self.assertIn("chklist_res_close", names, "跑完要关掉结果窗口")
        self.assertLess(names.index("chklist_res_close"), names.index("chklist_close"),
                        "先关结果窗口再关检查表")
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["chklist_res_close"], {"chklist": CHECKLIST, "nact": "1", "mode": "hide"})
        self.assertEqual(commands["chklist_close"], {"mode": "hide", "chklist": CHECKLIST})
        self.assertEqual(names.count("units"), 2, "切 mm 与恢复各一次")

    def test_origin_role_and_manual_step(self):
        service = LineCheckService(self.genesis, origin=True)
        self.genesis.steps = ("NET", "PCS")
        self.assertEqual(service.load_context().step, "NET")
        self.assertEqual(self.service.load_context().step, "PCS")
        self.genesis.steps = ("custom", "PCS")
        self.assertEqual(service.load_context().step, "")
        self.assertFalse(service.load_context().ready)
        self.assertEqual(service.load_context("custom").step, "custom")

    def test_ui_request_rejects_new_job_before_check(self):
        request = LineCheckRequest("jobY", "orig", ("GTL",), check_job=True)
        self.assertFalse(self.service.run(request).ok)
        self.assertNotIn("open_step", self._names())

    def test_preserves_unrelated_layers_added_during_analysis(self):
        self.genesis.temp_layers = ("GTL+++", "operator", "L2+++", "xytd_bk_abcdef01")
        self.assertTrue(self.service.run(self.request).ok)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])

    def test_run_cleans_up_temp_layers_created_by_check(self):
        self.genesis.temp_layers = ("GTL+++",)
        self.genesis.report_text = "Spacing 6.0\n"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])

    def test_run_rejects_layer_outside_copper_layers(self):
        result = self.service.run(LineCheckRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在可检查的线路层", result.message)
        self.assertNotIn("chklist_run", self._names())

    def test_run_requires_at_least_one_layer(self):
        result = self.service.run(LineCheckRequest("JobX", "edit", ()))
        self.assertFalse(result.ok)
        self.assertIn("至少勾选一个", result.message)

    def test_run_closes_checklist_when_check_raises(self):
        def boom(command, **params):
            if command == "chklist_run":
                raise RuntimeError("管道断了")
            self.genesis.commands.append((command, params))
            return "0", ""

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("管道断了", result.message)
        names = [name for name, _ in self.genesis.commands]
        self.assertIn("chklist_close", names, "中途失败也必须关检查表")
        self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")

    def test_run_aborts_on_nonzero_status_and_cleans_up(self):
        self.genesis.run_status = "58001"
        self.genesis.run_answer = "检查表执行失败"
        self.genesis.temp_layers = ("GTL+++",)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("Genesis chklist_run 返回非零状态码 58001：检查表执行失败", result.message)
        names = self._names()
        self.assertNotIn("chklist_res_show", names)
        self.assertNotIn("chklist_report_cat", names)
        self.assertIn("chklist_close", names)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertEqual(self.genesis.units, "inch")

    def test_run_leaves_existing_layers_when_matrix_read_fails(self):
        with patch.object(self.genesis, "list_layers", side_effect=[OSError("无法读取矩阵"), self.genesis.layers]):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("无法读取矩阵", result.message)
        self.assertEqual(self.genesis.deleted, [])
        self.assertNotIn("chklist_run", self._names())

    def test_run_reports_positions_for_both_values(self):
        self.genesis.layer_features = {
            "GTL": "#P 0 0 r5 P 0\n#L 0 0 1 0 r2 P 0\n#P 0.5 0.1 r10 P 0",
            "GBL": "", "L2": "", "f01": "", "drl": "",
        }
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        for p in (result.spacing_place, result.width_place):
            self.assertTrue(p.ready)
            self.assertEqual((p.job, p.step, p.layer, p.index), ("JobX", "edit", "GTL", 0))
        self.assertGreater(float(result.min_spacing), 0.508)
        self.assertEqual(result.min_width, "0.051")

    def test_run_survives_snapshot_failure(self):
        """快照导出失败不能让整个检查失败；已读到的分类值照常保留。"""
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0\n#L 0 0 1 0 r2.36 P 0"}
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_res_snapshot":
                self.genesis.commands.append((command, params))
                return "58001", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("检查不完整", result.states)
        self.assertEqual(result.min_width, "0.060", "快照失败仍保留已验证的走线")
        self.assertEqual(result.min_spacing, "")
        self.assertIn("chklist_close", self._names(), "失败也要关检查表")

    def test_parse_category_catalog_reads_single_quoted_lines(self):
        """实机导出用单引号，且分类有 60+ 个。"""
        text = "\n".join([
            ".checklist valor_analysis_signal",
            ".action Signal Layer Checks",
            ".category 'l2l' 'Line to Line' 3 5 10 0 0",
            ".category 'p2p' 'Pad to pad' 1 2 3 0 0",
        ])
        self.assertEqual(
            parse_category_catalog(text),
            [("l2l", "Line to Line", 18), ("p2p", "Pad to pad", 6)],
        )
        self.assertEqual(parse_category_catalog(""), [])

    def test_result_categories_pick_spacing_and_width_only(self):
        text = "\n".join([
            ".category 'p2p' 'Pad to pad' 0 0 0 0 0",
            ".category 'c2c' 'Circuit to circuit' 1998 1089 108 0 0",
            ".category 'l2l' 'Line to Line' 0 0 0 0 0",
            ".category 'self_spacing' 'Same Net Spacing' 80 5 8 0 0",
            ".category 'conductor_width' 'Conductor width' 11684 1267 6479 39 0",
            ".category 'sliver' 'Slivers' 5978 0 0 0 0",
        ])
        spacing, width = result_categories(text)
        self.assertEqual(spacing, [("c2c", "Circuit to circuit", 3195)], "0 处跳过、同网络不取")
        self.assertEqual(width, ("conductor_width", "Conductor width", 19469))
        self.assertEqual(result_categories(""), ([], ("", "", 0)))

    def test_size_from_snapshot_reads_space_separated_fields(self):
        line = "valor_analysis_signal 1 valor_analysis_signal {} gtl 3.1466 199.1445 {} R 200"
        self.assertEqual(size_from_snapshot(line.format("c2c", "149.89")), ("c2c", "0.150"))
        self.assertEqual(size_from_snapshot(line.format("c2c", "0.1499")), ("c2c", "0.150"), "已是 mm 不再折算")
        self.assertEqual(size_from_snapshot("too few fields"), ("", ""))

    def test_run_reads_unsaved_features_once_per_layer_and_reports_empty_layer(self):
        self.genesis.layers[1] = LayerMeta("gbl", "board", _SIGNAL, "bottom")
        self.genesis.layer_features = {
            "GTL": "#P 0 0 r10 P 0\n#L 0 0 1 0 r2.754 P 0",
            "gbl": "",
            "L2": "#L 0 0 1 1 r125 P 0",
        }
        disk_file = self._features_file("")
        with patch.object(lc, "layer_features_path", return_value=disk_file) as features_path:
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL", "gbl")))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_width, result.min_width_count), ("0.070", 1))
        self.assertEqual(result.width_place.layer, "GTL")
        self.assertEqual((result.empty_layers, result.no_trace_layers), (("gbl",), ()))
        self.assertIn("检查不完整", result.states)
        features_path.assert_not_called()
        self.assertEqual(
            self.genesis.commands[:2],
            [("do_info_text", {"args": f"-t layer -e JobX/edit/{layer} -d FEATURES", "units": "inch"})
             for layer in ("GTL", "gbl")],
        )
        self.assertEqual(self._names().count("do_info_text"), 5, "补读内层及两钻孔层，所选层不重复")
        self.assertTrue({"feat_hist_open", "feat_hist_close"}.isdisjoint(self._names()))

    def test_run_skips_checklist_when_all_selected_layers_are_empty(self):
        self.genesis.layer_features = {"GTL": "", "GBL": "# comment\n", "L2": "#L 0 0 1 1 r100 P"}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.empty_layers, self.request.layers)
        self.assertEqual((result.min_spacing, result.min_width, result.spacing_threshold_mm), ("", "", ""))
        self.assertEqual(result.warning_level, "danger")
        self.assertIn("所选线路层均为空层（GTL、GBL）", result.warning_banner)
        self.assertEqual(self._names(), ["do_info_text"] * 2)

    def test_run_reports_pads_and_surfaces_without_traces(self):
        self.genesis.layer_features = {"GTL": "#P 1 2 r100 P 0", "GBL": "", "L2": "#S P 0\n#T 0 0 std P"}
        self._clear_spacing_and_width_counts()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.empty_layers, result.no_trace_layers), (("GBL",), ("GTL",)))
        self.assertEqual((result.min_spacing, result.min_width), ("", ""))
        self.assertIn("检查不完整", result.states)
        self.assertIn("L2 铜面读取失败", result.message)

    def test_run_retests_zero_spacing_catalog_and_reads_expanded_measurements(self):
        self.genesis.layer_features = {"GTL": "#A 0 0 1 1 0.5 0.5 r100 P 0 N", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        self.genesis.expanded_categories = dict(self.genesis.categories, l2l=("Line to Line", 3, "440"))
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any(i.place.size_mm == "0.440000000" for i in result.findings))
        self.assertEqual((result.min_width, result.min_width_count), ("", 0))
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertIn("默认 0.254 mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测",
                      result.notes)
        params = [args["params"] for name, args in self.genesis.commands if name == "chklist_cupd"]
        self.assertEqual(params, [build_params(self.request.layers, spacing) for spacing in ("254", "508")])
        steps = {"chklist_single", "chklist_erf", "chklist_cupd", "chklist_run",
                 "chklist_res_show", "chklist_report_cat", "chklist_res_sel_category", "VOF", "VON"}
        self.assertEqual([name for name in self._names() if name in steps], [
            "chklist_single", "chklist_erf", "chklist_cupd", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "VOF", "chklist_cupd", "VON", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "chklist_res_sel_category",
        ])
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_run_keeps_first_results_when_genesis_rejects_expanded_spacing(self):
        self.genesis.layer_features = {"GTL": "#P 1 2 r100 P 0", "GBL": "", "L2": ""}
        for key, screen in lc.SPACING_CATEGORY_KEYS:
            self.genesis.categories[key] = (screen, 0, "")
        self.genesis.expanded_cupd_status = "58006"
        self.genesis.run_answer = "首轮检查完成"
        self.genesis.temp_layers = ("GTL+++",)

        result = self.service.run(self.request)

        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.spacing_threshold_mm, result.warning_level), ("0.254", "danger"))
        self.assertEqual((result.min_spacing, result.min_width, result.min_width_count), ("", "", 0))
        self.assertIn("Genesis 回显：首轮检查完成", result.message)
        self.assertIn("检查不完整", result.states)
        self.assertIn("自动放大至 0.508 mm 复测被 Genesis 拒绝（状态码 58006），保留 0.254 mm 阈值结果",
                      result.notes)
        names = self._names()
        expanded = self.genesis.commands.index(("chklist_cupd", {
            "params": build_params(self.request.layers, "508"), "mode": "regular", "nact": "1", "chklist": CHECKLIST,
        }))
        self.assertEqual(names[expanded - 1:expanded + 2], ["VOF", "chklist_cupd", "VON"])
        self.assertEqual(names.count("chklist_run"), 1)
        self.assertEqual(names.count("chklist_report_cat"), 1)
        self.assertLess(expanded, names.index("chklist_res_close"))
        self.assertLess(names.index("chklist_res_close"), names.index("chklist_close"))
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertEqual(self.genesis.units, "inch")
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_run_logs_von_failure_after_expanded_spacing_update(self):
        self.genesis.layer_features = {"GTL": "#L 0 0 1 1 r98.43 P", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        with self.assertLogs(lc.logger, level="WARNING") as logs:
            with patch.object(self.genesis, "von", side_effect=OSError(22, "模拟管道写入失败")) as von:
                result = self.service.run(self.request)

        von.assert_called_once_with()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertIn("恢复 Genesis VON 失败", logs.output[0])

    def test_run_skips_all_zero_categories_after_retest(self):
        self.genesis.layer_features = {"GTL": "#L 0 0 1 1 r98.43 P", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_spacing, result.min_width), ("", ""), "孤立线不统计")
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertEqual(result.empty_layers, ("GBL",))
        self.assertEqual(self._names().count("chklist_run"), 2)
        self.assertTrue({"chklist_res_sel_category", "chklist_res_snapshot"}.isdisjoint(self._names()))
        self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")

    def test_run_width_only_on_selected_layers(self):
        self.genesis.layer_features = {n: f"#P 0 0 r10 P 0\n#L 0 0 1 0 {sym} P 0"
                                       for n, sym in [("GTL", "r2.754"), ("GBL", "r4"), ("L2", "r2.36")]}
        for names, width, layer in [(("GTL", "GBL"), "0.070", "GTL"),
                                    (("GTL", "GBL", "L2"), "0.060", "L2")]:
            result = self.service.run(LineCheckRequest("JobX", "edit", names))
            self.assertEqual((result.min_width, result.width_place.layer), (width, layer))

    def test_no_fallback_to_disk_dcode_or_conductor_width(self):
        with patch.object(lc, "layer_features_path", return_value=self._features_file(_FEATURES_SAMPLE)):
            result = self.service.run(self.request)
        self.assertEqual(result.min_width, "")
        self.assertIn("检查不完整", result.states)
        self.assertNotIn("Conductor width", result.message)

    def test_run_never_uses_conductor_width_without_features(self):
        """无 Line 数据时不能用导体宽度冒充线宽。"""
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_width, result.min_width_count), ("", 0))
        self.assertFalse(result.width_place.ready)

    def test_run_reports_no_width_without_any_source(self):
        self.genesis.drop_width_category = True
        with patch.object(lc, "layer_features_path", return_value=None):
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


if __name__ == "__main__":
    unittest.main()
