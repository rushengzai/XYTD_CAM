"""钻带双单位核验整数微米化：比特级精度回归与 50,000 孔性能基准测试。"""

from __future__ import annotations

import gc
import random
import re
import time
import unittest
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from itertools import product, zip_longest
from statistics import median

if __package__:
    from .perf_worker import isolated_benchmark
else:
    from perf_worker import isolated_benchmark

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.registration import (
    AmbiguousPosition,
    DrillRegistration,
    _PER_INCH,
    _PER_MM,
    _axis_ticks,
    _axis_ticks_decimal,
    _check_mm_mil,
    _decimal,
    _lt_um,
    _lt_um_decimal,
    _mm_matches_mil_scaled,
    _parse_scaled12,
    _um,
)
from xytd_cam.modules.drl.verify import _feature, verify_drl

_LIMITS = dict(
    gPROF_LIMITSxmin="0",
    gPROF_LIMITSymin="0",
    gPROF_LIMITSxmax="600",
    gPROF_LIMITSymax="600",
)
_HEADER = "### Layer - f01_ features data ###\n"
_TABLE_TMPL = (
    "set ncrepTOOL=(1)\n"
    "set ncrepSIZE=({size})\n"
    "set ncrepHITS=({hits})\n"
    "set ncrepSHAPE=({shape})\n"
    "set ncrepTYPE=(Plate)\n"
    "set ncrepFINISH_SIZE=(-1)\n"
    "set ncrepSTEP=(.overlay)\n"
)


def _ref_orient(reg: DrillRegistration, x, y, width, height):
    if reg.angle == 90:
        x, y = y, width - x
    elif reg.angle == 180:
        x, y = width - x, height - y
    elif reg.angle == 270:
        x, y = height - y, x
    if reg.mirror:
        x = (height if reg.angle in (90, 270) else width) - x
    return x, y


def _ref_point(reg: DrillRegistration, x_mm: str, y_mm: str):
    x, y = _decimal(x_mm, "X") * reg.x_scale, _decimal(y_mm, "Y") * reg.y_scale
    x, y = _ref_orient(reg, x, y, reg.width, reg.height)
    return _um(x * 1000), _um(y * 1000)


def _ref_lt_point(reg: DrillRegistration, x: int, y: int):
    x, y = int(x * reg.x_scale), int(y * reg.y_scale)
    width, height = int(reg.width * _PER_MM), int(reg.height * _PER_MM)
    x, y = _ref_orient(reg, x, y, width, height)
    return _lt_um_decimal(x), _lt_um_decimal(y)


def _ref_paired_point(reg: DrillRegistration, mm, inch):
    xs, ys = (_axis_ticks_decimal(m, i) for m, i in zip(mm, inch))
    points = {_ref_lt_point(reg, x, y) for x, y in product(xs, ys)}
    if len(points) != 1:
        raise AmbiguousPosition("双单位坐标存在多个不同的加工位置，无法唯一核验。")
    return points.pop()


def _ref_verify_paired_holes_decimal(drl, layer: str, features: str, inch_features: str, reg: DrillRegistration):
    """复现改造前纯 Decimal + 内联正则热循环，用于 50,000 孔同批对照计时。"""
    mm_it = iter(features.splitlines())
    in_it = iter(inch_features.splitlines())
    next(mm_it)
    next(in_it)
    expected = Counter()
    for line, inch in zip_longest(mm_it, in_it):
        if not line or not line.strip():
            continue
        body, _, attrs = line.partition(";")
        other, _, other_attrs = inch.partition(";")
        parts = re.sub(r"^#\d+\s+", "", body.strip()).split()
        imperial = re.sub(r"^#\d+\s+", "", other.strip()).split()
        if (len(imperial) != len(parts) or imperial[0] != parts[0]
                or imperial[4:] != parts[4:] or attrs != other_attrs
                or other.split()[0] != body.split()[0]):
            raise ValueError("双单位图元类型、编号或属性不一致。")
        if not re.fullmatch(r"r[0-9.]+", parts[3]):
            raise ValueError("刀具符号不支持。")
        raw = _decimal(parts[3][1:], "图元刀径")
        _decimal(parts[6], "圆孔角度")
        mil = _decimal(imperial[3][1:], "英制图元刀径")
        if (raw / Decimal("25.4")).quantize(Decimal(".001"), rounding=ROUND_HALF_UP) != mil:
            raise ValueError("双单位图元刀径不一致。")
        start = _ref_paired_point(reg, parts[1:3], imperial[1:3])
        expected[("T01", start, None)] += 1
    actual = Counter((s.tool.number, op.start, op.end) for s in drl.sections for op in s.operations)
    if expected - actual or actual - expected:
        raise ValueError("参考核验差集非空。")


def _capture(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as exc:  # noqa: BLE001
        return ("err", type(exc), str(exc))


def _measure_pairs(reference, current, *, clock=time.perf_counter, collect=gc.collect):
    """固定六对样本，双方各先测三次。计时前同等回收，计时期间保留正常 GC。"""
    checks = (reference, current)
    samples = ([], [])
    for index in (0, 1, 1, 0) * 3:
        collect()
        start = clock()
        checks[index]()
        samples[index].append(clock() - start)
    return samples


class PairedTimingTests(unittest.TestCase):
    def test_balanced_order_keeps_all_samples(self):
        events = []
        ticks = iter(t for i in range(12) for t in (100 * i, 100 * i + i + 1))

        def clock():
            events.append("T")
            return next(ticks)

        old, new = _measure_pairs(
            lambda: events.append("R"), lambda: events.append("N"),
            clock=clock, collect=lambda: events.append("G"),
        )
        self.assertEqual("".join(events), "".join(f"GT{op}T" for op in "RNNR" * 3))
        self.assertEqual(old, [1, 4, 5, 8, 9, 12])
        self.assertEqual(new, [2, 3, 6, 7, 10, 11])

    def test_verification_error_stops_sampling(self):
        def fail():
            calls.append("fail")
            raise ValueError("孔位不符")

        def ok():
            calls.append("ok")

        for checks, expected in (((fail, ok), ["fail"]), ((ok, fail), ["ok", "fail"])):
            calls = []
            with self.assertRaisesRegex(ValueError, "孔位不符"):
                _measure_pairs(*checks, clock=lambda: 0, collect=lambda: None)
            self.assertEqual(calls, expected)


class DrillVerifyPerfAndPrecisionTests(unittest.TestCase):
    def test_half_micron_boundaries_and_rejection(self):
        # 1) NC 刀表半微米拒止
        drl = parse_drl(
            b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.202\nDETECT,ON\nATC,ON\n%\n"
            b"G93X0Y0\nT01\nX1.000Y1.000\nM30\n"
        )
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        for bad_size in ("201.5", "0.5", "400.5", "1299.5"):
            table = _TABLE_TMPL.format(size=bad_size, hits=1, shape="hole")
            with self.subTest(size=bad_size), self.assertRaisesRegex(ValueError, "半微米"):
                verify_drl(drl, "f01_", _HEADER + f"#P 1 1 r{bad_size} P 0 0 N\n", table, reg)

        # 2) _lt_um 在正负半微米及其 ±1 tick 邻域与纯 Decimal 参考 100% 比特级一致
        critical_ticks = [
            0, 1, -1, 199, 200, 201, -199, -200, -201,
            599, 600, 601, -599, -600, -601,
            89410199, 89410200, 89410201,  # 223.5255 mm 实测边界
            -89410199, -89410200, -89410201,
            10**12 - 200, 10**12, 10**12 + 200, -(10**12 + 200),
        ]
        rng = random.Random(101)
        for _ in range(300):
            base = rng.randint(-500000, 500000) * 400 + 200
            critical_ticks.extend((base - 1, base, base + 1))
        for ticks in critical_ticks:
            self.assertEqual(_lt_um(ticks), _lt_um_decimal(ticks), f"ticks={ticks}")

    def test_negative_coords_zero_and_signed_zero_equivalence(self):
        regs = [
            DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False),
            DrillRegistration.from_profile(_LIMITS, "1.00001", "1.0003", 0, False),
            DrillRegistration.from_profile(_LIMITS, "1.0001", "0.9997", 90, True),
            DrillRegistration.from_profile(_LIMITS, "0.9999", "1.0002", 180, False),
            DrillRegistration.from_profile(_LIMITS, "1.0002", "1.0001", 270, True),
        ]
        mm_cases = [
            "0", "-0", "0.0", "-0.0", "-0.0000000", "0.0005", "-0.0005",
            "-0.0000025", "0.0000025", "-12.345", "-223.5255", "-50.15",
            ".5", "-.5", "0.0000001", "-0.0000001",
        ]
        for reg in regs:
            for xm in mm_cases:
                ym = mm_cases[-1 - mm_cases.index(xm)]
                self.assertEqual(_capture(reg.point, xm, ym), _capture(_ref_point, reg, xm, ym))
        axis_pairs = [
            ("0", "0"), ("-0", "0"), ("0", "-0.0"), ("-0.0", "-0.0000000"),
            ("-0.0000025", "-0.0000001"), ("0.0000025", "0.0000001"),
            ("-25.4", "-1.0000000"), ("-12.345", "-0.4860236"),
            ("-223.5255", "-8.8002165"), ("-0.0000001", "-0.0000000"),
            ("-165", "-6.4961000"), ("-1", "-0.0393701"),
        ]
        reg = regs[1]
        for mm_v, in_v in axis_pairs:
            self.assertEqual(_capture(_axis_ticks, mm_v, in_v), _capture(_axis_ticks_decimal, mm_v, in_v))
            self.assertEqual(
                _capture(reg.paired_point, (mm_v, "0"), (in_v, "0")),
                _capture(_ref_paired_point, reg, (mm_v, "0"), (in_v, "0")),
            )
            self.assertEqual(
                _capture(reg._paired_xy, mm_v, "0", in_v, "0", True),
                _capture(_ref_paired_point, reg, (mm_v, "0"), (in_v, "0")),
            )

    def test_inch_mm_25_4_rounding_and_0_508_tolerance_boundaries(self):
        # 25.4 换算临界（含精确 .xxx5 半位、微扰上下界、极小值与非法值）
        pairs = [
            ("0.0127", "0.001"), ("0.0127", "0.000"),
            ("0.012699999", "0.000"), ("0.012699999", "0.001"),
            ("0.0381", "0.002"), ("0.0381", "0.001"),
            ("0.0001", "0"), ("0.0001", "0.000"),
            ("201", "7.913"), ("201", "7.914"),
            ("501.88", "19.759"), ("501.88", "19.760"),
            ("1482.52", "58.367"), ("1482.52", "58.368"),
            ("1299.97", "51.18"), ("1299.97", "51.180"), ("1299.97", "51.181"),
            ("1300", "51.181"), ("1300", "51.18"),
            ("201", "7.9130001"), ("201", "-7.913"),
        ]
        for mm_txt, mil_txt in pairs:
            mm_dec = Decimal(mm_txt)
            ref_ok = (mm_dec / Decimal("25.4")).quantize(Decimal(".001"), rounding=ROUND_HALF_UP) == Decimal(mil_txt)
            mm_s, mil_s = _parse_scaled12(mm_txt), _parse_scaled12(mil_txt)
            self.assertIsNotNone(mm_s)
            self.assertIsNotNone(mil_s)
            self.assertEqual(_mm_matches_mil_scaled(mm_s, mil_s), ref_ok, (mm_txt, mil_txt))
            if ref_ok:
                _check_mm_mil(mm_txt, mil_txt, mm_dec, "英制", "不一致")
            else:
                with self.assertRaisesRegex(ValueError, "不一致"):
                    _check_mm_mil(mm_txt, mil_txt, mm_dec, "英制", "不一致")

        # 0.508 网格容差与整微米 ±12 简写边界（含双候选触发 AmbiguousPosition）
        reg = DrillRegistration.from_profile(_LIMITS, "1.00001", "1.0003", 0, False)
        tol_cases = [
            ("50.15", "1.9744094"),   # 跨舍入边界双候选
            ("1", "0.0393701"),
            ("1", "0.0393700"),
            ("1", "0.0393713"),       # +12.5 ticks 附近
            ("1", "0.0393714"),       # 超出 ±12 简写范围
            ("1.0000025", "0.0393702"),
            ("1.0000025", "0.0393701"),
            ("1.0000025", "0.0393703"),
        ]
        for mm_v, in_v in tol_cases:
            self.assertEqual(_capture(_axis_ticks, mm_v, in_v), _capture(_axis_ticks_decimal, mm_v, in_v))
            self.assertEqual(
                _capture(reg._paired_xy, mm_v, "1", in_v, "0.0393701", True),
                _capture(_ref_paired_point, reg, (mm_v, "1"), (in_v, "0.0393701")),
            )

    def test_r51_18_slot_conversion_and_mixed_features(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        drl = parse_drl(
            b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.201\nT02C1.300\nDETECT,ON\nATC,ON\n%\n"
            b"G93X0Y0\nT01\nX1.000Y1.000\nX2.000Y2.000\nT02\nX1.000Y1.000G85X2.000Y2.000\nM30\n"
        )
        table = (
            "set ncrepTOOL=(1 2)\nset ncrepSIZE=(201 1300)\nset ncrepHITS=(2 1)\n"
            "set ncrepSHAPE=(hole slot)\nset ncrepTYPE=(Plate Plate)\n"
            "set ncrepFINISH_SIZE=(-1 1300)\nset ncrepSTEP=(.overlay .overlay)\n"
        )
        mm = _HEADER + "#P 1 1 r201 P 0 0 N\n#P 2 2 r201 P 0 0 N\n#L 1 1 2 2 r1299.97 P 7\n"
        inch = _HEADER + (
            "#P 0.0393701 0.0393701 r7.913 P 0 0 N\n"
            "#P 0.0787402 0.0787402 r7.913 P 0 0 N\n"
            "#L 0.0393701 0.0393701 0.0787402 0.0787402 r51.18 P 7\n"
        )
        source = (
            "set gTOOLdrill_size=(201 1299.97)\nset gTOOLfinish_size=(201 1299.97)\n"
            "set gTOOLshape=(hole slot)\nset gTOOLtype=(plated plated)\n"
            "set gTOOLtype2=(standard standard)\nset gTOOLcount=(2 1)\n"
            "set gTOOLmin_tol=(0 0)\nset gTOOLmax_tol=(0 0)\n"
        )
        verify_drl(drl, "f01_", mm, table, reg, inch_features=inch, source_tools=source)
        with self.assertRaisesRegex(ValueError, "刀径不一致"):
            verify_drl(drl, "f01_", mm, table, reg, inch_features=inch.replace("r51.18", "r51.181"), source_tools=source)
        with self.assertRaisesRegex(ValueError, "镀别"):
            verify_drl(drl, "f01_", mm.replace("P 7", "P 7;.drill=non_plated"), table, reg,
                       inch_features=inch.replace("P 7", "P 7;.drill=non_plated"), source_tools=source)

    def test_scientific_notation_and_malformed_fallback(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1.0001", "1.0003", 0, False)
        bad_tokens = [
            "1e-3", "1E2", "-2.5e1", "+1.0", "1.", ".", "-", "", "NaN", "Inf",
            "12345678901", "0.1234567890123", "1_000", " 1.0", "١.٢", "1.2.3",
        ]
        for token in bad_tokens:
            self.assertIsNone(_parse_scaled12(token), f"token={token!r}")
            self.assertEqual(_capture(_axis_ticks, token, "0"), _capture(_axis_ticks_decimal, token, "0"))
            self.assertEqual(_capture(_axis_ticks, "1", token), _capture(_axis_ticks_decimal, "1", token))
            self.assertEqual(_capture(reg.point, token, "1"), _capture(_ref_point, reg, token, "1"))
            self.assertEqual(
                _capture(reg._paired_xy, token, "1", "0.0393701", "0.0393701", token.isascii()),
                _capture(_ref_paired_point, reg, (token, "1"), ("0.0393701", "0.0393701")),
            )
        # 科学计数法符号回退与异常类型一致
        with self.assertRaises(ValueError):
            _feature("#P 1 1 r2e2 P 0 0 N", reg, "#P 0.0393701 0.0393701 r7.913 P 0 0 N")
        with self.assertRaisesRegex(ValueError, "英制图元刀径"):
            _feature("#P 1 1 r201 P 0 0 N", reg, "#P 0.0393701 0.0393701 r7.913e0 P 0 0 N")

    def test_random_corpus_bit_exact_equivalence(self):
        rng = random.Random(20261225)
        regs = [
            DrillRegistration.from_profile(_LIMITS, sx, sy, angle, mirror)
            for sx, sy in (("1", "1"), ("1.0001", "1.0003"), ("0.99985", "1.00015"))
            for angle in (0, 90, 180, 270)
            for mirror in (False, True)
        ]
        for i in range(4000):
            reg = regs[i % len(regs)]
            mode = i % 5
            if mode == 0:
                # 精确整微米简写（含 ±12 偏移）
                tx_true = rng.randint(-100000, 500000) * 400 + rng.randint(-12, 12)
                tx_mm = round(tx_true / 400) * 400
                ty_true = rng.randint(-100000, 500000) * 400 + rng.randint(-12, 12)
                ty_mm = round(ty_true / 400) * 400
            elif mode == 1:
                # 精确半微米边界
                tx_true = tx_mm = rng.randint(-200000, 500000) * 400 + 200
                ty_true = ty_mm = rng.randint(-200000, 500000) * 400 + 200
            else:
                # 全网格任意 tick
                tx_true = tx_mm = rng.randint(-50000000, 200000000)
                ty_true = ty_mm = rng.randint(-50000000, 200000000)
            mx = f"{tx_mm / 400000:.7f}".rstrip("0").rstrip(".") or "0"
            my = f"{ty_mm / 400000:.7f}".rstrip("0").rstrip(".") or "0"
            ix = f"{tx_true / 10160000:.7f}"
            iy = f"{ty_true / 10160000:.7f}"
            if i % 97 == 0:
                ix = f"{(tx_true + 15) / 10160000:.7f}"  # 故意制造不一致异常
            self.assertEqual(_capture(_axis_ticks, mx, ix), _capture(_axis_ticks_decimal, mx, ix))
            self.assertEqual(_capture(reg.point, mx, my), _capture(_ref_point, reg, mx, my))
            self.assertEqual(
                _capture(reg._paired_xy, mx, my, ix, iy, True),
                _capture(_ref_paired_point, reg, (mx, my), (ix, iy)),
            )

    @isolated_benchmark
    def test_50000_holes_dual_unit_speedup_and_accuracy(self):
        count = 50000
        reg = DrillRegistration.from_profile(_LIMITS, "1.0001", "1.0003", 0, False)
        mm_lines = ["### Layer - f01_ features data ###"]
        inch_lines = ["### Layer - f01_ features data ###"]
        drl_lines = [
            "M48", "METRIC,LZ", "VER,1", "FMAT,2", "T01C0.201",
            "DETECT,ON", "ATC,ON", "%", "G93X0Y0", "T01",
        ]
        for i in range(count):
            x_ticks = 400000 + (i % 500) * 400050
            y_ticks = 400000 + (i // 500) * 500000
            x_mm = f"{x_ticks / 400000:.7f}".rstrip("0").rstrip(".")
            y_mm = f"{y_ticks / 400000:.7f}".rstrip("0").rstrip(".")
            x_in = f"{x_ticks / 10160000:.7f}"
            y_in = f"{y_ticks / 10160000:.7f}"
            mm_lines.append(f"#P {x_mm} {y_mm} r201 P 0 0 N")
            inch_lines.append(f"#P {x_in} {y_in} r7.913 P 0 0 N")
            ux, uy = reg.lt_point(x_ticks, y_ticks)
            drl_lines.append(f"X{ux / 1000:.3f}Y{uy / 1000:.3f}")
        drl_lines.append("M30")
        mm_text = "\n".join(mm_lines) + "\n"
        inch_text = "\n".join(inch_lines) + "\n"
        drl = parse_drl(("\n".join(drl_lines) + "\n").encode("ascii"))
        table = _TABLE_TMPL.format(size="201", hits=count, shape="hole")

        old, new = _measure_pairs(
            lambda: _ref_verify_paired_holes_decimal(drl, "f01_", mm_text, inch_text, reg),
            lambda: verify_drl(drl, "f01_", mm_text, table, reg, inch_features=inch_text),
        )
        old_sec, new_sec = median(old), median(new)
        speedup = old_sec / new_sec
        detail = (
            f"中位 old={old_sec:.4f}s new={new_sec:.4f}s speedup={speedup:.2f}x，"
            f"各轮秒数 old={[round(t, 4) for t in old]} new={[round(t, 4) for t in new]}"
        )
        self.assertGreaterEqual(
            speedup, 4.0,
            f"50,000 孔双单位核验提速不足：{detail}",
        )


if __name__ == "__main__":
    unittest.main()
