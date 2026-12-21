"""钻带前置清孔的只读拦截与部分写入保护。"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock, patch

if __package__:
    from . import test_output_drl as drl
    from .fakes import FakeTransport
else:
    import test_output_drl as drl
    from fakes import FakeTransport
from xytd_cam.core.genesis_client import GenesisClient, parse_csh_info
from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.output_drl import OutputDrlService
from xytd_cam.ui.contracts import TOOL_SPECS


class OutputDrlPreflightTests(drl.OutputDrlCase):
    def setUp(self):
        super().setUp()
        self.target.mkdir()
        self.previous = self.target / "JOBX F01_.DRL"
        self.previous.write_bytes(drl._OLD_DRL)
        self.genesis.steps.add("rotated")
        self.genesis.sr_steps["pnl"] = ("rotated",)
        self.genesis.rotated_steps["rotated"] = "edit"

    def _assert_stopped(self, result):
        self._assert_no_delivery(result, self.request, self.previous)
        self.assertEqual(list(self.target.parent.glob("xytd_export_*")), [])

    def _assert_read_only(self):
        result = self.service.run(self.request)
        self._assert_stopped(result)
        self.genesis.calls.com.assert_not_called()
        self.assertNotIn("可能已修改工单", result.message)
        return result.message

    @contextmanager
    def _panel_attrs(self, names, values):
        read = self.genesis.do_info

        def panel_attrs(args, units="mm"):
            if args.endswith("/pnl -d ATTR"):
                return parse_csh_info(f"set gATTRname = ({names})\nset gATTRval = ({values})")
            return read(args, units=units)

        with patch.object(self.genesis, "do_info", side_effect=panel_attrs):
            yield

    def test_panel_with_only_blank_source_values_follows_its_own_sr(self):
        self.genesis.steps.add("pcs-2")
        self.genesis.rotated_steps["rotated"] = "pcs-2"
        for names, values in ((".rotated_of", "''"), (".flipped_of", "' '"),
                              (".rotated_of other .flipped_of", "'' edit ''")):
            with self.subTest(names=names), self._panel_attrs(names, values):
                self.genesis.calls.reset_mock()
                result = self.service.run(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "pcs-2", ("f01",)),
                    ("chklist_run", "JobX", "pnl", ("f01",)),
                    ("update_dependent_step", "JobX", "rotated"),
                    ("flatten_layer", "JobX", "pnl", "f01"),
                ])

    def test_panel_with_incomplete_or_conflicting_sources_stops_before_writing(self):
        for names, values in ((".rotated_of .flipped_of", "''"),
                              (".rotated_of .rotated_of", "'' ''"),
                              (".rotated_of .flipped_of", "'' edit"),
                              (".rotated_of .flipped_of", "edit rotated")):
            with self.subTest(names=names, values=values), self._panel_attrs(names, values):
                self.assertIn("pnl", self._assert_read_only())

    def test_blank_source_on_rotated_panel_variant_still_stops_before_writing(self):
        self.genesis.steps.add("pnl-90")
        self.request = replace(self.request, step="pnl-90")
        self.genesis.rotated_steps["pnl-90"] = ""
        self.assertIn("pnl-90", self._assert_read_only())

    def test_dependent_attribute_without_value_is_not_an_empty_table(self):
        read = self.genesis.do_info
        for attrs in ({"gATTRname": [".rotated_of"], "gATTRval": []},
                      {"gATTRname": ".flipped_of"}, {"gATTRname": ".rotated_of", "gATTRval": " "},
                      {"gATTRname": [".rotated_of", ".flipped_of"], "gATTRval": [" ", "edit"]},
                      {"gATTRname": [" "], "gATTRval": ["edit"]},
                      {"gATTRname": [".rotated_of", ".flipped_of"], "gATTRval": ["edit", "pnl"]}):
            def invalid_attrs(args, units="mm"):
                return attrs if args.endswith("/rotated -d ATTR") else read(args, units=units)

            with self.subTest(attrs=attrs), patch.object(self.genesis, "do_info", side_effect=invalid_attrs):
                self.assertIn("rotated", self._assert_read_only())

    def test_unreadable_step_tables_cannot_redirect_dedup_to_unrelated_edit(self):
        self.genesis.steps.add("pcs-2")
        self.genesis.rotated_steps["rotated"] = "pcs-2"
        read = self.genesis.do_info
        for step, field, reply in (
            ("pnl", "SR", ""), ("pnl", "SR", "set gSRnx = ()"),
            ("rotated", "SR", ""), ("rotated", "ATTR", "unexpected data"),
            ("rotated", "ATTR", "set gATTRname = ()"),
            ("rotated", "ATTR", "set gATTRval = ()"),
            ("rotated", "ATTR", "set gATTRname = (.rotated_of\nset gATTRval = (pcs-2)"),
            ("pcs-2", "SR", ""), ("pcs-2", "ATTR", ""),
        ):
            def damaged(args, units="mm"):
                if args.endswith(f"/{step} -d {field}"):
                    return parse_csh_info(reply)
                return read(args, units=units)

            with self.subTest(step=step, field=field, reply=reply), patch.object(
                    self.genesis, "do_info", side_effect=damaged):
                self.assertIn(step, self._assert_read_only())

    def test_explicit_empty_step_tables_allow_named_fallback(self):
        read = self.genesis.do_info

        def empty_tables(args, units="mm"):
            if args.endswith(" -d SR"):
                return parse_csh_info("set gSRstep = ()")
            if args.endswith(" -d ATTR"):
                return parse_csh_info("set gATTRname = ()\nset gATTRval = ()")
            return read(args, units=units)

        with patch.object(self.genesis, "do_info", side_effect=empty_tables):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_source_missing_from_job_must_not_fall_back_to_edit(self):
        self.genesis.rotated_steps["rotated"] = "pcs-missing"
        self.assertIn("pcs-missing", self._assert_read_only())

    def test_dependent_cycle_stops_before_opening_any_step(self):
        self.genesis.rotated_steps["edit"] = "rotated"
        self.assertIn("rotated", self._assert_read_only())

    def test_original_and_conflicting_roles_are_not_writable_sources(self):
        self.genesis.steps.update(("edit-90", "orig", "net", "part"))
        self.genesis.sr_steps["pnl"] = ("part", "edit-90")
        for source in ("orig", "net", "edit"):
            self.genesis.rotated_steps["edit-90"] = source
            config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "orig": ["edit"], "edit": ["part"]})
            with self.subTest(source=source), patch("xytd_cam.modules.output_drl.load_step_naming_config",
                                                    return_value=config):
                self.assertIn(source, self._assert_read_only())

    def test_fallback_must_not_follow_edit_into_an_original(self):
        self.genesis.steps.add("orig")
        self.genesis.sr_steps.clear()
        self.genesis.rotated_steps["edit"] = "orig"
        self.assertIn("orig", self._assert_read_only())

    def test_incomplete_sr_cannot_trigger_whole_job_fallback(self):
        read = self.genesis.do_info
        for rows in ({"gSRnx": ["1"]}, {"gSRstep": [" "], "gSRny": ["1"]},
                     {"gSRstep": ["edit"], "gSRnx": ["1", "1"]}):
            def broken_sr(args, units="mm"):
                return rows if args.endswith("/pnl -d SR") else read(args, units=units)

            with self.subTest(rows=rows), patch.object(self.genesis, "do_info", side_effect=broken_sr):
                self.assertIn("pnl", self._assert_read_only())

    @contextmanager
    def _selected_type(self, replacement, *, after_reads=0):
        read = self.genesis.do_info
        rows = 0

        def changed_matrix(args, units="mm"):
            nonlocal rows
            data = read(args, units=units)
            if args.split()[5] == "ROW":
                rows += 1
                if rows > after_reads:
                    if replacement is None:
                        del data["gROWlayer_type"]
                    elif isinstance(replacement, list):
                        data["gROWlayer_type"] = replacement
                    else:
                        data["gROWlayer_type"][data["gROWname"].index("f01")] = replacement
            return data

        with patch.object(self.genesis, "do_info", side_effect=changed_matrix):
            yield

    def test_missing_layer_type_column_cannot_skip_dedup(self):
        with self._selected_type(None):
            self._assert_read_only()

    def test_short_layer_type_column_cannot_skip_dedup(self):
        with self._selected_type([]):
            self._assert_read_only()

    def test_blank_selected_layer_type_cannot_skip_dedup(self):
        with self._selected_type(" "):
            self._assert_read_only()

    def test_selected_drill_changed_to_document_after_context_load(self):
        self.service = OutputDrlService(self.genesis, job="JobX", step="pnl")
        self.assertEqual(self.service.load_context().layers[0].layer_type, "drill")
        with self._selected_type("document"):
            self._assert_read_only()

    def _rpc_service(self):
        # 工作台每次 RPC 都创建新服务，不能依赖 load_context 留在上个实例的状态。
        def dispatch(tool_id, action, args, kwargs):
            tool = TOOL_SPECS[tool_id]
            service = tool.service(self.genesis, **(tool.options or {}))
            return getattr(service, action)(*args, **kwargs)

        bridge = Mock()
        bridge.call.side_effect = dispatch
        return create_rpc_service("output_drl", bridge)

    def test_runner_rechecks_selected_type_even_with_new_service_instance(self):
        self.service = self._rpc_service()
        self.assertEqual(self.service.load_context().layers[0].layer_type, "drill")
        with self._selected_type("signal"):
            self._assert_read_only()

    def test_runner_keeps_explicit_non_drill_compatibility(self):
        proxy = self._rpc_service()
        with self._selected_type("document"):
            self.assertEqual(proxy.load_context().layers[0].layer_type, "document")
            result = proxy.run(self.request)
        self.assertTrue(result.ok, result.message)
        commands = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertNotIn("chklist_run", commands)
        self.assertIn("ncd_ncf_export", commands)

    def test_selected_drill_changed_before_first_step_is_rechecked(self):
        with self._selected_type("signal", after_reads=1):
            self._assert_read_only()

    def test_truncated_column_before_first_step_even_if_first_type_is_present(self):
        with self._selected_type(["drill"], after_reads=1):
            self._assert_read_only()

    def test_duplicate_layer_rows_cannot_disagree_about_drilling(self):
        read = self.genesis.do_info

        def duplicate(args, units="mm"):
            data = read(args, units=units)
            if args.split()[5] == "ROW":
                data.update(gROWname=["f01", "F01"], gROWlayer_type=["drill", "document"])
            return data

        with patch.object(self.genesis, "do_info", side_effect=duplicate):
            self.assertIn("f01", self._assert_read_only().lower())

    def test_mixed_request_rechecks_non_drill_type_before_first_write(self):
        self.request = replace(self.request, layers=("f01", "f02"))
        with self._selected_type(["drill", "document"]):
            with self._selected_type(["drill", "drill"], after_reads=1):
                self._assert_read_only()

    def test_failed_matrix_read_does_not_claim_checklist_was_sent(self):
        read = self.genesis.list_layers
        with patch.object(self.genesis, "list_layers", side_effect=[read("JobX"), EOFError("matrix EOF")]):
            message = self._assert_read_only()
        self.assertIn("matrix EOF", message)
        self.assertNotIn("结果未知", message)

    def test_temp_created_between_steps_is_preserved_and_stops_sync(self):
        read = self.genesis.do_info

        def occupied(args, units="mm"):
            matrix = read(args, units=units)
            # 首步收尾快照已形成，第二步开始前才出现同名层。
            if args.split()[5] == "ROW" and self.genesis.drill_events() == [("chklist_run", "JobX", "edit", ("f01",))]:
                self.genesis.layers.add("F01+++")
            return matrix

        with patch.object(self.genesis, "do_info", side_effect=occupied):
            result = self.service.run(self.request)
        self._assert_stopped(result)
        self.assertIn("edit：f01 已删除重孔", result.message)
        self.assertIn("F01+++", result.message)
        self.assertIn("F01+++", self.genesis.layers)
        self.assertEqual(self.genesis.drill_events(), [("chklist_run", "JobX", "edit", ("f01",))])

    def test_temp_created_before_first_checklist_is_not_deleted(self):
        com = self.genesis.com

        def occupied(command, **params):
            if command == "chklist_cupd":
                self.genesis.layers.add("F01+++")
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=occupied):
            result = self.service.run(self.request)
        self._assert_stopped(result)
        self.assertIn("F01+++", result.message)
        self.assertIn("F01+++", self.genesis.layers)
        self.assertNotIn("可能已修改工单", result.message)
        self.assertEqual(self.genesis.drill_events(), [])

    def test_unconfirmed_unit_restore_stops_export_before_second_step(self):
        com = self.genesis.com

        def ignored(command, **params):
            if command == "units" and params["type"] == "inch":
                return "0", ""
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=ignored):
            result = self.service.run(self.request)
        self._assert_stopped(result)
        self.assertRegex(result.message, "inch.*mm")
        self.assertIn("未回滚", result.message)
        self.assertIn("edit：f01 已执行删除重孔", result.message)
        self.assertEqual(self.genesis.drill_events(), [("chklist_run", "JobX", "edit", ("f01",))])

    def test_failed_inner_sync_stops_outer_sync_and_export(self):
        self.genesis.steps.add("pnl-90")
        self.genesis.rotated_steps["pnl-90"] = "pnl"
        self.genesis.failure = "update_dependent_step"
        self.request = replace(self.request, step="pnl-90")
        result = self.service.run(self.request)
        self._assert_stopped(result)
        self.assertIn("未回滚", result.message)
        self.assertIn("update_dependent_step", result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "rotated"),
        ])

    def test_type_changed_during_sync_stops_before_nc(self):
        read = self.genesis.do_info

        def changed_after_sync(args, units="mm"):
            data = read(args, units=units)
            if args.split()[5] == "ROW" and any(item.args[0] == "update_dependent_step"
                                               for item in self.genesis.calls.com.call_args_list):
                data["gROWlayer_type"][data["gROWname"].index("f01")] = "signal"
            return data

        with patch.object(self.genesis, "do_info", side_effect=changed_after_sync):
            result = self.service.run(self.request)
        self._assert_stopped(result)
        commands = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertIn("update_dependent_step", commands)
        self.assertNotIn("create_layer", commands)
        self.assertNotIn("ncd_ncf_export", commands)
        self.assertIn("edit：f01 已删除重孔", result.message)
        self.assertIn("pnl：f01 已删除重孔", result.message)

    def _fail_second_step(self, command, *, disconnect=False):
        transport = FakeTransport(self.genesis.layers)
        client = GenesisClient(transport)
        send, recv = transport.send_line, transport.recv_line
        runs = []

        def interrupt(line):
            send(line)
            if line.startswith("@%#%@COM chklist_run,"):
                runs.append(tuple(transport.affected))
            if len(runs) == 2 and line.startswith(f"@%#%@COM {command},"):
                transport.replies.clear()
                if not disconnect:
                    transport.replies.extend(("19", "second step error"))

        def receive():
            if disconnect and not transport.replies:
                raise EOFError("second step disconnected")
            return recv()

        with patch.object(client, "do_info", self.genesis.do_info), \
                patch.object(transport, "send_line", side_effect=interrupt), \
                patch.object(transport, "recv_line", side_effect=receive):
            result = OutputDrlService(client).run(self.request)
        self._assert_stopped(result)
        self.assertEqual(runs, [("f01",), ("f01",)])
        opened = [line for line in transport.commands if line.startswith("COM open_entity,")]
        self.assertEqual(len(opened), 2)
        self.assertIn("name=edit,", opened[0])
        self.assertIn("name=pnl,", opened[1])
        for line in transport.commands:
            self.assertFalse(line.startswith(("COM update_dependent_step,", "COM create_layer,", "COM ncd_")), line)
        self.assertIn("edit：f01 已删除重孔", result.message)
        self.assertIn("pnl", result.message)
        self.assertIn("未回滚", result.message)
        if disconnect:
            self.assertTrue(client.communication_failed)
            self.assertTrue(transport.commands[-1].startswith(f"COM {command},"))
            self.assertIn("VON", result.message)
        else:
            self.assertIn("second step error", result.message)
            self.assertEqual(transport.commands[-1], "VON ")
        return result.message

    def test_second_step_nonzero_stops_sync_and_nc(self):
        self.assertIn("19", self._fail_second_step("chklist_run"))

    def test_second_step_close_failure_preserves_completed_work(self):
        message = self._fail_second_step("chklist_close")
        self.assertIn("收尾失败", message)
        self.assertIn("pnl：f01 已执行删除重孔", message)

    def test_second_step_lost_reply_names_uncertain_step_and_layer(self):
        message = self._fail_second_step("chklist_run", disconnect=True)
        self.assertRegex(message, r"pnl.*f01.*(未知|不明|未确认)")
