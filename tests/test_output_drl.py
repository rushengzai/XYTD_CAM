from __future__ import annotations

import hashlib
import os
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import FakeTransport, PanelFake, isolate_step_naming
else:
    from fakes import FakeTransport, PanelFake, isolate_step_naming
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.drl.basics import build_drill_filename
from xytd_cam.modules.drl.service import OutputDrlService, default_job_drill_dir
from xytd_cam.contracts import DeleteDupHoleRequest, LayerMeta, OutputDrlRequest
from tests.temp_paths import temp_dir

if __package__:
    from .drl_export_fake import _DRL, FakeGenesis, _FEATURES, _OLD_DRL, _TABLE
else:
    from drl_export_fake import _DRL, FakeGenesis, _FEATURES, _OLD_DRL, _TABLE
if __package__:
    from .drl_profile_cases import _DrlProfileCases
else:
    from drl_profile_cases import _DrlProfileCases
if __package__:
    from .drl_source_cases import _DrlSourceCases
else:
    from drl_source_cases import _DrlSourceCases
if __package__:
    from .drl_machine_cases import _DrlMachineCases
else:
    from drl_machine_cases import _DrlMachineCases
if __package__:
    from .drl_canned_text_cases import _DrlCannedTextCases
else:
    from drl_canned_text_cases import _DrlCannedTextCases


class OutputDrlCase(unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        self.step_naming_env = isolate_step_naming(self, self.target.parent)
        self.root = self.target.parent / "genesis"
        env = patch.dict(os.environ, {"GENESIS_DIR": str(self.root), "TEMP": str(self.target.parent)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("sys/hooks/ncd/config/machines/lt_excellon", "sys/hooks/ncd/set_table",
                     "sys/hooks/ncd/out_file", "AutoCAM.LT/ncd_set_table.LT.exe", "AutoCAM.LT/ncd_out_file.LT.exe"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.genesis = FakeGenesis()
        self.service = OutputDrlService(self.genesis)
        self.request = OutputDrlRequest("JobX", "pnl", str(self.target), ("f01",))

    def _delivery_cases(self):
        for auto_sort in (False, True):
            for name in ("ascii", "中文 空格"):
                target = self.target / ("sorted" if auto_sort else "selected") / name
                folder = target / "A0" / "DRL" / "一比一" if auto_sort else target
                folder.mkdir(parents=True, exist_ok=True)
                previous = folder / "JOBX F01_.DRL"
                previous.write_bytes(_OLD_DRL)
                self.genesis.calls.reset_mock()
                yield replace(self.request, layers=("f01", "f02"), auto_sort=auto_sort, output_dir=str(target)), previous

    def _assert_no_delivery(self, result, request, previous):
        self.assertFalse(result.ok, result.message)
        self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
        self.assertEqual(previous.read_bytes(), _OLD_DRL)
        self.assertEqual([p for p in Path(request.output_dir).rglob("*") if p.is_file()], [previous])
        self.assertEqual(self.genesis.layers.intersection({"f01_", "f02_"}), set())
        for item in self.genesis.calls.com.call_args_list:
            if item.args[0] == "ncd_ncf_export":
                self.assertFalse(Path(item.kwargs["dir"]).exists())


class OutputDrlTests(_DrlCannedTextCases, _DrlProfileCases, _DrlSourceCases, _DrlMachineCases, OutputDrlCase):
    def test_lt_rounded_hole_preserves_nc_bytes_and_keeps_strict_delivery_checks(self):
        # 现场第 5 行的双单位图元，对照 T01 850 µm。另加同刀圆孔和直槽验证缓存与孔型。
        features = ("#P 15.0535575 18.22148 r849.99 P 1 0 N\n"
                    "#P 0 1 r849.99 P 1 0 N\n#L 1 2 3 2 r850 P 1\n")
        table = _TABLE.replace("201 201", "850 850").replace("HITS=(1 1)", "HITS=(2 1)")
        output = _DRL.replace(b"0.201", b"0.850").replace(b"X0.000", b"X15.054Y18.221\nX0.000")
        self.genesis.source_features = self.genesis.features = features
        self.genesis.source_tools = (self.genesis.source_tools.replace("201 201", "849.99 850")
                                     .replace("count=(1 1)", "count=(2 1)"))
        self.genesis.table, self.genesis.output = table, output
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), output)

        request, previous = next(self._delivery_cases())
        for reason, pads, report, data in (
                ("孔位", features, table, output.replace(b"X0.000", b"X0.001")),
                ("加工数", features, table.replace("HITS=(2 1)", "HITS=(1 1)"), output),
                ("刀号或刀径", features, table, output.replace(b"0.850", b"0.849")),
                ("无对应", features.replace("r850", "r849.99"), table, output),
                ("尾孔", features.replace("0 N\n", "0 N;.drill_first_last=last\n", 1), table, output)):
            with self.subTest(reason=reason):
                self.genesis.features, self.genesis.table, self.genesis.output = pads, report, data
                result = self.service.run(request)
                self.assertIn(reason, result.message)
                self.assertIn("钻带内容未核验通过", result.message.splitlines()[0])
                self._assert_no_delivery(result, request, previous)

    def test_bad_slot_logs_both_original_feature_lines_and_preserves_existing_output(self):
        request, previous = next(self._delivery_cases())
        self.genesis.features = _FEATURES.replace("#L 1 2 3 2 r201 P 0", "  #L 1 2 3 2 r201 P 0 extra ;.x=abc")
        with self.assertLogs("xytd_cam.modules.drl.verify", "ERROR") as captured:
            result = self.service.run(request)
        self._assert_no_delivery(result, request, previous)
        self.assertIn("FEATURES 第 3 行", result.message)
        self.assertNotIn(".x=abc", result.message)
        self.assertEqual(captured.records[0].drl_feature, (
            "f01_", 3, "  #L 1 2 3 2 r201 P 0 extra ;.x=abc",
            "#L 0.0393701 0.0787402 0.1181102 0.0787402 r7.913 P 0 extra;.x=abc"))

    def test_previous_valid_output_cannot_fill_a_missing_export(self):
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        com = self.genesis.com

        def report_success_without_writing(command, **params):
            return ("0", "") if command == "ncd_ncf_export" else com(command, **params)

        with patch.object(self.genesis, "com", side_effect=report_success_without_writing):
            result = self.service.run(self.request)
        self.assertIn("钻带内容未核验通过", result.message.splitlines()[0])
        self.assertIn(previous.name, result.message)
        self._assert_no_delivery(result, self.request, previous)

    def test_rechecks_manifest_and_validated_bytes_after_von(self):
        def late_change():
            if not self.genesis._command_scope_active:
                output = next(item for item in self.genesis.calls.com.call_args_list if item.args[0] == "ncd_ncf_export")
                # 同长度且语法合法的内容也不能取代已校验的文件。
                (Path(output.kwargs["dir"]) / filename).write_bytes(_OLD_DRL)

        for filename in ("JOBX F01_.DRL", "extra.DRL"):
            with self.subTest(filename=filename), patch.object(self.genesis, "von", side_effect=late_change):
                self.genesis.calls.reset_mock()
                result = self.service.run(replace(self.request, layers=("f01", "f02")))
                self.assertFalse(result.ok)
                self.assertIn(filename, result.message)
                self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_second_destination_busy_restores_first_and_reports_delivery_error(self):
        replace_path = Path.replace

        def busy_second(source, target):
            if target == second:
                observed.append(previous.read_bytes())
                raise PermissionError("destination busy")
            return replace_path(source, target)

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(Path, "replace", busy_second):
                second = previous.with_name("JOBX F02_.DRL")
                second.write_bytes(b"old second")
                observed = []
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(second.name, result.message.splitlines()[0])
                self.assertIn("destination busy", result.message.splitlines()[0])
                self.assertEqual(observed, [_DRL])
                self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
                self.assertEqual({p: p.read_bytes() for p in previous.parent.iterdir()},
                                 {previous: _OLD_DRL, second: b"old second"})
                self.assertEqual(list(self.target.parent.glob("xytd_export_*")), [])

    def test_target_changed_or_created_during_nc_is_not_overwritten(self):
        com = self.genesis.com
        concurrent = _DRL.replace(b"X0.000", b"X7.000")

        def update_target(command, **params):
            if command == "ncd_ncf_export" and params["name"] == previous.name:
                changed.write_bytes(concurrent)
            return com(command, **params)

        for layer in ("F01", "F02"):
            with self.subTest(layer=layer), patch.object(self.genesis, "com", side_effect=update_target):
                folder = self.target / layer
                folder.mkdir(parents=True)
                previous = folder / "JOBX F01_.DRL"
                previous.write_bytes(_OLD_DRL)
                changed = folder / f"JOBX {layer}_.DRL"
                request = replace(self.request, layers=("f01", "f02"), output_dir=str(folder))
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(changed.as_posix(), result.message.replace("\\", "/"))
                self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
                self.assertEqual({p: p.read_bytes() for p in folder.iterdir()},
                                 {previous: _OLD_DRL, changed: concurrent})

    def test_unreadable_old_target_stops_before_any_genesis_write(self):
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        open_path = Path.open

        def deny_read(path, *args, **kwargs):
            if path == previous:
                raise PermissionError("cannot read old file")
            return open_path(path, *args, **kwargs)

        with patch.object(Path, "open", deny_read):
            result = self.service.run(self.request)
        self.assertIn(previous.name, result.message)
        self.assertIn("cannot read old file", result.message)
        self.genesis.calls.com.assert_not_called()
        self._assert_no_delivery(result, self.request, previous)

    def test_backup_cleanup_failure_reports_delivered_batch_and_residual_path(self):
        folder = self.target / "A0" / "DRL" / "一比一"
        folder.mkdir(parents=True)
        names = ("JOBX F01_.DRL", "JOBX F02_.DRL")
        (folder / names[0]).write_bytes(_OLD_DRL)
        unlink_path = Path.unlink

        def keep_backup(path, *args, **kwargs):
            if path.suffix == ".bak":
                raise PermissionError("backup busy")
            return unlink_path(path, *args, **kwargs)

        with patch.object(Path, "unlink", keep_backup):
            result = self.service.run(replace(self.request, layers=("f01", "f02"), auto_sort=True))
        self.assertFalse(result.ok)
        self.assertEqual((result.output_dir, result.exported_files), (folder.as_posix(), names))
        self.assertEqual(result.sorted_paths, tuple((folder / name).as_posix() for name in names))
        backup, = folder.glob("*.bak")
        self.assertIn("已交付", result.message)
        self.assertIn("backup busy", result.message)
        self.assertIn(backup.as_posix(), result.message.replace("\\", "/"))
        self.assertEqual(backup.read_bytes(), _OLD_DRL)
        self.assertEqual([(folder / name).read_bytes() for name in names], [_DRL, _DRL])

    def test_each_batch_uses_fresh_empty_directory_and_publishes_only_after_von(self):
        com = self.genesis.com
        von = self.genesis.von
        batches = set()
        names = ("JOBX F01_.DRL", "JOBX F02_.DRL")

        def record_directory(command, **params):
            if command == "ncd_ncf_export":
                directory = Path(params["dir"])
                if params["name"] == names[0]:
                    self.assertNotIn(directory, batches)
                    self.assertEqual(list(directory.iterdir()), [])
                    batches.add(directory)
                else:
                    self.assertIn(directory, batches)
                    self.assertTrue((directory / names[0]).is_file())
            return com(command, **params)

        def finish():
            if self.genesis._command_scope_active:
                return
            self.assertEqual(previous.read_bytes(), _OLD_DRL)
            self.assertFalse((previous.parent / names[1]).exists())
            von()

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(self.genesis, "com", side_effect=record_directory), \
                    patch.object(self.genesis, "von", side_effect=finish):
                result = self.service.run(request)
                self.assertTrue(result.ok, result.message)
                self.genesis.calls.von.assert_called_once_with()
                self.assertEqual(result.exported_files, names)
                self.assertEqual({p.name: p.read_bytes() for p in previous.parent.iterdir()}, dict.fromkeys(names, _DRL))
                self.assertFalse(any(directory.exists() for directory in batches))

    def test_dedup_runs_on_edit_and_pnl_before_export(self):
        self.genesis.steps = {"PNL", "EDIT"}
        result = self.service.run(replace(self.request, step="PNL"))
        self.assertTrue(result.ok, result.message)
        commands = self.genesis.calls.com.call_args_list
        runs = [i for i, item in enumerate(commands) if item.args[0] == "chklist_run"]
        self.assertEqual(len(runs), 2, "edit 与 pnl 各应跑一遍删除重孔")
        opened = [item.kwargs["name"] for item in commands if item.args[0] == "open_entity"]
        self.assertEqual(opened, ["EDIT", "PNL", "PNL"], "删除重孔各打开一次，导出前再打开所选 Step")
        export = next(i for i, item in enumerate(commands) if item.args[0] == "ncd_ncf_export")
        self.assertLess(max(runs), export, "删除重孔必须全部早于钻带导出")
        self.assertEqual(result.message.splitlines()[0], "钻带导出完成")

    def test_dedup_covers_pcs_main_panel_and_selected_export_step_once(self):
        self.genesis.steps = {"pcs", "pnl", "pnl-2", "set"}
        for step, dedup in (("pnl", ["pcs", "pnl"]), ("pnl-2", ["pcs", "pnl", "pnl-2"]),
                            ("set", ["pcs", "pnl", "set"])):
            with self.subTest(step=step):
                self.genesis.calls.com.reset_mock()
                result = self.service.run(replace(self.request, step=step, output_dir=str(self.target / step)))
                self.assertTrue(result.ok, result.message)
                commands = self.genesis.calls.com.call_args_list
                opened = [entry.kwargs["name"] for entry in commands if entry.args[0] == "open_entity"]
                self.assertEqual(opened, dedup + [step])
                self.assertEqual(result.message.splitlines()[1:], [
                    *(f"{name}：f01 已执行删除重孔" for name in dedup), f"清孔结果　{step} 毫米展开孔位和记录数未变",
                ])

    def test_dedup_prefers_related_single_piece_and_falls_back_on_empty_tree(self):
        self.genesis.steps = {"edit", "pcs-2", "pnl"}
        for children, expected in ((("pcs-2",), "pcs-2"), ((), "edit")):
            with self.subTest(children=children):
                self.genesis.calls.reset_mock()
                self.genesis.sr_steps["pnl"] = children
                result = self.service.run(replace(self.request, output_dir=str(self.target / expected)))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.message.splitlines()[1:], [
                    f"{expected}：f01 已执行删除重孔", "pnl：f01 已执行删除重孔", "清孔结果　pnl 毫米展开孔位和记录数未变",
                ])
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", expected, ("f01",)),
                    ("chklist_run", "JobX", "pnl", ("f01",)),
                    ("flatten_layer", "JobX", "pnl", "f01"),
                ])

    def test_dedup_preflight_reads_matrix_once_and_delegates_step_opening(self):
        self.genesis.steps = {"EDIT", "PNL"}
        matrix = (LayerMeta("f01", "board", "drill"), LayerMeta("gko", "board", "document"))
        request = replace(self.request, step="PNL", layers=("f01", "gko"))

        def before_sync(*args, **kwargs):
            list_layers.assert_called_once_with("JobX", strict_types=True)
            open_step.assert_not_called()

        with patch.object(self.genesis, "list_layers", return_value=matrix) as list_layers, \
                patch.object(self.genesis, "open_step") as open_step, \
                patch.object(self.genesis, "sync_dependent_steps", side_effect=before_sync) as sync, \
                patch("xytd_cam.modules.drl.service.DeleteDupHoleService") as service_type:
            service_type.return_value.run.return_value.ok = True
            result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        sync.assert_called_once_with("JobX", "PNL", dependent_steps=())
        open_step.assert_called_once_with("JobX", "PNL", require_group=True)
        self.assertEqual(service_type.return_value.run.call_args_list, [
            call(DeleteDupHoleRequest("JobX", "EDIT", ("f01",))),
            call(DeleteDupHoleRequest("JobX", "PNL", ("f01",))),
        ])

    def test_dedup_failure_aborts_export(self):
        self.genesis.failure = "chklist_run"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("删除重孔前置失败", result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertEqual(names.count("chklist_run"), 1, "首个 Step 失败即中止，不再跑下一个")
        self.assertNotIn("ncd_ncf_export", names)
        self.assertNotIn("create_layer", names)
        self.assertFalse(self.target.exists())

    def test_dedup_skips_missing_step_and_layerless_step(self):
        self.genesis.steps = {"pnl"}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("edit：工单无此 Step，跳过删除重孔", result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertEqual(names.count("chklist_run"), 1)

    def test_dedup_reports_configured_names_when_both_roles_are_missing(self):
        self.genesis.steps = {"set"}
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "edit": ["unit"], "pnl": ["board"]})
        with patch("xytd_cam.modules.drl.service.load_step_naming_config", return_value=config):
            result = self.service.run(replace(self.request, step="set"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message.splitlines()[1:], [
            "unit：工单无此 Step，跳过删除重孔",
            "board：工单无此 Step，跳过删除重孔",
            "set：f01 已执行删除重孔",
            "清孔结果　set 毫米展开孔位和记录数未变",
        ])

    def test_dedup_only_touches_selected_layers(self):
        """未勾选的钻孔层（f02）不能被删重孔波及。"""
        self.genesis.layers = {"f01", "f02", "f03"}
        result = self.service.run(replace(self.request, layers=("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message.splitlines()[1:], [
            "edit：f01 已执行删除重孔", "pnl：f01 已执行删除重孔", "清孔结果　pnl 毫米展开孔位和记录数未变",
        ])
        marked = [item.kwargs["name"] for item in self.genesis.calls.com.call_args_list
                  if item.args[0] == "affected_layer" and item.kwargs.get("affected") == "yes"]
        self.assertEqual(marked, ["f01", "f01"], "edit 与 pnl 各自只圈 f01 这一层")

    def test_dedup_skipped_when_selected_layer_is_not_drill(self):
        """勾选的层不是钻孔层时，整个 Step 跳过删重孔，但钻带导出照常进行。"""
        self.genesis.layers = {"f01", "gko"}
        original_do_info = self.genesis.do_info

        def row_with_signal(args, units="mm"):
            data = original_do_info(args, units=units)
            if args.split()[5] == "ROW":
                data = dict(data, gROWname=["f01", "gko"], gROWcontext=["board", "misc"],
                            gROWlayer_type=["drill", "document"], gROWside=["none"])
            return data

        self.genesis.do_info = row_with_signal
        self.genesis.calls.do_info.reset_mock()
        result = self.service.run(replace(self.request, layers=("gko",)))
        self.assertTrue(result.ok, result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertNotIn("chklist_run", names)
        self.assertIn("ncd_ncf_export", names)
        self.assertIn("所选图层无钻孔层，跳过删除重孔", result.message)
        self.assertEqual(names.count("open_entity"), 1)

    def test_validation_blocks_missing_step_layer_and_conflicting_names(self):
        for request in (replace(self.request, step="no-step"), replace(self.request, layers=("f03",)),
                        replace(self.request, layers=("f01", "F01_")), replace(self.request, angle=45),
                        replace(self.request, machine=" "), replace(self.request, layers=()),
                        replace(self.request, x_scale=float("inf")), replace(self.request, y_scale=0),
                        replace(self.request, y_scale=float("nan")), replace(self.request, y_scale=0.0000049),
                        replace(self.request, layers=("f01", "f01")), replace(self.request, x_scale=0.000001),
                        replace(self.request, job="bad,job"), replace(self.request, machine="lt_excellon\nCOM")):
            with self.subTest(request=request):
                self.assertFalse(self.service.run(request).ok)
        self.genesis.calls.com.assert_not_called()
        self.assertFalse(self.target.exists())

    def _assert_generation_failure(self, result):
        self.assertFalse(result.ok)
        first = result.message.splitlines()[0]
        self.assertIn("钻带生成或导出失败，内容未核验", first)
        self.assertNotIn("钻带内容未核验通过", first)

    def test_only_create_drill_status_10004_includes_troubleshooting(self):
        original = self.genesis.com
        for failed in ("ncd_cre_drill", "ncd_register", "ncd_ncf_export"):
            def fail_command(command, **params):
                if command == failed:
                    return "10004", "NC error"
                return original(command, **params)

            with self.subTest(failed=failed), patch.object(self.genesis, "com", fail_command):
                with self.assertLogs("xytd_cam.modules.drl.service", "ERROR"):
                    result = self.service.run(self.request)
                self._assert_generation_failure(result)
                self.assertIn(f"{failed} 失败，状态码 10004：NC error", result.message)
                for hint in ("drlopti", "Hook", "sed", "未关闭弹窗", "logs/gnd.log"):
                    self.assertEqual(hint in result.message, failed == "ncd_cre_drill", result.message)
                self.assertNotIn("f01_", self.genesis.layers)

    def test_create_drill_failure_still_cleans_temp_and_restores_units(self):
        self.genesis.units = "mm"
        self.genesis.failure = "ncd_cre_drill"
        with self.assertLogs("xytd_cam.modules.drl.service", "ERROR"):
            result = self.service.run(self.request)
        self._assert_generation_failure(result)
        self.assertRegex(result.message, "ncd_cre_drill.*19")
        self.assertNotIn("drlopti", result.message)
        self.assertNotIn("f01_", self.genesis.layers)
        self.assertEqual(self.genesis.units, "mm")
        self.assertEqual(self.genesis.calls.com.call_args_list[-6:], [
            call("display_layer", number=1, name="f01", display="yes"), call("work_layer", name="f01"),
            call("get_work_layer"), call("delete_layer", layer="f01_"), call("units", type="mm"), call("get_units"),
        ])
