"""按真实选择范围模拟临时层尾孔线转孔，检查出错时不配刀、不交付。"""

from dataclasses import replace
from unittest.mock import call

from xytd_cam.modules.drl.drl_machine import MACHINE
from xytd_cam.modules.drl.review import ReviewLayer, check_source_layer
from xytd_cam.modules.drl.temp import _ExportCleanup, _prepare_flat

if __package__:
    from . import test_output_drl as drl
else:
    import test_output_drl as drl


_ATTR = ".drill=plated,.drill_first_last=last"
_TAIL = "#L 4 5 4 5 r201 P 3;" + _ATTR + "\n"
_PAD = "#P 4 5 r201 P 3 0 N;" + _ATTR + "\n"
_SOURCE = drl._FEATURES + _TAIL
_FLAT = drl._FEATURES + _PAD


class _TailGenesis(drl.FakeGenesis):
    def __init__(self):
        super().__init__()
        self.source_features = self.features = _SOURCE
        self.work_layer = "f01"
        self.source_tools = self.source_tools.replace("count=(1 1)", "count=(1 2)")
        self.table = self.table.replace("HITS=(1 1)", "HITS=(2 1)")
        self.output = self.output.replace(b"M30", b"X4.000Y5.000\nM30")
        self.edits = []
        self.damage = None

    def do_info_text(self, args, units="mm"):
        result = super().do_info_text(args, units)
        if "/f01_ -d TOOL" in args and self.edits:
            return result.replace("count=(1 2)", "count=(2 1)")
        return result

    def com(self, command, **params):
        answer = super().com(command, **params)
        if command == "filter_area_end" and self._filter_types == ("line",):
            # 公共 fake 的极性列只适用于 Pad，线段的极性在第七列。
            assert self._filter_polarity == "positive"
            assert self._filter_attrs == [".drill_first_last=last"]
            self._selected_lines = [
                i for i, row in enumerate(self.features.splitlines())
                if row.startswith("#L ") and row.split()[6] == "P"
                and self._filter_attrs[0] in row.partition(";")[2].split(",")
            ]
        if command == "sel_line2pad" and answer[0] == "0":
            self.edits.append((self.work_layer, self.affected.copy(), self.units, tuple(self._selected_lines)))
            rows = self.features.splitlines()
            for i in self._selected_lines:
                body, _, attrs = rows[i].partition(";")
                _, x, y, _, _, symbol, polarity, number = body.split()
                rows[i] = f"#P {x} {y} {symbol} {polarity} {number} 0 N;{attrs}"
            self.features = "\n".join(rows) + "\n"
            if self.damage:
                self.features = self.damage(self.features)
        return answer


class TailLineTests(drl.OutputDrlCase):
    def _run(self, *, damage=None, count=None, failure=""):
        self.host = host = _TailGenesis()
        host.damage, host.select_count_override, host.failure = damage, count, failure
        result = drl.OutputDrlService(host).run(self.request)
        self.assertEqual(host.source_features, _SOURCE)
        self.assertEqual(host.layers, {"f01", "f02"})
        self.assertEqual((host.units, host.work_layer), ("inch", "f01"))
        self.assertFalse(host._filter_types or host._filter_attrs)
        self.names = [c.args[0] for c in host.calls.com.call_args_list]
        if not result.ok:
            self.assertNotIn("ncset_cur", self.names)
            self.assertFalse(any(self.target.rglob("*.DRL")))
        return result

    def test_only_tail_line_changes_and_passes_lt_delivery(self):
        result = self._run()
        self.assertTrue(result.ok, result.message)
        self.assertIn("零长", result.message)
        self.assertEqual(self.host.edits, [("f01_", {"f01_"}, "mm", (2,))])
        self.assertEqual(self.host.features, _FLAT)
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), self.host.output)
        commands = self.host.calls.com.call_args_list
        self.assertIn(call("filter_atr_set", filter_name="popup", condition="yes",
                           attribute=".drill_first_last", option="last"), commands)
        self.assertLess(self.names.index("get_select_count"), self.names.index("sel_line2pad"))
        self.assertLess(self.names.index("sel_line2pad"), self.names.index("ncset_cur"))

    def test_no_tail_requires_no_selection_or_conversion(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        names = [c.args[0] for c in self.genesis.calls.com.call_args_list]
        self.assertFalse({"filter_atr_set", "filter_area_end", "sel_line2pad"}.intersection(names))

    def test_multiple_tails_preserve_each_attribute_group_and_multiplicity(self):
        second = _TAIL.replace("4 5 4 5", "6 7 6 7").replace(".drill=plated,", "")
        for swap in (False, True):
            host = _TailGenesis()
            host.features += second + second
            host.layers.add("f01_")
            if swap:
                host.damage = lambda text: text.replace(".drill=plated,", "").replace(
                    "6 7 r201 P 3 0 N;", "6 7 r201 P 3 0 N;.drill=plated,", 1)
            args = (drl.OutputDrlService(host), "JobX", "pnl", "f01", "f01_", self.request,
                    _ExportCleanup(host, []), [], [], None, None)
            if swap:
                with self.assertRaisesRegex(RuntimeError, "属性"):
                    _prepare_flat(*args)
            else:
                evidence, _ = _prepare_flat(*args)
                self.assertEqual(evidence.features.count("#P 6 7"), 2)
            self.assertEqual(host.edits, [("f01_", {"f01_"}, "mm", (2, 3, 4))])

    def test_wrong_or_ambiguous_count_stops_before_edit(self):
        for count in (0, 2, "1.0", "1 extra"):
            with self.subTest(count=count):
                self.assertFalse(self._run(count=count).ok)
                self.assertIn("get_select_count", self.names)
                self.assertNotIn("sel_line2pad", self.names)

    def test_failed_conversion_restores_editor(self):
        self.assertFalse(self._run(failure="sel_line2pad").ok)
        self.assertIn("sel_line2pad", self.names)

    def test_corrupt_readback_stops_before_nc(self):
        for old, new in (
            (_PAD, ""), (_PAD, _PAD * 2), (_PAD, _TAIL), ("#P 4 5", "#P 4.0000001 5"),
            ("r201 P 3", "r202 P 3"), ("r201 P 3", "r201 N 3"), (",.drill_first_last=last", ""),
            (".drill=plated,", ""), ("1 2 3 2", "1 2 3 3"), ("#P 0 1", "#P 0 2"),
        ):
            with self.subTest(old=old, new=new):
                self.assertFalse(self._run(damage=lambda text: text.replace(old, new)).ok)
                self.assertEqual(len(self.host.edits), 1)

    def test_xytd_preflight_and_flat_tool_counts_follow_the_conversion(self):
        host = _TailGenesis()
        source = host.do_info_text("-t layer -e JobX/pnl/f01 -d FEATURES -o break_sr")
        row = ReviewLayer("f01", "preflight", source, source_tools=host.source_tools)
        check_source_layer(row, lt=True, xytd=True)
        self.assertFalse(row.findings)
        host.layers.add("f01_")
        evidence, _ = _prepare_flat(
            drl.OutputDrlService(host), "JobX", "pnl", "f01", "f01_", replace(self.request, machine=MACHINE),
            _ExportCleanup(host, []), [], [], None, None,
        )
        self.assertTrue(evidence.features.endswith(_FLAT))
        self.assertIn("count=(2 1)", evidence.source_tools)
        self.assertIn(_ATTR, evidence.inch_features)
        self.assertEqual((evidence.converted_sources, evidence.converted_pads), ((), ()))
