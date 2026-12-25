from __future__ import annotations

import os
import tempfile
import unittest
from fakes import FakeTransport, isolate_step_naming
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.ui.contracts import FengbianRequest, FengbianResult


def _sr_fill_command(margin: float) -> str:
    return (
        "COM sr_fill,polarity=positive,step_margin_x=1,step_margin_y=1.5,"
        f"step_max_dist_x=2540,step_max_dist_y=2540,sr_margin_x={margin},sr_margin_y={margin},"
        "sr_max_dist_x=0,sr_max_dist_y=0,nest_sr=yes,stop_at_steps=,consider_feat=no,"
        "consider_drill=no,consider_rout=no,dest=affected_layers,attributes=no,use_profile=use_profile"
    )


class PanelTransport(FakeTransport):
    def __init__(self, layers=None):
        super().__init__(layers=layers)
        self.data = {name: f"#P 1 1 r100 P 0 0 N ;.name={name}\n#P 1 1 r50 N 0 0 N" for name in self.layers}
        self.created = []
        self.issue = ""

    def set_layers(self, layers):
        self.layers = set(layers)
        self.data = {name: f"#P 1 1 r100 P 0 0 N ;.name={name}\n#P 1 1 r50 N 0 0 N" for name in self.layers}

    def send_line(self, line):
        command = line[len("@%#%@"):]
        name, _, payload = command.partition(",")
        params = dict(pair.split("=", 1) for pair in payload.split(",") if "=" in pair)
        if name == "COM info" and "-t layer" in payload:
            self.commands.append(command)
            _, _, _, path, _, field = params["args"].split()
            layer = path.split("/")[-1]
            if field == "EXISTS":
                value = "set gEXISTS=" + ("yes" if layer in self.layers else "no")
            elif field == "FEAT_HIST":
                value = f"set gFEAT_HISTtotal={len(self.data[layer].splitlines())}"
            else:
                assert field == "FEATURES" and params["units"] == "mm"
                value = f"### Layer - {layer} features data ###\n" + self.data[layer]
                if layer == "gtl" and self.issue == "header only":
                    value = value.splitlines()[0]
            Path(params["out_file"]).write_text(value, encoding="ascii")
            self.replies.extend(("0", ""))
            return

        if name == "COM delete_layer" and self.issue == "locked" and params["layer"] == self.created[0]:
            self.failures[name] = ("9", "locked")
            super().send_line(line)
            del self.failures[name]
            return
        super().send_line(line)
        if not self.replies or self.replies[0] != "0":
            return
        if name == "COM create_layer":
            layer = params["layer"]
            assert layer not in self.layers
            self.layers.add(layer)
            self.created.append(layer)
            self.data[layer] = ""
        elif name == "COM flatten_layer":
            layer = params["target_layer"]
            self.created.append(layer)
            self.data[layer] = self.data[params["source_layer"]]
        elif name == "COM delete_layer":
            del self.data[params["layer"]]
        elif name == "COM sr_fill":
            for layer in self.affected:
                self.data[layer] = "#P 0 0 r300 P 0 0 N\n"
        elif name == "COM merge_layers":
            if self.issue != "skip merge":
                self.data[params["dest_layer"]] += self.data[params["source_layer"]]
        elif name == "COM sel_delete":
            for layer in self.affected:
                self.data[layer] = ""
        elif name == "COM get_affect_layer" and self.issue == "other layer" and self.affected == ["gtl"]:
            self.replies[-1] = "gtl unowned"
        elif name == "COM sel_copy_other":
            source, = self.affected
            layer = params["target_layer"]
            self.write_layers.append((name, (source, layer)))
            if layer == "gbl" and source.startswith("xytd_fs_"):
                if self.issue == "lost":
                    self.replies.clear()
                    raise EOFError("disconnected")
                if self.issue in ("manual pad", "late pad"):
                    self.data["gtl"] += "\n#P 8 9 r100 P 0 0 N ;.name=manual"
                if self.issue in ("reject", "restore fails", "manual pad"):
                    self.replies.clear()
                    self.replies.extend(("19", "write error"))
                    return
            if layer == "gbl" and self.issue == "restore fails":
                return
            data = self.data[source]
            if layer.startswith("xytd_fbak_") and self.issue == "backup order":
                data = "\n".join(reversed(data.splitlines()))
            if layer == "gbl" and self.issue == "strip attr" and source.startswith("xytd_fs_"):
                data = data.replace(";.name=b", "")
            self.data[layer] += data


class FengbianTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        environment = patch.dict(os.environ, {"GENESIS_DIR": scratch.name}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        isolate_step_naming(self, scratch.name)
        self.transport = PanelTransport({"t", "b", "gtl", "gbl"})
        self.client = GenesisClient(self.transport)
        active = patch.object(self.client, "get_active_context", return_value=("JobX", "pnl"))
        active.start()
        self.addCleanup(active.stop)

    def run_mode(self, mode="pnl", step="pnl"):
        service = FengbianService(self.client, mode)
        return service.run(FengbianRequest("JobX", step, mode))

    def assert_success_flow(self, mode, step, sources, targets, initial_temps, original_units):
        self.transport.set_layers((*sources, *targets, *initial_temps))
        self.transport.units = original_units
        work_layer = self.transport.work_layer
        affected = tuple(self.transport.affected)
        for layer in initial_temps:
            self.transport.data[layer] = "unowned"
        before = self.transport.data.copy()
        with patch.object(self.client, "get_active_context", return_value=("JobX", step)):
            result = self.run_mode(mode, step=step)
        expected_title = "PNL封边" if mode == "pnl" else "SET封边"
        self.assertEqual(result, FengbianResult(True, mode, tuple(targets), f"{expected_title}完成"))
        temps = self.transport.created[:len(targets)]
        stages = self.transport.created[len(targets):2 * len(targets)]
        backups = self.transport.created[2 * len(targets):]
        self.assertEqual(len(backups), len(targets))
        anchor = sources[0]
        margin = 0.3 if mode == "pnl" else 0.2
        expected = [
            "VOF", f"COM open_entity,name={step},type=step,iconic=no,job=JobX", "AUX set_group,group=7",
            "COM get_units", *(["COM units,type=mm", "COM get_units"] if original_units == "inch" else []),
            "COM get_work_layer", "COM get_affect_layer", "COM get_disp_layers",
            "COM affected_layer,affected=no,mode=all", "COM clear_layers",
            f"COM display_layer,name={anchor},display=yes,number=1", f"COM work_layer,name={anchor}",
            "COM display_sr,display=yes",
            *(f"COM flatten_layer,source_layer={src},target_layer={tmp},selective=no"
              for src, tmp in zip(sources, temps)),
            f"COM display_layer,name={anchor},display=no,number=1",
        ]

        def create(layer):
            return f"COM create_layer,ins_layer=,layer={layer},context=misc,polarity=positive,type=signal"

        def scope(layer, operation):
            return ["COM affected_layer,affected=no,mode=all", f"COM display_layer,number=1,name={layer},display=yes",
                    f"COM work_layer,name={layer}", f"COM affected_layer,affected=yes,mode=single,name={layer}",
                    "COM sel_clear_feat", "COM get_affect_layer", operation, "COM sel_clear_feat",
                    "COM affected_layer,affected=no,mode=all"]

        def copy(layer):
            return f"COM sel_copy_other,dest=layer_name,target_layer={layer},invert=no,size=0"

        expected.extend([
            *(create(stage) for stage in stages),
            "COM affected_layer,affected=no,mode=all",
            *(f"COM affected_layer,affected=yes,mode=single,name={stage}" for stage in stages),
            "COM sel_clear_feat", "COM get_affect_layer", _sr_fill_command(margin),
            *(f"COM merge_layers,source_layer={tmp},dest_layer={stage},invert=yes"
              for tmp, stage in reversed(list(zip(temps, stages)))),
            "COM sel_clear_feat", "COM affected_layer,affected=no,mode=all",
        ])
        for target, backup in zip(targets, backups):
            expected += [create(backup), *scope(target, copy(backup))]
        for target, stage in zip(targets, stages):
            expected += scope(target, "COM sel_delete") + scope(stage, copy(target))
        expected.extend([
            *(f"COM delete_layer,layer={name}" for name in self.transport.created),
            "COM affected_layer,affected=no,mode=all", "COM clear_layers",
            *([f"COM display_layer,name={work_layer},display=yes,number=1", f"COM work_layer,name={work_layer}"]
              if work_layer else []),
            *(f"COM affected_layer,affected=yes,mode=single,name={name}" for name in affected),
            *(["COM units,type=inch"] if original_units == "inch" else []), "COM get_units", "VON",
        ])
        self.assertEqual(self.transport.operations(), expected)
        self.assertEqual(self.transport.write_layers, [
            ("COM sr_fill", tuple(stages)), *([("COM merge_layers", tuple(stages))] * len(targets)),
            *(("COM sel_copy_other", (target, backup)) for target, backup in zip(targets, backups)),
            *(entry for target, stage in zip(targets, stages)
              for entry in (("COM sel_delete", (target,)), ("COM sel_copy_other", (stage, target)))),
        ])
        self.assertEqual((self.transport.work_layer, tuple(self.transport.affected)), (work_layer, affected))
        self.assertEqual(sum(" -d EXISTS" in cmd for cmd in self.transport.commands), len(targets) * 2)
        self.assertFalse(set(self.transport.created) & self.transport.layers)
        self.assertEqual(self.transport.units, original_units)
        self.assertEqual(self.transport.data, {
            **before, **{target: "#P 0 0 r300 P 0 0 N\n" + before[src] for src, target in zip(sources, targets)}
        })

    def test_pnl_two_layers_inch_with_stale_temp(self):
        self.transport.work_layer = "l3"
        self.transport.affected = ["b", "l2"]
        self.assert_success_flow("pnl", "pnl", ("t", "b"), ("gtl", "gbl"), ("t++",), "inch")

    def test_pnl_six_layers_millimeters_auto_adapts(self):
        self.assert_success_flow(
            "pnl", "pnl", ("t", "2", "3", "4", "5", "b"), ("gtl", "l2", "l3", "l4", "l5", "gbl"), (), "mm",
        )

    def test_pnl_missing_top_outer_pair_uses_first_active_source_as_anchor(self):
        self.assert_success_flow("pnl", "pnl", ("2", "b"), ("l2", "gbl"), (), "mm")

    def test_set_mode_uses_02_margin_and_auto_resolves_role_set(self):
        self.assert_success_flow("set", "set", ("t", "2", "3", "b"), ("gtl", "l2", "l3", "gbl"), (), "mm")

    def test_set_load_context_resolves_set_step_from_pnl_and_rejects_missing_set(self):
        self.transport.set_layers(("t", "gtl", "b", "gbl"))
        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")), \
                patch.object(self.client, "list_steps", return_value=("edit", "set", "pnl")):
            ctx = FengbianService(self.client, "set").load_context()
        self.assertEqual((ctx.job, ctx.step, ctx.mode, ctx.title), ("JobX", "set", "set", "SET封边"))
        self.assertEqual(len(ctx.active_pairs), 2)
        self.assertEqual(len(ctx.skipped_pairs), 8)
        self.assertEqual(ctx.missing_layers, ())

        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")), \
                patch.object(self.client, "list_steps", return_value=("edit", "pnl")):
            with self.assertRaisesRegex(RuntimeError, "没有 SET"):
                FengbianService(self.client, "set").load_context()

    def test_set_run_rejects_non_set_step_and_never_drifts(self):
        result = self.run_mode("set", step="pnl")
        self.assertFalse(result.ok)
        self.assertIn("连片", result.message)
        self.assertFalse(self.transport.operations())

    def test_unpaired_and_empty_active_pairs_perform_no_writes(self):
        # 仅存在源层 2 缺目标层 l2 -> 不成对拦截
        self.transport.set_layers(("t", "gtl", "2", "b", "gbl"))
        result = self.run_mode("pnl")
        self.assertFalse(result.ok)
        self.assertIn("不成对", result.message)
        self.assertIn("l2", result.message)
        self.assertFalse(self.transport.operations())

        # 无任何可执行层对 -> 拦截
        self.transport.set_layers(("gko",))
        empty = self.run_mode("pnl")
        self.assertFalse(empty.ok)
        self.assertIn("没有可执行", empty.message)
        self.assertFalse(self.transport.operations())

    def test_fill_or_merge_failure_restores_editor_state_and_inches(self):
        for failure in ("COM sr_fill", "COM merge_layers"):
            with self.subTest(failure=failure):
                self.transport.commands.clear()
                self.transport.units = "inch"
                self.transport.work_layer = "b"
                self.transport.affected = ["t"]
                self.transport.failures = {failure: ("17", "bad command")}
                with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                    result = self.run_mode()
                self.assertFalse(result.ok)
                self.assertIn("17", result.message)
                self.assertEqual(self.transport.operations()[-10:], [
                    *(f"COM delete_layer,layer={name}" for name in self.transport.created[-2:]),
                    "COM affected_layer,affected=no,mode=all", "COM clear_layers",
                    "COM display_layer,name=b,display=yes,number=1",
                    "COM work_layer,name=b", "COM affected_layer,affected=yes,mode=single,name=t",
                    "COM units,type=inch", "COM get_units", "VON",
                ])
                self.assertFalse(set(self.transport.created) & self.transport.layers)
                self.assertEqual(self.transport.units, "inch")

    def test_temp_delete_failure_does_not_skip_remaining_cleanup(self):
        self.transport.units = "inch"
        self.transport.issue = "locked"
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("删除图层 " + self.transport.created[0], result.message)
        commands = self.transport.operations()
        for layer in self.transport.created[1:]:
            self.assertIn(f"COM delete_layer,layer={layer}", commands)
            self.assertNotIn(layer, self.transport.layers)
        self.assertEqual(commands[-5:], ["COM affected_layer,affected=no,mode=all", "COM clear_layers",
                                        "COM units,type=inch", "COM get_units", "VON"])

    def test_open_group_failure_does_not_write_to_other_editor(self):
        self.transport.failures = {"AUX set_group": ("12", "invalid group")}
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "AUX set_group.*12")
        self.assertEqual(self.transport.operations(), [
            "VOF", "COM open_entity,name=pnl,type=step,iconic=no,job=JobX", "AUX set_group,group=7", "VON",
        ])

    def test_load_context_uses_active_context_and_reports_active_skipped_and_partial(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "3", "b", "gbl"))
        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")) as get_active:
            context = FengbianService(self.client, "pnl").load_context()
        get_active.assert_called_once_with(live=True)
        self.assertEqual((context.job, context.step, context.mode, context.title), ("JobX", "pnl", "pnl", "PNL封边"))
        self.assertEqual(context.missing_layers, ("l3",))
        self.assertEqual([pair.target_layer for pair in context.partial_pairs], ["l3"])
        self.assertEqual([pair.target_layer for pair in context.active_pairs], ["gtl", "l2", "gbl"])
        self.assertEqual(len(context.skipped_pairs), 6)
        self.assertEqual(len(context.pairs), 10)

    def test_run_if_ready_only_writes_when_paired_and_non_empty(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "3", "b", "gbl"))
        with patch.object(self.client, "get_active_context", return_value=("JobX", "pnl")):
            service = FengbianService(self.client, "pnl")
            context, result = service.run_if_ready()
            self.assertEqual(context.missing_layers, ("l3",))
            self.assertIsNone(result)
            self.assertFalse(self.transport.operations())

            self.transport.set_layers(("t", "gtl", "2", "l2", "3", "l3", "b", "gbl"))
            self.client.invalidate_cache()
            context, result = service.run_if_ready()
            self.assertTrue(result.ok, result.message)
            self.assertEqual(self.transport.operations().count("COM sel_delete"), 4)

    def test_non_panel_never_auto_runs(self):
        with patch.object(self.client, "get_active_context", return_value=("JobX", "edit")):
            _, result = FengbianService(self.client, "pnl").run_if_ready()
            self.assertFalse(result.ok)
            self.assertIn("拼板", result.message)
            self.assertFalse(self.transport.write_layers)

    def test_custom_panel_alias_is_allowed_but_a_dual_role_is_blocked(self):
        service = FengbianService(self.client, "pnl")
        request = FengbianRequest("JobX", "master", "pnl")
        with patch.object(self.client, "get_active_context", return_value=("JobX", "master")), \
                patch("xytd_cam.modules.fengbian.load_step_naming_config") as config:
            config.return_value = StepNamingConfig(PRESET_CUSTOM, edit=("master",), pnl=("master",))
            self.assertFalse(service.run(request).ok)
            self.assertFalse(self.transport.commands)
            config.return_value = StepNamingConfig(PRESET_CUSTOM, pnl=("master",))
            result = service.run(request)
            self.assertTrue(result.ok, result.message)

    def test_ignored_mm_switch_never_creates_or_clears_layers(self):
        self.transport.units = "inch"
        self.transport.failures = {"COM units": ("0", "")}
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("未切换到 mm", result.message)
        self.assertFalse(self.transport.created)
        self.assertFalse(self.transport.write_layers)

    def test_step_missing_inner_layer_target_blocks_unpaired_write(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "3", "l3", "b", "gbl"))
        with patch.object(self.client, "exists", side_effect=lambda kind, name: not name.endswith("/l3")):
            result = self.run_mode("pnl")
            self.assertFalse(result.ok)
            self.assertIn("l3", result.message)
            self.assertFalse(self.transport.write_layers)

    def test_merge_failure_does_not_clear_any_original_layer(self):
        self.transport.failures = {"COM merge_layers": ("17", "bad command")}
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("17", result.message)
        for cmd, layers in self.transport.write_layers:
            self.assertFalse({"gtl", "gbl"}.intersection(layers), (cmd, layers))

    def test_ignored_merge_and_changed_backup_order_block_first_write(self):
        originals = self.transport.data.copy()
        for issue in ("skip merge", "backup order", "other layer", "header only"):
            with self.subTest(issue=issue), self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                self.transport.issue = issue
                result = self.run_mode()
                self.assertFalse(result.ok, result.message)
                self.assertEqual(self.transport.data, originals)
                self.assertNotIn("COM sel_delete", self.transport.operations())

    def test_empty_flattened_inner_layer_stops_before_fill(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "b", "gbl"))
        self.transport.data["2"] = ""
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode("pnl")
        self.assertFalse(result.ok, result.message)
        self.assertIn("2 展平结果为空", result.message)
        self.assertFalse(self.transport.write_layers)

    def test_rejected_second_write_restores_both_targets(self):
        self.transport.issue = "reject"
        originals = self.transport.data.copy()
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok, result.message)
        self.assertIn("已恢复并复核：gtl、gbl", result.message)
        self.assertEqual(self.transport.data, originals)
        self.transport.data["gtl"] = ""
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            self.assertFalse(self.run_mode().ok)
        self.assertEqual(self.transport.data["gtl"], "")

    def test_manual_pad_on_first_layer_is_preserved_if_second_write_fails(self):
        original = self.transport.data.copy()
        self.transport.issue = "manual pad"
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn(".name=manual", self.transport.data["gtl"])
        self.assertEqual(self.transport.data["gbl"], original["gbl"])
        backup, = set(self.transport.layers).difference(original)
        self.assertIn("gtl 保留备份 " + backup, result.message)
        self.assertEqual(self.transport.data[backup], original["gtl"])

    def test_late_pad_is_detected_by_whole_panel_readback_and_preserved(self):
        original = self.transport.data.copy()
        self.transport.issue = "late pad"
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn(".name=manual", self.transport.data["gtl"])
        self.assertEqual(self.transport.data["gbl"], original["gbl"])
        backup, = set(self.transport.layers).difference(original)
        self.assertIn("gtl 保留备份 " + backup, result.message)
        self.assertEqual(self.transport.data[backup], original["gtl"])

    def test_truncated_pad_or_surface_header_cannot_be_verified_as_a_backup(self):
        for row in ("#P", "#S P 0", "#L 0 1 2"):
            with self.subTest(row=row), self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                self.transport.data["gtl"] = row
                result = self.run_mode()
                self.assertFalse(result.ok)
                self.assertEqual(self.transport.data["gtl"], row)
                self.assertNotIn("COM sel_delete", self.transport.operations())

    def test_attribute_damage_is_unconfirmed_so_target_and_backup_are_kept(self):
        original = self.transport.data.copy()
        self.transport.issue = "strip attr"
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("图元或属性复核不一致", result.message)
        self.assertEqual(self.transport.data["gtl"], original["gtl"])
        backup, = set(self.transport.layers).difference(original)
        self.assertIn("gbl 保留备份 " + backup, result.message)
        self.assertEqual(self.transport.data[backup], original["gbl"])

    def test_failed_restore_preserves_verified_backup_and_recovers_other_layer(self):
        originals = self.transport.data.copy()
        self.transport.issue = "restore fails"
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertIn("恢复未确认", result.message)
        backup, = set(self.transport.layers).difference(originals)
        self.assertIn("gbl 保留备份 " + backup, result.message)
        self.assertEqual(self.transport.data[backup], originals["gbl"])
        self.assertEqual(self.transport.data["gtl"], originals["gtl"])

    def test_lost_commit_reply_stops_wire_and_names_intact_backups(self):
        originals = self.transport.data.copy()
        self.transport.issue = "lost"
        with self.assertLogs(level="ERROR"):
            result = self.run_mode()
        self.assertFalse(result.ok)
        self.assertTrue(self.client.communication_failed)
        self.assertIn("不要重复执行", result.message)
        self.assertIn("target_layer=gbl", self.transport.commands[-1])
        for target, backup in zip(("gtl", "gbl"), self.transport.created[-2:]):
            self.assertIn(target + " 保留备份 " + backup, result.message)
            self.assertEqual(self.transport.data[backup], originals[target])

    def test_changed_job_stops_before_open_and_rechecks_after_open(self):
        for active in ((("JobB", "pnl"),), (("JobX", "pnl"), ("JobX", "edit"))):
            with self.subTest(active=active), patch.object(self.client, "get_active_context", side_effect=active), \
                    self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                self.transport.commands.clear()
                result = self.run_mode()
                self.assertFalse(result.ok)
                self.assertFalse(self.transport.write_layers)
                self.assertEqual(len(active) == 2, any("open_entity" in c for c in self.transport.commands))

    def test_invalid_mode_is_rejected_before_genesis_calls(self):
        for bad in ("2l", "4l", "3l"):
            with self.assertRaises(ValueError):
                FengbianService(self.client, bad)
            with self.assertRaises(ValueError):
                FengbianService(self.client).run(FengbianRequest("JobX", "pnl", bad))
        self.assertFalse(self.transport.commands)
