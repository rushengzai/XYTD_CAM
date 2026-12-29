"""pnl 普通非镀孔的双单位、展平 TOOL、NC 刀表、成品四方核验。"""

import hashlib
import os
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl import verify_tools as drl_verify_tools
from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.review import load_review, review_id
from xytd_cam.modules.drl.review import read_review
from xytd_cam.modules.drl.verify import DrillRegistration, verify_drl

if __package__:
    from .test_output_drl import OutputDrlCase
else:
    from test_output_drl import OutputDrlCase


_HEADER = "### Layer - f01_ features data ###\n"
_MM = "#P 7.4 4 r400.64 P 5 0 N;.drill=non_plated\n#P 7.4 10 r400.64 P 5 0 N;.drill=non_plated\n"
_INCH = ("#P 0.2913386 0.1574803 r15.773 P 5 0 N;.drill=non_plated\n"
         "#P 0.2913386 0.3937008 r15.773 P 5 0 N;.drill=non_plated\n")
_NC = """set ncrepTOOL=(4)
set ncrepSIZE=(400.63)
set ncrepHITS=(2)
set ncrepSHAPE=(hole)
set ncrepTYPE=(Nplate)
set ncrepSTEP=(.overlay)
"""
_SOURCE = """set gTOOLdrill_size=(400.64)
set gTOOLshape=(hole)
set gTOOLtype=(non_plated)
set gTOOLtype2=(standard)
set gTOOLcount=(2)
set gTOOLmin_tol=(0)
set gTOOLmax_tol=(0)
"""
_DRL = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT04C0.401\r\nDETECT,ON\r\nATC,ON\r\n%\r\n"
        b"G93X0Y0\r\nT04\r\nX7.400Y10.000\r\nX7.400Y4.000\r\nM30\r\n")
_REG = DrillRegistration.from_profile(dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0",
                                           gPROF_LIMITSxmax="30", gPROF_LIMITSymax="18"), "1", "1", 0, False)


def _check(mm=_MM, inch=_INCH, nc=_NC, source=_SOURCE, data=_DRL, findings=None):
    verify_drl(parse_drl(data), "f01_", _HEADER + mm, nc, _REG, source_tools=source, findings=findings,
               inch_features=(_HEADER + inch) if inch is not None else None)


class NplateTests(unittest.TestCase):
    def test_only_two_measured_pairs_with_independent_source_and_nc_assignment(self):
        for old, mil, new, diameter in (("400.64", "15.773", "400.63", b"0.401"),
                                        ("600.64", "23.647", "600.63", b"0.601")):
            with self.subTest(size=old):
                findings = []
                _check(_MM.replace("400.64", old), _INCH.replace("15.773", mil),
                       _NC.replace("400.63", new) + "set ncrepFINISH_SIZE=(351)\n",
                       _SOURCE.replace("400.64", old) + "set gTOOLfinish_size=(352)\n",
                       _DRL.replace(b"0.401", diameter), findings)
                self.assertEqual({f.level for f in findings}, {"equivalent"})
                text = " ".join(f.message for f in findings)
                for detail in ("T04", old, mil, new, "普通非镀孔", "共 2 次"):
                    self.assertIn(detail, text)

    def test_exact_diameter_is_still_preferred_without_special_conversion(self):
        _check(nc=_NC.replace("400.63", "400.64"), source="")

    def test_nearby_diameters_mixed_plating_and_incomplete_tool_tables_stay_isolated(self):
        for kwargs in (
            {"source": ""}, {"inch": None}, {"inch": _INCH.replace("15.773", "15.774")},
            {"nc": _NC.replace("400.63", "400.635")}, {"nc": _NC.replace("400.63", "400.65")},
            {"nc": _NC.replace("Nplate", "Plate")}, {"nc": _NC.replace("Nplate", "Via")},
            {"source": _SOURCE.replace("non_plated", "plated")}, {"source": _SOURCE.replace("hole", "slot")},
            {"source": _SOURCE.replace("standard", "press_fit")}, {"source": _SOURCE.replace("count=(2)", "count=(1)")},
            {"source": _SOURCE.replace("(0)", "(1)")}, {"source": _SOURCE.replace("400.64", "400.63")},
            {"mm": _MM.replace("400.64", "400.639")}, {"mm": _MM.replace("400.64", "400.63", 1)},
            {"mm": _MM.replace("400.64", "440.64"), "inch": _INCH.replace("15.773", "17.348"),
             "nc": _NC.replace("400.63", "440.63"), "source": _SOURCE.replace("400.64", "440.64"),
             "data": _DRL.replace(b".401", b".441")},
        ):
            with self.subTest(case=kwargs), self.assertRaises(ValueError):
                _check(**kwargs)

    def test_following_rows_cannot_inherit_plating_or_source_tool_number_from_cache(self):
        for original, replacement in ((";.drill=non_plated", ""), ("non_plated", "plated"),
                                      (";.drill", ";.canned_text,.drill"), ("P 5", "P 6"), ("P 5", "P 0")):
            def change(text):
                first, second = text.splitlines()
                return first + "\n" + second.replace(original, replacement)

            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, "第 3 行"):
                _check(mm=change(_MM), inch=change(_INCH))

    def test_double_plating_assignment_for_same_nc_tool_is_not_merged(self):
        split = "\n".join(row[:-1] + " " + row.split("(")[1] for row in _NC.splitlines())
        split = split.replace("Nplate Nplate", "Plate Nplate").replace("2 2", "1 1")
        with self.assertRaisesRegex(ValueError, "缺少唯一"):
            _check(nc=split)

    def test_inconsistent_flat_tool_group_is_parsed_once_but_each_hole_has_a_location(self):
        findings = []
        with patch.object(drl_verify_tools, "_lt_hole_hits", wraps=drl_verify_tools._lt_hole_hits) as groups:
            with self.assertRaisesRegex(ValueError, "缺少唯一"):
                _check(source=_SOURCE.replace("count=(2)", "count=(1)"), findings=findings)
            self.assertEqual(groups.call_count, 1)
            _check()
            self.assertEqual(groups.call_count, 2, "不同批次不能共享刀表结论")
        self.assertEqual([i.level for i in findings], ["review", "review"])
        for issue, y in zip(findings, ("4", "10"), strict=True):
            self.assertIn("T04", issue.message)
            self.assertIn(f"Y={y} mm", issue.message)

    def test_bad_drl_tool_or_one_micron_changes_are_never_equivalent(self):
        for orig, wrong in ((b"C0.401", b"C0.400"), (b"T04", b"T05"), (b"4.000", b"4.001"),
                            (b"X7.400Y4.000\r\n", b""), (b"Y10.000", b"Y4.000")):
            findings = []
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                _check(data=_DRL.replace(orig, wrong), findings=findings)
            self.assertIn("error", {f.level for f in findings})
            self.assertNotIn("equivalent", {f.level for f in findings})

    def test_unconfirmed_intermediate_rounding_never_passes_or_hides_a_location_error(self):
        for actual, shifted, expected in ((b".126", False, {"review"}), (b".126", True, {"review", "error"}),
                                          (b".127", False, {"error"}), (b".124", False, {"error"})):
            payload = _DRL.replace(b".401", actual)
            if shifted:
                payload = payload.replace(b"Y4.000", b"Y4.001")
            findings = []
            with self.subTest(header=actual, shifted=shifted), self.assertRaisesRegex(ValueError, "刀号或刀径"):
                _check(_MM.replace("400.64", "125.45"), _INCH.replace("15.773", "4.939"),
                       _NC.replace("400.63", "125.45"), _SOURCE.replace("400.64", "125.45"), payload, findings)
            self.assertEqual({i.level for i in findings}, expected, findings)
            if actual == b".126":
                self.assertIn("半微米", findings[0].message)
            if shifted:
                self.assertIn("4001", " ".join(i.message for i in findings))


class NplateExportTests(OutputDrlCase):
    def setUp(self):
        super().setUp()
        cam = self.genesis
        cam.source_features = cam.features = _MM
        cam.source_tools = _SOURCE
        cam.table, cam.output = _NC, _DRL

    def test_pnl_uses_its_actual_flat_table_and_never_rewrites_the_pad_or_delivered_bytes(self):
        with self.assertLogs("xytd_cam.modules.output_drl", level="INFO") as logs:
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("15.773 mil", "\n".join(logs.output))
        raw = _NC.replace("\n", os.linesep).encode("ascii")
        self.assertIn(f"xytd_nc_0.txt，{len(raw)} 字节，SHA256={hashlib.sha256(raw).hexdigest()}", "\n".join(logs.output))
        self.assertEqual((self.target / result.exported_files[0]).read_bytes(), _DRL)
        self.genesis.calls.do_info_text.assert_any_call("-t layer -e JobX/pnl/f01_ -d TOOL -o break_sr", units="mm")
        self.assertNotIn("sel_change_sym", [c.args[0] for c in self.genesis.calls.com.call_args_list])

    def test_recheck_can_only_use_archived_tool_and_original_drl_without_contacting_genesis(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("旧判据")):
            failed = self.service.run(self.request)
        key = review_id(failed.message)
        self.assertFalse(failed.ok or self.target.exists())
        _, _, rows, _ = read_review(key)
        self.assertEqual((rows[0].source_tools, rows[0].data), (_SOURCE, _DRL))
        self.genesis.calls.reset_mock()
        checked = load_review(key, recheck=True)
        self.assertEqual(checked.level, "equivalent", checked.text)
        self.assertIn("15.773 mil", checked.text)
        self.assertFalse(self.genesis.calls.mock_calls)
        self.assertFalse(self.target.exists())
        self.assertEqual(load_review(key).level, "review")
