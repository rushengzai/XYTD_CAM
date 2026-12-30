"""Batch 2 离线验收。只用合成图元、模拟管道和本轮独立临时目录。"""

from contextlib import nullcontext, redirect_stderr
from dataclasses import replace
import io, json, os, shutil, subprocess, sys, tarfile
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/vm"))
import vm_e2e_batch2 as batch
import vm_e2e_batch2_fixture as fx

CLEAN = NS(ok=True, cleanup_notes=("已清理临时层：xytd_c2m_tmp_e2e_cu_mesh",))
TEXT = ["#T 100 20 standard P 0 N 1 1 1 'AB' 1", "#T 110 20 standard P 90 N 1 1 1 'AB' 1", "#P 120 20 text P 0 0 N;.nomenclature"]
BOX = [96, 14, 126, 26]

class Workspace(unittest.TestCase):
    def setUp(self):
        base = ROOT / "build" / "test_tmp"
        base.mkdir(parents=True, exist_ok=True)
        self.work = base / f"tmp-batch2-{uuid4().hex}"
        self.work.mkdir()
        self.addCleanup(shutil.rmtree, self.work)
        self.vm = batch.VM(self.work)
        for name in getattr(self, "mock_methods", ()):
            setattr(self.vm, name, Mock())

    def outcome(self, valid):
        return nullcontext() if valid else self.assertRaises(AssertionError)

    def write(self, name, data):
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

class PayloadTests(Workspace):
    def test_modes(self):
        args = batch.parse_args(["--stage-payload", "--payload-dir", str(self.work)])
        self.assertEqual((args.stage_payload, args.payload_dir), (True, self.work))
        self.assertTrue(all(batch.parse_args(["--run-guest", *opt]).run_guest for opt in ([], ["--phases", "2.4,2.1"])))
        for args in ([], ["--stage-payload"], ["--stage-payload", "--run-guest", "--payload-dir", "x"],
                     ["--run-guest", "--phases", "2.5"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                batch.parse_args(args)

    def test_embeddable_import_without_qt_or_pythonpath(self):
        code = ("import sys; sys.path.insert(0, 'scripts/vm'); "
                "import vm_e2e_batch2 as b, vm_e2e_batch2_fixture as f; "
                "assert not any(m.startswith('PyQt5') for m in sys.modules); "
                "assert str(b.HERE) in sys.path and str(f.PAYLOAD/'src') in sys.path")
        subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, check=True, capture_output=True)

    def test_frozen_and_fixture_payloads_have_distinct_lf_launchers(self):
        root, dest = self.work / "repo", self.work / "payload"
        files = ("dist/XYTD_CAM_Suite/XYTD_Runner.exe", "dist/XYTD_CAM_Suite/_internal/data.bin",
                 "src/xytd_cam/core/genesis_client.py", "src/xytd_cam/__init__.py",
                 "scripts/vm/vm_e2e_harness.py", "scripts/vm/vm_e2e_batch2.py", "scripts/vm/vm_e2e_batch2_fixture.py")
        for src in files:
            self.write(root / src, src.encode("ascii"))
        self.write(root / "src/xytd_cam/__pycache__/old.pyc", b"stale")
        self.assertRaises(AssertionError, batch.stage_payload, root, root / "unsafe")
        batch.stage_payload(root, dest)
        for src in files:
            dst = src.removeprefix("dist/").removeprefix("scripts/vm/")
            self.assertEqual((dest / dst).read_bytes(), src.encode("ascii"))
        self.assertFalse(list(dest.rglob("*.tgz")) + list(dest.rglob("*.pyc")))
        self.assertEqual((dest / "runner_entry.csh").read_bytes(),
                         b"#!/bin/csh -f\nC:/xytd_run/current/payload/XYTD_CAM_Suite/XYTD_Runner.exe $argv\n")
        self.assertEqual((dest / "fixture_b2_entry.csh").read_bytes(),
                         b"#!/bin/csh -f\nC:/xytd_py312/python.exe "
                         b"C:/xytd_run/current/payload/vm_e2e_batch2_fixture.py --guest-fixture $argv\n")
        self.assertRaises(AssertionError, batch.stage_payload, root, dest)

    def test_host_cannot_start_guest_pipeline(self):
        with patch.dict(os.environ, USERNAME="host"), patch.object(batch.VM, "connect") as connect:
            self.assertRaises(AssertionError, batch.main, ["--run-guest"])
            connect.assert_not_called()

    def test_fixture_receipt_tracks_open_page_even_on_error(self):
        vm = self.vm
        vm.scratch.mkdir()
        vm.instance, vm.gateway = NS(session="17@vm"), Mock()

        def respond(script, params, session_id, **kwargs):
            self.assertEqual((script, session_id), ("C:/xytd_run/current/payload/fixture_b2_entry.csh", "17@vm"))
            req, res = map(Path, params.split())
            data = json.loads(req.read_text("utf8"))
            self.assertEqual((data["job"], data["step"], data["sid"]), (batch.JOB, "edit_cu", session_id))
            closing = data["op"] == "close_page"
            batch.h.write_json(res, dict(ok=closing, page=not closing, value=None, error="造样失败"))
            return 0, ""

        vm.gateway.run_script.side_effect = respond
        self.assertRaisesRegex(AssertionError, "造样失败", vm.fixture, "activate", batch.JOB, "edit_cu")
        self.assertEqual(vm.pages, [(batch.JOB, "edit_cu")])
        vm.fixture("close_page", batch.JOB, "edit_cu")
        self.assertEqual(vm.pages, [])
        vm.gateway._run.assert_not_called()

    def test_unowned_jobs_cannot_be_mutated(self):
        c = Mock()
        with patch.object(fx.h, "job_action") as action:
            for job, sid in (("production", "17"), (batch.JOB, "18"), (batch.EXP, "18")):
                self.write(f"{job}.created", b"17")
                for op in ("copy_step", "open", "close"):
                    self.assertRaises(AssertionError, fx.dispatch, c, self.work, op, job, "edit_cu", sid, {}, {})
            action.assert_not_called()
            c.com.assert_not_called()
            c.com.return_value = "1", "yes S01Lab"
            self.assertRaises(AssertionError, fx.dispatch, c, self.work, "close", batch.EXP, "", "17", {}, {})
            c.checked_com.assert_not_called()

    def test_checkout_around_open_and_close_is_exclusive_to_owned_export_job(self):
        for job, answer in ((batch.EXP, "yes S01Lab"), (batch.EXP, "no"), (batch.JOB, "yes"), (batch.NEG, "yes")):
            self.write(f"{job}.created", b"17")
            c = Mock(com=Mock(return_value=("0", answer)))
            with self.subTest(job=job, answer=answer), patch.object(fx.h, "job_action", c.action):
                for op in ("open", "close"):
                    fx.dispatch(c, self.work, op, job, "", "17", {}, {})
                expected = [call.action(c, "open", job, "17", {}, self.work)]
                if job == batch.EXP:
                    expected.extend((call.checked_com("check_inout", mode="out", type="job", job=job),
                                     call.com("check_inout", mode="test", type="job", job=job)))
                    if answer.startswith("yes"):
                        expected.append(call.checked_com("check_inout", mode="in", type="job", job=job))
                expected.append(call.action(c, "close", job, "17", {}, self.work))
                self.assertEqual(c.mock_calls, expected)

    def test_copy_only_from_edit_and_never_replace_existing_steps(self):
        for job, step in ((batch.JOB, "edit_art"), (batch.EXP, "orig_ref"), (batch.NEG, "orig_ref")):
            self.write(f"{job}.created", b"17")
            c = Mock()
            c.list_steps.side_effect = [("edit", "pnl"), ("edit", "pnl", step), ("edit", "pnl", step)]
            fx.dispatch(c, self.work, "copy_step", job, step, "17", {}, {})
            c.checked_com.assert_called_once_with("copy_entity", type="step", source_job=job, source_name="edit",
                                                  dest_database="", dest_job=job, dest_name=step)
            self.assertRaises(AssertionError, fx.dispatch, c, self.work, "copy_step", job, step, "17", {}, {})
            self.assertEqual(c.checked_com.call_count, 1)

class SelectionTests(Workspace):
    def setUp(self):
        super().setUp()
        self.write(f"{batch.JOB}.created", b"17")
        self.c = Mock(list_steps=Mock(return_value=("edit_art",)), aux=Mock(return_value=("0", "")),
                      get_active_context=Mock(return_value=(batch.JOB, "edit_art")),
                      metric_units=Mock(return_value=nullcontext()), get_units=Mock(return_value="inch"))
        answers = {"get_select_count": "4", "get_work_layer": "e2e_se_aux"}
        self.c.checked_com.side_effect = lambda command, **kw: answers.get(command, "")
        self.options = dict(group="123", layer="e2e_se_aux", box=[1, 2, 12, 13])

    def select(self):
        return fx.dispatch(self.c, self.work, "select", batch.JOB, "edit_art", "17", self.options, {})

    def test_pipe_group_precedes_display_and_preserves_selection(self):
        result = self.select()
        self.assertEqual((result["count"], result["units"]), (4, "inch"))
        self.c.aux.assert_called_once_with("set_group", group="123")
        commands = [item.args[0] for item in self.c.mock_calls if item[0] in {"aux", "checked_com"}]
        self.assertTrue(commands[0] == "set_group" and "open_entity" not in commands)
        self.assertTrue(commands.index("display_layer") < commands.index("work_layer") < commands.index("filter_area_strt"))
        self.assertEqual(commands.count("filter_area_xy"), 2)
        self.assertFalse({"sel_clear_feat", "clear_layers"} & set(commands[commands.index("filter_area_end"):]))
        self.assertIn(call("work_layer", name="e2e_se_aux"), self.c.checked_com.call_args_list)

    def test_invalid_selection_never_writes(self):
        for group in (None, "", "1,job=other", "-1"):
            options = dict(self.options, group=group) if group is not None else {"layer": "e2e_se_aux", "box": self.options["box"]}
            self.assertRaises(AssertionError, fx.dispatch, self.c, self.work, "select", batch.JOB, "edit_art", "17", options, {})
        self.c.aux.assert_not_called()
        for status, step, layer in (("-1", "edit_art", fx.AUX), ("0", "pnl", fx.AUX), ("0", "edit_art", fx.MESH)):
            self.c.aux.return_value = (status, "")
            self.c.get_active_context.return_value = (batch.JOB, step)
            self.options["layer"] = layer
            self.assertRaises(AssertionError, self.select)
        self.assertRaises(AssertionError, fx.dispatch, self.c, self.work, "remove", batch.JOB, "edit_art", "17",
                          dict(group="123", layer="gto"), {})
        self.c.checked_com.assert_not_called()

    def test_matrix_baseline_detects_both_new_and_missing_layers(self):
        vm = self.vm
        vm.golden[batch.JOB] = ["gtl", "gto", "f01"]
        vm.fixture = Mock(return_value=["gto", "gtl", "f01", "e2e_se_aux"])
        vm.clean(batch.JOB, "edit_art", ("e2e_se_aux",))
        for extra in ("xytd_char_tmp", "gtl+++", "f01_", "ct-", "cb-", "dist_map", None):
            vm.fixture.return_value = ["gtl", "gto"] + (["f01", extra] if extra else [])
            self.assertRaises(AssertionError, vm.clean, batch.JOB, "edit_art")

    def test_pinned_proxy_refuses_group_drift_before_load_or_write(self):
        bridge = NS(_lock=nullcontext(), _gateway=Mock(), _directory=Mock(return_value=self.work))
        target = batch.JOB, "edit_art", "123"
        with patch("xytd_cam.core.job_scope.JobScope.discover_locked") as lock:
            proxy = batch.pinned_service(bridge, "char_edit", *target)
            lock.assert_called_once_with(bridge._gateway, self.work, *target[:2])
        for action in ("load_context", "run"):
            route = ("17@vm", *target, "readonly_entity")
            proxy._job_scope.prepare.return_value = Mock(), route, Mock()
            kwargs = {}
            proxy._prepare_target(action, (), kwargs, self.work, None)
            self.assertEqual(kwargs["_job_scope"], ("17@vm", *target, "strict_existing"))
            for mismatch in (("other", "edit_art", "123"), (batch.JOB, "pnl", "123"), (batch.JOB, "edit_art", "124")):
                proxy._job_scope.prepare.return_value = Mock(), ("17@vm", *mismatch, "existing"), Mock()
                self.assertRaises(AssertionError, proxy._prepare_target, action, (), {}, self.work, None)

    def test_selected_roundtrip_requires_frozen_group_layer_count_and_units(self):
        vm = self.vm
        vm.bridge, vm.bind_editor, vm.fixture = Mock(), Mock(return_value="123"), Mock()
        req = NS(job=batch.JOB, step="edit_art", work_layer="e2e_se_aux")
        with patch.object(batch, "pinned_service") as pinned:
            service = pinned.return_value
            service.run.return_value = CLEAN
            for count, layer, units in ((4, "e2e_se_aux", "inch"), (3, "e2e_se_aux", "inch"),
                                        (4, "gto", "inch"), (4, "e2e_se_aux", "mm")):
                service.reset_mock()
                vm.fixture.reset_mock()
                vm.fixture.side_effect = [dict(count=4, units="inch"), units]
                service.load_context.return_value = NS(job=batch.JOB, step="edit_art", work_layer=layer,
                                                       selected_feature_count=count)
                correct = count == 4 and layer == req.work_layer
                with self.subTest(count=count, layer=layer, units=units), self.outcome(correct and units == "inch"):
                    vm.selected("stretch_edge", req, self.options["box"], expected=4)
                vm.bind_editor.assert_called_with(batch.JOB, "edit_art")
                self.assertEqual(vm.fixture.call_args_list[0], call("select", batch.JOB, "edit_art", **self.options))
                pinned.assert_called_with(vm.bridge, "stretch_edge", batch.JOB, "edit_art", "123")
                if correct:
                    service.run.assert_called_once_with(req)
                    vm.fixture.assert_called_with("units", batch.JOB, "edit_art", group="123")
                else:
                    service.run.assert_not_called()

def contour(x, y, right, top, kind="I"):
    return [f"#OB {x} {y} {kind}", f"#OS {right} {y}", f"#OS {right} {top}", f"#OS {x} {top}", f"#OS {x} {y}", "#OE"]

class GeometryTests(unittest.TestCase):
    def test_surface_hole_and_control_hash_include_full_contours(self):
        outside = ["#S P 0", *contour(35, 0, 45, 10), "#SE", "#L 35 11 45 11 r100 P 0"]
        solid = ["#S P 0", *contour(0, 0, 20, 20), *contour(7, 7, 13, 13, "H"), "#SE"]
        mesh = ["#L 0 0 6 6 r100 P 0", "#L 13 7 20 0 r100 P 0", "#L 0 0 0 20 r100 P 0"]
        before, after = fx.mesh_stats(solid + outside), fx.mesh_stats(mesh + outside)
        raw = [row for row in solid + outside if row != "#SE"]
        for sample in (raw, raw[:len(solid)-1]):
            batch.check_solid(fx.mesh_stats(sample))
        self.assertEqual(fx.mesh_stats(raw)["outside"], fx.mesh_stats([r for r in mesh+outside if r != "#SE"])["outside"])
        for other in ("#P 36 5 r120 P 0", "#A 35 0 37 0 36 0 r120 P 0 Y", "#T 38 8 standard P 0 N 1 1 1 'AB' 1"):
            self.assertEqual(fx.mesh_stats([*raw[:-1], other])["outside"][other[:2]], 1)
        self.assertRaises(AssertionError, fx.mesh_stats, solid[:-2])
        self.assertEqual((before["outer"], before["holes"], before["surfaces"]), ([0, 0, 20, 20], [[7, 7, 13, 13]], 1))
        self.assertEqual((after["lines"], after["diagonal"]), (3, 2))
        self.assertEqual(after["outside"], before["outside"])
        for index in (2, -1):
            altered = [r.replace("45", "44") if i == index % len(outside) else r for i, r in enumerate(outside)]
            self.assertNotEqual(fx.mesh_stats(mesh + altered)["outside"], before["outside"])
        self.assertFalse(fx.mesh_stats(["#S P 0", *contour(0, 0, 20, 20), "#SE", *outside])["holes"])

    def test_stretch_requires_closed_axis_aligned_rectangle(self):
        rows = ["#L 5 4 22 4 r100 P 0", "#L 22 4 22 14 r100 P 0", "#L 22 14 5 14 r100 P 0", "#L 5 14 5 4 r100 P 0"]
        self.assertEqual(fx.rectangle(rows[::-1]), [5, 4, 22, 14])
        for bad in (rows[:-1], rows + rows[:1], rows[:3] + rows[:1], rows[:3] + ["#L 5 14 6 4 r100 P 0"]):
            self.assertRaises(AssertionError, fx.rectangle, bad)

    def test_cover_rejects_partial_replacement_wrong_symbol_and_outside_change(self):
        box = BOX
        base = ["#L 0 0 1 1 r100 P 0", "#T 5 6 standard P 0 N 1 1 1 'OUT' 1", "#P 8 6 text P 0 0 N;.nomenclature"]
        before = base + TEXT
        dots = [f"#P {x+dx} {20+dy} r120 P 0 0 N" for x in (100, 110, 120)
                for dx in (0, .2, .4, .6, .8, 1) for dy in (0, .2, .4, .6)]
        strokes = [row for x in (100, 110, 120) for row in (
            f"#L {x} 20 {x+.2} 20.7 r120 P 0 ;.nomenclature", f"#A {x} 20 {x+1} 20 {x+.5} 20 r120 P 0 Y",
            f"#P {x+.5} 20.5 r120 P 0 0 N", f"#L {x} 20.1 {x+.3} 20.5 r120 P 0",
            f"#L {x} 20.2 {x+.4} 20.4 r120 P 0", f"#P {x+.1} 20.1 r120 P 0 0 N")]
        fx.check_chars(before, base + dots, box)
        self.assertEqual(fx.check_chars(before, base + strokes, box), [6, 6, 6])
        for bad in (s.replace("r120 P", value) for s in strokes[:3] for value in ("r120 N", "r121 P")):
            self.assertRaises(AssertionError, fx.check_chars, before, base + strokes + [bad], box)
        self.assertRaises(AssertionError, fx.check_chars, before, base + strokes + ["#L 100 20 110 20 r120 P 0"], box)
        for bad in (base + dots + before[-1:], base + dots + before[-2:-1], base + dots[:-24],
                    base[1:] + dots, base[:-1] + dots,
                    base + [row.replace("r120", "r121") for row in dots],
                    base + [dots[0]] * len(dots), base + dots + ["#P 123.8 24.9 r120 P 0 0 N"]):
            self.assertRaises(AssertionError, fx.check_chars, before, bad, box)

class DrillTests(Workspace):
    mock_methods = ("service", "fixture")
    job, step = "e2e_2s_b2", "edit_drl"

    def setUp(self):
        super().setUp()
        from xytd_cam.contracts import SlotTool
        self.tool = SlotTool
        self.service = self.vm.service.return_value
        self.rows = [f"#P {x} 3 r420 P 7 0 N" for x in (1, 2, 3)]

    def test_tool_registration_preserves_old_table_and_checks_features_and_counts(self):
        from xytd_cam.modules.drill.table import ToolRow, _add_params
        old = ToolRow(self.tool(7, "hole", 680, 680), type="plate", type2="standard", count=1, bit="7")
        extra = ToolRow(self.tool(19, "slot", 690, 690), count=1)
        moved = replace(old, tool=replace(old.tool, number=12))
        self.assertEqual(fx.added_tool([old], [extra, moved], "slot", 690), 19)
        for change in (dict(shape="slot"), dict(finish_size_um=681), dict(drill_size_um=681), {}):
            bad = replace(old, tool=replace(old.tool, **change)) if change else replace(old, count=2)
            self.assertRaisesRegex(AssertionError, "actual=.*original=", fx.added_tool, [old], [extra, bad], "slot", 690)
        line = "#L 30.000 6 33 6.0 r690 P 19"
        for op, shape, size, rows in (("dr_slot", "slot", 690, [line]),
                                      ("dr_pair", "hole", 420, ["#P 30 6 r420 P 19 0 N", "#P 30.62 6 r420 P 19 0 N"])):
            before = ["#P 3 3 r680 P 7 0 N"]
            bad_number = [*rows[:-1], rows[-1].replace("P 19", "P 0")]
            for actual, diameter, count, features in (
                (shape, size, len(rows), rows), ("hole" if shape == "slot" else "slot", size, len(rows), rows),
                (shape, size+1, len(rows), rows), (shape, size, 0, rows), (shape, size, len(rows), bad_number),
                (shape, size, len(rows), rows*2), (shape, size, len(rows), [rows[0].replace("30.", "31.")]),
                (shape, size, len(rows), [*rows[:-1], rows[-1].replace("P 19", "P 7")]),
                (shape, size, len(rows), [rows[0].replace(f"r{size}", "r680")]),
            ):
                c = Mock(isolated_layer_scope=Mock(return_value=nullcontext()))
                new = ToolRow(self.tool(19, actual, diameter, diameter), type="plate", count=count)
                ok = (actual, diameter, count, features) == (shape, size, len(rows), rows)
                with self.subTest(op=op, new=new, rows=features), patch.object(fx, "safe_origin", return_value=(30, 6)), \
                        patch("xytd_cam.modules.drill.table.read_tool_rows", side_effect=[(old,), (replace(old, bit=""), new)]), \
                        patch.object(fx.h, "features", side_effect=[before, before+features]), self.outcome(ok):
                    self.assertEqual(fx.drill_fixture(c, self.job, self.step, op, {}), 19)
                commands = c.checked_com.call_args_list
                self.assertEqual([r.args[0] for r in commands], (["add_line"] if op == "dr_slot" else ["add_pad"]*2)
                                 + ["tools_tab_reset", "tools_tab_add", "tools_tab_add", "tools_set"])
                self.assertEqual(commands[-3], call("tools_tab_add", **_add_params(old, old.tool)))
                params = commands[-2].kwargs
                self.assertEqual([params[k] for k in ("num", "shape", "type", "finish_size", "drill_size")],
                                 [8, shape, "plate", size, size])
                self.assertEqual(commands[-1], call("tools_set", layer="f01", thickness=0, slots="yes", user_params=""))
                if op == "dr_slot":
                    self.assertNotIn("slot_len", params)
                    self.assertEqual(commands[0], call("add_line", xs=30, ys=6, xe=33, ye=6, symbol="r690",
                                                       polarity="positive", attributes="no"))
                else:
                    self.assertEqual([(p.kwargs["x"], p.kwargs["y"], p.kwargs["symbol"]) for p in commands[:2]],
                                     [(30, 6, "r420"), (30.62, 6, "r420")])
        self.assertRaises(AssertionError, fx.drill_fixture, c, self.job, "pnl", "dr_pair", {})

    def test_three_duplicates_and_unique_holes_are_independently_checked(self):
        ignored = ["#P 1 3 r420 N 7 0 N", "#L 1 3 3 3 r420 P 7", "#P 1 3 s420 P 7 0 N"]
        self.assertEqual(fx.hole_counts(self.rows + ignored), {(x, 3, 420): 1 for x in (1, 2, 3)})
        self.service.load_context.return_value = NS(ready=True, layers=("f01",), error_message="")
        self.service.run.return_value = NS(ok=True, message="")
        for before, after, valid in ((self.rows * 2, self.rows, True), (self.rows, self.rows, False),
                                     (self.rows * 2, self.rows[:2], False),
                                     (self.rows * 2, self.rows + self.rows[:1], False)):
            self.vm.fixture.side_effect = [None, dict(rows=before), dict(rows=after)]
            with self.subTest(before=before, after=after), self.outcome(valid):
                batch.delete_duplicates(self.vm, self.job, self.step)

    def test_missing_slot_is_seeded_then_all_tool_fields_are_verified(self):
        hole, slot = self.tool(2, "hole", 400, 420), self.tool(3, "slot", 640, 680)
        correct = replace(slot, drill_size_um=682)
        self.service.apply.return_value = NS(ok=True, changed=1, message="")
        for actual in ((hole, correct), (hole, slot), (hole, self.tool(3, "slot", 642, 682)),
                       (self.tool(2, "hole", 400, 422), correct), (correct,)):
            self.service.load_context.side_effect = [
                NS(ready=True, error_message="", tools_by_layer=(("f01", tools),)) for tools in ((hole,), (hole, slot))]
            self.service.load_tools.return_value = actual
            self.vm.fixture.reset_mock()
            with self.subTest(actual=actual), self.outcome(actual == (hole, correct)):
                batch.increment_slots(self.vm, self.job, self.step)
            self.vm.fixture.assert_called_once_with("dr_slot", self.job, self.step)
        self.assertRaises(AssertionError, batch.tool_table, (hole, hole))

    def resize(self, *, blocked=False, changed=0, reason="孔距不足 · 预计 70.0000 µm < 100 µm",
               initial=420, number=7, final=450, modified=False):
        tools = (self.tool(7, "hole", 420, 420),)
        self.vm.fixture.side_effect = [7, dict(rows=self.rows), dict(rows=[] if modified else self.rows)]
        self.service.load_context.side_effect = [
            NS(ready=True, error_message="", tools_by_layer=(("f01", tools),), snapshot=s) for s in ("a", "b")]
        self.service.apply.side_effect = [NS(ok=blocked, changed=changed, message=reason), NS(ok=True, changed=1, message="")]
        self.service.load_tools.side_effect = [(self.tool(7, "hole", 420, initial),),
                                               (self.tool(number, "hole", 420, final),)]
        batch.resize_drill(self.vm, self.job, self.step)

    def test_resize_negative_then_positive_with_fresh_snapshot_same_tool(self):
        self.resize()
        requests = [item.args[0] for item in self.service.apply.call_args_list]
        self.assertEqual([(r.snapshot, r.picks[0].layer, r.picks[0].tool_number, r.picks[0].target_um)
                          for r in requests], [("a", "f01", 7, 550), ("b", "f01", 7, 450)])
        self.assertEqual(self.service.load_tools.call_args_list, [call(self.job, self.step, "f01")] * 2)

        for args in (dict(blocked=True), dict(changed=1), dict(reason="通信超时"), dict(initial=550),
                     dict(number=8), dict(final=449), dict(modified=True)):
            self.assertRaises(AssertionError, self.resize, **args)

    def test_endhole_delta_is_exact_including_attributes_and_multiplicity(self):
        tag = ".drill_first_last=last"
        new = f"#P 100.000 5 r450 P 7 0 N ;.a=yes,{tag}"
        expected = [(100, 5, 450)]
        fx.verify_tail(self.rows, [new, *self.rows], expected)
        for wrong in (new.replace("100.000", "100.001"), new.replace("r450", "r451"),
                      new.replace(tag, ".other" + tag), new.replace(tag, '.comment="' + tag + '"'),
                      new.replace(tag, ""), new.replace("=last", "=first"), new + ",.drill_first_last=first"):
            self.assertRaises(AssertionError, fx.verify_tail, self.rows, [*self.rows, wrong], expected)
        for after in (self.rows, [new, *self.rows[:-1]], [new, new, *self.rows]):
            self.assertRaises(AssertionError, fx.verify_tail, self.rows, after, expected)

    def test_pnl_is_rechecked_even_after_drill_failure(self):
        self.vm.fixture.side_effect = [dict(rows=self.rows), dict(rows=self.rows[:2])]
        with patch.object(batch, "delete_duplicates", side_effect=RuntimeError("interrupted")), \
                self.assertRaisesRegex(AssertionError, "pnl/f01"):
            batch.drill(self.vm, self.job, self.step)
        self.assertEqual(self.vm.fixture.call_args_list, [call("dr_read", self.job, "pnl")] * 2)
        self.assertEqual(self.vm.golden["pnl/f01"]["rows"], self.rows)

    def test_endhole_uses_locked_step_and_checks_both_plan_and_features(self):
        sizes = (420, 680)
        self.service.load_context.return_value = NS(job=self.job, step=self.step, tools_by_layer=(("f01", sizes),))
        self.service.load_tools.return_value = sizes
        dots = [NS(x=30, y=6, diameter_um=420), NS(x=31.55, y=6, diameter_um=680)]
        added = [f"#P {p.x} {p.y} r{p.diameter_um} P 7 0 N ;.drill_first_last=last" for p in dots]
        for plan in (dots, dots[:1]):
            self.vm.fixture.side_effect = [(30, 6), dict(rows=self.rows), dict(rows=self.rows + added)]
            self.service.apply.return_value = NS(ok=True, message="", placements=plan)
            with self.subTest(plan=plan), self.outcome(len(plan) == 2):
                batch.add_tail(self.vm, self.job, self.step)
            self.vm.service.assert_called_with("endhole", self.job, self.step)
            self.service.load_context.assert_called_with()
            sent = self.service.apply.call_args
            self.assertEqual((sent.kwargs["expected_tool_sizes_um"], sent.args[0].step), (sizes, self.step))

def network(short=0):
    report = NS(short_count=short, ref_step="orig_ref", target_step="edit", has_defects=bool(short))
    return NS(ok=not short, netlist_report=report, exported_files=(), message="", sorted_paths=())

class ExportTests(Workspace):
    mock_methods = ("fixture", "shot", "clean", "service")

    def test_short_is_seeded_only_in_negative_edit(self):
        c = Mock()
        rows = [f"#P {x} 2.1 r400 P 0 0 N" for x in (3, 8, 17)] + ["#P 48 2.1 r400 N 0 0 N"]
        with patch.object(batch.h, "features", return_value=rows):
            for job, step in ((batch.EXP, "edit"), (batch.NEG, "orig_ref"), (batch.NEG, "pnl")):
                self.assertRaises(AssertionError, fx.seed_short, c, job, step)
            c.checked_com.assert_not_called()
            data = fx.seed_short(c, batch.NEG, "edit")
            line = c.checked_com.call_args
            self.assertEqual((data["pads"], line.args, line.kwargs["xs"], line.kwargs["xe"]), (3, ("add_line",), 3, 17))
            self.assertIn(call("work_layer", name="gtl"), c.checked_com.call_args_list)
        with patch.object(batch.h, "features", return_value=[rows[0]] * 4), self.assertRaises(AssertionError):
            fx.seed_short(c, batch.NEG, "edit")

    def test_real_report_and_actual_short_required(self):
        batch.check_netlist(network(), False)
        batch.check_netlist(network(1), True)
        for target, field, value in (("result", "ok", True), ("result", "exported_files", ("leak",)),
                                     ("report", "short_count", 0), ("report", "ref_step", "orig"),
                                     ("report", "target_step", "pnl"), ("result", "netlist_report", None)):
            result = network(2)
            setattr(result if target == "result" else result.netlist_report, field, value)
            self.assertRaises(AssertionError, batch.check_netlist, result, True)
        result = network(1)
        result.ok = True
        self.assertRaises(AssertionError, batch.check_netlist, result, False)

    def test_negative_pipeline_requires_empty_output_tree(self):
        run = self.vm.service.return_value.run
        run.return_value = network(1)
        with patch.object(batch.h, "capture_screen") as shot:
            batch.negative(self.vm, batch.NEG)
            shot.assert_called_once_with(self.work / "12_gerber_short_blocked.png")
        self.assertEqual(self.vm.fixture.call_args_list[:2], [
            call("copy_step", batch.NEG, "orig_ref"), call("short", batch.NEG, "edit")])
        request = run.call_args.args[0]
        self.assertEqual((request.step, request.netlist_check, request.netlist_ref_step, request.netlist_cur_step,
                          Path(request.output_dir)), ("pnl", True, "orig_ref", "edit", self.work / "exports/b2_neg"))

        def leaky_run(req):
            self.write(Path(req.output_dir) / "subdir/leak.gbr", b"stale")
            return network(1)

        self.vm.out = self.work / "other"
        run.side_effect = leaky_run
        with patch.object(batch.h, "capture_screen"), self.assertRaises(AssertionError):
            batch.negative(self.vm, batch.NEG)

    def test_normal_pipeline_selects_all_layers_and_preserves_clean_reference(self):
        tools = ["output_tgz", "output_dxf", "output_gerber", "output_drl", "gold_area"]
        services = [Mock(run=Mock(return_value=network())) for _ in tools]
        services[-1].compute.return_value = NS(ok=True, area_mm2=1250, area_dm2=.125, message="")
        self.vm.service.side_effect = services
        with patch.object(batch, "lt_ready", return_value=True), patch.object(batch, "check_exports") as validate:
            batch.normal(self.vm, batch.EXP)
        self.assertTrue(batch.h.report_ok(self.vm.records))
        self.assertEqual([c.args[1] for c in validate.call_args_list], ["CAM", "JG", "GBR", "DRL"])
        self.assertEqual(self.vm.service.call_args_list, [call(t, batch.EXP, "pnl") for t in tools])
        self.vm.fixture.assert_called_once_with("copy_step", batch.EXP, "orig_ref")
        requests = {k: v.run.call_args.args[0] for k, v in zip(tools, services[:-1])}
        self.assertTrue(all(r.auto_sort and Path(r.output_dir) == self.work / "exports/b2_normal" for r in requests.values()))
        gerber, drill = requests["output_gerber"], requests["output_drl"]
        for req, layers in ((requests["output_dxf"], ["gko", "gtl"]), (gerber, ["gtl", "gbl", "ct", "cb"])):
            self.assertEqual([l.name for l in req.layers], layers)
        self.assertEqual((gerber.netlist_check, gerber.netlist_ref_step, gerber.netlist_cur_step), (True, "orig_ref", "edit"))
        self.assertEqual((drill.layers, drill.machine), (("f01",), "lt_excellon"))
        self.assertEqual(self.vm.clean.call_count, 5)

    def test_missing_lt_requires_exact_preflight_and_clean_fallback(self):
        dest = self.work / "exports"
        output = self.write("exports/B2/DRL/一比一/test.drl", b"M48\nM30")
        run = self.vm.service.return_value.run
        blocked = dict(ok=False, message="依赖预检失败", exported_files=(), sorted_paths=())
        with patch.object(batch, "GENESIS_ROOT", self.work):
            for path in (batch.MACHINES / "lt_excellon", "sys/hooks/ncd/set_table", "sys/hooks/ncd/out_file"):
                self.write(path, b"config")
            self.assertFalse(batch.lt_ready())
            self.write(batch.MACHINES / "default_excellon", b"")
            for machine in (None, "basic_excellon", "excellon", "excellon2", "default_excellon"):
                if machine:
                    self.write(batch.MACHINES / machine, b"config")
                run.reset_mock()
                run.side_effect = [NS(**blocked), NS(ok=True, message="", sorted_paths=(output,))]
                with self.outcome(machine):
                    batch.export_drl(self.vm, batch.EXP, dest)
                self.assertEqual([r.args[0].machine for r in run.call_args_list], ["lt_excellon"] + ([machine] if machine else []))
            for bad in (dict(ok=True), dict(message="通讯错误"), dict(exported_files=("x",)), dict(sorted_paths=("x",)),
                        "matrix", "file"):
                self.vm.fixture.side_effect = [["f01"], ["f01", "f01_"] if bad == "matrix" else ["f01"]]
                def reject(req):
                    if bad == "file":
                        output.write_bytes(b"M48\nM31")
                    return NS(**(blocked | bad if isinstance(bad, dict) else blocked))
                run.reset_mock()
                run.side_effect = reject
                self.assertRaises(AssertionError, batch.export_drl, self.vm, batch.EXP, dest)
                run.assert_called_once()

    def test_only_known_clean_hook_block_is_recorded_without_delivery(self):
        vm, dest = self.vm, self.work
        self.write(batch.MACHINES / "default_excellon", b"config")
        msg = "ncd_cre_drill 失败，状态码 10004 | edit：f01 已执行删除重孔 | pnl：f01 已执行删除重孔"
        base = dict(ok=False, exported_files=(), sorted_paths=(), message=msg)
        blocked = NS(**(base | dict(message="依赖预检失败")))
        with patch.object(batch, "GENESIS_ROOT", self.work):
            for bad in ({}, *(dict(message=msg.replace(key, key+"9")) for key in ("10004", "edit", "pnl")),
                        dict(message=msg+"收尾失败"), dict(exported_files=("x",)), dict(sorted_paths=("x",)), "dirty", "leak"):
                vm.golden.clear()
                vm.clean.side_effect = AssertionError if bad == "dirty" else None
                if bad == "leak":
                    self.write("B2/DRL/一比一/file.drl", b"leak")
                vm.service.return_value.run.side_effect = [blocked, NS(**(base | bad if isinstance(bad, dict) else base))]
                with self.subTest(bad=bad), self.outcome(not bad):
                    batch.export_drl(vm, batch.EXP, dest)
                    vm.clean.assert_called_with(batch.EXP, "pnl")
                    self.assertEqual(vm.records[-1]["detail"], batch.DRL_ENV_LIMIT)
                self.assertEqual(vm.golden, {} if bad else {"drl_env_limit": batch.DRL_ENV_LIMIT})

    def test_gold_runs_even_after_export_failure(self):
        gold = self.vm.service.return_value.compute
        gold.return_value = NS(ok=True, area_mm2=1, area_dm2=.0001, message="")
        with patch.object(batch, "normal_exports", side_effect=RuntimeError):
            self.assertRaises(RuntimeError, batch.normal, self.vm, batch.EXP)
        self.vm.service.assert_called_once_with("gold_area", batch.EXP, "pnl")
        gold.assert_called_once()
        self.vm.clean.assert_called_once_with(batch.EXP, "pnl")
        self.assertTrue(batch.h.report_ok(self.vm.records))

    def test_gerber_requires_complete_layers_end_marker_and_exact_duplicates(self):
        from xytd_cam.core.export_sorter import sort_exported_files
        req = batch._gerber_request(batch.EXP, self.work)
        data = b"%FSLAX24Y24*%\nM02*\n"
        files = [self.write(f"raw/{req.prefix}{l.name}{req.suffix}", l.name.encode() + data) for l in req.layers]
        result = sort_exported_files(files, job=req.job, selected_dir=self.work, kind="gbr", auto_sort=req.auto_sort)
        root = self.work / "B2"
        paths = [root / folder / file.name for folder, group in (("飞针资料/生产稿", files), ("GERBER", files[:2])) for file in group]
        self.assertCountEqual(list(map(Path, result.target_paths)), paths)
        batch.check_exports(root, "GBR", NS(sorted_paths=paths))
        direct = [self.write(f"B2/GBR/board-{layer}.gbr", data) for layer in ("gtl", "gbl", "ct", "cb")]
        wrong_copy = self.write(root / "GERBER" / paths[2].name, paths[2].read_bytes())
        for bad in (direct, direct + paths[4:], paths[:-1], paths + [wrong_copy], paths[:-1] + [wrong_copy],
                    paths[:-1] + paths[:1], paths[1:] + [self.write("outside.gbr", data)]):
            self.assertRaises(AssertionError, batch.check_exports, root, "GBR", NS(sorted_paths=bad))
        for index, content in ((2, b"M02*"), (3, b"%FSLAX24Y24*%"), (4, paths[1].read_bytes()),
                               (5, paths[1].read_bytes() + b"\n")):
            original = paths[index].read_bytes()
            paths[index].write_bytes(content)
            self.assertRaises(AssertionError, batch.check_exports, root, "GBR", NS(sorted_paths=paths))
            paths[index].write_bytes(original)

    def test_drill_requires_one_to_one_directory_header_and_end(self):
        for target, content, good in (("一比一/a.drl", b"M48\nT01\nM30", True), ("一比一/a.drl", b"T01\nM30", True),
                                      ("a.drl", b"M48\nM30", False), ("一比一/a.drl", b"M48", False),
                                      ("一比一/a.drl", b"M30", False)):
            path = self.write("DRL/" + target, content)
            with self.subTest(path=path, content=content), self.outcome(good):
                batch.check_exports(self.work, "DRL", NS(sorted_paths=[path]))

    def test_dxf_requires_entities_in_each_file(self):
        data = b"0\nSECTION\n2\nENTITIES\n0\nLINE\n10\n0\n20\n1\n11\n3\n21\n4\n0\nENDSEC\n0\nEOF\n"
        paths = [self.write(f"JG/{layer}.dxf", data) for layer in ("gko", "gtl")]
        batch.check_exports(self.work, "JG", NS(sorted_paths=paths))
        paths[1].write_bytes(b"0\nEOF\n")
        self.assertRaises(AssertionError, batch.check_exports, self.work, "JG", NS(sorted_paths=paths))

    def test_cam_tar_verified_in_memory_without_writing_sample_archives(self):
        path = self.work / "CAM" / "board.tgz"
        real_open = tarfile.open
        for payload in (b"job data", b""):
            stream = io.BytesIO()
            with real_open(fileobj=stream, mode="w:gz") as archive:
                info = tarfile.TarInfo("matrix/matrix")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            with patch.object(Path, "is_file", return_value=True), patch.object(Path, "stat", return_value=NS(st_size=1)), \
                    patch.object(tarfile, "open", return_value=real_open(fileobj=io.BytesIO(stream.getvalue()), mode="r:gz")) as read, \
                    self.outcome(payload):
                batch.check_exports(self.work, "CAM", NS(sorted_paths=(path,)))
            read.assert_called_once_with(path, "r:gz")
        self.assertFalse(path.exists())

class SeedTests(Workspace):
    def test_mesh_seed_has_two_islands_one_hole_and_control_line(self):
        from xytd_cam.modules.copper.common import CONTOURIZE
        c = Mock(list_layers=Mock(return_value=[]))
        fx.seed(c, batch.JOB, "edit_cu", "mesh")
        commands = c.checked_com.call_args_list
        names = [r.args[0] for r in commands]
        self.assertFalse(any(n.startswith("add_surf") for n in names))
        self.assertEqual(names[names.index("add_pad"):], ["add_pad"] * 3 + ["sel_clear_feat", "sel_contourize", "add_line"])
        pads = [r.kwargs for r in commands if r.args == ("add_pad",)]
        self.assertEqual([(p["x"], p["y"], p["symbol"], p["polarity"]) for p in pads],
                         [(10, 10, "s20000", "positive"), (10, 10, "s6000", "negative"), (40, 5, "s10000", "positive")])
        self.assertEqual(commands[-2], call("sel_contourize", **CONTOURIZE))
        self.assertEqual(commands[-1], call("add_line", attributes="no", xs=35, ys=12, xe=45, ye=12,
                                             symbol="r100", polarity="positive"))
        layer = commands[0].kwargs
        self.assertEqual((layer["layer"], layer["context"], layer["type"]), ("e2e_cu_mesh", "misc", "signal"))

    def test_gtl_seed_contourizes_only_the_new_square(self):
        from xytd_cam.modules.copper.common import CONTOURIZE
        for count in ("1", "0", "2"):
            answers = {"get_select_count": count, "get_work_layer": "gtl"}
            c = Mock(checked_com=Mock(side_effect=lambda command, **kw: answers.get(command, "")))
            with self.subTest(count=count), patch.object(fx.h, "features", return_value=["#L 0 0 45 1 r100 P 0"]), \
                    patch.object(fx.h, "bounds", side_effect=[[0, 2, 25, 42], [0, 0, 45, 1]]), \
                    self.outcome(count == "1"):
                fx.seed(c, batch.JOB, "edit_cu", "surface")
            calls = c.checked_com.call_args_list
            self.assertEqual([(r.kwargs["x"], r.kwargs["y"], r.kwargs["symbol"], r.kwargs["polarity"])
                              for r in calls if r.args == ("add_pad",)], [(65, 12, "s10000", "positive")])
            self.assertEqual([(r.kwargs["x"], r.kwargs["y"]) for r in calls if r.args == ("filter_area_xy",)],
                             [(59, 6), (71, 18)])
            self.assertEqual([r for r in calls if r.args == ("sel_contourize",)], [calls[-1]] if count == "1" else [])
            self.assertTrue(count != "1" or calls[-1] == call("sel_contourize", **CONTOURIZE))

    def test_existing_gtl_surface_does_not_trigger_recontouring(self):
        c = Mock()
        with patch.object(fx.h, "features", return_value=["#S P 0", *contour(0, 0, 5, 5), "#SE"]):
            fx.seed(c, batch.JOB, "edit_cu", "surface")
        self.assertFalse({"add_pad", "sel_contourize", "filter_area_strt"} &
                         {r.args[0] for r in c.checked_com.call_args_list})

    def test_profile_relative_rectangle_and_angled_text_seeds(self):
        c = Mock(list_layers=Mock(return_value=[]))
        with patch.object(fx.h, "bounds", return_value=[-3, 2, 25, 42]):
            fx.seed(c, batch.JOB, "edit_art", "rect")
        edges = [r.kwargs for r in c.checked_com.call_args_list if r.args == ("add_line",)]
        self.assertEqual([(r["xs"], r["ys"]) for r in edges], [(1, 6), (24.6, 6), (24.6, 38), (1, 38)])
        self.assertEqual([(r["xe"], r["ye"]) for r in edges], [(24.6, 6), (24.6, 38), (1, 38), (1, 6)])
        with patch.object(fx.h, "bounds", side_effect=[[-3, 2, 25, 42], [1, 1, 45, 45]]), \
                patch.object(fx.h, "features", return_value=["#L 1 1 45 45 r120 P 0"]):
            box = fx.seed(c, batch.JOB, "edit_art", "texts")
        texts = [r.kwargs for r in c.checked_com.call_args_list if r.args == ("add_text",)]
        self.assertEqual([r["angle"] for r in texts], [0, 90, 45])
        self.assertEqual((box, [(r["x"], r["y"]) for r in texts]), ([56, 1, 86, 13], [(60, 7), (70, 7), (80, 7)]))

class PhaseTests(Workspace):
    mock_methods = ("connect", "prepare", "fixture", "selected", "shot", "clean", "service", "bind_editor")

    def test_independent_phase_selection_and_fixed_sample(self):
        vm = self.vm
        self.assertEqual(str(batch.SAMPLE.as_posix()), "C:/xytd_samples/2s43791a0.tgz")
        self.assertEqual((batch.JOB, batch.EXP, batch.NEG), ("e2e_2s_b2", "e2e_2s_b2_exp", "e2e_2s_b2_neg"))
        with patch.object(batch, "run_phase") as phase, patch.object(batch, "normal") as normal, \
                patch.object(batch, "negative") as negative:
            for name, step, func in (("2.1", "edit_cu", batch.copper), ("2.2", "edit_art", batch.art),
                                     ("2.3", "edit_drl", batch.drill)):
                batch.run_batch(vm, [name])
                vm.prepare.assert_called_once_with(batch.JOB, batch.SAMPLE)
                phase.assert_called_once_with(vm, batch.JOB, step, func)
                self.assertFalse(normal.called or negative.called)
                for mock in (vm.prepare, phase):
                    mock.reset_mock()
            self.assertTrue(batch.h.report_ok(vm.records))
            for error in (None, RuntimeError("broken")):
                normal.side_effect = error
                batch.run_batch(vm, ["2.4"])
                phase.assert_not_called()
                self.assertEqual(normal.call_args_list, [call(vm, batch.EXP)] * (1 if error is None else 2))
                self.assertEqual(negative.call_args_list, [call(vm, batch.NEG)] * normal.call_count)
                self.assertEqual(vm.prepare.call_args_list, [call(batch.EXP, batch.SAMPLE), call(batch.NEG, batch.SAMPLE)])
                self.assertEqual(batch.h.report_ok(vm.records), error is None)
                vm.prepare.reset_mock()

    def test_cleanup_after_failure_is_limited_to_owned_phase_layers(self):
        vm = self.vm
        vm.golden[batch.JOB] = ["gtl", "gto", "f01"]
        vm.fixture.side_effect = [None, ["gtl", "e2e_cu_mesh", "e2e_se_aux", "gtl_cu", "other"], None, None]
        self.assertRaisesRegex(RuntimeError, "failed", batch.run_phase, vm, batch.JOB, "edit_cu", Mock(side_effect=RuntimeError("failed")))
        self.assertEqual(vm.fixture.call_args_list, [
            call("copy_step", batch.JOB, "edit_cu"), call("matrix", batch.JOB, "edit_cu"),
            call("remove", batch.JOB, "edit_cu", layer="e2e_cu_mesh"),
            call("remove", batch.JOB, "edit_cu", layer="gtl_cu")])
        self.assertEqual(vm.clean.call_count, 2)

    def test_paused_linear_separation_is_rejected_before_any_copper_write(self):
        for name, action in (("MESH_ACTIONS", ("linear_separate", "never.png")), ("DFM_ACTIONS", "linear_separate")):
            with patch.object(batch, name, (*getattr(batch, name), action)):
                self.assertRaises(AssertionError, batch.copper, self.vm, batch.JOB, "edit_cu")
            self.assertFalse(self.vm.fixture.called or self.vm.selected.called or self.vm.service.called)

    def test_copper_roundtrip_and_whole_layer_dfm(self):
        vm = self.vm
        self.assertFalse(batch.cleanup_ok(NS(ok=False, cleanup_notes=())))
        for token in ("失败", "异常", "残留", "未清理", "未确认", "保留"):
            self.assertFalse(batch.cleanup_ok(NS(ok=True, cleanup_notes=(*CLEAN.cleanup_notes, "临时层"+token))))
        outside = ["#S P 0", *contour(35, 0, 45, 10), "#SE", "#L 35 12 45 12 r100 P 0"]
        solid = ["#S P 0", *contour(0, 0, 20, 20), *contour(7, 7, 13, 13, "H"), "#SE"]
        lines = ["#L 0 0 6 6 r100 P 0", "#L 13 7 20 0 r100 P 0"]
        vm.fixture.side_effect = [None, solid + outside, lines + outside, solid + outside, None, None, solid, None]
        service = vm.service.return_value
        service.load_context.return_value = NS(ready=True, copper_layers=("gtl",), error_message="")
        service.run.return_value = CLEAN
        batch.copper(vm, batch.JOB, "edit_cu")
        self.assertEqual([c.args[0] for c in vm.selected.call_args_list], ["copper_to_mesh", "mesh_to_copper"])
        for _, req, box, _ in (c.args for c in vm.selected.call_args_list):
            self.assertEqual((req.mode, req.work_layer, box), ("partial", "e2e_cu_mesh", [-1, -1, 21, 21]))
        tools = ["surface_separate", "smooth_copper", "fill_gap", "teardrop", "chamfer"]
        self.assertEqual([c.args[0] for c in vm.service.call_args_list], tools)
        self.assertNotIn("linear_separate", [c.args[0] for c in vm.selected.call_args_list + vm.service.call_args_list])
        for req in (item.args[0] for item in service.run.call_args_list):
            self.assertEqual((req.mode, req.layers, req.suffix), ("whole", ("gtl",), "_cu"))
        self.assertEqual([c.args[0] for c in vm.shot.call_args_list], [
            "01_cu_before_mesh.png", "02_cu_after_mesh.png", "03_cu_back_to_copper.png", "04_cu_dfm_done.png"])

    def test_solid_requires_large_opening_and_expected_outline(self):
        for outer, holes in (([0, 0, 20, 19], [[7, 7, 13, 13]]), ([0, 0, 20, 20], []),
                             ([0, 0, 20, 20], [[7, 7, 13, 12]])):
            self.assertRaises(AssertionError, batch.check_solid, dict(surfaces=1, lines=0, outer=outer, holes=holes))

    def test_art_rejects_wrong_angle_or_misplaced_diagonal_pad_before_write(self):
        original = ["#L 0 0 1 1 r100 P 0"]
        text, pad = TEXT[:2], TEXT[2]
        for added in (text + [pad.replace("120", "121")], text + [pad.replace("20 text", "21 text")],
                      text + [pad.replace("text", "r120")], text + ["#T 120 20 standard P 45 N 1 1 1 'AB' 1"],
                      [text[0], text[1].replace("90", "0"), pad], text + [pad, pad]):
            self.vm.fixture.side_effect = [original, BOX, original + added]
            self.assertRaises(AssertionError, batch.art, self.vm, batch.JOB, "edit_art")
            self.vm.selected.assert_not_called()

    def test_art_requests_and_geometry_for_both_stretch_modes(self):
        def rectangle(x, y, right, top):
            return [f"#L {x} {y} {right} {y} r100 P 0", f"#L {right} {y} {right} {top} r100 P 0",
                    f"#L {right} {top} {x} {top} r100 P 0", f"#L {x} {top} {x} {y} r100 P 0"]

        vm = self.vm
        original = ["#L 0 0 1 1 r100 P 0"]
        before = original + TEXT
        after = original + [f"#P {x+dx} {20+dy} r120 P 0 0 N" for x in (100, 110, 120)
                            for dx in (0, .2, .4, .8, 1) for dy in (0, .2, .4, .6)]
        vm.fixture.side_effect = [original, BOX, before, after, [0, 0, 20, 30],
                                  rectangle(4, 4, 19.6, 26), rectangle(4, 4, 20.3, 26), rectangle(3.5, 4, 20.3, 26.5)]
        vm.selected.return_value = NS(processed_chars=6, symbol="r120")
        batch.art(vm, batch.JOB, "edit_art")
        self.assertEqual([c.args[0] for c in vm.selected.call_args_list], ["char_edit", "stretch_edge", "stretch_edge"])
        text, auto, manual = [c.args[1] for c in vm.selected.call_args_list]
        self.assertEqual((text.work_layer, text.height, text.dot_diameter, text.spacing, text.direction, text.selected_count),
                         ("gto", .8, .12, .1, "AUTO", 3))
        self.assertEqual((auto.mode, auto.direction, auto.ref_type, auto.offset_mm, auto.near_threshold_mm),
                         ("auto_near", "out", "profile", .3, 1))
        self.assertEqual((manual.mode, manual.direction, manual.ref_type, manual.edges, manual.offset_mm),
                         ("manual_edges", "out", "none", ("top", "left"), .5))
        self.assertEqual([c.args[0] for c in vm.shot.call_args_list], [
            "05_char_before.png", "06_char_after.png", "07_stretch_before.png", "08_stretch_after.png"])

if __name__ == "__main__":
    unittest.main()
