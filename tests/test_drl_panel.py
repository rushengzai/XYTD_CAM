"""用合成 Step 验证钻层展开、坐标精度和无法确定的输入。"""

import unittest
from decimal import Decimal as D
from unittest.mock import patch

from xytd_cam.modules.drl.compare import expand_panel


HEADER = "UNITS=INCH\nX_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n"
TOOL = "TOOLS {\nNUM=1\nSHAPE=HOLE\nDRILL_SIZE=10\nFINISH_SIZE=10\n}\n"
SLOT_TOOL = TOOL.replace("HOLE", "SLOT")
PAD = "$0 r10\n@4 .drill_first_last\nP 0.125 -0.25 0 P 1 0;4=last\n"
SLOT = "$0 r10\nL -1 2 0.5 3 0 P 1\n"


def _repeat(name, **changes):
    fields = dict(NAME=name, X=0, Y=0, DX=0, DY=0, NX=1, NY=1, ANGLE=0, MIRROR="NO")
    fields.update(changes)
    return "STEP-REPEAT {\n" + "".join(f"{key}={value}\n" for key, value in fields.items()) + "}\n"


class _Source:
    def __init__(self, steps):
        self.steps = steps

    def read_step(self, step, layer):
        if layer != "f01":
            raise AssertionError(layer)
        return self.steps[step]


def _expand(steps, x="1", y="1"):
    return expand_panel(_Source(steps), "pnl", "f01", D(x), D(y), None)


class DrlPanelTests(unittest.TestCase):
    def test_nested_clockwise_rotations_and_array_pitch_transform_both_slot_endpoints(self):
        steps = {
            "pnl": (HEADER + _repeat("SET", X=-4, Y=5, NY=2, DY=7, ANGLE=270), TOOL, PAD),
            "set": (HEADER + _repeat("edit", X=2, Y=-1, NX=2, DX=3, ANGLE=90), "", ""),
            "edit": (HEADER, SLOT_TOOL, SLOT),
        }
        records = _expand(steps)
        self.assertEqual(len(records), 5)
        pad, *slots = records
        self.assertEqual((pad.step, pad.start, pad.end, pad.feature.last), ("pnl", (3175, -6350), None, True))
        self.assertEqual([(s.start, s.end) for s in slots], [
            ((-101600, 228600), (-63500, 254000)),
            ((-101600, 304800), (-63500, 330200)),
            ((-101600, 406400), (-63500, 431800)),
            ((-101600, 482600), (-63500, 508000)),
        ])
        for slot in slots:
            self.assertEqual((slot.step, slot.feature.line, slot.diameter_um), ("edit", 2, 254))
            self.assertFalse(slot.feature.issue)

    def test_five_decimal_scale_applied_after_placement_and_before_rounding(self):
        steps = {
            "pnl": (HEADER + _repeat("edit", X=2, Y=-3), "", ""),
            "edit": (HEADER, SLOT_TOOL, "$0 r10\nL -0.99999 1.99999 -3.00001 4.00001 0 P 1\n"),
        }
        original, = _expand(steps)
        scaled, = _expand(steps, x="1.00001", y="1.0003")
        # 1.00001 inch = 25400.254 μm。先舍入到 25400 再涨缩会漏掉 1 μm。
        self.assertEqual((original.start, original.end), ((25400, -25400), (-25400, 25400)))
        self.assertEqual((scaled.start, scaled.end), ((25401, -25408), (-25401, 25408)))
        self.assertEqual(scaled.diameter_um, 254)

    def test_overlapping_repeats_and_180_degree_rotation_keep_multiplicity(self):
        steps = {
            "pnl": (HEADER + _repeat("edit", ANGLE=180) * 2, "", ""),
            "edit": (HEADER, TOOL, PAD),
        }
        self.assertEqual([h.start for h in _expand(steps)], [(-3175, 6350), (-3175, 6350)])

    def test_nonzero_origins_and_invalid_units_are_rejected(self):
        for key in ("X_DATUM", "Y_DATUM", "X_ORIGIN", "Y_ORIGIN"):
            header = HEADER.replace(key + "=0", key + "=-0.001")
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "pnl/f01.*" + key):
                _expand({"pnl": (header, TOOL, PAD)})
        for index in range(3):
            data = [HEADER, TOOL, PAD]
            data[index] = "UNITS=MM\n" + data[index]
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "pnl/f01.*单位"):
                _expand({"pnl": tuple(data)})

    def test_reject_mirroring_unverified_angles_and_invalid_array_counts(self):
        with self.assertRaisesRegex(ValueError, "MIRROR"):
            _expand({"pnl": (HEADER + "MIRROR=YES\n", TOOL, PAD)})
        for fields in (dict(MIRROR="YES"), dict(ANGLE=45), dict(NX=0), dict(NY=-1), dict(NX="1.5")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "pnl/f01"):
                _expand({"pnl": (HEADER + _repeat("edit", **fields), TOOL, PAD)})

    def test_unsupported_scale_values_do_not_create_coordinates(self):
        for value in ("NaN", "Infinity", "-1", "0"):
            for x, y in ((value, "1"), ("1", value)):
                with self.subTest(x=x, y=y), self.assertRaisesRegex(ValueError, "有限正数"):
                    _expand({"pnl": (HEADER, TOOL, PAD)}, x, y)

    def test_cycle_reports_step_chain(self):
        steps = {"pnl": (HEADER + _repeat("edit"), TOOL, PAD),
                 "edit": (HEADER + _repeat("PNL"), "", "")}
        with self.assertRaisesRegex(ValueError, "pnl.*edit.*pnl"):
            _expand(steps)

    def test_repeat_limit_includes_existing_parent_features(self):
        steps = {"pnl": (HEADER + _repeat("edit", NX=2, NY=2), TOOL, PAD),
                 "edit": (HEADER, TOOL, PAD)}
        with patch("xytd_cam.modules.drl.compare._MAX_RECORDS", 4), self.assertRaisesRegex(ValueError, "超过"):
            _expand(steps)

    def test_parent_alone_cannot_exceed_limit(self):
        with patch("xytd_cam.modules.drl.compare._MAX_RECORDS", 1), self.assertRaisesRegex(ValueError, "超过"):
            _expand({"pnl": (HEADER, TOOL, PAD + "P 1 1 0 P 1 0\n")})

    def test_truncation_in_child_cannot_leave_apparently_valid_parent_only(self):
        for child in (
            (HEADER + _repeat("next")[:-2], TOOL, PAD),
            (HEADER + _repeat("next").replace("MIRROR=NO\n", ""), TOOL, PAD),
            (HEADER.replace("Y_DATUM=0\n", ""), TOOL, PAD),
            (HEADER, TOOL[:-2], PAD),
            (HEADER, SLOT_TOOL, SLOT[:-4]),
        ):
            with self.subTest(child=child), self.assertRaisesRegex(ValueError, "edit/f01"):
                _expand({"pnl": (HEADER + _repeat("edit"), TOOL, PAD), "edit": child})

    def test_empty_layer_tree_is_not_a_valid_comparison_source(self):
        with self.assertRaisesRegex(ValueError, "没有加工记录"):
            _expand({"pnl": (HEADER + _repeat("edit"), "", ""), "edit": (HEADER, TOOL, "")})
