"""验证实际日志时间线、进程隔离、实时实体清单与 Xmanager 窗口证据。"""

import os
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core import genesis_session as resolver
from xytd_cam.core.genesis_session import EditorChanged
from xytd_cam.core.genesis_log import parse_active_step_from_log, parse_group_timeline, read_instance_log
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.genesis_session import EditorWindows
from tests.temp_paths import temp_dir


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
        born = int((datetime(2026, 12, 28, 20, 1).timestamp() + 11644473600) * 10_000_000)
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, born)
        self.view = EditorWindows((100, 11, 17), frozenset({20}), frozenset())
        self.gateway = Mock()
        self.gateway.unique_instance.return_value = self.instance
        self.gateway.probe_editor.return_value = self.instance.session, "beta", "pnl"
        self.jobs = ("alpha", "beta")
        self.steps = {"alpha": ("pnl",), "beta": ("orig", "pnl")}
        self.enterContext(patch("xytd_cam.core.genesis_session.editor_windows", side_effect=lambda _: self.view))
        self.enterContext(patch.object(resolver, "gateway_jobs", side_effect=lambda *a: self.jobs))
        self.enterContext(patch.object(resolver, "gateway_steps", side_effect=lambda *a: self.steps[a[-1]]))

    def resolve(self, text, **kwargs):
        with patch.object(resolver, "read_instance_log", return_value=text):
            return resolver.resolve_context(self.gateway, Path.cwd(), **kwargs)

    def test_only_live_groups_from_this_instance_are_trusted(self):
        for text in (OPEN.replace("beta", "gone"), OPEN.replace("pnl", "gone"),
                     OPEN.replace("GFX 42 1", "GFX 42 2"), OPEN.replace("2026", "2025"),
                     OPEN.replace("GFX 42", "GFX 43"), OPEN + records("close_job,job=BETA (-1)")):
            with self.subTest(text=text):
                context = self.resolve(OTHER + text)
                self.assertEqual((context.job, context.group), ("alpha", "0"))
        self.gateway.probe_editor.assert_not_called()

    def test_initialization_group_and_normalized_names(self):
        for command in ("units,type=inch", "zoom_home", "zoom_area", "display_layer", "work_layer",
                        "set_group,group=3"):
            with self.subTest(command=command):
                context = self.resolve(records("open_entity,job=BETA,type=step,name=PnL (1)", command + " (3)"))
                self.assertEqual((context.job, context.step, context.group), ("beta", "pnl", "3"))
                self.assertEqual(context.source, "log_group")
        self.gateway.probe_editor.assert_not_called()

    def test_first_canvas_command_binds_before_explicit_set_group(self):
        for command in ("set_panel_start", "sredit_popup", "add_pad", "filter_area_strt"):
            with self.subTest(command=command):
                text = records("open_entity,job=2s43831a0,type=step,name=set (-1)", f"{command} (2)")
                for suffix in ("", records("set_group,group=2 (-1)")):
                    timeline = parse_group_timeline(text + suffix, self.instance)
                    self.assertEqual(timeline.groups, (("2", ("2s43831a0", "set")),))
                    self.assertEqual(timeline.active, ("2s43831a0", "set"))

    def test_open_without_group_beats_stale_display_until_first_zoom(self):
        self.jobs = ("2s43831a0",)
        self.steps = {"2s43831a0": ("orig", "set")}
        self.gateway.probe_editor.return_value = self.instance.session, "2s43831a0", "orig"
        text = records("open_entity,job=2s43831a0,type=step,name=SET (-1)", "disp_on (-1)",
                       "origin_on (-1)", "list_open_jobs (-1)", "info (-1)", "get_units (0)")
        opened = self.resolve(text)
        self.assertEqual((opened.job, opened.step, opened.group, opened.source),
                         ("2s43831a0", "set", None, "log_open"))
        self.assertFalse(opened.groups)
        bound = self.resolve(text + records("zoom_home (2)"))
        self.assertEqual((bound.step, bound.group, bound.source), ("set", "2", "log_group"))
        self.gateway.probe_editor.assert_not_called()

    def test_closing_script_page_preserves_unbound_user_page(self):
        text = records("open_entity,job=2s43831a0,type=step,name=set (-1)", "display_get_conf (-1)",
                       "set_group,group=0 (-1)", "script_run,name=runner (-1)",
                       "open_entity,job=2s43831a0,type=step,name=orig (-1)", "set_group,group=0 (-1)",
                       "origin_on (-1)", "set_group,group=0 (-1)", "editor_page_close (0)")
        for instance in (None, self.instance):
            with self.subTest(instance=instance):
                timeline = parse_group_timeline(text, instance)
                self.assertEqual(timeline.active, ("2s43831a0", "set"))
                self.assertEqual(timeline.closed, {("2s43831a0", "orig")})
                self.assertFalse(timeline.groups)
                bound = parse_group_timeline(text + records("zoom_home (2)"), instance)
                self.assertEqual(bound.groups, (("2", ("2s43831a0", "set")),))

    def test_pending_switch_does_not_overwrite_another_open_step(self):
        steps = ("orig", "edit", "set", "pnl", "custom_1")
        self.steps["beta"] = steps
        self.view = replace(self.view, editors=frozenset({20, 21}))
        for first in steps:
            for second in steps:
                if first == second:
                    continue
                with self.subTest(first=first, second=second):
                    text = records(f"open_entity,job=beta,type=step,name={first} (-1)",
                                   "set_group,group=0 (-1)", f"open_entity,job=beta,type=step,name={second} (0)")
                    opened = self.resolve(text)
                    self.assertEqual((opened.step, opened.group, opened.source), (second, None, "log_open"))
                    text += records("zoom_home (0)")
                    old = self.resolve(text)
                    self.assertEqual((old.step, old.group), (first, "0"))
                    new = self.resolve(text + records("add_pad (1)"))
                    self.assertEqual([(g.step, g.group) for g in new.groups], [(second, "1"), (first, "0")])
        self.gateway.probe_editor.assert_not_called()

    def test_script_close_removes_temporary_group_without_reviving_it(self):
        script = records("script_run,name=output_dxf (-1)", "open_entity,job=beta,type=step,name=edit (-1)",
                         "set_group,group=3 (-1)", "editor_page_close (3)")
        tail = records("origin_on (-1)", "set_group,group=0 (-1)", "zoom_home (3)", "set_group,group=3 (-1)")
        for instance in (None, self.instance):
            for base in ("", OTHER):
                with self.subTest(instance=instance, base=base):
                    original = parse_group_timeline(base, instance)
                    for suffix in ("", tail):
                        timeline = parse_group_timeline(base + script + suffix, instance)
                        self.assertEqual(timeline.groups, original.groups)
                        self.assertEqual(timeline.active, original.active)
                        self.assertEqual(timeline.closed, {("beta", "edit")})

    def test_script_closing_user_group_only_changes_activity_if_active_was_closed(self):
        for group, remaining, closed in (("0", OPEN, "alpha"), ("3", OTHER, "beta")):
            with self.subTest(group=group):
                text = OTHER + OPEN + records("script_run,name=cleanup (-1)", f"editor_page_close ({group})",
                                              "origin_on (-1)", f"zoom_home ({group})")
                timeline = parse_group_timeline(text, self.instance)
                expected = parse_group_timeline(remaining, self.instance)
                self.assertEqual((timeline.groups, timeline.active), (expected.groups, expected.active))
                self.assertEqual(timeline.closed, {(closed, "pnl")})

    def test_script_groups_need_user_interaction_and_do_not_survive_job_close(self):
        text = OTHER + records("script_run,name=runner (-1)", "open_entity,job=beta,type=step,name=edit (-1)",
                               "set_group,group=4 (-1)", "open_entity,job=beta,type=step,name=pnl (-1)",
                               "set_group,group=5 (-1)", "origin_on (-1)", "set_group,group=0 (-1)",
                               "units,type=inch (4)", "get_units (5)")
        original = parse_group_timeline(OTHER, self.instance)
        self.assertEqual(parse_group_timeline(text, self.instance), original)
        for command, step, group in (("sredit_popup (4)", "edit", "4"), ("set_group,group=5 (-1)", "pnl", "5")):
            with self.subTest(command=command):
                promoted = parse_group_timeline(text + records(command), self.instance)
                self.assertEqual(promoted.active, ("beta", step))
                self.assertEqual(promoted.groups, ((group, ("beta", step)), *original.groups))
        closed = parse_group_timeline(text + records("close_job,job=BETA (-1)", "add_pad (4)", "zoom_home (5)"),
                                      self.instance)
        self.assertEqual(closed.closed, {("beta", "edit"), ("beta", "pnl")})
        self.assertEqual(closed.groups, original.groups)

    def test_minimized_page_does_not_block_same_job_or_other_job(self):
        for job in ("alpha", "beta"):
            self.view = replace(self.view, iconic=frozenset({21}), editor_icons=frozenset({21}),
                                icon_pages=((job.upper(), "ORIG" if job == "beta" else "PNL"),))
            other = OTHER if job == "alpha" else OTHER.replace("alpha", "beta").replace("pnl", "orig")
            context = self.resolve(OPEN + other)
            self.assertEqual((context.job, context.group), ("beta", "3"))
            self.assertEqual(len(context.groups), 2)
        self.view = replace(self.view, editors=frozenset())
        self.assertFalse(self.resolve(OTHER + OPEN).job)
        self.gateway.probe_editor.assert_not_called()

    def test_interaction_selects_mru_even_with_several_visible_windows(self):
        self.view = replace(self.view, editors=frozenset({20, 21, 22}))
        for command in ("zoom_out", "pan_left", "sel_single_feat", "display_layer", "work_layer",
                        "affected_layer", "add_pad"):
            with self.subTest(command=command):
                context = self.resolve(OPEN + OTHER + records(command + " (3)"))
                self.assertEqual((context.job, context.group), ("beta", "3"))
                self.assertEqual([item.group for item in context.groups], ["3", "0"])
        self.gateway.probe_editor.assert_not_called()

    def test_no_window_disables_stale_log_and_display(self):
        self.view = replace(self.view, editors=frozenset())
        context = self.resolve(OPEN)
        self.assertFalse(context.job)
        self.assertFalse(context.groups)
        self.assertEqual(dict(context.choices), self.steps)
        self.jobs = ("alpha",)
        context = self.resolve(OTHER)
        self.assertEqual((context.job, context.step, context.group, context.source),
                         ("alpha", "pnl", None, "single_step"))
        self.gateway.probe_editor.assert_not_called()

    def test_scripts_and_default_reset_never_override_user_activity(self):
        text = OTHER + OPEN + RUN.replace("set_group,group=3", "set_group,group=0").replace(
            records("disp_on (-1)"), records("open_entity,job=beta,type=step,name=orig (-1)",
                                    "set_group,group=7 (-1)", "zoom_area (7)", "work_layer (0)"))
        text += records("display_get_conf,file=default (0)", "get_units (0)", "info,args=matrix (0)")
        self.assertEqual(self.resolve(text).group, "3")
        self.assertEqual(parse_active_step_from_log(text), ("beta", "pnl"))
        self.assertIsNone(parse_active_step_from_log(records("script_run,name=runner (0)") + OPEN
                                                     + records("origin_on (-1)", "set_group,group=3 (-1)")))
        self.assertEqual(self.resolve(text + records("sel_rect (0)")).group, "0")
        partial = records("script_run,name=runner (0)", "origin_on (0)", "work_layer,name=xxx (3)")
        self.assertEqual(self.resolve(OPEN + OTHER + partial + ZOOM).group, "0")
        self.assertEqual(self.resolve(OPEN + OTHER + RUN + ZOOM).group, "3")
        self.gateway.probe_editor.assert_not_called()

    def test_close_and_reopen_same_name_and_reuse_group(self):
        closed = OPEN + records("open_entity,job=beta,type=step,name=PNL (-1)", "editor_page_close (3)",
                                "zoom_home (8)")
        timeline = parse_group_timeline(closed, self.instance)
        self.assertFalse(timeline.groups)
        self.assertIsNone(timeline.active)
        self.assertIn(("beta", "pnl"), timeline.closed)
        reopened = OPEN.replace("(3)", "(8)").replace("group=3", "group=8")
        for previous in (OPEN, OPEN + records("editor_page_close (3)"), OPEN + records("close_job,job=beta (3)")):
            context = self.resolve(previous + reopened + records("editor_page_close (3)"))
            self.assertEqual([(g.group, g.step) for g in context.groups], [("8", "pnl")])
        context = self.resolve(OPEN + OTHER.replace("group=0", "group=3"))
        self.assertEqual([(g.group, g.job) for g in context.groups], [("3", "alpha")])
        closed = self.resolve(OPEN + records("editor_page_close (3)"))
        self.assertFalse(closed.groups)
        self.assertFalse(closed.job)

    def test_display_fallback_once_only_for_live_page_and_expanded_window(self):
        self.gateway.probe_editor.return_value = self.instance.session, "BETA", "PNL"
        context = self.resolve(ZOOM)
        self.assertEqual((context.job, context.step, context.group, context.source),
                         ("beta", "pnl", None, "display_conf"))
        self.gateway.probe_editor.assert_called_once()
        for page in (("gone", "pnl"), ("beta", "gone")):
            self.gateway.probe_editor.return_value = self.instance.session, *page
            self.assertFalse(self.resolve("").job)
        self.gateway.probe_editor.reset_mock()
        self.assertFalse(self.resolve("", allow_display=False).job)
        self.view = None
        self.assertFalse(self.resolve("").job)
        self.gateway.probe_editor.assert_not_called()

    def test_failed_lookup_or_ambiguous_inventory_never_invents_a_group(self):
        self.gateway.probe_editor.side_effect = RuntimeError("stale")
        context = self.resolve("")
        self.assertFalse(context.job)
        self.assertEqual(dict(context.choices), self.steps)
        self.jobs = ()
        with self.assertRaisesRegex(EditorChanged, "工单"):
            self.resolve("")

    def test_instance_or_window_changes_during_resolution_block_dispatch(self):
        with patch("xytd_cam.core.genesis_session.editor_windows",
                   side_effect=[self.view, replace(self.view, editors=frozenset({21}))]):
            with self.assertRaisesRegex(EditorChanged, "窗口"):
                self.resolve(OPEN)
        self.gateway.unique_instance.side_effect = [self.instance, replace(self.instance, created=9)]
        with self.assertRaisesRegex(EditorChanged, "实例"):
            self.resolve(OPEN)

    def test_rotation_uses_exact_pid_and_two_archives_across_script_boundary(self):
        for prefix in ("log-genflex186a1.42", "log-genflex.42"):
            with self.subTest(prefix=prefix), temp_dir() as folder:
                root = Path(folder)
                with patch.dict(os.environ, {"XYTD_GENESIS_LOG_DIR": folder}):
                    (root / (prefix + ".20261228.1910")).write_text(OPEN.replace("pnl", "orig"), "ascii")
                    (root / (prefix + ".20261228.1930")).write_text((OTHER + OPEN).rstrip(), "ascii")
                    (root / (prefix + ".20261228.1940")).write_text(records("script_run,name=x (3)"), "ascii")
                    (root / prefix).write_text(records("zoom_in (0)", "origin_on (-1)", "set_group,group=0 (-1)"),
                                               "ascii")
                    (root / "log-genflex186a1.142").write_text(OTHER, "ascii")
                    (root / "log-genflex186a9.42").write_text(OTHER.replace("GFX 42 1", "GFX 42 9"), "ascii")
                    text = read_instance_log(self.instance)
                    self.assertNotIn("name=orig", text)
                    self.assertEqual(parse_group_timeline(text, self.instance).groups,
                                     (("3", ("beta", "pnl")), ("0", ("alpha", "pnl"))))
                    with (root / prefix).open("a", encoding="ascii") as stream:
                        stream.write(records("editor_page_close (3)"))
                    updated = read_instance_log(self.instance)
                    self.assertEqual(parse_group_timeline(updated, self.instance).groups,
                                     (("0", ("alpha", "pnl")),))
