"""规范化后 TOOL 才拆号时，必须用同一临时层真实重读的双单位图元完成核验。"""

import unittest
from unittest.mock import Mock, patch

from xytd_cam.modules.drl.review import load_review, review_id
from xytd_cam.modules.drl.review import read_review
from xytd_cam.modules.drl.verify_tools import checked_number_refresh
from xytd_cam.modules import output_drl_temp as temp

if __package__:
    from . import test_output_drl as drl
    from .test_drl_shared_sources import _tools
else:
    import test_output_drl as drl
    from test_drl_shared_sources import _tools


_QUERY = "-t layer -e JobX/pnl/f01_ -d "
_HEADER = "### Layer - f01_ features data ###\n"
_ORIGINAL = (
    "#P 1 1 r400.64 P 7 0 N\n"
    "#P 2 1 r400.64 P 5 0 N;.drill=non_plated\n"
    "#P 3 1 r400.64 P 5 0 N;.canned_text,.drill=non_plated\n"
)
_NORMALIZED = _ORIGINAL.replace("#P 3 1 r400.64", "#P 3 1 r400")
_REFRESHED = _NORMALIZED.replace("r400.64 P 5", "r400.64 P 8")
_INCH = (
    "#P 0.0393701 0.0393701 r15.773 P 7 0 N\n"
    "#P 0.0787402 0.0393701 r15.773 P 8 0 N;.drill=non_plated\n"
    "#P 0.1181102 0.0393701 r15.748 P 5 0 N;.canned_text,.drill=non_plated"
)
_TOOLS = (
    ("5", "non_plated", 1, "hole", "400"),
    ("7", "plated", 1, "hole", "400.64"),
    ("8", "non_plated", 1, "hole", "400.64"),
)
_SUMMARY = _tools([("", *row[1:]) for row in _TOOLS])
_DIRECT = _tools(_TOOLS)
_MIL = _DIRECT.replace("'400'", "'15.748'").replace("'400.64'", "'15.773'")
_NC = """set ncrepTOOL=(1 2 2)
set ncrepSIZE=(400 400.63 400.63)
set ncrepHITS=(1 1 1)
set ncrepSHAPE=(hole hole hole)
set ncrepTYPE=(Nplate Plate Nplate)
set ncrepSTEP=(.overlay .overlay .overlay)
"""
_DRL = (b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.400\nT02C0.401\nDETECT,ON\nATC,ON\n%\n"
        b"G93X0Y0\nT01\nX3.000Y1.000\nT02\nX1.000Y1.000\nX2.000Y1.000\nM30\n")


class CannedSplitTests(unittest.TestCase):
    def _evidence(self, raw="350", mil="13.78"):
        def metric(value):
            return value.replace("400.64", raw).replace(".canned_text,", ".canned_text,.nomenclature,")

        def imperial(value):
            return value.replace("15.773", mil).replace(".canned_text,", ".canned_text,.nomenclature,")

        initial = _HEADER + metric(_ORIGINAL)
        prior = _HEADER + metric(_NORMALIZED), _HEADER + imperial(_INCH.replace("P 8", "P 5"))
        fresh = _HEADER + metric(_REFRESHED), _HEADER + imperial(_INCH)
        return initial, prior, fresh, metric(_SUMMARY), (metric(_DIRECT), imperial(_MIL))

    def test_split_requires_the_actual_original_diameter_in_both_units(self):
        for raw, mil in (("350", "13.78"), ("500", "19.685"), ("400.64", "15.773")):
            with self.subTest(raw=raw):
                initial, *rest = self._evidence(raw, mil)
                self.assertEqual(checked_number_refresh(initial, *rest), {"5": "8"})
                with self.assertRaisesRegex(ValueError, "同号拆分"):
                    checked_number_refresh(initial.replace(f"#P 3 1 r{raw}", "#P 3 1 r399"), *rest)
        with self.assertRaisesRegex(ValueError, "双单位原径不符"):
            checked_number_refresh(*self._evidence(mil="13.781"))

    def test_bind_numbers_uses_only_the_proven_pair_after_refresh(self):
        initial, prior, fresh, source, numbered = self._evidence()
        client = Mock()
        client.do_info_text.side_effect = [*numbered, *fresh]
        with patch.object(temp, "needs_measured", return_value=True), patch.object(temp, "bind_rounds") as bind, \
                patch.object(temp, "check_xytd_tools") as check:
            result = temp._flat_tool_evidence(client, _QUERY, "f01", "f01_", initial, prior, source,
                                              ("r350",), [], xytd=True, need_numbers=True)
        self.assertEqual(result, (*fresh, numbered))
        check.assert_called_once_with(source, fresh[0], "f01_", inch_features=fresh[1], numbered_tools=numbered)
        bind.assert_called_once_with(source, precise=check.return_value)


class RefreshNumberedToolsTests(drl.OutputDrlCase):
    def setUp(self):
        super().setUp()
        g = self.genesis
        g.source_features = g.features = _ORIGINAL
        g.source_tools = _tools([("", "plated", 1, "hole", "400.64"),
                                 ("", "non_plated", 2, "hole", "400.64")])
        g.output, g.table = _DRL, _NC
        self.events = []
        self.after = {"mm": _HEADER + _REFRESHED, "inch": _HEADER + _INCH}
        self.tables = {"mm": _DIRECT, "inch": _MIL}
        self.first = {}
        read, com = g.do_info_text, g.com

        def command(cmd, **kwargs):
            if cmd in ("sel_change_sym", "ncset_cur", "ncd_cre_drill", "ncd_ncf_export"):
                self.events.append(cmd)
            return com(cmd, **kwargs)

        def info(args, units="mm"):
            if not args.startswith(_QUERY):
                return read(args, units)
            kind = args.removeprefix(_QUERY)
            self.events.append((kind, units))
            if kind == "TOOL -o break_sr":
                return _SUMMARY
            if kind == "TOOL":
                return self.tables[units]
            self.assertEqual(kind, "FEATURES")
            if ("TOOL", "inch") in self.events:
                if isinstance(self.after[units], Exception):
                    raise self.after[units]
                return self.after[units]
            result = read(args, units)
            if "sel_change_sym" in self.events:
                self.first[units] = result
            return result

        self.enterContext(patch.object(g, "com", side_effect=command))
        self.enterContext(patch.object(g, "do_info_text", side_effect=info))

    def test_tool_generation_splits_only_the_ordinary_hole_and_refreshes_before_nc(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.first, {"mm": _HEADER + _NORMALIZED, "inch": _HEADER + _INCH.replace("P 8", "P 5")})
        self.assertEqual(self.events, [
            ("FEATURES", "mm"), "sel_change_sym", ("FEATURES", "mm"), ("FEATURES", "inch"),
            ("TOOL -o break_sr", "mm"), ("TOOL", "mm"), ("TOOL", "inch"),
            ("FEATURES", "mm"), ("FEATURES", "inch"),
            "ncset_cur", "ncset_cur", "ncd_cre_drill", "ncd_ncf_export",
        ])
        self.assertEqual(self.genesis.source_features, _ORIGINAL)
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual((self.target / result.exported_files[0]).read_bytes(), _DRL)

    def test_review_uses_the_new_original_pair_without_live_queries_or_delivery(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("fixture")):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        key = review_id(result.message)
        _, _, rows, _ = read_review(key)
        row, = rows
        self.assertEqual((row.features, row.inch_features), (_HEADER + _REFRESHED, _HEADER + _INCH))
        self.assertEqual(row.numbered_tools, (_DIRECT, _MIL))
        self.assertEqual((row.source_tools, row.normalized, row.data), (_SUMMARY, ("r400.64",), _DRL))
        self.events.clear()
        self.genesis.calls.reset_mock()
        report = load_review(key, recheck=True)
        self.assertEqual(report.level, "equivalent", report.text)
        self.assertFalse(self.events or self.genesis.calls.mock_calls or self.target.exists())
        self.assertEqual(read_review(key)[2], rows)

    def assert_no_export(self):
        original = self.genesis.source_features
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
        self.assertIn(("TOOL", "inch"), self.events)
        self.assertEqual(self.events.count("sel_change_sym"), 1)
        after_tools = self.events[self.events.index(("TOOL", "inch")) + 1:]
        expected = [("FEATURES", "mm")]
        if not isinstance(self.after["mm"], Exception):
            expected.append(("FEATURES", "inch"))
        self.assertEqual(after_tools, expected)
        self.assertNotIn("ncd_ncf_export", self.events)
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual(self.genesis.source_features, original)
        self.assertFalse(list(self.target.glob("*.DRL")))
        key = review_id(result.message)
        _, _, rows, _ = read_review(key)
        row, = rows
        self.assertEqual((row.name, row.stage, row.data), ("f01", "export", None))
        self.assertEqual(row.numbered_tools, (self.tables["mm"], self.tables["inch"]))
        self.assertEqual((row.source_tools, row.normalized), (_SUMMARY, ("r400.64",)))
        # 读回中断时用最后完整的一对原文，禁止新毫米和旧英寸拼成同批证据。
        pair = self.first if any(isinstance(v, Exception) for v in self.after.values()) else self.after
        self.assertEqual((row.features, row.inch_features), (pair["mm"], pair["inch"]))
        self.assertEqual(load_review(key, recheck=True).level, "review")
        self.assertEqual(read_review(key)[2], rows)

    def test_coordinate_drift_in_both_units_even_if_the_result_would_match(self):
        self.after["mm"] = self.after["mm"].replace("#P 2 1", "#P 6 1")
        self.after["inch"] = self.after["inch"].replace("0.0787402", "0.2362205")
        self.genesis.output = _DRL.replace(b"X2.000", b"X6.000")
        self.assert_no_export()

    def test_attribute_drift_in_both_units_even_if_still_plated(self):
        for units in self.after:
            self.after[units] = self.after[units].replace("P 7 0 N", "P 7 0 N;.drill=plated")
        self.assert_no_export()

    def test_metric_keeps_stale_number(self):
        self.after["mm"] = _HEADER + _NORMALIZED
        self.assert_no_export()

    def test_inch_keeps_stale_number(self):
        self.after["inch"] = self.after["inch"].replace("P 8", "P 5")
        self.assert_no_export()

    def test_changed_ordinary_number_never_shared_the_canned_text_number(self):
        # 最终表和图元都一致，但普通孔原为 6 号，并未与 5 号钻字共刀。
        self.genesis.features = self.genesis.source_features = _ORIGINAL.replace(
            "P 5 0 N;.drill=", "P 6 0 N;.drill=")
        self.assert_no_export()

    def test_both_units_and_tables_swap_text_and_ordinary_numbers(self):
        # 即使两张表跟着一起交换，普通孔保持旧号、钻字另换号也不符合本次取证。
        for units in self.after:
            self.after[units] = (self.after[units].replace("P 5 ", "P tmp ")
                                 .replace("P 8 ", "P 5 ").replace("P tmp ", "P 8 "))
            self.tables[units] = self.tables[units].replace("'5' '7' '8'", "'8' '7' '5'")
        self.assert_no_export()

    def test_metric_refresh_raises_before_inch_read(self):
        self.after["mm"] = RuntimeError("fixture")
        self.assert_no_export()

    def test_inch_refresh_raises_after_new_metric_returned(self):
        self.after["inch"] = OSError("fixture")
        self.assert_no_export()

    def test_refresh_omits_one_ordinary_hole_in_both_units(self):
        for units in self.after:
            header, plated, ordinary, text = self.after[units].splitlines(keepends=True)
            self.after[units] = header + plated + text
        self.assert_no_export()

    def test_geometry_rows_reordered_in_both_units(self):
        # 编号、位置集合和加工次数不变，不能将换序当成仅拆号。
        for units in self.after:
            header, plated, ordinary, text = self.after[units].splitlines(keepends=True)
            self.after[units] = header + ordinary + plated + text
        self.assert_no_export()
