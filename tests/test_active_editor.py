"""多工单自动定位只产生候选，Runner 另行核对组内实时页。"""

import subprocess
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.core import active_editor as active
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows


def records(*commands):
    return "".join("***********COMMAND    28Dec2026.200113.967 GFX 42 1 03.05(187654)(05) Windows\n"
                   + command + "\n" for command in commands)


OPEN = records("open_entity,job=beta,type=step,name=pnl,iconic=no (-1)", "units,type=inch (3)",
               "set_group,group=3 (-1)")
OTHER = records("open_entity,job=alpha,type=step,name=pnl (-1)", "set_group,group=0 (-1)")
ZOOM = records("zoom_area,x1=0 (3)")
RUN = records("script_run,name=runner.exe,params=--rpc dir/req_123.json dir/res_123.json (3)",
              "list_open_jobs,file=list (3)", "info,args=steps (3)", "set_group,group=3 (-1)",
              "display_get_conf,file=probe (3)", "disp_on (-1)", "origin_on (-1)",
              "list_open_jobs,file=list (-1)", "display_get_conf,file=default (-1)", "set_group,group=0 (-1)")


class ActiveEditorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        self.now = datetime(2026, 12, 28, 20, 1, 14).timestamp()
        born = int((self.now - 60 + 11644473600) * 10_000_000)
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, born)
        self.view = EditorWindows((100, 11, 17), frozenset({20}), frozenset())
        self.target = active.ActiveEditor("beta", "pnl", "3", self.view.host, 20)
        self.jobs = ("alpha", "beta")
        self.choices = (("alpha", ("pnl",)), ("beta", ("orig", "pnl")))
        prefix = "log-genflex186a1.42"
        self.cursor = SimpleNamespace(prefix=prefix, path=self.root / prefix)
        self.enterContext(patch.object(active, "editor_windows", side_effect=lambda _: self.view))
        self.enterContext(patch.object(active, "capture_genesis_log_cursor", return_value=self.cursor))
        self.enterContext(patch.object(active, "_read_recent_genesis_log", side_effect=lambda *a, **kw: self.text))
        self.enterContext(patch.object(active.time, "time", side_effect=lambda: self.now))
        self.gateway = GatewayClient(self.root / "gateway.exe")
        self.gateway._instance = self.instance
        self.gateway._session = self.instance.session
        self.calls = []
        self.group = "3"
        self.gateway._run = self.query

    def query(self, session, command, *, timeout):
        self.assertEqual(session, self.instance.session)
        self.assertTrue(command.startswith("COM display_get_conf,file="))
        self.calls.append(command)
        Path(command.partition("file=")[2]).write_text(
            "job=beta\nstep=pnl\nlayers=f01\nx1=0\ny1=0\nx2=1\ny2=1\nwidth=on\nsr=no\n"
            "profile=yes\nnegative=no\n", encoding="ascii")
        self.text += records(f"{command[4:]} ({self.group})")
        return subprocess.CompletedProcess([], 0, "0", "")

    def find(self, text):
        self.text = text
        return active.identify_editor(self.instance, self.choices, self.gateway, self.root, self.jobs)

    def test_unique_window_and_complete_group_map_ignore_old_default(self):
        self.assertEqual(self.find(OTHER + records("editor_page_close (0)") + OPEN
                                   + records("set_group,group=0 (-1)")), self.target)
        self.assertEqual(self.find(OTHER).group, "0")
        self.assertFalse(self.calls)

    def test_only_known_minimized_page_of_other_job_can_be_excluded(self):
        self.view = replace(self.view, iconic=frozenset({21}), editor_icons=frozenset({21}),
                            icon_pages=(("alpha", "pnl"),))
        self.assertEqual(self.find(OTHER + OPEN), self.target)
        self.assertIsNone(self.find(OPEN))
        self.view = replace(self.view, icon_pages=(("beta", "orig"),))
        self.assertIsNone(self.find(OTHER.replace("alpha", "beta").replace("pnl", "orig") + OPEN))
        self.view = replace(self.view, editor_icons=frozenset())
        self.assertIsNone(self.find(OTHER + OPEN))

    def test_multiple_or_no_visible_editors_and_changed_handle_require_choice(self):
        for editors in (frozenset(), frozenset({20, 21})):
            self.view = replace(self.view, editors=editors)
            self.assertIsNone(self.find(OTHER + OPEN + ZOOM))
        with patch.object(active, "editor_windows", side_effect=[replace(self.view, editors=frozenset({20})),
                                                               replace(self.view, editors=frozenset({21}))]):
            self.assertIsNone(self.find(OPEN))

    def test_missing_conflicting_reused_or_foreign_group_is_not_proof(self):
        for text in (OPEN.rstrip(), OPEN.split("set_group")[0], OPEN.replace("group=3", "group=4"),
                     OTHER + OPEN, OPEN + OTHER.replace("group=0", "group=3"),
                     OPEN.replace("beta", "gone"), OPEN.replace("pnl", "gone"),
                     OPEN.replace("GFX 42 1", "GFX 42 2"), OPEN.replace("2026", "2025"),
                     OPEN.replace("GFX 42", "GFX 43"), OPEN + records("close_job,job=beta (-1)")):
            with self.subTest(text=text):
                self.assertIsNone(self.find(text))
        self.cursor.prefix = "log-genflex186a1.142"
        self.assertIsNone(self.find(OPEN))

    def test_rotated_log_requires_user_action_and_matching_fresh_query_in_same_group(self):
        self.assertEqual(self.find(ZOOM), self.target)
        for self.group in ("-1", "0"):
            self.assertIsNone(self.find(ZOOM))
        self.assertEqual(len(self.calls), 3)

    def test_scripts_default_queries_or_stale_actions_are_not_user_activity(self):
        for text in (RUN, records("set_group,group=3 (-1)"), ZOOM + records("editor_page_close (3)"),
                     records("script_run,name=test (3)") + ZOOM + records("origin_on (-1)"),
                     ZOOM + records("set_group,group=0 (-1)")):
            self.assertIsNone(self.find(text))
        self.now += 301
        self.assertIsNone(self.find(ZOOM))
        self.assertFalse(self.calls)

    def test_same_verified_window_survives_default_reset_but_not_lost_continuity(self):
        self.gateway._verified_editor = self.gateway.editor_binding, self.jobs, self.target, "req_123.json"
        self.now += 301
        self.assertEqual(self.find(ZOOM + RUN), self.target)
        self.assertFalse(self.calls)
        for text in (RUN.replace("req_123", "req_124"), RUN.replace("origin_on", "disp_on"),
                     RUN.replace("probe (3)", "probe (0)"), RUN + records("editor_page_close (3)"),
                     RUN + records("script_run,name=other (3)"), RUN + records("zoom_out (0)")):
            with self.subTest(text=text):
                self.assertIsNone(self.find(text))
        self.view = replace(self.view, editors=frozenset({21}))
        self.assertIsNone(self.find(RUN))
        self.view = replace(self.view, editors=frozenset({20}))
        self.jobs += ("gamma",)
        self.assertIsNone(self.find(RUN))
