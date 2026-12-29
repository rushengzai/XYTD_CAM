"""单选与全选的跨层网络结论，使用独立的全层同精度建铜对照。"""

import math
import unittest
from itertools import combinations

from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.geometry import build_layer
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.contracts import LayerMeta


def _pair(symbol, x=".0239729"):
    return f"#P 0 0 {symbol} P 0\n#P {x} .0008562 {symbol} P 0"


def _bridge(x=".0239729", drill="r10"):
    top = _pair("r20", x).replace("\n", " ;.net_name=A\n") + " ;.net_name=B"
    return {"gtl": top, "gbl": _pair("r24", x), "f01": _pair(drill, x)}


class _LayerSource:
    def __init__(self, texts, *, spans=None, plating="plated"):
        self.texts = texts
        self.spans = spans or {}
        self.plating = plating
        self.reads = []
        self.layers = [LayerMeta(name, "board", "drill" if name.startswith("f") else "signal", "none")
                       for name in texts]

    def do_info(self, args, units):
        assert units == "mm"
        if args.endswith("-d PROF_LENGTH"):
            return {"gPROF_LENGTH": "0"}
        if args.endswith("-d ROW"):
            matrix = {"gROWname": list(self.texts), "gROWpolarity": ["positive"] * len(self.texts)}
            if self.spans:
                matrix["gROWdrl_start"] = [self.spans.get(name, ("", ""))[0] for name in self.texts]
                matrix["gROWdrl_end"] = [self.spans.get(name, ("", ""))[1] for name in self.texts]
            return matrix
        assert args.endswith("-d TOOL -o break_sr"), args
        return {"gTOOLshape": ["hole", "slot"], "gTOOLtype": [self.plating] * 2,
                "gTOOLdrill_size": ["254", "254"]}

    def do_info_text(self, args, units):
        assert units == "inch" and args.endswith("-d FEATURES"), args
        name = args.split()[3].rsplit("/", 1)[-1]
        self.reads.append(name)
        value = self.texts[name]
        if isinstance(value, Exception):
            raise value
        return value


class LineNetworkTests(unittest.TestCase):
    def scan(self, texts, selected=("gtl",), *, prefetched=(), incomplete=False, **kwargs):
        source = _LayerSource(texts, **kwargs)
        run = Inspection("job", "edit", selected, spacing_limit_mm=.040)
        run.raw.update({name: texts[name] for name in prefetched})
        vias = run.read(source, source.layers)
        run.calculate(vias)
        report = run.result({}, "0.040")
        if incomplete:
            self.assertTrue(run.errors)
            self.assertIn("检查不完整", report.states)
        else:
            self.assertFalse(run.errors)
            self.assertNotIn("检查不完整", report.states)
        self.assertTrue(all(f.place.layer in selected for f in report.findings))
        self.assertEqual(len(set(source.reads)), len(source.reads))
        self.assertTrue(set(prefetched).isdisjoint(source.reads))
        return report, run, source.reads

    def reference(self, texts, selected, vias):
        boards = {name: build_layer(name, text) for name, text in texts.items() if not name.startswith("f")}
        findings, errors = analyze_spacing(boards, selected, {}, vias, spacing_limit_mm=.040)
        self.assertFalse(errors)
        return [(f.kind, f.note) for f in findings if f.kind in ("short", "review")]

    def test_plated_bridge_short_is_visible_from_either_side(self):
        texts = _bridge()
        self.assertAlmostEqual((.024 - math.hypot(.0239729, .0008562)) * 25400, .300105, places=6)
        span = ("gtl", "gbl")
        vias = [(0., 0., .254, span), (.0239729 * 25.4, .0008562 * 25.4, .254, span)]
        for selected in (("gtl",), ("gbl",), span):
            with self.subTest(selected=selected):
                expected = self.reference(texts, selected, vias)
                self.assertEqual([kind for kind, _ in expected], ["short"])
                report, run, _ = self.scan(texts, selected)
                self.assertIn("网络短路", report.states)
                self.assertEqual([(f.kind, f.note) for f in report.findings if f.kind == "short"], expected)
                self.assertEqual(run.boards["gbl"].copper.geom_type, "Polygon")

    def test_bridge_requires_touching_copper_and_plated_holes_or_slots(self):
        for drill in ("r10", "oval14x10"):
            for x, plating, short in ((".0239729", "plated", True),
                                      (".0239729", "non_plated", False),
                                      (".0241", "plated", False)):
                with self.subTest(drill=drill, x=x, plating=plating):
                    report, _, _ = self.scan(_bridge(x, drill), plating=plating)
                    self.assertEqual("网络短路" in report.states, short)
                    self.assertEqual({f.kind for f in report.findings}, {"short"} if short else {"spacing"})

    def test_two_blind_spans_through_an_untagged_inner_layer(self):
        # 每个孔只跨两层。内层两块铜的亚微米重叠是 A 和 B 之间唯一通路。
        texts = {
            "gtl": "#P 0 0 r20 P 0 ;.net_name=A",
            "l2": _pair("r24"),
            "gbl": "#P .0239729 .0008562 r20 P 0 ;.net_name=B",
            "other": "#P 1 0 r20 P 0",
            "f01": "#P 0 0 r10 P 0",
            "f02": "#P .0239729 .0008562 r10 P 0",
        }
        spans = {"f01": ("gtl", "l2"), "f02": ("l2", "gbl")}
        vias = [(0., 0., .254, spans["f01"]), (.0239729 * 25.4, .0008562 * 25.4, .254, spans["f02"])]
        for size in (1, 2, 3):
            for selected in combinations(("gtl", "l2", "gbl"), size):
                with self.subTest(selected=selected):
                    expected = self.reference(texts, selected, vias)
                    self.assertEqual([kind for kind, _ in expected], ["short"])
                    report, run, _ = self.scan(texts, selected, prefetched=selected, spans=spans)
                    self.assertEqual([(f.kind, f.note) for f in report.findings if f.kind == "short"], expected)
                    self.assertNotIn("other", run.boards)
        report, run, _ = self.scan(texts, ("other",), spans=spans)
        self.assertEqual(report.states, ("检查通过",))
        self.assertEqual(set(run.boards), {"other"})

    def test_disconnected_matching_labels_require_review_with_or_without_prefetch(self):
        texts = {"gtl": "#P 0 0 r20 P 0 ;.net_name=A", "gbl": "#P 1 0 r20 P 0 ;.net_name=A"}
        for order in (texts, dict(reversed(texts.items()))):
            for selected in (("gtl",), ("gbl",), ("gtl", "gbl")):
                for prefetched in ((), selected):
                    with self.subTest(order=tuple(order), selected=selected, prefetched=prefetched):
                        expected = self.reference(order, selected, [])
                        self.assertEqual(expected, [("review", "网络 A 未确认跨铜岛导通")])
                        report, _, _ = self.scan(order, selected, prefetched=prefetched)
                        self.assertEqual(report.states, ("待复核",))
                        self.assertEqual([(f.kind, f.note) for f in report.findings], expected)

    def test_prefetch_does_not_reorder_the_reference_island_for_three_matching_layers(self):
        texts = {name: f"#P {x} 0 r20 P 0 ;.net_name=A" for x, name in enumerate(("gtl", "l2", "gbl"))}
        for selected in (("gtl",), ("l2",), ("gbl",), ("gtl", "gbl")):
            with self.subTest(selected=selected):
                report, _, _ = self.scan(texts, selected, prefetched=selected)
                self.assertEqual([(f.kind, f.note) for f in report.findings], self.reference(texts, selected, []))

    def test_label_on_connected_layer_also_checks_outside_the_blind_span(self):
        texts = {"gtl": "#P 0 0 r20 P 0", "l2": "#P 0 0 r20 P 0 ;.net_name=A",
                 "gbl": "#P 1 0 r20 P 0 ;.net_name=A", "f01": "#P 0 0 r10 P 0"}
        spans = {"f01": ("gtl", "l2")}
        expected = self.reference(texts, ("gtl",), [(0., 0., .254, spans["f01"])])
        self.assertEqual(expected, [("review", "网络 A 未确认跨铜岛导通")])
        report, _, _ = self.scan(texts, spans=spans)
        self.assertEqual([(f.kind, f.note) for f in report.findings], expected)

    def test_same_name_on_unrelated_buried_span_is_not_a_connection(self):
        texts = {"gtl": "#P 0 0 r20 P 0 ;.net_name=A", "l2": "#P 0 0 r20 P 0 ;.net_name=A",
                 "gbl": "#P 0 0 r20 P 0", "f01": "#P 0 0 r10 P 0"}
        report, _, _ = self.scan(texts, spans={"f01": ("l2", "gbl")})
        self.assertEqual([(f.kind, f.note) for f in report.findings], [("review", "网络 A 未确认跨铜岛导通")])
        connected, _, _ = self.scan(texts, spans={"f01": ("gtl", "l2")})
        self.assertEqual(connected.states, ("检查通过",))

    def test_matching_islands_connected_by_untagged_copper_are_reviewed_only_once(self):
        tagged = "#P 0 0 r20 P 0 ;.net_name=A"
        texts = {"gtl": tagged, "l2": "#P 0 0 r20 P 0", "l3": tagged,
                 "gbl": "#P 1 0 r20 P 0 ;.net_name=A", "f01": "#P 0 0 r10 P 0", "f02": "#P 0 0 r10 P 0"}
        spans = {"f01": ("gtl", "l2"), "f02": ("l2", "l3")}
        vias = [(0., 0., .254, span) for span in spans.values()]
        for order in (texts, dict(reversed(texts.items()))):
            with self.subTest(order=tuple(order)):
                expected = self.reference(order, ("gbl",), vias)
                self.assertEqual(expected, [("review", "网络 A 未确认跨铜岛导通")])
                report, _, _ = self.scan(order, ("gbl",), spans=spans)
                self.assertEqual([(f.kind, f.note) for f in report.findings], expected)

    def test_off_selection_mixed_net_island_matches_full_stack_baseline(self):
        # 未选中的独立铜岛同时含 A、B，不可只建有 A 的半边把它当成单名铜岛。
        texts = {"gtl": "#P 0 0 r20 P 0 ;.net_name=A", "l2": "#P 1 0 r20 P 0 ;.net_name=A",
                 "gbl": "#P 1 0 r20 P 0 ;.net_name=B", "f01": "#P 1 0 r10 P 0"}
        spans = {"f01": ("l2", "gbl")}
        expected = self.reference(texts, ("gtl",), [(25.4, 0., .254, spans["f01"])])
        report, _, _ = self.scan(texts, spans=spans)
        self.assertEqual([(f.kind, f.note) for f in report.findings], expected)

    def test_unrelated_buried_span_without_a_net_baseline_needs_no_copper_reads(self):
        texts = {"gtl": "#P 0 0 r20 P 0", "l2": RuntimeError("unrelated copper unavailable"),
                 "gbl": "#P 1 0 r20 P 0", "f01": "#P 1 0 r10 P 0"}
        report, run, reads = self.scan(texts, spans={"f01": ("l2", "gbl")})
        self.assertEqual(report.states, ("检查通过",))
        self.assertEqual(set(run.boards), {"gtl"})
        self.assertTrue({"l2", "gbl"}.isdisjoint(reads))

    def test_invalid_or_erased_tags_do_not_trigger_a_stack_read(self):
        for label in ("", "None", "n/A", "UNKNOWN", "$none$", "no_net", "n/c", "A\n#P 0 0 r30 N 0"):
            with self.subTest(label=label):
                texts = {"gtl": "#P 1 0 r20 P 0\n#P 0 0 r20 P 0 ;.net_name=" + label,
                         "gbl": "#P 0 0 r20 P 0 ;.net_name=A"}
                report, _, reads = self.scan(texts)
                self.assertEqual(report.states, ("检查通过",))
                self.assertEqual(reads, ["gtl"])

    def test_exact_tag_scan_builds_only_candidates_then_checks_actual_copper(self):
        texts = {
            "gtl": "#P 0 0 r20 P 0 ;.net_name=A",
            "l2": "#P 0 0 r20 P 0 ;.net_name=AB\n#P 1 0 r20 P 0 ;.net_name=a",
            "l3": "#P 0 0 r20 P 0 ;.net_name=unknown",
            "gbl": "#P 0 0 r20 P 0 ;.net_name=A\n#P 0 0 r30 N 0",
        }
        report, run, reads = self.scan(texts, prefetched=("gtl", "l2"))
        self.assertEqual(report.states, ("检查通过",))
        self.assertCountEqual(reads, ["l3", "gbl"])
        self.assertNotIn("l2", run.boards)
        self.assertNotIn("l3", run.boards)

    def test_failed_label_lookup_cannot_silently_pass(self):
        for data in (RuntimeError("read failed"), None, "ERROR READ FAILED"):
            with self.subTest(data=data):
                texts = {"gtl": "#P 0 0 r20 P 0 ;.net_name=A", "gbl": data}
                report, _, _ = self.scan(texts, incomplete=True)
                self.assertIn("gbl", report.message)

    def test_empty_layer_is_valid_evidence_of_no_matching_labels(self):
        for data in ("", "### Layer - gbl features data ###\n"):
            with self.subTest(data=data):
                texts = {"gtl": "#P 0 0 r20 P 0 ;.net_name=A", "gbl": data}
                report, run, reads = self.scan(texts)
                self.assertEqual(report.states, ("检查通过",))
                self.assertIn("gbl", reads)
                self.assertNotIn("gbl", run.boards)
