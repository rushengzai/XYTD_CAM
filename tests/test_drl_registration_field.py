"""V3.49 合成工单的平移消歧、涨缩注册与逐孔拒交。输入不从钻带反算。"""

import unittest
from decimal import Decimal
from unittest.mock import Mock

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.verify import DrillRegistration, DrillRepeat, verify_drl


_SOURCE = "### Layer - f01 features data ###\n"
_FLAT = "### Layer - f01_ features data ###\n"
_START = "M48\nMETRIC,LZ\nVER,1\nFMAT,2\n"
_BODY = "DETECT,ON\nATC,ON\n%\nG93X0Y0\nT01\n"
_TABLE = """set ncrepTOOL=(1 2 3)
set ncrepSIZE=(200 300 400)
set ncrepFINISH_SIZE=(-1 -1 -1)
set ncrepSHAPE=(hole hole hole)
set ncrepTYPE=(Plate Plate Plate)
set ncrepHITS=(1 1 1)
set ncrepSTEP=(.overlay .overlay .overlay)
"""


def _registration(width, height, sx, sy, angle, mirror):
    limits = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0",
                  gPROF_LIMITSxmax=str(width), gPROF_LIMITSymax=str(height))
    return DrillRegistration.from_profile(limits, sx, sy, angle, mirror)


def _profile_points(sx, sy, angle, mirror):
    # 本组源点是整数毫米，五位倍率乘积恰好落在网格上，且均远离半微米边界。
    # 单位 0.01 µm，直接按涨缩后的矩形各边到孔的距离计算，槽保留方向。
    for x, y in ((1, 1), (2, 1), (4, 1), (5, 1), (2, 3)):
        left, right = x * sx, (8 - x) * sx
        bottom, top = y * sy, (5 - y) * sy
        a, b = {
            0: (right if mirror else left, bottom),
            90: (top if mirror else bottom, right),
            180: (left if mirror else right, top),
            270: (bottom if mirror else top, left),
        }[angle]
        yield (a + 50) // 100, (b + 50) // 100


def _drill(points):
    first, second, start, end, last = (
        f"X{x // 1000}.{x % 1000:03d}Y{y // 1000}.{y % 1000:03d}" for x, y in points
    )
    text = (_START + "T01C0.300\nT02C0.400\nT03C0.500\n" + _BODY
            + f"{first}\n{second}\nT02\n{start}G85{end}\nT03\n{last}\nM30\n")
    return parse_drl(text.encode("ascii"))


class FieldRegistrationTests(unittest.TestCase):
    def test_single_child_translation_requires_dual_unit_proof(self):
        reg = _registration(14, 8, "1.00151", "1.0000", 0, False)
        local_mm = "#P 11 3 r300 P 1 0 N"
        local_inch = "#P 0.4330709 0.1181102 r11.811 P 1 0 N"
        mm = _FLAT + "#P 1.656 0.75 r200 P 1 0 N\n#P 3.4 2 r400 P 2 0 N\n" + local_mm
        inch = (_FLAT + "#P 0.0651969 0.0295276 r7.874 P 1 0 N\n"
                "#P 0.1338583 0.0787402 r15.748 P 2 0 N\n" + local_inch)
        sr = {"gSR" + k: [v] for k, v in dict(step="set", nx="1", ny="1", xa="1.4", ya="0",
                                               dx="0", dy="0", angle="0", mirror="no").items()}
        proof = DrillRepeat(
            sr, dict(sr, gSRxa=["0.0551181"]),
            _SOURCE + "#P 0.256 0.75 r200 P 1 0 N\n#P 2 2 r400 P 2 0 N",
            _SOURCE + "#P 0.0100787 0.0295276 r7.874 P 1 0 N\n#P 0.0787402 0.0787402 r15.748 P 2 0 N",
            _SOURCE + local_mm, _SOURCE + local_inch,
        )

        def check(first, reader=None):
            text = (_START + "T01C0.200\nT02C0.300\nT03C0.400\n" + _BODY
                    + f"X{first}Y0.750\nT02\nX11.017Y3.000\nT03\nX3.405Y2.000\nM30\n")
            verify_drl(parse_drl(text.encode("ascii")), "f01_", mm, _TABLE, reg,
                       inch_features=inch, read_repeat=reader)

        for first in ("1.658", "1.659"):
            with self.subTest(first=first), self.assertRaisesRegex(ValueError, "多个不同的加工位置"):
                check(first)
        reader = Mock(return_value=proof)
        check("1.658", reader)
        reader.assert_called_once_with()
        reader.reset_mock()
        with self.assertRaisesRegex(ValueError, "孔位.*缺 1 条，多 1 条"):
            check("1.659", reader)
        reader.assert_called_once_with()

    def test_scaled_profile_and_directed_slot(self):
        mm = (_FLAT + "#P 1 1 r300 P 1 0 N\n#P 2 1 r300 P 1 0 N\n"
              "#P 2 3 r500 P 3 0 N\n#L 4 1 5 1 r400 P 2")
        inch = (_FLAT + "#P 0.0393701 0.0393701 r11.811 P 1 0 N\n"
                "#P 0.0787402 0.0393701 r11.811 P 1 0 N\n"
                "#P 0.0787402 0.1181102 r19.685 P 3 0 N\n"
                "#L 0.1574803 0.0393701 0.1968504 0.0393701 r15.748 P 2")
        table = (_TABLE.replace("200 300 400", "300 400 500").replace("hole hole hole", "hole slot hole")
                 .replace("HITS=(1 1 1)", "HITS=(2 1 1)"))
        # 实测中转坐标仅作反例。每行依次为两个圆孔、有向槽首尾、末孔，单位 µm。
        rejected = {
            "ny": ((6990, 1020), (5980, 1020), (3960, 1020), (2950, 1020), (5980, 3060)),
            "nx": ((1020, 6990), (1020, 5980), (1020, 3960), (1020, 2950), (3060, 5980)),
            "nr": ((3980, 6990), (3980, 5980), (3980, 3960), (3980, 2950), (1940, 5980)),
            "na": ((6990, 3980), (5980, 3980), (3960, 3980), (2950, 3980), (5980, 1940)),
            "nb": ((1010, 3980), (2020, 3980), (4040, 3980), (5050, 3980), (2020, 1940)),
            "nd": ((3980, 1010), (3980, 2020), (3980, 4040), (3980, 5050), (1940, 2020)),
            "nv": ((3980, 7010), (3980, 6020), (3980, 4040), (3980, 3050), (1940, 6020)),
        }
        for tag, angle, mirror in (
            ("nc", 0, False), ("nm", 90, True), ("ns", 0, False), ("ny", 0, True),
            ("nx", 90, False), ("nr", 90, True), ("na", 180, False), ("nb", 180, True),
            ("nd", 270, False), ("ne", 270, True), ("nv", 90, True),
        ):
            with self.subTest(tag=tag):
                sx, sy = ("1.0000", "1.0000") if tag in ("nc", "nm") else ("1.01001", "1.02003")
                if tag == "nv":
                    sx = "0.98999"
                reg = _registration(8, 5, sx, sy, angle, mirror)
                points = _profile_points(int(Decimal(sx) * 100000), int(Decimal(sy) * 100000), angle, mirror)
                verify_drl(_drill(points), "f01_", mm, table, reg, inch_features=inch)
                if tag in rejected:
                    with self.assertRaisesRegex(ValueError, "孔位.*缺 4 条，多 4 条"):
                        verify_drl(_drill(rejected[tag]), "f01_", mm, table, reg, inch_features=inch)

    def test_integer_micron_shift_fails_at_1_050_mm(self):
        # 离线构造。涨缩后板宽 3232032 格，孔位 424204 格。整数补偿丢掉 32 格。
        reg = _registration(8, 5, "1.01001", "1.02003", 0, True)
        self.assertEqual(reg.lt_point(420000, 400000), (7020, 1020))
        self.assertEqual((3200000 + 80 * 400 - 424204 + 200) // 400, 7019)
        table = ("set ncrepTOOL=(1)\nset ncrepSIZE=(300)\nset ncrepFINISH_SIZE=(-1)\n"
                 "set ncrepSHAPE=(hole)\nset ncrepTYPE=(Plate)\nset ncrepHITS=(1)\nset ncrepSTEP=(.overlay)\n")

        def check(x):
            text = _START + "T01C0.300\n" + _BODY + f"X{x}Y1.020\nM30\n"
            verify_drl(parse_drl(text.encode("ascii")), "f01_", _FLAT + "#P 1.05 1 r300 P 1 0 N",
                       table, reg, inch_features=_FLAT + "#P 0.0413386 0.0393701 r11.811 P 1 0 N")

        check("7.020")
        with self.assertRaisesRegex(ValueError, "孔位.*缺 1 条，多 1 条"):
            check("7.019")
