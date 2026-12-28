"""清孔回执及同名钻带交付的可复现验收。"""

from dataclasses import replace

from xytd_cam.core.drl_review_store import ReviewLayer
from xytd_cam.modules.output_drl_result import DrillCleanupStats

if __package__:
    from .test_output_drl import OutputDrlCase, _DRL, _OLD_DRL
else:
    from test_output_drl import OutputDrlCase, _DRL, _OLD_DRL


def _source(layer, rows):
    return f"### Layer - {layer} features data ###\n" + rows


class DrillReceiptTests(OutputDrlCase):
    def test_success_replaces_matching_old_file_without_changing_its_neighbors(self):
        for request, previous in self._delivery_cases():
            untouched = previous.with_name("other.DRL")
            untouched.write_bytes(_OLD_DRL)
            result = self.service.run(request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(len(result.exported_files), 2)
            self.assertEqual(previous.read_bytes(), _DRL)
            self.assertEqual(untouched.read_bytes(), _OLD_DRL)
            self.assertIn("清孔结果　pnl 毫米展开孔位和记录数未变", result.message)
            self.assertNotIn("仍有同名钻带", result.message)

    def test_existing_file_is_reported_but_left_alone_on_preflight_failure(self):
        self.genesis.source_features = "#A 1 2 2 3 0 0 r200 P 1 N\n"
        for request, previous in self._delivery_cases():
            result = self.service.run(request)
            self._assert_no_delivery(result, request, previous)
            self.assertFalse(result.requires_refresh)
            self.assertIn("输出目录仍有同名钻带，请勿作为本次成品使用", result.message)
            self.assertIn("复核编号", result.message.splitlines()[-1])
            self.assertFalse(self.genesis.drill_events())
        result = self.service.run(replace(self.request, output_dir=str(self.target / "new")))
        self.assertFalse(result.ok)
        self.assertNotIn("仍有同名钻带", result.message)

    def test_reduction_only_when_the_same_round_hole_remains_once(self):
        self.genesis.source_features += "#P 0 1 r201 P 0 0 N\n" * 2
        self.genesis.source_tools = self.genesis.source_tools.replace("count=(1 1)", "count=(3 1)")
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("清孔结果　pnl 毫米展开少了 2 条重复圆孔记录，涉及 1 个孔位", result.message)
        self.assertNotIn("已删除重孔", result.message)
        self.assertEqual((self.target / result.exported_files[0]).read_bytes(), _DRL)

    def test_verified_geometry_has_no_extra_genesis_queries_and_does_not_recount_each_step(self):
        rows = [f"#P {x} 2 r300 P 1 0 N\n" for x in range(72)]
        stats = DrillCleanupStats()
        stats.capture("f01", _source("f01", "".join(rows * 3)))
        after = _source("f01_", "".join(reversed(rows)).replace("P 1 0 N", "P 6 0 N"))
        record = ReviewLayer("f01", "verify", after)
        self.assertEqual(stats.summary("pnl", ("f01",), [record]),
                         "清孔结果　pnl 毫米展开少了 144 条重复圆孔记录，涉及 72 个孔位")

    def test_unavailable_or_changed_geometry_never_invents_a_count(self):
        hole = "#P 1 2 r300 P 1 0 N\n"
        slot = "#L 1 2 2 2 r300 P 2\n"
        for before, after in (
            ("", hole), (hole, ""), (hole, hole * 2), (hole * 3, hole * 2), (slot * 2, slot),
            (hole, hole.replace("r300", "r301")), (hole, hole.replace("1 2", "1 3")),
            (hole * 2, hole.rstrip() + ";.drill=via\n"), (hole * 2 + slot, slot),
            (hole + hole.replace("P 1 0 N", "P 2 0 N"), hole),
        ):
            with self.subTest(before=before, after=after):
                stats = DrillCleanupStats()
                stats.capture("f01", _source("f01", before))
                record = ReviewLayer("f01", "verify", _source("f01_", after))
                self.assertIn("实际减少数量未核实", stats.summary("pnl", ("f01",), [record]))

    def test_dependent_steps_do_not_report_a_count_without_current_source(self):
        self.genesis.steps.add("edit_rot45")
        self.genesis.sr_steps["pnl"] = ("edit_rot45",)
        self.genesis.rotated_steps["edit_rot45"] = "edit"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("清孔结果　pnl 已执行清孔，实际减少数量未核实", result.message)
