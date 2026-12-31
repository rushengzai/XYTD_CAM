"""Gerber netlist cases."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch
from xytd_cam.modules.output_gerber import parse_netlist_compare_report
from xytd_cam.contracts import GerberLayerOption, NetlistCompareReport, OutputGerberResult


CLEAN_REPORT = """MISMATCH SUMMARY REPORT
Mismatch Type: Shorted
Total : 0
Mismatch Type: Broken
Total : 0
"""

SHORTED_REPORT = """MISMATCH SUMMARY REPORT
Mismatch Type: Shorted

  NET00000              -   NET00000
  NET00004              -    "
  NET00002              -   NET00001
  NET00005              -    "
  NET00001              -   NET00002
  NET00003              -    "

Total : 3
Mismatch Type: Broken
Total : 0
"""

BROKEN_REPORT = """MISMATCH SUMMARY REPORT
Mismatch Type: Shorted
Total : 0
Mismatch Type: Broken
  NET00010 - NET00010
  "        - NET00011
Total : 1
"""


class _GerberNetlistCases:
    def _mock_netlist_report(self, report_bytes, *, failing_command=None, steps=("pnl", "orig", "edit")):
        self.transport.reset_mock()
        self.client.do_info.side_effect = [{"gSTEPS_LIST": list(steps)}, {"gROWname": ["gto", "cb"]}, {}, {}]
        paths = []

        def response(command, **params):
            if command == failing_command:
                return "13", "netlist command failed"
            if command == "netlist_save_compare_results":
                path = Path(params["out_file"])
                paths.append(path)
                if report_bytes is not None:
                    path.write_bytes(report_bytes)
            if command == "output":
                name = "JOBX-gto" if " X" in params["suffix"] else "JOBX-cb"
                (Path(params["dir_path"]) / (name + params["suffix"])).write_bytes(b"gbr")
            return "0", "mm" if command == "get_units" else ""

        self.client.com.side_effect = response
        return paths

    def _netlist_commands(self, ref_step, target_step, *, show_page=False):
        netlists = dict(job1="JobX", step1=ref_step, type1="ref", job2="JobX", step2=target_step, type2="ref")
        commands = [call("netlist_page_open", set="check", **netlists)] if show_page else []
        return commands + [
            call("netlist_recalc", job="JobX", step=ref_step, type="cur", display="top", layer_list=""),
            call("netlist_ref_update", job="JobX", source="cur", step=ref_step, radius="0", reduce="yes"),
            call("netlist_recalc", job="JobX", step=target_step, type="cur", display="bottom", layer_list=""),
            call("netlist_ref_update", job="JobX", source="cur", step=target_step, radius="0", reduce="yes"),
            call("netlist_recalc", job="JobX", step=ref_step, type="ref", display="top", layer_list=""),
            call("netlist_recalc", job="JobX", step=target_step, type="ref", display="bottom", layer_list=""),
            call("netlist_compare", **netlists, display="yes" if show_page else "no",
                 filter_ignore_net_names="no", filter_cad_problem="no", filter_nfp="no", filter_attr_diff="no",
                 filter_extra_on_pad="no", filter_backdrill="no"),
        ]

    def test_clean_netlist_passes_silently_before_opening_export_step(self):
        report_text = CLEAN_REPORT + "Mismatch Type: Extra\n  NET00002 - EXTRA\nTotal: 1\n结果\n"
        paths = self._mock_netlist_report(report_text.encode("gbk"), steps=("pnl", "before", "after"))
        request = replace(self.request, netlist_check=True, netlist_ref_step=" before ", netlist_cur_step=" after ")
        result = self.service.run(request)
        self.assertEqual(result, OutputGerberResult(
            True, self.target.as_posix() + "/", ("JOBX-cb.gbr", "JOBX-gto X-2.0Y-5.0.gbr"),
            "GBR 导出完成（网络检测通过）", NetlistCompareReport("before", "after", raw_summary=report_text),
        ))
        path, = paths
        self.assertTrue(path.as_posix().isascii())
        self.assertFalse(path.parent.exists())
        commands = self.client.com.call_args_list
        expected_netlist = self._netlist_commands("before", "after") + [
            call("netlist_save_compare_results", output="file", out_file=path.as_posix()),
            call("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
        ]
        self.assertEqual(commands[:len(expected_netlist)], expected_netlist)
        self.assertFalse(any(item.args[0].startswith("netlist_") for item in commands[len(expected_netlist):]))
        self.client.do_info.assert_has_calls([
            call("-t job -e JobX -d STEPS_LIST", units="mm"),
            call("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", units="mm"),
            call("-t step -e JobX/pnl -d SR", units="mm"),
            call("-t step -e JobX/pnl -d ATTR", units="mm"),
        ])
        self.assertEqual(self.client.do_info.call_count, 4)

    def test_syncs_rotated_step_after_netlist_check_and_before_output(self):
        steps = ("pnl", "orig", "edit", "edit_rot10")
        self._mock_netlist_report(CLEAN_REPORT.encode("utf-8"), steps=steps)
        self.client.do_info.side_effect = [
            {"gSTEPS_LIST": list(steps)}, {"gROWname": ["gto", "cb"]},
            {"gSRstep": "edit_rot10"}, {}, {},
            {"gATTRname": ".rotated_of", "gATTRval": "edit"}, {},
        ]
        netlist_reply = self.client.com.side_effect
        sync = call("update_dependent_step", job="JobX", step="edit_rot10")

        def reply(command, **params):
            if command == "output" and sync not in self.client.com.call_args_list:
                return "48025", "Dependent step error"
            return netlist_reply(command, **params)

        self.client.com.side_effect = reply
        result = self.service.run(replace(self.request, netlist_check=True))
        self.assertTrue(result.ok, result.message)
        commands = self.client.com.call_args_list
        names = [entry.args[0] for entry in commands]
        self.assertEqual(commands.count(sync), 1)
        self.assertLess(names.index("netlist_save_compare_results"), commands.index(sync))
        self.assertLess(commands.index(sync), names.index("output"))

    def test_clean_netlist_precedes_staged_gerber_delivery(self):
        job = "2S43556A0"
        target = self.target / "中文料号" / job
        filename = f"{job}-gto.gbr"
        request = replace(self.request, job=job, output_dir=str(target), prefix=f"{job}-",
                          layers=(GerberLayerOption("gto"),), netlist_check=True)
        for auto_sort in (True, False):
            with self.subTest(auto_sort=auto_sort):
                self._mock_netlist_report(CLEAN_REPORT.encode("utf-8"))
                netlist_reply = self.client.com.side_effect
                staging_dirs = []

                def reply(command, **params):
                    if command == "output":
                        staging = Path(params["dir_path"])
                        staging_dirs.append(staging)
                        (staging / (params["prefix"] + "gto" + params["suffix"])).write_bytes(b"Gerber")
                        return "0", ""
                    return netlist_reply(command, **params)

                self.client.com.side_effect = reply
                with patch.dict(os.environ, {"TEMP": str(self.target.parent)}):
                    result = self.service.run(replace(request, auto_sort=auto_sort))
                self.assertTrue(result.ok, result.message)
                folder = target / "A0" if auto_sort else target
                paths = (
                    folder / "飞针资料" / "生产稿" / filename, folder / "GERBER" / "激光晒网" / filename,
                ) if auto_sort else (target / filename,)
                self.assertEqual(result.output_dir, folder.as_posix())
                self.assertEqual(result.exported_files, (filename,))
                self.assertEqual(result.sorted_paths, tuple(path.as_posix() for path in paths))
                for path in paths:
                    self.assertEqual(path.read_bytes(), b"Gerber")
                directory, = staging_dirs
                self.assertEqual(directory.parent, self.target.parent)
                self.assertFalse(directory.exists())
                commands = [entry.args[0] for entry in self.client.com.call_args_list]
                self.assertLess(commands.index("netlist_save_compare_results"), commands.index("output"))

    def test_shorted_netlist_never_stages_or_sorts_gerber(self):
        target = self.target / "中文料号" / "2S43556A0"
        self._mock_netlist_report(SHORTED_REPORT.encode("utf-8"))
        with patch("xytd_cam.modules.output_gerber.run_staged_export") as staging, \
                patch("xytd_cam.modules.output_gerber.sort_exported_files") as sorter:
            result = self.service.run(replace(self.request, output_dir=str(target), auto_sort=True, netlist_check=True))
        self.assertFalse(result.ok)
        self.assertTrue(result.netlist_report.has_defects)
        self.assertEqual(result.exported_files, ())
        self.assertEqual(result.sorted_paths, ())
        self.assertFalse(target.exists())
        self.assertNotIn("output", [entry.args[0] for entry in self.client.com.call_args_list])
        staging.assert_not_called()
        sorter.assert_not_called()

    def test_shorted_or_broken_netlist_blocks_export_and_keeps_highlight_open(self):
        for text, short_count, broken_count in ((SHORTED_REPORT, 3, 0), (BROKEN_REPORT, 0, 1)):
            with self.subTest(short_count=short_count, broken_count=broken_count):
                paths = self._mock_netlist_report(text.encode("utf-8"))
                result = self.service.run(replace(self.request, netlist_check=True))
                self.assertFalse(result.ok)
                self.assertEqual(result.exported_files, ())
                self.assertFalse(self.target.exists())
                self.assertEqual(result.netlist_report, replace(
                    parse_netlist_compare_report(text, "orig", "edit"), genesis_page_opened=True,
                ))
                self.assertIn(f"短路 {short_count} 处，开路 {broken_count} 处", result.message)
                self.assertIn("已在 Genesis 打开比对页", result.message)
                path, = paths
                self.assertFalse(path.parent.exists())
                self.assertEqual(self.client.com.call_args_list, self._netlist_commands("orig", "edit") + [
                    call("netlist_save_compare_results", output="file", out_file=path.as_posix()),
                ] + self._netlist_commands("orig", "edit", show_page=True))

    def test_highlight_error_still_blocks_export_in_existing_directory(self):
        self.target.mkdir()
        self._mock_netlist_report(SHORTED_REPORT.encode("utf-8"), failing_command="netlist_page_open")
        with self.assertLogs("xytd_cam.modules.output_gerber", "WARNING") as logs:
            result = self.service.run(replace(self.request, netlist_check=True))
        self.assertIn("netlist_page_open", logs.output[0])
        self.assertFalse(result.ok)
        self.assertEqual(result.exported_files, ())
        self.assertEqual(result.netlist_report, parse_netlist_compare_report(SHORTED_REPORT, "orig", "edit"))
        self.assertIn("未能显示 Genesis 比对高亮", result.message)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual([item.args[0] for item in self.client.com.call_args_list], [
            "netlist_recalc", "netlist_ref_update", "netlist_recalc", "netlist_ref_update",
            "netlist_recalc", "netlist_recalc", "netlist_compare", "netlist_save_compare_results",
            "netlist_page_open",
        ])

    def test_failed_ref_update_blocks_export_before_compare(self):
        self._mock_netlist_report(CLEAN_REPORT.encode("utf-8"), failing_command="netlist_ref_update")
        with self.assertLogs("xytd_cam.modules.output_gerber", "ERROR"):
            result = self.service.run(replace(self.request, netlist_check=True))
        self.assertFalse(result.ok)
        self.assertIsNone(result.netlist_report)
        self.assertEqual(result.exported_files, ())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.client.com.call_args_list, self._netlist_commands("orig", "edit")[:2])

    def test_unavailable_or_malformed_report_blocks_export(self):
        for report_bytes, message in ((None, "无法读取网络检测报告"), (b"Mismatch Type: Shorted\nTotal : 0", "Broken")):
            with self.subTest(report_bytes=report_bytes):
                paths = self._mock_netlist_report(report_bytes)
                with self.assertLogs("xytd_cam.modules.output_gerber", "ERROR"):
                    result = self.service.run(replace(self.request, netlist_check=True))
                self.assertFalse(result.ok)
                self.assertIsNone(result.netlist_report)
                self.assertIn(message, result.message)
                self.assertEqual(result.exported_files, ())
                self.assertFalse(self.target.exists())
                path, = paths
                self.assertFalse(path.parent.exists())
                self.assertEqual([item.args[0] for item in self.client.com.call_args_list], [
                    "netlist_recalc", "netlist_ref_update", "netlist_recalc", "netlist_ref_update",
                    "netlist_recalc", "netlist_recalc", "netlist_compare", "netlist_save_compare_results",
                ])

    def test_invalid_netlist_steps_return_before_netlist_or_export_commands(self):
        for ref_step, target_step, message, step_queries in (
            (" ", "edit", "需要指定", 0), ("orig", " ", "需要指定", 0), ("edit ", " edit", "不能相同", 0),
            ("missing", "edit", "不存在参考 Step missing", 1), ("orig", "missing", "不存在目标 Step missing", 1),
        ):
            with self.subTest(ref_step=ref_step, target_step=target_step):
                self.transport.reset_mock()
                self.client.do_info.return_value = {"gSTEPS_LIST": ["pnl", "orig", "edit"]}
                result = self.service.run(replace(
                    self.request, netlist_check=True, netlist_ref_step=ref_step, netlist_cur_step=target_step,
                ))
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assertEqual(result.output_dir, self.target.as_posix() + "/")
                self.assertFalse(self.target.exists())
                self.client.com.assert_not_called()
                self.assertEqual(self.client.do_info.call_args_list, [
                    call("-t job -e JobX -d STEPS_LIST", units="mm"),
                ] * step_queries)

    def test_disabled_netlist_check_ignores_netlist_options_and_exports(self):
        paths = self._mock_netlist_report(None, steps=("pnl",))
        request = replace(self.request, netlist_check=False, netlist_ref_step=" ", netlist_cur_step=" ")
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message, "GBR 导出完成")
        self.assertEqual(result.exported_files, ("JOBX-cb.gbr", "JOBX-gto X-2.0Y-5.0.gbr"))
        self.assertIsNone(result.netlist_report)
        self.assertEqual(paths, [])
        self.assertFalse(any(item.args[0].startswith("netlist_") for item in self.client.com.call_args_list))
