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
        self.selection_count = "4"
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
        if command == "get_select_count":
            return "0", self.selection_count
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
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.report_dir = Path(scratch.name).resolve()
        probe = patch.object(lc, "PROBE_DIR", self.report_dir)
        probe.start()
        self.addCleanup(probe.stop)
        self.genesis = FakeGenesis(self.report_dir)
        self.service = LineCheckService(self.genesis)
        self.place = LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", 4,
                                    job="JobX", step="EDIT", size_mm="0.064", span_mm="0.064")

    def _locate_with_snapshot(self, request, row):
        original = self.genesis.reply

        def reply(command, params):
            if command != "chklist_res_snapshot":
                return original(command, params)
            if row is not None:
                stem = Path(params["dir_path"])
                stem.mkdir()
                (stem / f"{stem.name}.txt").write_text(f"{CHECKLIST} 1 {CHECKLIST} {row} R 200", encoding="utf-8")
            return "0", ""

        with patch.object(self.genesis, "reply", side_effect=reply):
            return self.service.locate(request)

    def test_locate_spacing_uses_native_marker_then_zooms_and_restores_units(self):
        with patch.object(self.genesis, "get_active_context") as active_context:
            result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", self.place, index=0),
                                                "c2c GTL 7.54980002 16.33889996 64.01")
        active_context.assert_not_called()
        self.assertTrue(result.ok, result.message)
        names = [name for name, _ in self.genesis.commands]
        self.assertEqual(names, ["open_step", "get_units", "units", "get_units", "affected_layer", "clear_layers",
                                 "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat", "VON",
                                 "VOF", "chklist_res_show", "chklist_report_cat", "chklist_res_set_severity",
                                 "chklist_res_sel_category", "chklist_res_goto_measure",
                                 "chklist_res_snapshot", "VON", "zoom_area", "units", "get_units"])
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["open_step"], {"job": "JobX", "step": "EDIT"})
        self.assertEqual(commands["display_layer"], {"name": "gtl", "display": "yes", "number": "1"})
        self.assertEqual(commands["work_layer"], {"name": "gtl"})
        self.assertEqual(commands["chklist_res_set_severity"],
                         {"chklist": CHECKLIST, "nact": "1", "severity": "3"})
        self.assertEqual(commands["chklist_res_sel_category"]["category"], "Circuit to circuit")
        self.assertEqual(commands["chklist_res_goto_measure"]["ind"], "4")
        self.assertEqual(commands["chklist_res_snapshot"]["mode"], "txt")
        self.assertEqual(list(self.report_dir.iterdir()), [])
        self.assertEqual(commands["zoom_area"], {"x1": "6.0498", "y1": "14.8389",
                                                "x2": "9.0498", "y2": "17.8389"})
        self.assertEqual(self.genesis.units, "inch", "定位结束恢复原单位")
        self.assertIn("EDIT / gtl 用 DFM 原生箭标高亮最小线距", result.message)
        self.assertIn("3.0 × 3.0 mm", result.message)

    def test_locate_spacing_keeps_native_index_when_request_defaults_to_one(self):
        place = lc.replace(self.place, category="c2c")
        result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", place),
                                            "c2c gtl 7.5498 16.3389 64")
        self.assertTrue(result.ok, result.message)
        self.assertIn("DFM 原生箭标", result.message)
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["chklist_res_sel_category"]["category"], "Circuit to circuit")
        self.assertEqual(commands["chklist_res_goto_measure"]["ind"], "4")

    def test_locate_spacing_hides_unverified_marker_before_local_selection(self):
        for row in ("p2p gtl 7.5498 16.3389 64", "c2c gbl 7.5498 16.3389 64",
                    "c2c gtl 7.549871 16.3389 64", "c2c gtl 7.5498 16.3389001 64",
                    "c2c gtl 7.5498 16.3389 64.061", "c2c gtl 7.5498 16.3389 64mm", None):
            with self.subTest(row=row):
                self.genesis.commands.clear()
                result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", self.place, 4), row)
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                self.assertNotIn("原生箭标", result.message)
                names = [name for name, _ in self.genesis.commands]
                hide = names.index("chklist_res_close")
                self.assertEqual(self.genesis.commands[hide][1]["mode"], "hide")
                self.assertLess(names.index("chklist_res_snapshot"), hide)
                selected = names.index("filter_area_end")
                self.assertLess(names.index("clear_highlight", hide), selected)
                work = names.index("work_layer", hide)
                self.assertEqual(self.genesis.commands[work][1], {"name": self.place.layer})
                self.assertLess(work, selected)
                self.assertLess(selected, names.index("zoom_area"))
                self.assertEqual(self.genesis.units, "inch")
                self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_locate_spacing_rejects_marker_across_process_limit_even_within_size_tolerance(self):
        place = lc.replace(self.place, size_mm="0.040")
        result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", place, 4),
                                            "c2c gtl 7.5498 16.3389 39.999")
        self.assertTrue(result.ok, result.message)
        self.assertIn("局部高亮", result.message)

    def test_locate_spacing_never_guesses_missing_size_or_conflicting_index(self):
        for request in (LineCheckLocateRequest("spacing", lc.replace(self.place, size_mm="")),
                        LineCheckLocateRequest("spacing", lc.replace(self.place, index=0)),
                        LineCheckLocateRequest("spacing", self.place, index=3)):
            with self.subTest(request=request):
                self.genesis.commands.clear()
                result = self.service.locate(request)
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                self.assertNotIn("chklist_res_show", dict(self.genesis.commands))

    def test_locate_spacing_cleans_only_its_own_partial_snapshot_on_error(self):
        other = self.report_dir / "xytd_snap_other_locate"
        other.mkdir()
        original = self.genesis.reply

        def fail(command, params):
            answer = original(command, params)
            if command == "chklist_res_snapshot":
                raise OSError("快照导出中断")
            return answer

        with patch.object(self.genesis, "reply", side_effect=fail):
            result = self.service.locate(LineCheckLocateRequest("spacing", self.place, 4))
        self.assertTrue(result.ok, result.message)
        self.assertIn("局部高亮", result.message)
        self.assertIn("chklist_res_snapshot", dict(self.genesis.commands))
        self.assertEqual(list(self.report_dir.iterdir()), [other])
        self.assertEqual(self.genesis.units, "inch")

    def test_locate_spacing_does_not_read_stale_measurement_when_select_or_goto_fails(self):
        original = self.genesis.reply
        for failed in ("chklist_report_cat", "chklist_res_set_severity", "chklist_res_sel_category",
                       "chklist_res_goto_measure"):
            with self.subTest(failed=failed):
                self.genesis.commands.clear()

                def fail(command, params):
                    return ("8002", "") if command == failed else original(command, params)

                with patch.object(self.genesis, "reply", side_effect=fail):
                    result = self.service.locate(LineCheckLocateRequest("spacing", self.place, 4))
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                commands = dict(self.genesis.commands)
                self.assertIn(failed, commands)
                self.assertNotIn("chklist_res_snapshot", commands)
                self.assertEqual(commands["chklist_res_close"]["mode"], "hide")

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
                                 "area_type": "rectangle", "inside_area": "yes", "intersect_area": "yes"}),
            ("get_select_count", {}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("VON", {}),
            ("zoom_area", {"x1": "6.0000", "y1": "16.0000", "x2": "14.0000", "y2": "24.0000"}),
            ("units", {"type": "inch"}), ("get_units", {}),
        ]
        self.assertEqual(self.genesis.commands[0], ("open_step", {"job": "JobY", "step": "pnl"}))
        self.assertEqual(self.genesis.commands[-len(expected):], expected)
        self.assertIn("pnl / gtl 选中最小线距附近图元作局部高亮", result.message)
        self.assertIn("8.0 × 8.0 mm", result.message)

    def test_local_selection_never_reports_highlight_without_selected_features(self):
        place = lc.replace(self.place, index=0)
        for count in ("0", "", "invalid"):
            with self.subTest(count=count):
                self.genesis.commands.clear()
                self.genesis.selection_count = count
                result = self.service.locate(LineCheckLocateRequest("spacing", place))
                self.assertTrue(result.ok, result.message)
                self.assertIn("定位到最小线距位置", result.message)
                self.assertNotIn("局部高亮", result.message)
                commands = dict(self.genesis.commands)
                self.assertEqual(commands["filter_area_end"]["inside_area"], "yes")
                self.assertEqual(commands["filter_area_end"]["intersect_area"], "yes")
                self.assertIn("zoom_area", commands)
                self.assertEqual(self.genesis.units, "inch")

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
                self.assertEqual(names, ["open_step", "get_units", "units", "get_units", "affected_layer", "clear_layers",
                                         "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat",
                                         "VON", "affected_layer", "VOF", "filter_reset", "filter_set",
                                         "filter_highlight", "filter_reset", "sel_single_feat", "VON",
                                         "affected_layer", "zoom_area", "units", "get_units"])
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
        self.assertEqual(self.genesis.commands[-6:], [
            ("sel_single_feat", {"operation": "select", "x": "10.0000", "y": "20.0000",
                                 "tol": "0.0500", "cyclic": "no"}),
            ("VON", {}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("zoom_area", {"x1": "8.5000", "y1": "18.5000", "x2": "11.5000", "y2": "21.5000"}),
            ("units", {"type": "inch"}), ("get_units", {}),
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

    def test_close_results_must_not_reopen_a_job_or_step_that_is_no_longer_active(self):
        for job, step in (("JobY", "edit"), ("JobX", "pnl")):
            with self.subTest(job=job, step=step), patch.object(
                self.genesis, "get_active_context", return_value=(job, step)
            ) as read:
                self.service.close_results("JobX", "edit")
                self.assertEqual(self.genesis.commands, [])
                read.assert_called_once_with(live=True)

    def test_close_results_after_switch_while_binding_does_not_clear_new_page(self):
        with patch.object(self.genesis, "get_active_context", side_effect=[("JobX", "edit"), ("JobX", "pnl")]):
            self.service.close_results("JobX", "edit")
        self.assertEqual(self.genesis.commands, [("open_step", {"job": "JobX", "step": "edit"})])

    def test_close_results_without_location_does_not_clear_markers(self):
        self.service.close_results("JobX", "edit", clear_markers=False)
        names = [name for name, _ in self.genesis.commands]
        self.assertIn("chklist_res_close", names)
        self.assertNotIn("clear_highlight", names)
        self.assertNotIn("sel_clear_feat", names)

    def test_close_results_switch_during_unload_preserves_new_page_selection(self):
        with patch.object(self.genesis, "get_active_context", side_effect=[
            ("JobX", "edit"), ("JobX", "edit"), ("JobX", "set")
        ]):
            self.service.close_results("JobX", "edit")
        names = [name for name, _ in self.genesis.commands]
        self.assertEqual(names, ["open_step", "VOF", "chklist_res_close", "chklist_close", "VON"])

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
            "chklist_report_cat", "chklist_res_set_severity", "chklist_res_sel_category",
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

    def _prepare_gtl_without_profile(self):
        self.genesis.layers = self.genesis.layers[:1]
        self.genesis.do_info = lambda query, **kw: (
            {"gPROF_LENGTH": "0"} if query.endswith("PROF_LENGTH") else
            {"gROWname": ["GTL"], "gROWpolarity": ["positive"]})
        self._clear_spacing_and_width_counts()

    def test_live_symbol_read_once_and_reused_for_critical_spacing(self):
        self._prepare_gtl_without_profile()
        symbol = "construct+31_inc_1.969"
        self.genesis.layer_features = {
            "GTL": (f"#P 0 0 {symbol} P 26 0 N\n"
                    f"#P {(.254 + .04)/25.4:.15f} 0 {symbol} P 26 0 N"),
            symbol: (f"### Symbol - {symbol} features data ###\n"
                     "#S P 0\n#OB -.005 -.003 I\n#OS .005 -.003\n"
                     "#OS .005 .003\n#OS -.005 .003\n#OE"),
        }
        result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertEqual(result.states, ("检查通过",), result.message)
        self.assertEqual((result.min_spacing, result.min_spacing_count), ("0.040", 1))
        gap, = result.findings
        self.assertEqual((gap.kind, gap.category, gap.place.span_mm), ("spacing", "p2p", "0.1524000"))
        self.assertEqual(gap.place.x, "0.1470000")
        queries = [p for cmd, p in self.genesis.commands if cmd == "do_info_text"
                   and p["args"].startswith("-t symbol")]
        self.assertEqual(queries, [{"args": f"-t symbol -e JobX/{symbol} -d FEATURES", "units": "inch"}])
        self.assertEqual(self.genesis.units, "inch")
        self.assertEqual(self._names().count("VOF"), self._names().count("VON"))

    def test_unresolved_custom_pad_cannot_disappear_or_use_a_stale_symbol(self):
        self._prepare_gtl_without_profile()
        for symbol in ("missing", "i274x.freepoly0-d18.d26", "../other", "bad,units=mm"):
            with self.subTest(symbol=symbol):
                self.genesis.commands.clear()
                self.genesis.layer_features = {
                    "GTL": f"#P 0 0 s8 P 0\n#P .01 0 {symbol} N 27 0 N",
                    "i274x.freepoly0-d18.d26": "### Symbol - other features data ###\n#P 0 0 r8 P 0",
                }
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
                self.assertIn("检查不完整", result.states)
                self.assertIn("GTL 铜面读取失败", result.message)
                self.assertFalse(result.findings)
                self.assertEqual(self.genesis.units, "inch")
                self.assertEqual(self._names().count("VOF"), self._names().count("VON"))
                if "/" in symbol or "," in symbol:
                    self.assertEqual(self._names().count("do_info_text"), 1)

    def test_full_run_inch_input_no_profile_and_native_index(self):
        self._prepare_gtl_without_profile()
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

    def test_run_reads_bare_snapshot_sizes_in_microns_even_below_one(self):
        """模拟快照与铜面无法配对，直接核对原生复核项的尺寸和定位。"""
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        for size, expected in (("149.89", "0.149890000"), ("0.1499", "0.000149900")):
            with self.subTest(size=size):
                self.genesis.categories["c2c"] = ("Circuit to circuit", 1, size)
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
                self.assertEqual(result.states, ("待复核",), result.message)
                self.assertEqual(result.min_spacing, "")
                self.assertEqual(len(result.findings), 1)
                item = result.findings[0]
                self.assertEqual((item.kind, item.category, item.source), ("review", "c2c", "Genesis"))
                place = item.place
                self.assertEqual((place.layer, place.index, place.size_mm), ("GTL", 1, expected))
                self.assertEqual((place.x, place.y), ("3.1466000", "199.1445000"))

    def test_run_marks_unrecognized_snapshot_units_incomplete_and_cleans_up(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        for size in ("0.1499mm", "149.89micron", "0.25 mils", "0.25 µm", "0.25 inch", "0.25 nm"):
            with self.subTest(size=size):
                self.genesis.commands.clear()
                self.genesis.categories["c2c"] = ("Circuit to circuit", 1, size)
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
                self.assertEqual(result.states, ("检查不完整",), result.message)
                self.assertIn("Circuit to circuit 第 1 处快照重复或无效", result.message)
                self.assertFalse(result.findings)
                self.assertEqual(result.min_spacing, "")
                self.assertEqual(self.genesis.units, "inch")
                self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")
                self.assertIn("chklist_close", self._names())
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_unconfirmed_metric_units_stop_check_and_location_before_coordinates_are_used(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 s10 P 0\n#P 0 .012 s10 P 0"
        with patch.object(self.genesis, "get_units", return_value="inch"):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
            self.assertIn("检查不完整", result.states)
            self.assertIn("未切换到 mm", result.message)
            self.assertNotIn("chklist_single", self._names())
            self.assertEqual(result.spacing_place.size_mm, "0.050800000")
            located = self.service.locate(LineCheckLocateRequest("spacing", result.spacing_place))
            self.assertFalse(located.ok)
            self.assertNotIn("zoom_area", self._names())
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

    def test_all_severities_are_selected_before_reading_yellow_and_green_measurements(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        catalog = """.category 'p2p' 'Pad to pad' 0 2 24 0 0 0
.category 'p2c' 'Pad to circuit' 0 37 3 0 0 0
.category 'c2c' 'Circuit to circuit' 0 0 0 0 0 0
.category 'l2l' 'Line to Line' 0 0 1 0 0 0
.category 'c2l' 'Circuit to Line' 0 0 0 0 0 0"""
        rows = {"p2p": "25.19501 27.0145 236.38 Y 250", "p2c": "64.6463425 18.123665 200 Y 250",
                "l2l": "63.64126 26.95025 199.52 G 200"}
        original = self.genesis.reply
        show_all = False

        def reply(command, params):
            nonlocal show_all
            status = original(command, params)
            if command == "chklist_report_cat":
                Path(params["out_file"]).write_text(catalog, encoding="utf-8")
            elif command == "chklist_res_set_severity":
                show_all = params == {"chklist": CHECKLIST, "nact": "1", "severity": "0"}
            elif command == "chklist_res_snapshot":
                # 只看红档时选类和跳转仍返回成功，快照却停留在第一类。
                key = self.genesis.selected_key if show_all else "p2p"
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text(
                    f"{CHECKLIST} 1 {CHECKLIST} {key} gtl {rows[key]}", encoding="utf-8")
            return status

        with patch.object(self.genesis, "reply", side_effect=reply), self.assertLogs(lc.logger, "INFO") as logs:
            result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
        self.assertNotIn("检查不完整", result.states)
        self.assertEqual(self._names().count("chklist_res_set_severity"), 1)
        self.assertEqual({f.category: (f.place.index, f.place.layer, f.place.x, f.place.y, f.place.size_mm)
                          for f in result.findings}, {
            "p2p": (1, "GTL", "25.1950100", "27.0145000", "0.236380000"),
            "p2c": (1, "GTL", "64.6463425", "18.1236650", "0.200000000"),
            "l2l": (1, "GTL", "63.6412600", "26.9502500", "0.199520000"),
        })
        stats = logs.records[0].args
        self.assertEqual(stats["dfm_254um"]["severity_counts"]["p2c"], (0, 37, 3, 0, 0, 0))
        self.assertEqual(stats["dfm_254um"]["counts"], {"p2p": 26, "p2c": 40, "c2c": 0, "l2l": 1, "c2l": 0})
        self.assertEqual((stats["goto"], stats["snapshots"], stats["valid_snapshots"]), (3, 3, 3))

    def test_red_bottom_layer_keeps_priority_over_yellow_top_and_next_class_can_switch_back(self):
        self._prepare_gtl_without_profile()
        self.genesis.layers.append(LayerMeta("GBL", "board", _SIGNAL, "bottom"))
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "#P 2 2 r8 P 0"}
        original = self.genesis.reply
        severity = None
        catalog = """.category 'p2p' 'Pad to pad' 0 1 0 0 0 0
.category 'p2c' 'Pad to circuit' 1 2 0 0 0 0
.category 'c2c' 'Circuit to circuit' 0 0 0 0 0 0
.category 'l2l' 'Line to Line' 0 0 1 0 0 0
.category 'c2l' 'Circuit to Line' 0 0 0 0 0 0"""

        def reply(command, params):
            nonlocal severity
            status = original(command, params)
            if command == "chklist_report_cat":
                Path(params["out_file"]).write_text(catalog, encoding="utf-8")
            elif command == "chklist_res_set_severity":
                severity = params["severity"]
            elif command == "chklist_res_snapshot":
                key = self.genesis.selected_key
                row = {"p2p": "gtl 25 27 236.38 Y 250", "l2l": "gtl 63 26 199.52 G 200",
                       "p2c": "gbl 616.105 3.95 170 R 200" if severity == "3" else "gtl 618.75 7.16 240 Y 250"}
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text(f"a 1 b {key} {row[key]}", encoding="utf-8")
            return status

        with patch.object(self.genesis, "reply", side_effect=reply):
            result = self.service.run(self.request)
            p = next(item.place for item in result.findings if item.category == "p2c")
            self.assertEqual((p.layer, p.size_mm, p.index), ("GBL", "0.170000000", 1))
            self.assertEqual([args["severity"] for name, args in self.genesis.commands
                              if name == "chklist_res_set_severity"], ["0", "3", "0"])
            located = self.service.locate(LineCheckLocateRequest("spacing", p))
            self.assertIn("原生箭标", located.message)
            self.assertEqual(severity, "3")
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_failed_severity_switch_preserves_geometry_and_stops_native_reads(self):
        self._prepare_gtl_without_profile()
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "177.8")
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0\n#P 0 .015 r8 P 0"}
        original = self.genesis.reply

        def reply(command, params):
            if command == "chklist_res_set_severity":
                return "8002", ""
            return original(command, params)

        with patch.object(self.genesis, "reply", side_effect=reply):
            result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
        self.assertIn("检查不完整", result.states)
        self.assertIn("严重度切换失败", result.message)
        self.assertEqual(result.spacing_place.size_mm, "0.177800000")
        self.assertNotIn("chklist_res_sel_category", self._names())
        self.assertNotIn("chklist_res_snapshot", self._names())
        self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")
        self.assertEqual(self.genesis.units, "inch")
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_red_prefix_switches_to_all_and_reselects_category_for_next_index(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "30")
        original = self.genesis.reply

        def reply(command, params):
            status = original(command, params)
            if command == "chklist_report_cat":
                path = Path(params["out_file"])
                path.write_text(path.read_text().replace("'Pad to pad' 1 0", "'Pad to pad' 1 1"))
            elif command == "chklist_res_set_severity":
                self.genesis.selected_key = ""
            elif command == "chklist_res_snapshot" and self.genesis.goto_index == 2:
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text(
                    f"a 1 b {self.genesis.selected_key} gtl 3 4 200 Y 250", encoding="utf-8")
            return status

        with patch.object(self.genesis, "reply", side_effect=reply):
            result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
            self.assertEqual([(f.place.index, f.place.size_mm) for f in result.findings],
                             [(1, "0.030000000"), (2, "0.200000000")])
            self.assertEqual([args["severity"] for name, args in self.genesis.commands
                              if name == "chklist_res_set_severity"], ["3", "0"])
            self.assertEqual(self._names().count("chklist_res_sel_category"), 2)
            p = result.findings[1].place
            located = self.service.locate(LineCheckLocateRequest("spacing", p))
            self.assertIn("原生箭标", located.message)
            self.assertEqual(dict(self.genesis.commands)["chklist_res_set_severity"]["severity"], "0")
            self.assertEqual(self.genesis.goto_index, 2)

    def _filtered_viewer(self, rows, *, first=1, next_status="0", all_rows=None, key="p2p"):
        """模拟结果窗口的 Index 有偏移，筛选后仍由箭头逐条移动。"""
        original = self.genesis.reply
        red = [row for row in rows if " R " in row]
        screen = dict(lc.SPACING_CATEGORY_KEYS)[key]
        self.genesis.categories[key] = (screen, len(red), "1")
        visible = rows
        cursor = 0

        def reply(command, params):
            nonlocal visible, cursor
            status = original(command, params)
            if command == "chklist_report_cat":
                path = Path(params["out_file"])
                prefix = f"'{screen}' {len(red)} "
                path.write_text(path.read_text().replace(prefix + "0", prefix + str(len(rows)-len(red))))
            elif command == "chklist_res_set_severity":
                visible = red if params["severity"] == "3" else (all_rows or rows)
            elif command == "chklist_res_sel_category":
                cursor = 0
            elif command == "chklist_res_goto_measure":
                cursor = min(len(visible)-1, max(0, int(params["ind"])-first))
            elif command == "chklist_next_meas":
                self.assertEqual(params, {})
                if next_status != "0":
                    return next_status, ""
                cursor = (cursor + 1) % len(visible)
            elif command == "chklist_res_snapshot":
                self.assertEqual(self.genesis.units, "mm")
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text(
                    f"{CHECKLIST} 1 {CHECKLIST} {key} {visible[cursor]}", encoding="utf-8")
            return status

        return patch.object(self.genesis, "reply", side_effect=reply)

    def test_locate_verifies_offset_and_replays_if_catalog_does_not_predict_index(self):
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "25.4")
        rows = [f"gtl 2.67208 {y} 10.16 R 200" for y in range(1, 130)]
        place = LineCheckPlace("Pad to circuit", "gtl", "2.67208", "128", 128,
                               job="JobX", step="edit", size_mm="0.01016")
        for first, gotos, steps in ((2, ["128", "129"], 0), (8, ["128", "129", "1"], 127)):
            with self.subTest(first=first), self._filtered_viewer(rows, first=first, key="p2c"):
                self.genesis.commands.clear()
                result = self.service.locate(LineCheckLocateRequest("spacing", place, 128))
                self.assertIn("原生箭标", result.message)
                self.assertEqual([p["ind"] for cmd, p in self.genesis.commands
                                  if cmd == "chklist_res_goto_measure"], gotos)
                self.assertEqual(self._names().count("chklist_next_meas"), steps)
                self.assertEqual(self._names().count("chklist_res_snapshot"), len(gotos) + steps)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_locate_invalid_offset_snapshot_clears_arrow_and_uses_local_selection(self):
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "25.4")
        place = LineCheckPlace("Pad to circuit", "gtl", "2.67208", "4.572", 2,
                               job="JobX", step="edit", size_mm="0.01016")
        rows = ["gtl 2.67208 67.564 10.16 R 200", "gtl 2.67208 4.572 10.16mil R 200"]
        with self._filtered_viewer(rows, first=2, key="p2c"):
            result = self.service.locate(LineCheckLocateRequest("spacing", place, 2))
        self.assertIn("局部高亮", result.message)
        self.assertEqual(self._names().count("chklist_res_snapshot"), 2)
        self.assertNotIn("chklist_next_meas", self._names())
        self.assertLess(self._names().index("chklist_res_close"), self._names().index("filter_area_end"))
        self.assertEqual(self.genesis.units, "inch")
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_real_metric_round_pad_rows_match_submicron_gap_and_restore_units(self):
        self._prepare_gtl_without_profile()
        # E105 的 r10 圆焊盘，中心距按英寸回读。同一处快照在 inch 下为 0.02 mil。
        self.genesis.layer_features["GTL"] = "\n".join(
            f"#P {x} {y} r10 P 0 0 N" for y, right in
            (("0.1", "0.11002"), ("0.2", "0.1104"), ("0.3", "0.1112"), ("0.4", "0.119"))
            for x in ("0.1", right))
        rows = ["gtl 2.6672525 2.54 0.51 R 200", "gtl 2.67208 5.08 10.16 R 200",
                "gtl 2.68224 7.62 30.5 R 200", "gtl 2.7813 10.16 228.6 Y 250"]
        for units in ("inch", "mm"):
            with self.subTest(units=units), self._filtered_viewer(rows):
                self.genesis.units = units
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
                self.assertEqual(result.states, ("制程异常",), result.message)
                self.assertEqual([(f.kind, f.place.index, f.place.size_mm) for f in result.findings],
                                 [("limit", 1, "0.000508000"), ("limit", 2, "0.010160000"),
                                  ("limit", 3, "0.030480000"), ("spacing", 4, "0.228600000")])
                self.assertEqual(self.genesis.units, units)
                located = self.service.locate(LineCheckLocateRequest("spacing", result.findings[0].place))
                self.assertIn("原生箭标", located.message)
                self.assertEqual(self.genesis.units, units)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_filtered_indices_preserve_consecutive_limits_and_locate_out_of_order(self):
        self._prepare_gtl_without_profile()
        gaps = (0.508, 10.16, 30.48, 50.8, 76.2)
        self.genesis.layer_features["GTL"] = "\n".join(
            f"#P {x / 25.4:.15f} {y / 25.4:.15f} s10 P 0"
            for y, gap in enumerate(gaps, 1)
            for x in (3 - .127 - gap / 2000, 3 + .127 + gap / 2000))
        rows = [f"gtl 3 {y} {gap:.2f} R 200" for y, gap in enumerate(gaps, 1)]
        with self._filtered_viewer(rows, first=27):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
            self.assertEqual(result.states, ("制程异常",), result.message)
            verified = [f for f in result.findings if f.place.index]
            self.assertEqual([(f.kind, f.place.index, f.place.size_mm) for f in verified],
                             [("limit", 1, "0.000508000"), ("limit", 2, "0.010160000"),
                              ("limit", 3, "0.030480000"), ("spacing", 4, "0.050800000")])
            self.assertEqual(result.spacing_place, verified[3].place)
            for i in (3, 2, 4, 1, 2):
                p = verified[i-1].place
                located = self.service.locate(LineCheckLocateRequest("spacing", p))
                self.assertIn("原生箭标", located.message)
                self.assertEqual(self.genesis.units, "inch")
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_switch_to_all_does_not_skip_yellow_before_red(self):
        self._prepare_gtl_without_profile()
        self.genesis.layers.append(LayerMeta("GBL", "board", _SIGNAL, "bottom"))
        self.genesis.do_info = lambda query, **kw: (
            {"gPROF_LENGTH": "0"} if query.endswith("PROF_LENGTH") else
            {"gROWname": ["GTL", "GBL"], "gROWpolarity": ["positive", "positive"]})
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "#P 2 2 r8 P 0"}
        rows = ["gtl 3 5 225 Y 250", "gbl 3 1 20 R 200", "gbl 3 2 30 R 200"]
        with self._filtered_viewer(rows):
            result = self.service.run(self.request)
            self.assertEqual(result.states, ("待复核",), result.message)
            self.assertEqual([(f.place.index, f.place.layer, f.place.y) for f in result.findings],
                             [(1, "GBL", "1.0000000"), (2, "GBL", "2.0000000"), (3, "GTL", "5.0000000")])
            located = self.service.locate(LineCheckLocateRequest("spacing", result.findings[2].place))
            self.assertIn("原生箭标", located.message)
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_failed_advance_or_true_duplicate_never_skips_to_later_measurement(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = ["gtl 3 1 20 R 200", "gtl 3 1 20 R 200", "gtl 3 2 50 R 200"]
        for status, reason in (("8002", "8002"), ("0", "与第 1 处")):
            with self.subTest(status=status), self._filtered_viewer(rows, first=27, next_status=status):
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
                self.assertIn("检查不完整", result.states)
                self.assertIn(reason, result.message)
                self.assertEqual([f.place.index for f in result.findings], [1])
                self.assertEqual(self.genesis.units, "inch")
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_consecutive_limit_prefix_still_stops_at_128(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = [f"gtl 3 {y} 20 R 200" for y in range(1, 130)]
        with self._filtered_viewer(rows, first=27):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertIn("检查不完整", result.states)
        self.assertIn("128", result.message)
        self.assertEqual([f.place.index for f in result.findings], list(range(1, 129)))
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_changed_red_result_cannot_replace_first_yellow_after_switch(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = ["gtl 3 1 20 R 200", "gtl 3 3 225 Y 250"]
        with self._filtered_viewer(rows, all_rows=["gtl 3 2 30 R 200", rows[1]]):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertIn("检查不完整", result.states)
        self.assertIn("切换档位后红档测量与已读记录不符", result.message)
        self.assertEqual([f.place.index for f in result.findings], [1])
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_run_discards_snapshot_from_stale_category(self):
        """快照里的分类与目标不符时丢弃（空分类会残留上一次选择）。"""
        self.genesis.snapshot_override = "c2c"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([i.category for i in result.findings], ["c2c"])
        self.assertEqual(result.min_spacing, "")
        self.assertIn("检查不完整", result.states)
        self.assertIn("分类不符，期望 p2c，实际 c2c", result.message)

    def test_snapshot_diagnostics_distinguish_field_and_index_without_raw_data(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        self.genesis.categories["p2c"] = ("Pad to circuit", 2, "1")
        original = self.genesis.reply
        def snapshot(command, params):
            status = original(command, params)
            if command == "chklist_res_snapshot":
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text("private 1 b " + row, encoding="utf-8")
            return status

        for row, index, reason in (
                ("p2p gtl 1 2 236.38 Y 250", 1, "分类不符，期望 p2c，实际 p2p"),
                ("p2c gtl 1 2 236.38 Y 250", 1, "严重度不符"),
                ("p2c gbl 1 2 236.38", 1, "图层不在勾选范围"),
                ("p2c gtl x 2 236.38", 1, "坐标格式无效"),
                ("p2c gtl nan 2 236.38", 1, "坐标非有限值"),
                ("p2c gtl 1 2", 1, "字段不足"),
                ("p2c gtl 1 2 -2", 1, "尺寸非有限值或为负数"),
                ("p2c gtl 1 2 .23638 mm", 1, "尺寸单位未确认"),
                ("p2c gtl 1 2 236.38micron", 1, "尺寸格式或单位未确认"),
                ("p2c gtl 1 2 1", 2, "与第 1 处的图层、位置和尺寸重复")):
            with self.subTest(row=row), patch.object(self.genesis, "reply", side_effect=snapshot), \
                    self.assertLogs(lc.logger, "INFO") as logs:
                result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
                self.assertIn("检查不完整", result.states)
                self.assertIn(f"Pad to circuit 第 {index} 处", result.message)
                self.assertIn(reason, result.message)
                self.assertNotIn("private", result.message + str(logs.output))
                self.assertEqual(len(result.findings), index - 1)
                self.assertFalse(list(self.report_dir.iterdir()))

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

    def test_unit_failure_before_dfm_cannot_delete_another_source_layer(self):
        added = LayerMeta("GTL+++", "board", "misc")

        def units():
            if added not in self.genesis.layers:
                self.genesis.layers.append(added)
            return "inch"

        with patch.object(self.genesis, "get_units", side_effect=units):
            self.service.run(self.request)
        self.assertNotIn("chklist_run", self._names())
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(added, self.genesis.layers)
        self.assertNotIn("chklist_close", self._names())
        self.assertNotIn("chklist_res_close", self._names())

    def test_layer_created_during_dfm_setup_is_not_owned(self):
        original = self.genesis.com
        added = LayerMeta("gtl+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_cupd":
                self.genesis.layers.append(added)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            result = self.service.run(self.request)
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(added, self.genesis.layers)
        self.assertNotIn("chklist_run", self._names())
        self.assertIn("gtl+++", result.message)
        self.assertIn("chklist_close", self._names())
        self.assertNotIn("chklist_res_close", self._names())

    def test_layer_added_after_dfm_during_report_is_not_a_dfm_temp(self):
        original = self.genesis.com
        self.genesis.temp_layers = ("GTL+++",)
        added = LayerMeta("GBL+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_report_cat":
                self.genesis.layers.append(added)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            self.service.run(self.request)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertIn(added, self.genesis.layers)

    def test_unconfirmed_post_dfm_matrix_leaves_new_layers_untouched(self):
        read = self.genesis.list_layers
        self.genesis.temp_layers = ("GTL+++",)

        def fail_after_run(job):
            if self._names()[-1:] == ["chklist_run"]:
                raise OSError("矩阵不可读")
            return read(job)

        with patch.object(self.genesis, "list_layers", side_effect=fail_after_run):
            result = self.service.run(self.request)
        self.assertIn("无法核实 DFM 新增临时层", result.message)
        self.assertEqual(self.genesis.deleted, [])

    def test_retest_retains_verified_first_pass_temps_only(self):
        self._clear_spacing_and_width_counts()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": ""}
        self.genesis.temp_layers = ("GTL+++",)
        original = self.genesis.com
        external = LayerMeta("GBL+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_cupd" and "(pp_spacing=508)" in params["params"]:
                self.genesis.layers.append(external)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            result = self.service.run(self.request)
        self.assertIn("GBL+++", result.message)
        self.assertEqual(self._names().count("chklist_run"), 1)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertIn(external, self.genesis.layers)

    def test_retest_does_not_delete_external_replacement_of_retired_first_pass_temp(self):
        self._clear_spacing_and_width_counts()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": ""}
        self.genesis.temp_layers = ("GTL+++",)
        original = self.genesis.com
        replacement = LayerMeta("GTL+++", "board", "signal")

        def send(command, **params):
            if command == "chklist_run" and self._names().count(command) == 1:
                self.genesis.temp_layers = ()
                self.genesis.layers = [layer for layer in self.genesis.layers if layer.name != "GTL+++"]
            if command == "chklist_report_cat" and self._names().count(command) == 1:
                self.genesis.layers.append(replacement)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            self.service.run(self.request)
        self.assertEqual(self._names().count("chklist_run"), 2)
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(replacement, self.genesis.layers)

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
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_run":
                raise RuntimeError("管道断了")
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("管道断了", result.message)
        self.assertEqual(self.genesis.units, "inch")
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

    def test_invalid_severity_counts_are_missing_and_cannot_trigger_retest(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        for invalid in ("N/A", "0 0 0 0 ?", "0 -1 0 0 0", "1.5"):
            catalog = "\n".join(f".category '{key}' '{screen}' " + (invalid if key == "p2c" else "0 0 0 0 0")
                                for key, screen in lc.SPACING_CATEGORY_KEYS)
            with self.subTest(invalid=invalid), patch.object(self.service, "_category_catalog", return_value=catalog):
                self.genesis.commands.clear()
                result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
                self.assertEqual(self._names().count("chklist_run"), 1)
                self.assertIn("检查不完整", result.states)
                self.assertIn("分类清单不完整", result.message)
                self.assertNotIn("chklist_res_set_severity", self._names())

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
                 "chklist_res_show", "chklist_report_cat", "chklist_res_set_severity",
                 "chklist_res_sel_category", "VOF", "VON"}
        self.assertEqual([name for name in self._names() if name in steps], [
            "chklist_single", "chklist_erf", "chklist_cupd", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "VOF", "chklist_cupd", "VON", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "VOF", "chklist_res_set_severity", "VON", "chklist_res_sel_category",
        ])
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_run_logs_one_timing_summary_without_feature_or_snapshot_text(self):
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": "", "f01": "", "drl": ""}
        self._clear_spacing_and_width_counts()
        self.genesis.expanded_categories = dict(self.genesis.categories, c2c=("Circuit to circuit", 3, "149.89"))
        with self.assertLogs(lc.logger, "INFO") as logs:
            result = self.service.run(self.request)
        self.assertEqual(len(logs.records), 1)
        stats = logs.records[0].args
        self.assertEqual((stats["ok"], stats["states"]), (result.ok, result.states))
        self.assertEqual(stats["dfm_254um"]["counts"]["c2c"], 0)
        self.assertEqual(stats["dfm_508um"]["counts"]["c2c"], 3)
        for key in ("dfm_254um", "dfm_508um"):
            self.assertGreaterEqual(stats[key]["chklist_run_ms"], 0)
            self.assertEqual(stats[key]["categories"], len(self.genesis.categories))
        self.assertEqual((stats["goto"], stats["snapshots"], stats["valid_snapshots"]), (1, 1, 1))
        for name, layer in stats["layers"].items():
            self.assertEqual(layer["selected"], name in self.request.layers)
            self.assertEqual(layer["copper_features"], int(name == "GTL"))
            self.assertGreaterEqual(layer["features_ms"], 0)
            self.assertGreaterEqual(layer["build_ms"], 0)
        self.assertEqual(set(stats["layers"]), {"GTL", "GBL", "L2"})
        self.assertGreaterEqual(stats["layers"]["GTL"]["width_ms"], 0)
        for phase in ("vias", "snapshots", "cleanup", "spacing", "reconcile"):
            self.assertGreaterEqual(stats[phase + "_ms"], 0)
            self.assertLessEqual(stats[phase + "_ms"], stats["total_ms"])
        for private in ("#P 0 0", ".category ", "199.1445 149.89", "xytd_snap_"):
            self.assertNotIn(private, logs.output[0])

    def test_run_logs_failed_snapshot_attempt_and_cleanup(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        self.genesis.categories["c2c"] = ("Circuit to circuit", 1, "149.89")
        reply = self.genesis.reply

        def fail_snapshot(command, params):
            if command == "chklist_res_snapshot":
                raise RuntimeError("模拟通信中断")
            return reply(command, params)

        with patch.object(self.genesis, "reply", side_effect=fail_snapshot), self.assertLogs(lc.logger, "INFO") as logs:
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertIn("检查不完整", result.states)
        stats = logs.records[-1].args
        self.assertEqual((stats["goto"], stats["snapshots"], stats["valid_snapshots"]), (1, 1, 0))
        self.assertGreaterEqual(stats["snapshots_ms"], 0)
        self.assertGreaterEqual(stats["cleanup_ms"], 0)
        self.assertEqual(stats["states"], result.states)
        self.assertEqual(self.genesis.units, "inch")
        self.assertFalse(list(self.report_dir.iterdir()))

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
