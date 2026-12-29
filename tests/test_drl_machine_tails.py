"""独立机台按展平源序逐刀核对尾孔，原机台保持每段末孔判据。"""

from collections import Counter
import unittest

from xytd_cam.modules.drl.compare import wrong_tails
from xytd_cam.modules.drl.basics import DrlFile, DrlOperation, DrlSection, DrlTool


def _file(*parts):
    tools = {name: DrlTool(name, 200 + i, i) for i, (name, _) in enumerate(parts)}
    sections = []
    for name, xs in parts:
        ops = tuple(DrlOperation(i, (abs(x), 0), (99, 0) if x < 0 else None) for i, x in enumerate(xs))
        sections.append(DrlSection(tools[name], 1, ops))
    return DrlFile("synthetic", (), tuple(tools.values()), tuple(sections))


_A = ("T01", (3, 0), None)
_B = ("T01", (2, 0), None)
_C = ("T02", (6, 0), None)
_D = ("T02", (5, 0), None)


class MachineTailTests(unittest.TestCase):
    def test_interleaved_source_order_and_ordinary_prefix(self):
        tails = Counter((_A, _C, _B, _D))
        for prefix in ((1, 4), (4, 1), (-4,), ()):
            drl = _file(("T02", [6, 5]), ("T01", [*prefix, 3, 2]))
            self.assertEqual(wrong_tails(drl, tails, ordered=True), Counter())
            self.assertEqual(wrong_tails(drl, tails, ordered=False), Counter((_A, _C)))
        self.assertEqual(tails, Counter((_A, _C, _B, _D)))

    def test_reversal_interleaving_missing_duplicate_and_slot_replacement(self):
        for xs in ([2, 3], [3, 1, 2], [3, 2, 1], [3], [2], [3, 2, 3, 2], [2, 3, 2], [-3, 2], [3, -2]):
            with self.subTest(xs=xs):
                wrong = wrong_tails(_file(("T01", xs)), Counter((_A, _B)), ordered=True)
                self.assertTrue(wrong)
                self.assertLessEqual(wrong, Counter((_A, _B)))

    def test_only_one_section_per_marked_tool(self):
        tails = Counter((_A, _B))
        split = _file(("T01", [3]), ("T02", [6]), ("T01", [2]))
        self.assertEqual(wrong_tails(split, tails, ordered=False), Counter())
        self.assertEqual(wrong_tails(split, tails, ordered=True), tails)
        segmented = _file(("T01", [1]), ("T01", [3, 2]))
        self.assertEqual(wrong_tails(segmented, tails, ordered=True), tails)
        self.assertEqual(wrong_tails(_file(("T02", [3, 2])), tails, ordered=True), tails)

    def test_duplicate_source_or_product_centre_is_not_a_unique_tail(self):
        drl = _file(("T01", [3, 3]))
        self.assertEqual(wrong_tails(drl, Counter((_A, _A)), ordered=True), Counter((_A, _A)))
        self.assertEqual(wrong_tails(drl, Counter((_A,)), ordered=True), Counter((_A,)))
        self.assertFalse(wrong_tails(drl, Counter((_A,)), ordered=False))
        same = _file(("T01", [3]), ("T02", [3]))
        self.assertEqual(wrong_tails(same, Counter((_A,)), ordered=True), Counter((_A,)))
        marked = Counter((_A, ("T02", (3, 0), None)))
        self.assertEqual(wrong_tails(same, marked, ordered=True), marked)

    def test_single_hole_and_unmarked_tools(self):
        drl = _file(("T01", [3]), ("T02", [5, 6]))
        self.assertFalse(wrong_tails(drl, Counter(), ordered=True))
        for ordered in (False, True):
            self.assertFalse(wrong_tails(drl, Counter((_A, _C)), ordered=ordered))
            self.assertEqual(wrong_tails(drl, Counter((_A, _D)), ordered=ordered), Counter((_D,)))
