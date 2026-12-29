"""同批 TOOL 对直槽有明确反证时，精确匹配和离线复核都不能绕过它。"""

import unittest

from xytd_cam.modules.drl.review import _level, _recheck
from xytd_cam.modules.drl.review import ReviewLayer
from xytd_cam.modules.drl.verify_tools import needs_flat_tools, needs_numbered_tools

if __package__:
    from . import test_drl_numbered_tools as numbered
    from .test_drl_shared_sources import _case, _PL
else:
    import test_drl_numbered_tools as numbered
    from test_drl_shared_sources import _case, _PL


_PAIRS = (("400.64", "400.63"), ("600.64", "600.63"))


def _separate_tools(raw, nc):
    """T04 为精确圆刀，T05 为同一整数声明但须独立取证的有向直槽。"""
    case = _case(_PL, raw, slot=True)
    case["table"] = case["table"].replace("'4' '4'", "'4' '5'").replace(nc, raw, 1)
    drl = case["data"].decode("ascii").replace("DETECT", f"T05C0.{raw[0]}01\nDETECT")
    drl = drl.replace("T04\nX4.", "T05\nX4.").replace("\nX3.", "\nT04\nX3.")
    case["data"] = drl.encode("ascii")
    return case


def _rechecked(case):
    row = ReviewLayer(
        "f01", "verify", numbered._HEADER + case["mm"], numbered._HEADER + case["inch"],
        source_tools=case["source"], numbered_tools=case["direct"], table=case["table"], data=case["data"],
    )
    _recheck(row, {"machine": "lt_excellon", "job": "JobX"}, numbered._REG)
    return _level([row]), row.findings


class DrillToolContradictionTests(unittest.TestCase):
    def assert_stopped(self, case):
        with self.subTest(path="verify_drl"):
            items = []
            with self.assertRaises(ValueError):
                numbered._check(**case, items=items)
            self.assertTrue(items)
            self.assertNotIn("equivalent", {item.level for item in items})
        with self.subTest(path="recheck"):
            level, items = _rechecked(case)
            self.assertIn(level, ("review", "error"))
            self.assertTrue(items)
            self.assertNotIn("equivalent", {item.level for item in items})

    def assert_passes(self, case):
        numbered._check(**case, items=[])
        level, items = _rechecked(case)
        self.assertEqual(level, "equivalent", items)

    def test_unverified_slot_conversion_even_when_metric_features_look_exact(self):
        for raw, nc in _PAIRS:
            case = _separate_tools(raw, nc)
            self.assertTrue(needs_flat_tools(case["mm"]))
            self.assertTrue(needs_numbered_tools(case["source"], case["mm"]))
            self.assertIn(b"T05\nX4.000Y1.000G85X5.000Y1.000", case["data"])
            for feature_size in (raw, nc):
                with self.subTest(raw=raw, feature=feature_size):
                    # 只有槽的毫米回显变化。英制符号及成品整数声明均无从区分两种原径。
                    mm = case["mm"].replace(f"r{raw} P 16", f"r{feature_size} P 16")
                    self.assert_stopped(dict(case, mm=mm))

    def test_precise_hole_and_slot_with_matching_reports_are_still_accepted(self):
        for raw, nc in _PAIRS:
            with self.subTest(raw=raw):
                case = _separate_tools(raw, nc)
                self.assert_passes(dict(case, table=case["table"].replace(nc, raw)))

    def test_only_slot_at_nc_diameter_still_needs_flat_tool_evidence(self):
        for raw, nc in _PAIRS:
            case = _case((), raw, slot=True)
            case["mm"] = case["mm"].replace(raw, nc)
            with self.subTest(nc=nc, check="collect"):
                self.assertTrue(needs_flat_tools(case["mm"]))
            with self.subTest(nc=nc, check="contradiction"):
                self.assert_stopped(case)
            with self.subTest(nc=nc, check="exact"):
                self.assert_passes(dict(case, source=case["source"].replace(raw, nc), direct=None))

    def test_slot_precision_and_tabs_cannot_skip_tool_collection(self):
        for raw, nc in _PAIRS:
            case = _case((), raw, slot=True)
            for size in (raw, nc):
                for token in (f"r{size}\t", f"r{size}00 ", f"r0{size} "):
                    with self.subTest(symbol=token):
                        self.assertTrue(needs_flat_tools(case["mm"].replace(f"r{raw} ", token)))
            self.assert_stopped(dict(case, source="", direct=None, mm=case["mm"].replace(raw, nc)))

    def test_exact_slots_require_consistency_of_each_available_tool_record(self):
        for raw, nc in _PAIRS:
            case = _separate_tools(raw, nc)
            case["table"] = case["table"].replace(nc, raw)
            metric, imperial = case["direct"]
            for pair in ((metric.replace(raw, nc), imperial), (metric, imperial.replace("'16'", "'77'")),
                         (metric, imperial.replace("'slot'", "'hole'"))):
                with self.subTest(size=raw, changed=pair[0] != metric):
                    self.assert_stopped(dict(case, direct=pair))
            holes = _case(_PL, raw)
            holes.update(table=holes["table"].replace(nc, raw), direct=(holes["direct"][0], imperial))
            self.assert_stopped(holes)

    def test_missing_slot_in_features_nc_and_drl_is_still_visible_in_same_batch_tools(self):
        for raw, nc in _PAIRS:
            with self.subTest(raw=raw):
                holes = _case(_PL, raw)
                whole = _case(_PL, raw, slot=True)
                self.assert_stopped(dict(holes, table=holes["table"].replace(nc, raw),
                                         source=whole["source"], direct=whole["direct"]))

    def test_known_1299_slot_conversion_cannot_promote_via_or_unknown_attributes(self):
        case = _case((), slot=True)
        case.update(mm=case["mm"].replace("400.64", "1299.97"),
                    inch=case["inch"].replace("15.773", "51.18"),
                    source=case["source"].replace("400.64", "1299.97"),
                    table=case["table"].replace("400.63", "1300"),
                    data=case["data"].replace(b"0.401", b"1.300"), direct=None)
        for attrs in ("", ";.drill=plated", ";.drill=via", ";.drill=non_plated", ";.drill=unknown", ";.unknown=bad"):
            with self.subTest(attrs=attrs):
                variant = dict(case, **{k: case[k].rstrip() + attrs + "\n" for k in ("mm", "inch")})
                if attrs in ("", ";.drill=plated"):
                    self.assert_passes(variant)
                else:
                    self.assert_stopped(variant)

    def test_numbered_proof_also_checks_attributes_on_other_exact_rows(self):
        for attrs in (".drill=plated, .drill=via", ".unknown=bad"):
            with self.subTest(attrs=attrs):
                case = dict(source=numbered._SOURCE, table=numbered._NC, data=numbered._DRL,
                            direct=(numbered._DIRECT, numbered._MIL))
                for name, text in (("mm", numbered._MM), ("inch", numbered._INCH)):
                    case[name] = text.replace("P 5 0 N", "P 5 0 N;" + attrs)
                self.assert_stopped(case)
