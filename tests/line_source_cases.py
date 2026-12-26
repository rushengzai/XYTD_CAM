"""Line source cases."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch
from xytd_cam.modules import line_check as lc
from xytd_cam.modules.line_check import CHECKLIST, ERF
from xytd_cam.ui.contracts import LayerMeta, LineCheckLocateRequest, LineCheckRequest

if __package__:
    from .fakes import isolate_step_naming
    from .line_check_fake import SEAM_PADS, _SIGNAL
else:
    from fakes import isolate_step_naming
    from line_check_fake import SEAM_PADS, _SIGNAL


class _LineSourceCases:
    def _scan_both_steps(self, features, *, native_um=None):
        isolate_step_naming(self, self.report_dir)
        host = self.genesis
        host.layers = [layer for layer in host.layers if layer.name in features]
        host.layer_features = features
        names = [layer.name for layer in host.layers]
        self._clear_spacing_and_width_counts()
        if native_um is not None:
            host.categories["p2p"] = ("Pad to pad", 1, native_um)

        def info(args, units):
            if args.endswith("PROF_LENGTH"):
                return {"gPROF_LENGTH": "0"}
            if args.endswith("ROW"):
                return {"gROWname": names, "gROWpolarity": ["positive"] * len(names)}
            if args.endswith("TOOL -o break_sr"):
                return {"gTOOLshape": ["hole"], "gTOOLtype": ["plated"], "gTOOLdrill_size": ["254"]}
            return {}

        host.do_info = info
        results = []
        for origin, step in ((True, "orig"), (False, "edit")):
            with self.subTest(step=step):
                service = lc.LineCheckService(host, origin=origin)
                self.assertEqual(service.load_context().step, step)
                host.commands.clear()
                result = service.run(LineCheckRequest("JobX", step, ("GTL",), spacing_limit_mm=.04))
                self.assertTrue(result.ok, result.message)
                self.assertNotIn("检查不完整", result.states, result.message)
                self.assertEqual(result.layers, ("GTL",))
                reads = [p["args"] for cmd, p in host.commands if cmd == "do_info_text"]
                self.assertCountEqual(reads, [
                    f"-t layer -e JobX/{step}/{name} -d FEATURES" if name in names
                    else f"-t symbol -e JobX/{name} -d FEATURES" for name in features])
                self.assertEqual(host.units, "inch")
                if native_um is not None:
                    self.assertIn("chklist_res_snapshot", self._names())
                results.append(result)
        return results

    def test_prefetched_layer_keeps_short_across_plated_holes(self):
        data = {layer: f"#P 0 0 r{d} P 0\n#P .0239729 .0008562 r{d} P 0"
                for layer, d in (("GTL", 20), ("GBL", 24), ("f01", 10))}
        data["GTL"] = data["GTL"].replace("\n", " ;.net_name=A\n") + " ;.net_name=B"
        for result in self._scan_both_steps(data):
            self.assertIn("网络短路", result.states, result.message)
            short, = (f for f in result.findings if f.kind == "short")
            self.assertEqual((short.place.layer, short.place.step), ("GTL", result.step))
            self.assertEqual(result.warning_level, "danger")

    def test_prefetched_name_on_unconnected_island_requires_review(self):
        data = {"GTL": "#P 0 0 r20 P 0 ;.net_name=A", "GBL": "#P 1 0 r20 P 0 ;.net_name=A"}
        for result in self._scan_both_steps(data):
            self.assertEqual(result.states, ("待复核",), result.message)
            review, = result.findings
            self.assertEqual((review.kind, review.place.layer), ("review", "GTL"))
            self.assertIn("网络 A", review.note)
            self.assertEqual(result.warning_level, "warn")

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
        self.request = lc.replace(self.request, spacing_limit_mm=.040)
        self.genesis.categories["p2p"] = ("Pad to pad", 3, "1")
        self.genesis.layer_features = {"GTL": SEAM_PADS, "GBL": "", "L2": "", "drl": "", "f01": ""}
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
        self.genesis.layer_features["GTL"] = SEAM_PADS.replace("0.8 ", "0.81004 ")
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
            default = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
            self.assertTrue(default.ok, default.message)
            self.assertEqual(self._names().count("chklist_res_snapshot"), 1)
            self.assertEqual([f.place.size_mm for f in default.findings], ["0.030000000"])
            self.genesis.commands.clear()
            result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",), spacing_limit_mm=.040))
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
