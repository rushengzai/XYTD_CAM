"""钻带同因分组只改变展示，不放宽逐孔检查或省略同批证据。"""

from dataclasses import replace
from unittest.mock import Mock

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.review import check_source_layer, load_review, read_review, review_id
from xytd_cam.modules.drl.review import ReviewLayer
from xytd_cam.modules.drl.verify import DrillRegistration, verify_drl
from xytd_cam.modules.output_drl_checks import _preflight_layers

if __package__:
    from .test_output_drl import OutputDrlCase
else:
    from test_output_drl import OutputDrlCase


_EMPTY = "".join(f"set gTOOL{field} = ()\n" for field in (
    "num", "count", "shape", "type", "type2", "min_tol", "max_tol", "finish_size",
    "drill_size", "bit", "slot_len", "user_des",
))
_ARC = "#A 1 2 3 4 2 3 r1 P 0 Y;.comp=none,.rout_chain=1\n"


class GroupedReviewTests(OutputDrlCase):
    def fail_preflight(self, **changes):
        result = self.service.run(replace(self.request, **changes))
        self.assertFalse(result.ok)
        self.assertFalse(result.requires_refresh)
        self.assertFalse(result.exported_files)
        self.assertFalse(self.genesis.drill_events())
        self.assertFalse(self.target.exists())
        self.assertIn("未执行删除重孔", result.message)
        key = review_id(result.message)
        saved = load_review(key)
        replay = load_review(key, recheck=True)
        self.assertEqual((saved.level, replay.level), ("review", "review"))
        return result.message, saved.text, replay.text

    def test_many_unverified_holes_without_source_tables_stay_blocked(self):
        # 旧隔离件没有原编号 TOOL，不得从新批取表补齐。
        count = 1596
        header = "### Layer - drl_ features data ###\n"
        mm = header + "#P 0 0 r299.98 P 1 0 N\n" * count
        inch = header + "#P 0 0 r11.81 P 1 0 N\n" * count
        table = ("set ncrepTOOL=(1)\nset ncrepSIZE=(300)\nset ncrepSHAPE=(hole)\n"
                 f"set ncrepHITS=({count})\nset ncrepTYPE=(Plate)\nset ncrepSTEP=(.overlay)\n")
        reg = DrillRegistration.from_profile(self.genesis.profile, "1", "1", 0, False)
        for hits in (count, count - 1):
            raw = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.300\nDETECT,ON\nATC,ON\n%\nG93X0Y0\nT01\n"
                   + "X0.000Y0.000\n" * hits + "M30\n")
            row = ReviewLayer("drl", "verify")
            with self.assertLogs("xytd_cam.modules.drl.verify"), self.assertRaises(ValueError):
                verify_drl(parse_drl(raw.encode()), "drl_", mm, table, reg, inch_features=inch, findings=row.findings)
            grouped = [issue for issue in row.findings if issue.level == "review"]
            self.assertEqual([issue.occurrences for issue in grouped], [count])
            for token in ("299.98", "T01", "源刀号 1", "1596 处", "第 2 行"):
                self.assertIn(token, grouped[0].message)
            self.assertIn("第 3 行", grouped[0].example)
            self.assertIn("1096 项未展开", grouped[0].locations)
            self.assertEqual(any(issue.level == "error" for issue in row.findings), hits != count)

    def test_arcs_keep_examples_and_raw_evidence_once_per_layer(self):
        self.genesis.source_features = _ARC * 96
        message, saved, replay = self.fail_preflight(layers=("f01", "f02"))
        self.assertIn("2 组问题", message)
        self.assertIn("192 项", message)
        for text in (message, saved, replay):
            self.assertEqual(text.count("图元类型 '#A'"), 2)
            self.assertEqual(text.count("同组共 96 处"), 2)
            self.assertIn("终点 X=3 mm", text)
            self.assertNotIn(".rout_chain", text)
        _, batch, rows, _ = read_review(review_id(message))
        self.assertFalse(batch["complete"])
        self.assertEqual([r.features.count(_ARC) for r in rows], [96, 96])

    def test_late_cause_diameter_tool_and_bad_table_keep_independent_positions(self):
        self.genesis.source_features = (_ARC * 600 + _ARC.replace("r1", "r2") +
                                        _ARC.replace("P 0", "P 7") + "#S\n")
        self.genesis.source_tools = "set gTOOLtype=(unknown)\n"
        message, saved, replay = self.fail_preflight()
        self.assertIn("5 组问题", message)
        for text in (saved, replay):
            for token in ("同组共 600 处", "第 602 行", "钻径 2 µm", "第 603 行", "源刀号 7",
                          "第 604 行", "unknown"):
                self.assertIn(token, text)

    def test_distinct_group_limit_still_reports_exact_omissions(self):
        self.genesis.source_features = "".join(_ARC.replace("P 0", f"P {i}") for i in range(777))
        message, saved, replay = self.fail_preflight()
        self.assertIn("至少 500 组问题", message)
        self.assertIn("777 项", message)
        for text in (saved, replay):
            self.assertIn("同级另有 277 项未展开", text)
            self.assertIn("源刀号 499", text)
            self.assertNotIn("源刀号 500", text)

    def test_confirmed_differences_keep_both_directions_and_a_late_tool(self):
        header = "### Layer - f01_ features data ###\n"
        mm = header + "".join(f"#P {n} 1 r300 P 1 0 N\n" for n in range(600)) + "#P 1 2 r400 P 2 0 N\n"
        raw = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.300\nT02C0.400\nDETECT,ON\nATC,ON\n%\nG93X0Y0\nT01\n"
               + "".join(f"X{n}.001Y1.000\n" for n in range(600)) + "T02\nX1.000Y2.001\nM30\n")
        table = ("set ncrepTOOL=(1 2)\nset ncrepSIZE=(300 400)\nset ncrepSHAPE=(hole hole)\n"
                 "set ncrepHITS=(600 1)\nset ncrepTYPE=(Plate Plate)\nset ncrepSTEP=(.overlay .overlay)\n")
        reg = DrillRegistration.from_profile(self.genesis.profile, "1", "1", 0, False)
        row = ReviewLayer("f01", "verify")
        with self.assertLogs("xytd_cam.modules.drl.verify"), self.assertRaisesRegex(ValueError, "缺 601 条，多 601 条"):
            verify_drl(parse_drl(raw.encode()), "f01_", mm, table, reg, findings=row.findings)
        self.assertEqual([(f.level, f.occurrences) for f in row.findings],
                         [("error", 600), ("error", 1), ("error", 600), ("error", 1)])
        for index, label in ((1, "缺圆孔"), (3, "多圆孔")):
            self.assertIn("T02", row.findings[index].message)
            self.assertIn(label, row.findings[index].message)
        self.assertIn("DRL 第 613 行", row.findings[3].message)

    def test_shared_registration_risk_only_once_even_with_other_issues(self):
        self.genesis.profile.update(gPROF_LIMITSxmin="0.5")
        self.genesis.source_features = _ARC * 2
        message, saved, replay = self.fail_preflight(layers=("f01", "f02"))
        self.assertIn("3 组问题", message)
        for text in (message, saved, replay):
            self.assertEqual(text.count("LT 拼板 Profile"), 1)
            self.assertIn("f01、f02", text)
            self.assertIn("X=-500", text)
            self.assertIn("图元类型 '#A'", text)

    def test_empty_main_and_secondary_drills_both_stop_without_a_second_table_warning(self):
        self.genesis.source_features = ""
        self.genesis.source_tools = _EMPTY
        for layer, expected in (("f01", "主钻 F01 为空"), ("f02", "所选钻孔层为空")):
            for text in self.fail_preflight(layers=(layer,)):
                self.assertIn(expected, text)
                self.assertNotIn("TOOL 刀表为空", text)
                self.assertNotIn("共发现 2 项", text)

    def test_untrusted_empty_echo_keeps_both_issues(self):
        for header, tools in (("f02", _EMPTY), ("f01", "set gTOOLtype=()"), ("f01", "")):
            row = ReviewLayer("f01", "preflight", f"### Layer - {header} features data ###\n", source_tools=tools)
            with self.assertRaises(ValueError):
                check_source_layer(row, lt=True)
            self.assertEqual(len(row.findings), 2)
            self.assertFalse(any("主钻 F01 为空" in issue.message for issue in row.findings))

    def test_stats_reuse_validated_read_only_rows_without_recording_them(self):
        stats, records = Mock(), []
        reg = DrillRegistration.from_profile(self.genesis.profile, "1", "1", 0, False)
        for stale in (True, False):
            _preflight_layers(self.genesis, self.request, reg, records, stale=stale, panel=True, stats=stats)
        expected = "### Layer - f01 features data ###\n" + self.genesis.source_features
        stats.capture.assert_called_once_with("f01", expected)
        self.assertEqual(self.genesis.calls.do_info_text.call_count, 2)
        self.assertEqual(records, [])
