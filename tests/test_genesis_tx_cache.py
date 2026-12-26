"""GenesisClient 单事务级读缓存专项单元测试。"""

from __future__ import annotations

import os
import tempfile
import unittest
from collections import deque
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.step_naming import StepNamingConfig
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import LayerMeta, OriginRequest


class _TxCacheTransport:
    """最小协议仿真传输层，记录真实发往 Genesis 的每一条命令。"""

    def __init__(self, *, layers=None, steps=None, units="mm", active_job="JobX", active_step="edit"):
        self.layers = list(layers) if layers is not None else [
            ("gtl", "board", "signal", "top"),
            ("f01", "board", "drill", "none"),
            ("tmp1", "misc", "document", "none"),
        ]
        self.steps = list(steps) if steps is not None else ["edit", "pnl"]
        self.units = units
        self.active_job = active_job
        self.active_step = active_step
        self.commands: list[str] = []
        self.replies: deque[str] = deque()
        self.fail_next: dict[str, tuple[str, str]] = {}
        self.raise_on: dict[str, Exception] = {}

    def _count(self, prefix: str) -> int:
        return sum(1 for cmd in self.commands if cmd.startswith(prefix))

    def info_count(self, keyword: str = "") -> int:
        return sum(
            1 for cmd in self.commands
            if cmd.startswith("COM info,") and (not keyword or keyword in cmd)
        )

    def send_line(self, line: str) -> None:
        assert line.startswith("@%#%@"), line
        raw = line[len("@%#%@"):]
        self.commands.append(raw)
        kind, _, rest = raw.partition(" ")
        cmd_name = rest.split(",", 1)[0].strip() if rest else ""
        if cmd_name in self.raise_on:
            raise self.raise_on.pop(cmd_name)
        if kind in {"VOF", "VON", "DO_INFO", "SU_ON", "SU_OFF"}:
            return
        if kind in {"PAUSE", "MOUSE"}:
            self.replies.extend(("0", "", "OK"))
            return
        params = {}
        if "," in rest:
            for item in rest.split(",")[1:]:
                k, _, v = item.partition("=")
                params[k] = v
        if cmd_name in self.fail_next:
            self.replies.extend(self.fail_next.pop(cmd_name))
            return
        answer = ""
        if kind == "COM" and cmd_name == "info":
            args = params.get("args", "")
            out_file = Path(params["out_file"])
            if "-d ROW" in args:
                names = " ".join(f"'{item[0]}'" for item in self.layers)
                contexts = " ".join(f"'{item[1]}'" for item in self.layers)
                types = " ".join(f"'{item[2]}'" for item in self.layers)
                sides = " ".join(f"'{item[3]}'" for item in self.layers)
                out_file.write_text(
                    f"set gROWname = ({names})\n"
                    f"set gROWcontext = ({contexts})\n"
                    f"set gROWlayer_type = ({types})\n"
                    f"set gROWside = ({sides})\n",
                    encoding="utf-8",
                )
            elif "-d STEPS_LIST" in args:
                step_text = " ".join(f"'{s}'" for s in self.steps)
                out_file.write_text(f"set gSTEPS_LIST = ({step_text})\n", encoding="utf-8")
            elif "-d FEAT_HIST" in args:
                out_file.write_text("set gFEAT_HISTtotal = 0\n", encoding="utf-8")
            else:
                out_file.write_text("", encoding="utf-8")
        elif kind == "COM" and cmd_name == "get_units":
            answer = self.units
        elif kind == "COM" and cmd_name == "units":
            self.units = params["type"]
        elif kind == "COM" and cmd_name == "delete_layer":
            target = params["layer"]
            self.layers = [item for item in self.layers if item[0] != target]
        elif kind == "COM" and cmd_name == "create_layer":
            self.layers.append((params["layer"], "misc", "document", "none"))
        elif kind == "COM" and cmd_name == "display_get_conf":
            Path(params["file"]).write_text(
                f"job={self.active_job}\nstep={self.active_step}\n",
                encoding="utf-8",
            )
        elif kind == "COM" and cmd_name == "get_work_layer":
            answer = "gtl"
        elif kind == "COM" and cmd_name == "get_affect_layer":
            answer = "gtl f01"
        elif kind == "COM" and cmd_name == "get_disp_layers":
            answer = "gtl"
        elif kind == "COM" and cmd_name == "get_select_count":
            answer = "0"
        elif kind == "COM" and cmd_name == "ncd_get_current":
            answer = "lt_excellon"
        self.replies.extend(("0", answer))

    def recv_line(self) -> str:
        return self.replies.popleft()

    def close(self) -> None:
        pass


class _DeletionTransport(_TxCacheTransport):
    """在指定 FEAT_HIST 回执之后改变宿主状态，不覆盖客户端的缓存方法。"""

    def __init__(self, names, after_hist=0, change=None):
        super().__init__(steps=["edit"], active_job="job", layers=[
            ("gtl", "board", "signal", "top"),
            *((name, "misc", "document", "none") for name in names),
        ])
        self.after_hist = after_hist
        self.change = change
        self.fail_query = ""
        self.lose_delete_ack = False
        self.incomplete_row = ""

    def recv_line(self):
        if self.lose_delete_ack and self.commands[-1].startswith("COM delete_layer,"):
            raise OSError("broken pipe")
        reply = super().recv_line()
        if not self.replies and "-d FEAT_HIST" in self.commands[-1]:
            if self.info_count("-d FEAT_HIST") == self.after_hist:
                self.change(self)
        return reply

    def send_line(self, line):
        if self.fail_query and self.fail_query in line:
            self.fail_next["info"] = ("1", "read failed")
        super().send_line(line)
        if self.incomplete_row and "-d ROW" in line:
            path = Path(line.split("out_file=", 1)[1].split(",", 1)[0])
            rows = path.read_text(encoding="utf-8").splitlines()
            if self.incomplete_row == "short":
                rows[-1] = "set gROWside = ('top')"
            elif self.incomplete_row == "missing":
                rows.pop()
            else:
                rows = rows[:1]
            path.write_text("\n".join(rows), encoding="utf-8")

    def deletes(self):
        return [cmd for cmd in self.commands if cmd.startswith("COM delete_layer,")]


class GenesisTxCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(self._tmp.cleanup)
        env = patch.dict(os.environ, {"GENESIS_DIR": self._tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.transport = _TxCacheTransport()
        self.client = GenesisClient(self.transport)

    def _delete_plus(self, after_hist=0, change=None, names=("tmp+++",)):
        req = OriginRequest("job", "edit", "delete_plus_layers", layers=names)
        preview_host = _DeletionTransport(names)
        host = _DeletionTransport(names, after_hist, change)
        config = StepNamingConfig.from_preset("default")
        with patch("xytd_cam.modules.origin_common.load_step_naming_config", return_value=config):
            preview = OriginOperationsService(GenesisClient(preview_host), action=req.action).preview(req)
            self.assertTrue(preview.ok and preview.requires_confirmation and preview.token, preview.message)
            self.assertEqual(preview_host.deletes(), [])
            service = OriginOperationsService(GenesisClient(host), action=req.action)
            result = service.run(replace(req, confirmed=True, token=preview.token))
        self.assertGreaterEqual(host.info_count("-d FEAT_HIST"), after_hist)
        return host, result

    def test_delete_plus_rechecks_steps_metadata_and_editor_after_each_snapshot(self):
        def change_side(host):
            host.layers[0] = ("gtl", "board", "signal", "bottom")

        for change in (lambda host: host.steps.append("pnl"), change_side,
                       lambda host: setattr(host, "active_job", "other")):
            for after_hist in (1, 2):
                with self.subTest(change=change, after_hist=after_hist):
                    host, result = self._delete_plus(after_hist, change)
                    self.assertEqual(host.deletes(), [], result.message)
                    self.assertFalse(result.ok)
                    self.assertEqual(result.count, 0)
                    self.assertEqual(host.info_count("-d FEAT_HIST"), after_hist)

    def test_names_only_matrix_does_not_reuse_default_or_strict_metadata(self):
        host = _DeletionTransport(("tmp+++",))
        host.incomplete_row = "names_only"
        client = GenesisClient(host)
        self.assertEqual(client.list_layers("job")[-1], LayerMeta("tmp+++"))
        self.assertEqual(client.list_layers("job", check_optional_metadata=True)[-1], LayerMeta("tmp+++", "", "", ""))
        with self.assertRaisesRegex(RuntimeError, "gROWlayer_type"):
            client.list_layers("job", strict_metadata=True)

    def test_delete_plus_rejects_incomplete_matrix_even_when_defaults_match(self):
        for after_hist in (1, 2):
            for kind in ("short", "missing", "names_only"):
                with self.subTest(after_hist=after_hist, kind=kind):
                    host, result = self._delete_plus(after_hist, lambda h: setattr(h, "incomplete_row", kind))
                    self.assertEqual(host.deletes(), [], result.message)
                    self.assertFalse(result.ok)
                    self.assertEqual(host.info_count("-d FEAT_HIST"), after_hist)

    def test_delete_plus_stops_on_final_read_failure(self):
        for query in ("-d ROW", "-d STEPS_LIST"):
            with self.subTest(query=query):
                host, result = self._delete_plus(2, lambda h: setattr(h, "fail_query", query))
                self.assertEqual(host.deletes(), [])
                self.assertFalse(result.ok)
                self.assertIn("read failed", result.message)
        host, result = self._delete_plus(2, lambda h: h.fail_next.update(display_get_conf=("1", "")))
        self.assertFalse(result.ok)
        self.assertEqual(host.deletes(), [])

    def test_delete_plus_never_retries_or_counts_unverified_write(self):
        def lose_ack(host):
            host.lose_delete_ack = True

        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            host, result = self._delete_plus(3, lose_ack, ("tmp+++", "tmp2+++"))
        self.assertEqual([row[0] for row in host.layers], ["gtl", "tmp2+++"])
        self.assertEqual(host.deletes(), ["COM delete_layer,layer=tmp+++"])
        self.assertFalse(result.ok)
        self.assertEqual(result.count, 0)
        self.assertIn("tmp+++ 删除未确认", result.message)

    def test_delete_plus_accounts_for_verified_deletions_only(self):
        names = ("tmp+++", "tmp2+++")
        host, result = self._delete_plus(4, lambda h: h.steps.append("pnl"), names)
        self.assertEqual(host.deletes(), ["COM delete_layer,layer=tmp+++"])
        self.assertFalse(result.ok)
        self.assertEqual(result.count, 1)
        self.assertIn("已核实删除：tmp+++。", result.message)
        host, result = self._delete_plus(names=names)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.count, 2)
        self.assertEqual(host.deletes(), [f"COM delete_layer,layer={name}" for name in names])

    def test_repeated_readonly_queries_hit_cache_within_single_transaction(self):
        first_layers = self.client.list_layers("JobX")
        second_layers = self.client.list_layers("JobX")
        self.assertEqual(first_layers, second_layers)
        self.assertEqual(self.transport.info_count("-d ROW"), 1)

        # 不同参数键与不同 job 各自独立缓存，互不串扰
        strict_layers = self.client.list_layers("JobX", strict_types=True)
        strict_layers_again = self.client.list_layers("JobX", strict_types=True)
        meta_layers = self.client.list_layers("JobX", strict_metadata=True)
        meta_layers_again = self.client.list_layers("JobX", strict_metadata=True)
        other_job_layers = self.client.list_layers("JobY")
        self.assertEqual(strict_layers, strict_layers_again)
        self.assertEqual(meta_layers, meta_layers_again)
        self.assertEqual(len(other_job_layers), 3)
        self.assertEqual(self.transport.info_count("-d ROW"), 4)

        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.transport.info_count("-d STEPS_LIST"), 1)

        self.assertEqual(self.client.get_units(), "mm")
        self.assertEqual(self.client.get_units(), "mm")
        self.assertEqual(self.transport._count("COM get_units"), 1)

    def test_readonly_whitelist_commands_preserve_cache(self):
        self.assertEqual(len(self.client.list_layers("JobX")), 3)
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.client.get_units(), "mm")

        notes: list[str] = []
        with self.client.command_scope(notes):
            self.client.com("zoom_home")
            self.client.com("zoom_area", x1=0, y1=0, x2=10, y2=10)
            self.client.com("vof")
            self.client.com("von")
            self.client.com("get_work_layer")
            self.client.com("get_affect_layer")
            self.client.com("get_disp_layers")
            self.client.com("get_select_count")
            self.client.com("ncd_get_current")
            self.client._exchange("DO_INFO", "-t matrix -e JobX/matrix -d ROW")
            self.client.get_active_context(live=True)
        self.client.vof()
        self.client.von()
        self.assertEqual(notes, [])

        # 所有白名单命令执行完毕后，三类元数据仍命中缓存，不产生额外底层查询
        self.assertEqual(len(self.client.list_layers("JobX")), 3)
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.client.get_units(), "mm")
        self.assertEqual(self.transport.info_count("-d ROW"), 1)
        self.assertEqual(self.transport.info_count("-d STEPS_LIST"), 1)
        self.assertEqual(self.transport._count("COM get_units"), 1)

    def test_mutating_and_navigation_commands_invalidate_cache_on_success_and_failure(self):
        cases = [
            ("create_layer", lambda c: c.com("create_layer", layer="added")),
            ("delete_layer", lambda c: c.com("delete_layer", layer="tmp1")),
            ("units", lambda c: c.com("units", type="inch")),
            ("open_entity", lambda c: c.com("open_entity", name="pnl", type="step", job="JobX")),
            ("copy_entity", lambda c: c.com("copy_entity", type="step", source_name="edit", dest_name="s2")),
            ("matrix_layer_type", lambda c: c.com("matrix_layer_type", layer="gtl", type="signal")),
            ("rename_layer", lambda c: c.com("rename_layer", old_name="tmp1", new_name="tmp2")),
            ("aux_set_group", lambda c: c.aux("set_group", group="1")),
            ("pause", lambda c: c.pause("confirm")),
        ]
        for label, action in cases:
            for failed in (False, True):
                if failed and label in ("aux_set_group", "pause"):
                    continue
                with self.subTest(command=label, failed=failed):
                    transport = _TxCacheTransport()
                    client = GenesisClient(transport)
                    client.list_layers("JobX")
                    client.list_steps("JobX")
                    client.get_units()
                    self.assertEqual(transport.info_count("-d ROW"), 1)
                    self.assertEqual(transport.info_count("-d STEPS_LIST"), 1)
                    self.assertEqual(transport._count("COM get_units"), 1)

                    if failed:
                        transport.fail_next[label] = ("19", "rejected")
                    action(client)

                    transport.steps = ["edit", "pnl", "set"]
                    transport.units = "inch"
                    self.assertEqual(client.list_steps("JobX"), ("edit", "pnl", "set"))
                    self.assertEqual(client.get_units(), "inch")
                    client.list_layers("JobX")
                    self.assertEqual(transport.info_count("-d ROW"), 2)
                    self.assertEqual(transport.info_count("-d STEPS_LIST"), 2)
                    self.assertEqual(transport._count("COM get_units"), 2)

    def test_communication_exception_also_clears_cache(self):
        self.client.list_layers("JobX")
        self.client.get_units()
        self.assertTrue(self.client._tx_cache)
        self.transport.raise_on["create_layer"] = OSError("broken pipe")
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            with self.assertRaises(GenesisCommunicationError):
                self.client.com("create_layer", layer="boom")
        self.assertEqual(self.client._tx_cache, {})

    def test_invalidate_cache_forces_fresh_queries(self):
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.client.get_units(), "mm")
        self.assertEqual(len(self.client.list_layers("JobX")), 3)

        self.transport.layers.append(("gbl", "board", "signal", "bottom"))
        self.transport.steps.append("set")
        self.transport.units = "inch"

        self.client.invalidate_cache()
        self.assertEqual(len(self.client.list_layers("JobX")), 4)
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl", "set"))
        self.assertEqual(self.client.get_units(), "inch")
        self.assertEqual(self.transport.info_count("-d ROW"), 2)
        self.assertEqual(self.transport.info_count("-d STEPS_LIST"), 2)
        self.assertEqual(self.transport._count("COM get_units"), 2)

    def test_distinct_client_instances_do_not_share_cache(self):
        transport_a = _TxCacheTransport(units="mm", steps=["edit"])
        transport_b = _TxCacheTransport(units="inch", steps=["pnl"])
        client_a = GenesisClient(transport_a)
        client_b = GenesisClient(transport_b)

        self.assertEqual(client_a.get_units(), "mm")
        self.assertEqual(client_b.get_units(), "inch")
        self.assertEqual(client_a.list_steps("JobX"), ("edit",))
        self.assertEqual(client_b.list_steps("JobX"), ("pnl",))

        client_a.invalidate_cache()
        self.assertEqual(client_b.get_units(), "inch")
        self.assertEqual(client_b.list_steps("JobX"), ("pnl",))
        self.assertEqual(transport_b._count("COM get_units"), 1)
        self.assertEqual(transport_b.info_count("-d STEPS_LIST"), 1)

    def test_delete_layers_quietly_and_cleanup_new_layers_bypass_stale_cache(self):
        before = self.client.list_layers("JobX")
        self.assertIn("tmp1", [layer.name for layer in before])
        self.assertEqual(self.transport.info_count("-d ROW"), 1)

        errors = self.client.delete_layers_quietly(["tmp1"])
        self.assertEqual(errors, [])

        after = self.client.list_layers("JobX")
        self.assertNotIn("tmp1", [layer.name for layer in after])
        self.assertEqual(self.transport.info_count("-d ROW"), 2)

        # cleanup_new_layers 在进入时也必须穿透缓存读取最新矩阵
        self.transport.layers.append(("extra_tmp", "misc", "document", "none"))
        baseline = {layer.name.lower() for layer in after}
        notes = self.client.cleanup_new_layers("JobX", baseline)
        self.assertTrue(notes and "extra_tmp" in notes[0])
        self.assertEqual(
            [layer.name for layer in self.client.list_layers("JobX")],
            ["gtl", "f01"],
        )

    def test_object_new_without_init_handles_cache_safely(self):
        client = object.__new__(GenesisClient)
        client._transport = self.transport
        client._log_dirs = ()
        client._log_dir = None

        # 未经 __init__ 直接调用 invalidate_cache / 只读查询 / 写命令均不报 AttributeError
        client.invalidate_cache()
        self.assertEqual(client.get_units(), "mm")
        self.assertEqual(client.get_units(), "mm")
        self.assertEqual(self.transport._count("COM get_units"), 1)

        self.assertEqual(client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.transport.info_count("-d STEPS_LIST"), 1)

        client.com("create_layer", layer="new_l")
        self.assertEqual(len(client.list_layers("JobX")), 4)

    def test_active_context_live_never_cached_and_unknown_units_not_cached(self):
        self.assertEqual(self.client.get_active_context(live=True), ("JobX", "edit"))
        self.transport.active_job = "JobY"
        self.transport.active_step = "pnl"
        self.assertEqual(self.client.get_active_context(live=True), ("JobY", "pnl"))
        self.assertEqual(self.transport._count("COM display_get_conf"), 2)

        self.transport.units = "?"
        self.assertEqual(self.client.get_units(), "")
        self.transport.units = "inch"
        self.assertEqual(self.client.get_units(), "inch")
        self.assertEqual(self.client.get_units(), "inch")
        self.assertEqual(self.transport._count("COM get_units"), 2)

    def test_working_units_hits_cache_inside_scope_and_invalidates_on_switch(self):
        with self.client.working_units("mm"):
            # 进入时 verify 实读并刷新缓存，作用域内只读查询命中缓存
            self.assertEqual(self.client.get_units(), "mm")
            self.assertEqual(self.transport._count("COM get_units"), 1)
        # 退出时 verify 再次核验单位
        self.assertEqual(self.transport._count("COM get_units"), 2)

        # 单位切换时写入命令必然清空缓存并恢复原单位
        self.transport.units = "inch"
        self.client.list_layers("JobX")
        self.assertEqual(self.transport.info_count("-d ROW"), 1)
        with self.client.working_units("mm"):
            self.assertEqual(self.client.get_units(), "mm")
            self.client.list_layers("JobX")
        self.assertEqual(self.transport.info_count("-d ROW"), 2)
        self.assertEqual(self.transport.units, "inch")
        self.assertEqual(self.client.get_units(), "inch")

    def test_fresh_flag_bypasses_and_refreshes_cache_and_failed_channel_never_serves_stale(self):
        self.assertEqual(len(self.client.list_layers("JobX")), 3)
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl"))
        self.assertEqual(self.client.get_units(), "mm")

        self.transport.layers.append(("extra", "misc", "document", "none"))
        self.transport.steps.append("set")
        self.transport.units = "inch"

        self.assertEqual(len(self.client.list_layers("JobX", fresh=True)), 4)
        self.assertEqual(self.client.list_steps("JobX", fresh=True), ("edit", "pnl", "set"))
        self.assertEqual(self.client.get_units(fresh=True), "inch")
        # fresh=True 刷新后再次常规查询直接命中新值
        self.assertEqual(len(self.client.list_layers("JobX")), 4)
        self.assertEqual(self.client.list_steps("JobX"), ("edit", "pnl", "set"))
        self.assertEqual(self.client.get_units(), "inch")
        self.assertEqual(self.transport.info_count("-d ROW"), 2)
        self.assertEqual(self.transport.info_count("-d STEPS_LIST"), 2)
        self.assertEqual(self.transport._count("COM get_units"), 2)

        # 通道已中断时绝不返回旧缓存
        self.client._communication_error = "broken pipe"
        with self.assertRaises(GenesisCommunicationError):
            self.client.get_units()
        with self.assertRaises(GenesisCommunicationError):
            self.client.list_layers("JobX")
        self.assertEqual(self.client._tx_cache, {})


if __name__ == "__main__":
    unittest.main()
