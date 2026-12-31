"""按 E105 命令顺序复现编辑页识别、组恢复、关页及临时层回读。"""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from xytd_cam.core import genesis_session as genesis_context
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.genesis_log import parse_group_timeline
from xytd_cam.core.genesis_session import EditorWindows
from xytd_cam.core.job_scope import RunnerJob


LOGS = Path(__file__).parent / "fixtures" / "e105_logs"
JOB = "demo_board"
OTHER = "demo_board_4l"
IMPEDANCE_LOG = "14_vm_real_e105_impedance_staging_readback.log"
SELECTION_LOG = "15_vm_real_e105_impedance_selection_lost.log"
CASES = {
    "01_set_panel_start_no_group.log": ("set", "2"),
    "02_netlist_recalc_virtual_group.log": ("pnl", "1"),
    "03_display_get_conf_stale_orig.log": ("pnl", "1"),
    "04_close_page_and_job_cleanup.log": ("", None),
    "05_script_open_then_user_interact.log": ("edit", "3"),
    "06_vm_real_e105_pnl_readonly_and_get_units.log": ("pnl", "2"),
    "07_vm_real_e105_multi_job_six_groups.log": ("set", "5", OTHER),
    "08_vm_real_e105_reopen_existing_group_and_script_stale_group.log": ("edit", "1", JOB),
    "09_vm_real_e105_drill_resize_chklist_group_stable.log": ("edit", "1", JOB),
    "10_vm_real_e105_open_pnl_new_group_and_rpc.log": ("pnl", "6", JOB),
    "11_vm_real_e105_cross_job_switch_back_existing_group.log": ("edit", "4", OTHER),
    "12_vm_real_e105_close_dual_jobs_empty_state.log": ("", None, ""),
    "13_vm_real_e105_script_copy_edit_and_zoom_home_promote.log": ("edit", "9"),
    # 只有脚本内的图层查询和清理，没有开页记录，不引入模拟显示回执。
    IMPEDANCE_LOG: ("", None, None, False),
    SELECTION_LOG: ("", None, None, False),
}
VM_CASES = [name for name in CASES if "07" <= name[:2] <= "12"]
SIX = (("5", (OTHER, "set")), ("4", (OTHER, "edit")), ("3", (OTHER, "orig")),
       ("2", (JOB, "set")), ("1", (JOB, "edit")), ("0", (JOB, "orig")))
REOPENED = (SIX[4], *SIX[:4], SIX[5])
SEVEN = (("6", (JOB, "pnl")), *REOPENED)
SWITCHED = (SIX[1], *SEVEN[:3], *SEVEN[4:])


def vm_log(number, through=None):
    """07–12 是同一会话的有序摘录，through 指本段最后一条命令的前缀。"""
    parts = []
    for name in VM_CASES:
        lines = (LOGS / name).read_text(encoding="ascii").splitlines()
        if int(name[:2]) == number:
            if through:
                end = next(i for i in range(1, len(lines), 2) if lines[i].startswith(through))
                lines = lines[:end + 1]
            return "\n".join(parts + lines)
        parts.extend(lines)
    raise ValueError(number)


class E105LogReplayTests(unittest.TestCase):
    def setUp(self):
        born = int((datetime(2026, 12, 28, 20, 1).timestamp() + 11644473600) * 10_000_000)
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, born)
        self.gateway = Mock()
        self.gateway.probe_editor.return_value = self.instance.session, JOB, "orig"
        view = EditorWindows((100, 11, 17), frozenset({20}), frozenset())
        self.enterContext(patch.object(genesis_context, "window_view", return_value=view))

    def replay(self, text, step, group, job=None, allow_display=True):
        timeline = parse_group_timeline(text, self.instance)
        jobs = (JOB,) if job is None else (JOB, OTHER)
        expected_job = (job or JOB) if step else ""
        self.assertEqual(timeline.active, (expected_job, step) if step else None)
        choices = tuple((name, ("orig", "edit", "set", "pnl")) for name in jobs)
        with patch.object(genesis_context, "read_instance_log", return_value=text):
            page = genesis_context.resolve_editor(self.instance, jobs, choices, self.gateway, LOGS,
                                                  allow_display=allow_display)
        source = "log_group" if group else "log_open" if step else ""
        self.assertEqual((page.job, page.step, page.group, page.source), (expected_job, step, group, source))
        return timeline

    def test_all_samples(self):
        samples = {path.name: path for path in LOGS.glob("*.log")}
        self.assertEqual(samples.keys(), CASES.keys())
        for name, path in samples.items():
            with self.subTest(sample=name):
                text = path.read_text(encoding="ascii")
                lines = text.splitlines()
                self.assertTrue(10 <= len(lines) <= 35)
                self.assertEqual(len(lines) % 2, 0)
                for header, command in zip(lines[::2], lines[1::2]):
                    self.assertTrue(header.startswith("***********COMMAND"))
                    self.assertRegex(command, r"^[a-z_]+.* \(-?\d+\)$")
                self.replay(vm_log(int(name[:2])) if name in VM_CASES else text, *CASES[name])

    def test_impedance_staging_readback_then_only_temporary_layer_removed(self):
        text = (LOGS / IMPEDANCE_LOG).read_text(encoding="ascii")
        self.assertFalse(self.replay(text, *CASES[IMPEDANCE_LOG]).groups)
        self.gateway.probe_editor.assert_not_called()
        commands = text.splitlines()[1::2]
        self.assertEqual(commands[0], "work_layer,name=zk_auto (0)")
        temporary = "xytd_ipnew_00000001"
        self.assertEqual([s for s in commands if " -t layer " in s], [
            f"info,out_file=info_csh.txt,write_mode=replace,units=mm,args= -t layer -e {JOB}/edit/{temporary} -d {d} (0)"
            for d in ("FEATURES", "FEAT_HIST") * 2
        ])
        self.assertEqual([s for s in commands if s.startswith(("sel_delete", "delete_layer", "sel_copy_other"))],
                         [f"delete_layer,layer={temporary} (0)"])
        self.assertEqual(commands[-2], f"delete_layer,layer={temporary} (0)")
        self.assertIn(" -t matrix ", commands[-1])

    def test_impedance_after_backup_rechecks_selection_before_restoring_display(self):
        text = (LOGS / SELECTION_LOG).read_text(encoding="ascii")
        self.assertFalse(self.replay(text, *CASES[SELECTION_LOG]).groups)
        self.gateway.probe_editor.assert_not_called()
        # (0) 是来源组号。46 → 0 由 trial06 报告确认，日志不提供计数回执。
        commands = text.splitlines()[1::2]
        self.assertEqual([s for s in commands if not s.startswith("display_get_conf,")], [
            "affected_layer,affected=no,mode=all (0)",
            "display_layer,number=1,name=zk_auto,display=yes (0)",
            "work_layer,name=zk_auto (0)",
            "affected_layer,affected=yes,mode=single,name=zk_auto (0)",
            "get_select_count (0)",
            "get_work_layer (0)",
            "get_affect_layer (0)",
            "get_units (0)",
            f"info,out_file=info_csh.txt,write_mode=replace,units=mm,args= -t layer -e {JOB}/edit/zk_auto"
            " -d FEATURES -o select (0)",
            "affected_layer,affected=no,mode=all (0)",
            "clear_layers (0)",
        ])

    def test_vm_reopen_before_script_group_correction(self):
        self.assertEqual(self.replay(vm_log(7), "set", "5", OTHER).groups, SIX)
        for number, job, old, new, stack in (
            (8, JOB, "5", "1", REOPENED),
            (11, OTHER, "6", "4", SWITCHED),
        ):
            with self.subTest(sample=number):
                stale = f"list_open_jobs,file=reply.txt ({old})"
                prefix = vm_log(number, stale)
                self.assertTrue(prefix.splitlines()[-3].startswith("script_run,"))
                for text in (vm_log(number, "open_entity,"), prefix,
                             vm_log(number, f"set_group,group={new} "), vm_log(number)):
                    self.assertEqual(self.replay(text, "edit", new, job).groups, stack)
        self.gateway.probe_editor.assert_not_called()

    def test_vm_drill_checklist_and_tool_query(self):
        for command in ("chklist_single,", "chklist_run,area=global,nact=1,chklist=valor_analysis_brd_drill (1)",
                        "chklist_close,", "info,out_file=info_csh.txt,write_mode=replace,units=mm,args= -t layer"):
            self.assertEqual(self.replay(vm_log(9, command), "edit", "1", JOB).groups, REOPENED)
        text = vm_log(9)
        self.assertIn("-e demo_board/edit/f01 -d TOOL (1)", text)
        self.assertEqual(self.replay(text, "edit", "1", JOB).groups, REOPENED)

    def test_vm_new_pnl_and_two_rpc_calls(self):
        text = vm_log(10)
        self.assertEqual(text[len(vm_log(9)):].count("script_run,"), 2)
        self.assertEqual(text.count("list_open_jobs,file=reply.txt (6)"), 2)
        for prefix in (vm_log(10, "units,type=inch (6)"), vm_log(10, "origin_on"), text):
            self.assertEqual(self.replay(prefix, "pnl", "6", JOB).groups, SEVEN)

    def test_vm_close_jobs_with_stale_inventory(self):
        first = self.replay(vm_log(12, f"close_job,job={JOB} "), "edit", "4", OTHER)
        self.assertEqual(first.groups, (SIX[1], SIX[0], SIX[2]))
        self.assertEqual(first.closed, {page for _, page in SEVEN if page[0] == JOB})
        self.gateway.probe_editor.return_value = self.instance.session, OTHER, "edit"
        for text in (vm_log(12, f"close_job,job={OTHER} "), vm_log(12)):
            final = self.replay(text, "", None, "")
            self.assertFalse(final.groups)
            self.assertEqual(final.closed, {page for _, page in SEVEN})

    def test_open_before_first_canvas_command(self):
        text = (LOGS / "01_set_panel_start_no_group.log").read_text(encoding="ascii")
        self.assertNotIn("set_group", text)
        self.assertEqual(text.splitlines()[-3::2], ["disp_on (-1)", "set_panel_start (2)"])
        self.replay("\n".join(text.splitlines()[:-2]), "set", None)
        self.gateway.probe_editor.assert_not_called()

    def test_virtual_group_reentry(self):
        text = (LOGS / "02_netlist_recalc_virtual_group.log").read_text(encoding="ascii")
        before, after = text.split("netlist_recalc,step=orig (1)")
        timeline = self.replay(before, "pnl", "1")
        group, (job, step) = timeline.groups[0]
        virtual = after.splitlines()[-1].split("(")[-1].rstrip(")")
        self.assertEqual(virtual, "718001")
        current = group
        client = GenesisClient(Mock())
        binding = client._runner_job = RunnerJob(job, step, "editor")
        client.command_scope = lambda notes: nullcontext()
        client.checked_com = Mock(side_effect=AssertionError("不应重新打开编辑页"))
        calls = []

        def aux(command, *, group):
            nonlocal current
            calls.append((command, group))
            current = group
            return "0", ""

        def probe(*, live):
            self.assertTrue(live)
            calls.append(("display_get_conf", current))
            return dict(timeline.groups).get(current, (JOB, "orig"))

        client.aux, client.get_active_context = aux, probe
        self.assertTrue(binding.try_group(client, group))
        current = virtual
        calls.clear()
        client.open_step(job, step)
        self.assertEqual(calls, [("set_group", "1"), ("display_get_conf", "1")])
        self.assertEqual((binding.context(), binding.group), ((JOB, "pnl"), "1"))

    def test_stale_display_reset(self):
        text = (LOGS / "03_display_get_conf_stale_orig.log").read_text(encoding="ascii")
        self.assertEqual(text.splitlines()[-3::2], ["display_get_conf,file=default (-1)", "set_group,group=0 (-1)"])
        timeline = self.replay(text, "pnl", "1")
        self.assertEqual(dict(timeline.groups)["0"], (JOB, "orig"))
        self.gateway.probe_editor.assert_not_called()

    def test_closed_pages_rejected_even_with_stale_inventory(self):
        text = (LOGS / "04_close_page_and_job_cleanup.log").read_text(encoding="ascii")
        closed = self.replay("\n".join(text.splitlines()[:-2]), "orig", "0")
        self.assertEqual(closed.closed, {(JOB, "pnl")})
        final = self.replay(text, "", None)
        self.assertEqual(final.closed, {(JOB, "orig"), (JOB, "pnl")})
        self.assertFalse(final.groups)
        self.gateway.probe_editor.assert_called_once()

    def test_script_page_promoted_only_on_interaction(self):
        text = (LOGS / "05_script_open_then_user_interact.log").read_text(encoding="ascii")
        initial = self.replay("\n".join(text.splitlines()[:-2]), "orig", "0")
        self.assertEqual(initial.groups, (("0", (JOB, "orig")),))
        final = self.replay(text, "edit", "3")
        self.assertEqual(final.groups, (("3", (JOB, "edit")), *initial.groups))

    def test_vm_script_copy_edit_stays_log_open_until_zoom_home_promotes(self):
        text = (LOGS / "13_vm_real_e105_script_copy_edit_and_zoom_home_promote.log").read_text(encoding="ascii")
        lines = text.splitlines()
        before_zoom = "\n".join(lines[:-4])
        pending = self.replay(before_zoom, "edit", None)
        self.assertFalse(pending.groups)
        promoted = self.replay(text, "edit", "9")
        self.assertEqual(promoted.groups, (("9", (JOB, "edit")),))
        self.gateway.probe_editor.assert_not_called()
