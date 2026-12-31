"""两次选择的七对差分线回放，独立量测结果，不用规划器重新解释输出。"""

from itertools import combinations, pairwise
from unittest import TestCase

from shapely.geometry import LineString

from xytd_cam.modules.impedance.model import Line
from xytd_cam.modules.impedance.pairing import pair_lines
from xytd_cam.modules.impedance.planner import plan

# 从两份公制 3.5 Gerber 提取，平移到左下角为原点。每行由线宽及一次落笔的坐标对构成，
# 单位 0.01 μm。保留原顺序、画线方向、回描、0.26 μm 中心线缺口以及人工层末尾两条短斜线。
_BEFORE = (
    "12700 0 1450009 185573 1450009 194057 1441501 5411394 1441501 5443017 1441501 5451526 1450009 5637073 1450009",
    "12700 0 1399997 185573 1399997 194057 1408481 5425059 1408481 5443017 1408481 5451526 1399997 5637073 1399997",
    "12700 5637073 1250010 5451501 1250010 5443017 1258493 194057 1258493 185573 1250010 0 1250010",
    "12700 5637073 1299997 5451526 1299997 5443017 1291514 194057 1291514 185573 1299997 0 1299997",
    "12700 5637073 1550009 5451501 1550009 5443017 1558493 225705 1558493 194057 1558493 185573 1550009 0 1550009",
    "12700 0 1699997 185573 1699997 194057 1708480 5425059 1708480 5443017 1708480 5451501 1699997 5637073 1699997",
    "12700 5637073 1599997 5451526 1599997 5443017 1591513 212040 1591513",
    "12700 212014 1591513 194057 1591513 185573 1599997 0 1599997",
    "12700 0 1750009 185573 1750009 194057 1741500 5411394 1741500 5443017 1741500 5451526 1750009 5637073 1750009",
    "15240 0 200000 190653 200000 197867 192786 223850 192786 5439207 192786 5446446 200000 5637073 200000",
    "15240 238582 157226 256287 157226 197867 157226 190653 149987 0 149987",
    "15240 5637073 50013 5446446 50013 5439207 42774 197867 42774 190653 50013 0 50013",
    "15240 5637073 0 5446421 0 5439207 7214 197867 7214 190653 0 0 0",
    "15240 0 349987 190653 349987 197867 342773 5402936 342773 5439207 342773 5446446 350012 5637073 350012",
    "15240 0 299999 190653 299999 197867 307213 5417668 307213 5439207 307213 5446421 299999 5637073 299999",
    "15240 256287 157226 5439207 157226 5446446 149987 5637073 149987",
)

_AFTER = (
    "5500 0 1450009 185573 1450009 203040 1432490 5402384 1432490 5434007 1432490 5451526 1450009 5637073 1450009",
    "5500 0 1399997 185573 1399997 203067 1417491 5416050 1417491 5433980 1417491 5451526 1399997 5637073 1399997",
    "5500 5637073 1250010 5451501 1250010 5434007 1267504 203067 1267504 185573 1250010 0 1250010",
    "5500 5637073 1299997 5451526 1299997 5433981 1282504 203067 1282504 185573 1299997 0 1299997",
    "5500 5637073 1550009 5451501 1550009 5434007 1567503 203067 1567503 185573 1550009 0 1550009",
    "5500 0 1699997 185573 1699997 203067 1717490 5416050 1717490 5434007 1717490 5451501 1699997 5637073 1699997",
    "5500 5637073 1599997 5451526 1599997 5433980 1582503 203067 1582503 185573 1599997 0 1599997",
    "5500 0 1750009 185573 1750009 203040 1732490 5402384 1732490 5434007 1732490 5451526 1750009 5637073 1750009",
    "6000 0 200000 190653 200000 207647 183006 234631 183006 5429393 183006 5446446 200000 5637073 200000",
    "6000 267067 167006 207613 167006 190653 149987 0 149987",
    "6000 5637073 50013 5446446 50013 5429427 32994 207613 32994 190653 50013 0 50013",
    "6000 5637073 0 5446421 0 5429428 16994 207647 16994 190653 0 0 0",
    "6000 0 349987 190653 349987 207772 332868 5392031 332868",
    "6000 5392281 333118 5429552 333118 5446446 350012 5637073 350012",
    "6000 0 299999 190653 299999 207522 316868 5406763 316868",
    "6000 5407013 317118 5429302 317118 5446421 299999 5637073 299999",
    "6000 267067 167006 5429427 167006 5446446 149987 5637073 149987",
    "6000 5406763 316868 5407013 317118",
    "6000 5392031 332868 5392281 333118",
)


def _lines(strokes):
    for stroke in strokes:
        width, *xy = (int(value) / 100000 for value in stroke.split())
        for start, end in pairwise(zip(xy[::2], xy[1::2], strict=True)):
            yield Line(start, end, width)


def _edges(lines):
    return sorted((min(line.start, line.end), max(line.start, line.end)) for line in lines)


def _terminal_edges(lines):
    edges = _edges(lines)
    return (sorted((a, b) for a, b in edges if a[0] == 0),
            sorted((b, a) for a, b in edges if b[0] == 56.37073))


def _cross_section(lines, x):
    return sorted(a[1] for a, b in _edges(lines) if a[0] < x < b[0] and a[1] == b[1])


class ImpedanceSampleTests(TestCase):
    def test_e105_grid_before_clearance_check_and_repeat(self):
        """首轮实测 3.858466 被写成 3.858465 mm。先格点化再验铜，仍需保持原端点。"""
        for source, width, gap, count in ((.127, 55, 95, 4), (.1524, 60, 100, 3)):
            incoming = tuple(l for l in _lines(_BEFORE) if l.width == source)
            result = plan(incoming, width, gap, e105=True)
            self.assertFalse(result.issues)
            self.assertEqual(len(result.added), count * 10)
            self.assertEqual(_terminal_edges(result.added), _terminal_edges(incoming))
            centers = _cross_section(result.added, 20.)
            for i in range(0, len(centers), 2):
                self.assertAlmostEqual(centers[i+1]-centers[i], (width+gap)/1000, places=9)
            for line in result.added:
                for coord in line.start + line.end:
                    self.assertAlmostEqual(coord*400000, round(coord*400000), places=7)
            self.assertFalse(plan(result.added, width, gap, e105=True).removed)

    def test_original_topology(self):
        lines = tuple(_lines(_BEFORE))
        self.assertEqual(len(lines), 81)
        pairs, issues = pair_lines(lines)
        self.assertFalse(issues)
        self.assertEqual(len(pairs), 7)
        self.assertCountEqual((i for pair in pairs for trace in pair for i in trace.ids), range(81))
        left, right = _terminal_edges(lines)
        ends = [(a[0], b[0]) for a, b in zip(left, right, strict=True)]
        expected = list(zip(ends[::2], ends[1::2], strict=True))
        actual = [tuple(sorted((min(t.points), max(t.points)) for t in pair)) for pair in pairs]
        self.assertCountEqual(actual, expected)

    def test_two_batches_with_unselected_copper(self):
        original, manual = tuple(_lines(_BEFORE)), tuple(_lines(_AFTER))
        self.assertEqual(len(manual), 80)
        self.assertEqual(_terminal_edges(original), _terminal_edges(manual))
        # 手工层的一对在两条微斜线之间短暂增距，不能把残留复制到输出。
        sampled = _cross_section(manual, 54.0)
        self.assertAlmostEqual(sampled[5] - sampled[4] - 0.060, 0.10250)
        layer = original
        for old, width, gap, count in ((0.127, 55, 95, 4), (0.1524, 60, 100, 3)):
            selected = tuple(line for line in layer if line.width == old)
            obstacles = tuple(line for line in layer if line.width != old)
            result = plan(selected, width, gap, obstacles)
            self.assertFalse(result.issues)
            self.assertEqual(len(result.pairs), count)
            self.assertCountEqual(result.removed, range(len(selected)))
            self.assertEqual({line.width for line in result.added}, {width / 1000})
            reference = tuple(line for line in manual if line.width == width / 1000)
            self._verify_routes(selected, result.added, reference, gap)
            repeat = plan(result.added, width, gap, obstacles)
            self.assertEqual(len(repeat.pairs), count)
            self.assertFalse(repeat.issues or repeat.added or repeat.removed)
            layer = obstacles + result.added
        self.assertEqual(_terminal_edges(layer), _terminal_edges(original))
        self.assertEqual(_cross_section(layer, 54.0), _cross_section(layer, 20.0))

    def test_manual_step_cleanup(self):
        original = tuple(line for line in _lines(_BEFORE) if line.width == 0.1524 and line.start[1] > 2.9)
        manual = tuple(line for line in _lines(_AFTER) if line.width == 0.06 and line.start[1] > 2.9)
        result = plan(manual, 60, 100)
        self.assertFalse(result.issues)
        retained = tuple(line for i, line in enumerate(manual) if i not in result.removed)
        self._verify_routes(original, retained + result.added, manual, 100, transitions=manual)

    def _verify_routes(self, original, result, reference, gap, transitions=None):
        lhs, rhs = _terminal_edges(original)
        self.assertEqual(_terminal_edges(result), (lhs, rhs))
        old = _cross_section(original, 20.0)
        manual = _cross_section(reference, 20.0)
        new = _cross_section(result, 20.0)
        self.assertEqual(len(new), len(lhs))
        for i in range(0, len(new), 2):
            self.assertAlmostEqual(new[i + 1] - new[i] - result[0].width, gap / 1000, delta=1e-6)
            center = (old[i] + old[i + 1]) / 2
            self.assertAlmostEqual((new[i] + new[i + 1]) / 2, center, delta=1e-6)
            # 人工层第三对主段中线比原中心低 1.25 μm，程序应保持原中心。
            correction = 0.00125 if 3.2 < center < 3.3 else 0
            for j in (i, i + 1):
                self.assertAlmostEqual(new[j], manual[j] + correction, delta=0.0000101)
        # 独立跟踪 5 段链（固定边、过渡、主段、过渡、固定边），不允许残留回描和微台阶。
        edges = _edges(result)
        self.assertTrue(all(a[0] < b[0] for a, b in edges))
        next_node = dict(edges)
        self.assertEqual(len(next_node), len(edges))
        diagonal = {}
        for a, b in _edges(transitions or original):
            if a[1] != b[1]:
                diagonal[a], diagonal[b] = b, a
        paths = []
        for left, right, y in zip(lhs, rhs, new, strict=True):
            points = [left[0]]
            for _ in range(5):
                points.append(next_node.pop(points[-1]))
            self.assertEqual(points[:2], list(left))
            self.assertEqual(points[-2:], list(reversed(right)))
            self.assertEqual((points[2][1], points[3][1]), (y, y))
            for (x0, y0), (x1, y1) in ((points[1], points[2]), (points[-2], points[-3])):
                x2, y2 = diagonal[x0, y0]
                self.assertAlmostEqual(x1, x0 + (x2 - x0) * (y1 - y0) / (y2 - y0), delta=1e-6)
            paths.append(LineString(points))
        self.assertFalse(next_node)
        for a, b in combinations(paths, 2):
            self.assertGreater(a.distance(b), result[0].width)
