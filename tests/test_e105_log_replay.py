"""按 E105 命令顺序复现编辑页识别、组恢复与关页故障。"""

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
CASES = {
    "01_set_panel_start_no_group.log": ("set", "2"),
    "02_netlist_recalc_virtual_group.log": ("pnl", "1"),
    "03_display_get_conf_stale_orig.log": ("pnl", "1"),
    "04_close_page_and_job_cleanup.log": ("", None),
    "05_script_open_then_user_interact.log": ("edit", "3"),
    "06_vm_real_e105_pnl_readonly_and_get_units.log": ("pnl", "2"),
}


class E105LogReplayTests(unittest.TestCase):
    def setUp(self):
        born = int((datetime(2026, 12, 28, 20, 1).timestamp() + 11644473600) * 10_000_000)
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, born)
        self.gateway = Mock()
        self.gateway.probe_editor.return_value = self.instance.session, JOB, "orig"
        view = EditorWindows((100, 11, 17), frozenset({20}), frozenset())
        self.enterContext(patch.object(genesis_context, "window_view", return_value=view))

    def replay(self, text, step, group):
        timeline = parse_group_timeline(text, self.instance)
        self.assertEqual(timeline.active, (JOB, step) if step else None)
        choices = ((JOB, ("orig", "edit", "set", "pnl")),)
        with patch.object(genesis_context, "read_instance_log", return_value=text):
            page = genesis_context.resolve_editor(self.instance, (JOB,), choices, self.gateway, LOGS)
        source = "log_group" if group else "log_open" if step else ""
        self.assertEqual((page.job, page.step, page.group, page.source), (JOB if step else "", step, group, source))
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
                self.replay(text, *CASES[name])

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
