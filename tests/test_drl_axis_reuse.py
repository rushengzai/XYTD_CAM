"""同层圆孔按轴复用。两种单位、轴方向、逐行歧义与图层证据互相独立。"""

import unittest
from unittest.mock import Mock, patch

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.registration import DrillRegistration
from xytd_cam.modules.drl.verify import verify_drl


_LIMITS = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0", gPROF_LIMITSxmax="8", gPROF_LIMITSymax="5")
_REG = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
_HEADER = "### Layer - f01_ features data ###\n"
_TOOLS = """set ncrepTOOL=(1)
set ncrepSIZE=(300)
set ncrepSHAPE=(hole)
set ncrepHITS=({})
set ncrepSTEP=(.overlay)
set ncrepTYPE=(Plate)
"""
_FILE = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.300\nDETECT,ON\nATC,ON\n%\nG93X0Y0\nT01\n")
_GRID = [(0, 0), (0, 1), (-2, 0), (0, 0), (-2, 1), (-2, 1)]


def _inputs(points):
    mm, inch = [_HEADER], [_HEADER]
    for x, y in points:
        mm.append(f"#P {x} {y} r300 P 1 0 N\n")
        inch.append(f"#P {x / 25.4:.7f} {y / 25.4:.7f} r11.811 P 1 0 N\n")
    return "".join(mm), "".join(inch)


def _verify(points, mm, inch, reg=_REG, reader=None):
    raw = _FILE + "".join(f"X{x:.3f}Y{y:.3f}\n" for x, y in points) + "M30\n"
    verify_drl(parse_drl(raw.encode("ascii")), "f01_", mm, _TOOLS.format(len(points)), reg,
               inch_features=inch, read_repeat=reader)


class AxisReuseTests(unittest.TestCase):
    def test_repeated_axes_and_repeated_positions_preserve_counts_and_exact_location(self):
        mm, inch = _inputs(_GRID)
        with patch.object(DrillRegistration, "_paired_xy", side_effect=_REG._paired_xy) as convert:
            _verify(_GRID, mm, inch)
            self.assertLess(convert.call_count, len(_GRID))
        for last in ((-2.001, 1), (-2, 1.001), (0, 1)):
            with self.subTest(last=last), self.assertRaisesRegex(ValueError, "缺 1 条，多 1 条"):
                _verify(_GRID[:-1]+[last], mm, inch)

    def test_changing_either_unit_on_either_axis_never_reuses_a_previous_result(self):
        mm, inch = _inputs(_GRID)
        for metric, axis in ((True, 1), (True, 2), (False, 1), (False, 2)):
            lines = (mm if metric else inch).splitlines()
            row = lines[-1].split()
            row[axis] = "0" if metric else "0.0000000"
            lines[-1] = " ".join(row)
            changed = "\n".join(lines)
            with self.subTest(metric=metric, axis=axis), self.assertRaisesRegex(ValueError, "毫米与英寸坐标不一致"):
                _verify(_GRID, changed if metric else mm, inch if metric else changed)

    def test_registered_values_never_cross_layer_or_axis(self):
        points = [(1, 2), (1, 2), (2, 1), (1, 1), (2, 2)]
        mm, inch = _inputs(points)
        _verify(points, mm, inch)
        for angle, mirror in ((0, False), (0, True), (90, False), (180, True), (270, False)):
            reg = DrillRegistration.from_profile(_LIMITS, "1.001", "0.998", angle, mirror)
            actual = [reg.lt_point(x * 400000, y * 400000) for x, y in points]
            _verify([(x / 1000, y / 1000) for x, y in actual], mm, inch, reg)

    def test_ambiguous_pair_needs_a_witness_for_every_record(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1.00151", "1", 0, False)
        mm = _HEADER + "#P 1.656 1.75 r300 P 1 0 N\n" * 4
        inch = _HEADER + "#P 0.0651969 0.0688976 r11.811 P 1 0 N\n" * 4
        points = [(1.658, 1.75), (1.658, 1.75), (1.659, 1.75), (1.658, 1.75)]
        positions = {i: (662401 if i == 4 else 662400, 700000) for i in range(2, 6)}
        proof = Mock()
        proof.resolve.return_value = positions
        reader = Mock(return_value=proof)
        _verify(points, mm, inch, reg, reader)
        reader.assert_called_once_with()
        del positions[5]
        with self.assertRaisesRegex(ValueError, "多个不同"):
            _verify(points, mm, inch, reg, reader)

    def test_many_unrelated_coordinates_return_to_direct_conversion(self):
        scattered = [(i / 10, i / 10) for i in range(260)] + [(1, 1), (2, 2)]
        with patch.object(DrillRegistration, "_paired_xy", side_effect=_REG._paired_xy) as convert:
            _verify(scattered, *_inputs(scattered))
            self.assertEqual(convert.call_count, len(scattered))
        points = [(i / 10, 1) for i in range(2090)] + [(0, 1), (1, 1)]
        mm, inch = _inputs(points)
        _verify(points, mm, inch)
        with self.assertRaisesRegex(ValueError, "毫米与英寸坐标不一致"):
            _verify(points, mm, inch.rsplit("0.0393701", 1)[0] + "0.0000000 r11.811 P 1 0 N\n")
