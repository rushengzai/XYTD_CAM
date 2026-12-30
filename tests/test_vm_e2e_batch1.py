"""Batch 1 离线验收。只使用合成数据，不启动 Genesis 或连接共享盘。"""

from contextlib import nullcontext, redirect_stderr
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from uuid import uuid4

from scripts.vm import vm_e2e_batch1 as batch
from scripts.vm import vm_e2e_harness as harness


def make_dxf(layers, declared=None):
    names = layers if declared is None else declared
    tables = "".join(f"0\nLAYER\n2\n{name}\n70\n0\n62\n7\n6\nCONTINUOUS\n" for name in names)
    lines = "".join(f"0\nLINE\n8\n{name}\n10\n1\n20\n2\n11\n10\n21\n20\n" for name in layers)
    dxf = (f"0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n{len(names)}\n"
           f"{tables}0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n{lines}0\nENDSEC\n0\nEOF\n")
    return dxf.replace("\n", "\r\n").encode("ascii")


class BatchFilesTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1] / "build" / "test_tmp"
        base.mkdir(parents=True, exist_ok=True)
        self.work = base / f"tmp-batch1-{uuid4().hex}"
        self.work.mkdir()
        self.addCleanup(shutil.rmtree, self.work)
        self.root = self.work / "repo"
        self.dest = self.work / "payload"

    def write(self, name, data):
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_cli_modes(self):
        args = batch.parse_args(["--stage-payload", "--payload-dir", str(self.dest),
                                 "--template-mb", "two.bin", "--template-mb4", "four.bin"])
        self.assertTrue(args.stage_payload)
        self.assertEqual(Path(args.payload_dir), self.dest)
        self.assertEqual(str(args.template_mb), "two.bin")
        self.assertEqual(str(args.template_mb4), "four.bin")
        self.assertTrue(batch.parse_args(["--run-guest"]).run_guest)
        for invalid in ([], ["--stage-payload"], ["--run-guest", "--stage-payload", "--payload-dir", str(self.dest)]):
            with self.subTest(argv=invalid), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                batch.parse_args(invalid)

    def test_page_receipts_track_failed_replacement_and_close_old_edit_before_dirty(self):
        vm = harness.VM(self.work)
        vm.scratch.mkdir()
        vm.gateway = Mock()
        vm.instance = SimpleNamespace(session="17@vm")
        vm.pages = [(batch.TWO, "orig"), (batch.TWO, "edit")]
        operations = []

        def respond(script, params, **kwargs):
            request, response = map(Path, params.split())
            command = json.loads(request.read_text("utf8"))
            op = command["op"]
            operations.append((op, command["step"]))
            harness.write_json(response, dict(ok=op != "seed_clean_orig", page=op == "dirty",
                                              value=None, error="复制失败"))
            return 0, ""

        vm.gateway.run_script.side_effect = respond
        with self.assertRaisesRegex(AssertionError, "复制失败"):
            vm.fixture("seed_clean_orig", batch.TWO, "orig", original_digest="raw")
        self.assertEqual(vm.pages, [(batch.TWO, "edit")])
        vm.fixture("dirty", batch.TWO, "orig")
        self.assertEqual(operations[-2:], [("close_page", "edit"), ("dirty", "orig")])
        self.assertEqual(vm.pages, [(batch.TWO, "orig")])

    def test_cleanup_does_not_reopen_deleted_orig_after_lost_reply(self):
        self.write(f"{batch.TWO}.created", b"17@vm")
        c = Mock()
        c.list_steps.return_value = ("edit", "set", "pnl")
        state = {}
        with patch.dict("sys.modules", vm_e2e_batch1=batch):
            harness.dispatch(c, self.work, "close_page", batch.TWO, "orig", "17@vm", {}, state)
        self.assertFalse(state["page"])
        c.checked_com.assert_not_called()

    def test_payload_files_and_lf_entry_points(self):
        paths = {
            "dist/XYTD_CAM_Suite/XYTD_Runner.exe": "XYTD_CAM_Suite/XYTD_Runner.exe",
            "dist/XYTD_CAM_Suite/_internal/data.bin": "XYTD_CAM_Suite/_internal/data.bin",
            "src/xytd_cam/core/genesis_client.py": "src/xytd_cam/core/genesis_client.py",
            "scripts/vm/vm_e2e_batch1.py": "vm_e2e_batch1.py",
            "scripts/vm/vm_e2e_harness.py": "vm_e2e_harness.py",
        }
        for src in paths:
            self.write(self.root / src, src.encode("ascii"))
        mb = self.write("two.bin", b"two")
        mb4 = self.write("four.bin", b"four")
        templates = {}
        copy2 = shutil.copy2

        def capture(src, dst, *args, **kwargs):
            if Path(dst).suffix == ".tgz":
                templates[Path(dst).relative_to(self.dest).as_posix()] = Path(src).read_bytes()
                return str(dst)
            return copy2(src, dst, *args, **kwargs)

        with patch.object(shutil, "copy2", side_effect=capture):
            harness.stage_payload(self.root, self.dest, mb, mb4)
        self.assertEqual(templates, {"templates/mb.tgz": b"two", "templates/mb+4.tgz": b"four"})
        self.assertEqual((mb.read_bytes(), mb4.read_bytes()), (b"two", b"four"))
        self.assertEqual({p.relative_to(self.root).as_posix(): p.read_bytes()
                          for p in self.root.rglob("*") if p.is_file()},
                         {p: p.encode("ascii") for p in paths})
        for src, dst in paths.items():
            self.assertEqual((self.dest / dst).read_bytes(), src.encode("ascii"))
        self.assertEqual((self.dest / "runner_entry.csh").read_bytes(),
                         b"#!/bin/csh -f\nC:/xytd_run/current/payload/XYTD_CAM_Suite/XYTD_Runner.exe $argv\n")
        self.assertEqual((self.dest / "fixture_entry.csh").read_bytes(),
                         b"#!/bin/csh -f\nC:/xytd_py312/python.exe "
                         b"C:/xytd_run/current/payload/vm_e2e_harness.py --guest-fixture $argv\n")

    def test_dxf_has_real_entities_in_both_smt_layers(self):
        pair = ["edit-smt-silk", "edit-smt-paste"]
        path = self.write("贴片图.dxf", make_dxf(pair))
        self.assertEqual(set(harness.validate_dxf(path, smt=True)), set(pair))
        invalid = [(a, b) for subset in (pair[:1], pair[1:], []) for a, b in ((subset, pair), (pair, subset))]
        for layers, declared in [*invalid, (["other-silk", "other-paste"], None)]:
            with self.subTest(layers=layers, declared=declared), self.assertRaises(AssertionError):
                harness.validate_dxf(self.write(path, make_dxf(layers, declared)), smt=True)

    def test_rpc_isolated_under_current_output(self):
        vm = harness.VM(self.work)
        vm.fixture = Mock(return_value=[])
        with patch.object(harness, "PAYLOAD", harness.HERE), patch.dict(os.environ, {
            "USERNAME": "S01Lab", "XYTD_PAYLOAD_DIR": str(harness.HERE), "XYTD_DEV_SRC": "",
        }), patch("xytd_cam.core.gateway_client.GatewayClient"):
            vm.connect()
            self.assertEqual(vm.bridge._directory(), self.work / "rpc")

    def test_export_receipt_must_match_filename_and_destination(self):
        vm = harness.VM(self.work)
        expected = self.dest / "E2E_2S_B1-贴片图.dxf"
        for name in (str(expected), ""):
            self.assertEqual(batch._export_path(vm, SimpleNamespace(exported_file=name), self.dest, True), expected)
        for wrong in (self.work / expected.name, self.dest / "E2E_2S_B1-单体图.dxf"):
            with self.assertRaises(AssertionError):
                batch._export_path(vm, SimpleNamespace(exported_file=str(wrong)), self.dest, True)

    def test_seed_smt_prefers_nonempty_sources_and_only_cleans_owned_layers(self):
        self.write(f"{batch.TWO}.created", b"sid")
        c = Mock(list_steps=Mock(return_value=("orig", "edit")))
        names = "gto 1--1-.gto GW-GBO gbo 1--1-.gpt gtp gbs".split()
        c.list_layers.return_value = [SimpleNamespace(name=n) for n in names]
        c.do_info.side_effect = lambda q, units: {"gFEAT_HISTtotal": "0" if "/gto " in q else "5"}
        def fixture(op, step="edit", **options):
            return harness.dispatch(c, self.work, op, batch.TWO, step, "sid", options, {})

        with patch.dict("sys.modules", vm_e2e_batch1=batch), patch.object(harness, "open_page"):
            with self.assertRaisesRegex(AssertionError, "越界"):
                fixture("seed_smt", "orig")
            seeded = fixture("seed_smt")
            self.assertEqual(seeded, ["gw-gto", "gw-gtp", "gw-gbp"])
            with self.assertRaisesRegex(AssertionError, "拒绝清理"):
                fixture("cleanup_smt", layers=["gw-gbo"])
            fixture("cleanup_smt", layers=seeded)
            with patch.object(c, "checked_com", side_effect=[None, RuntimeError("复制失败"), None]) as com:
                self.assertRaisesRegex(RuntimeError, "复制失败", fixture, "seed_smt")
                com.assert_called_with("delete_layer", layer="gw-gto")
        calls = c.checked_com.call_args_list
        self.assertEqual([a.kwargs["source_layer"] for a in calls[1:6:2]], ["1--1-.gto", "1--1-.gpt", "gbs"])
        self.assertEqual(calls[6:], [call("delete_layer", layer=n) for n in reversed(seeded)])

    def test_smt_drawing_requires_both_processes_and_always_cleans_up(self):
        from xytd_cam.contracts import LayerMeta, MakeDwgContext, MakeDwgExportResult, MakeDwgResult

        outputs = ("edit-smt-silk", "edit-smt-paste")
        created, seeded = (*outputs, "edit-smt-frame"), ["gw-gtp", "gw-gto"]

        def export(request):
            self.assertTrue(request.cleanup_after_export)
            self.assertEqual((request.output_layers, request.created_layers), (outputs, created))
            path = self.write(Path(request.output_dir) / "E2E_2S_B1-贴片图.dxf", make_dxf(outputs))
            return MakeDwgExportResult(True, exported_file=str(path), cleaned=True, deleted_layers=created)

        vm = harness.VM(self.work)
        vm.shot, service = Mock(), Mock()
        vm.service = Mock(return_value=service)
        matrix = ["gko", *seeded]
        snapshot = {"layers": matrix, "hist": {n: {"gFEAT_HISTtotal": 1} for n in matrix}}
        service.load_context.return_value = MakeDwgContext(batch.TWO, "edit", tuple(map(LayerMeta, matrix)))
        service.run.return_value = MakeDwgResult(True, outputs[0], tuple(seeded), frame_applied=True,
                                                 created_layers=created, output_layers=outputs)
        service.export_dwg.side_effect = export
        for count in (None, 0, 1):
            snapshot["layers"] = matrix if count is not None else matrix[:-1]
            snapshot["hist"]["gw-gtp"]["gFEAT_HISTtotal"] = count
            vm.records.clear()
            vm.fixture = Mock(side_effect=[seeded, snapshot, matrix, None])
            with nullcontext() if count else self.assertRaisesRegex(AssertionError, "paste" if count == 0 else "矩阵"):
                batch.drawing(vm, True)
            self.assertEqual(vm.fixture.call_args, call("cleanup_smt", batch.TWO, "edit", layers=seeded))
        self.assertTrue(harness.report_ok(vm.records))
        self.assertEqual(service.run.call_args.args[0].selected_layers, tuple(seeded))
        service.export_dwg.assert_called_once()

    def test_single_dxf_and_missing_or_empty_exports(self):
        path = self.work / "单体图.dxf"
        with self.assertRaises(AssertionError):
            harness.validate_dxf(path)
        for data in (b"", b"ENTITIES\nLINE\n", make_dxf([]), make_dxf(["edit-dwg"]).split(b"ENTITIES")[0]):
            with self.subTest(data=data[:10]), self.assertRaises(AssertionError):
                harness.validate_dxf(self.write(path, data))
        self.assertIn("edit-dwg", harness.validate_dxf(self.write(path, make_dxf(["edit-dwg"]))))

    def test_logs_filter_by_start_time_and_name(self):
        for name, stamp in [("log-genflex.old", 1000), ("log-genflex", 3000),
                            ("log-genflex.1", 4000), ("unrelated", 5000)]:
            path = self.write("src/" + name, name.encode("ascii"))
            os.utime(path, (stamp, stamp))
        harness.collect_logs(self.work / "src", self.dest, 2000.0)
        self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()},
                         {"log-genflex": b"log-genflex", "log-genflex.1": b"log-genflex.1"})
        harness.collect_logs(self.work / "src", self.work / "latest", 6000.0)
        self.assertEqual([p.name for p in (self.work / "latest").iterdir()], ["log-genflex.1"])

    def test_finish_records_failed_assertion_and_preserves_existing_template(self):
        vm = harness.VM(self.work)
        vm.gateway = Mock()
        vm.golden = {"orig": {"profile": [0, 0, 10, 12]}}
        vm.opened.extend(["mb", batch.TWO])
        vm.created_jobs.append(batch.TWO)
        vm.fixture = Mock(return_value=[])
        self.write("01_origin_dirty.png", b"sample")
        export = self.write("exports/makedwg/test.dxf", make_dxf(["edit-dwg"]))
        self.assertFalse(vm.attempt("原稿", vm.check, False, "断框应拦截", {"job": batch.TWO}))
        self.assertTrue(vm.attempt("独立环节", vm.check, True, "正常"))
        with patch.object(harness, "collect_logs") as logs:
            self.assertFalse(vm.finish())
        logs.assert_called_once()
        self.assertEqual(vm.fixture.call_args_list, [
            call("close", batch.TWO), call("close", "mb"), call("delete", batch.TWO), call("jobs")])
        self.assertEqual(json.loads((self.work / "golden.json").read_text("utf8")), vm.golden)
        report = json.loads((self.work / "report.json").read_text("utf8"))
        self.assertFalse(report["ok"])
        self.assertEqual(report["screenshots"], ["01_origin_dirty.png"])
        self.assertEqual([Path(p) for p in report["exports"]], [export.relative_to(self.work)])
        failure = report["assertions"][0]
        self.assertFalse(failure["assertions"][0]["ok"])
        self.assertIn("断框应拦截", failure["error"])
        self.assertIn("AssertionError", failure["traceback"])
        self.assertGreaterEqual(failure["seconds"], 0)

    def test_cleanup_error_cannot_skip_following_jobs_or_hide_log_failure(self):
        vm = harness.VM(self.work)
        vm.gateway = Mock()
        vm.created_jobs.extend([batch.TWO, batch.FOUR])
        vm.fixture = Mock(side_effect=[RuntimeError("删除失败"), None, []])
        with patch.object(harness, "collect_logs", side_effect=OSError("日志锁定")):
            self.assertFalse(vm.finish())
        self.assertEqual(vm.fixture.call_args_list, [
            call("delete", batch.FOUR), call("delete", batch.TWO), call("jobs")])
        report = json.loads((self.work / "report.json").read_text("utf8"))
        self.assertFalse(report["ok"])
        self.assertEqual([r["error"] for r in report["assertions"] if not r["ok"]], ["删除失败", "日志锁定"])


def template_text(inset, width=250, height=350):
    points = [(2.5, inset), (15.5, inset), (width - 2.5, inset),
              (2.5, height - inset), (width - 2.5, height - inset)]
    rows = [f"#P {x} {y} r2000 P 0" for x, y in points]
    if inset == 2.5:
        holes = [(2.7457, 82.2878), (2.7457, height - 152.7122),
                 (width - 3.0669, 87.2878), (width - 3.0669, height - 147.7122)]
    else:
        holes = [(x, base + 3 * i) for x in (5.75, 7.25, width - 5.75, width - 7.25)
                 for base in (52.4619, height - 124.9851) for i in range(4)]
    return "\n".join(rows + [f"#P {x} {y} r500 P 0" for x, y in holes])


class OriginSnapshotTests(unittest.TestCase):
    @staticmethod
    def client(profile):
        c = Mock()
        c.list_layers.return_value = [SimpleNamespace(name="gko", context="board", layer_type="rout")]
        # 右侧半圆弧的净极值为 35 mm，带线宽的 LIMITS 比净外框各侧多 0.5 mm。
        c.do_info_text.return_value = "\n".join([
            "### Layer - gko features data ###", "#L 10 5 30 5 r1000 P 0",
            "#A 30 5 30 15 30 10 r1000 P 0 N", "#L 30 15 10 15 r1000 P 0", "#L 10 15 10 5 r1000 P 0",
        ])

        def info(query, units):
            field = query.split()[-1]
            if field == "FEAT_HIST":
                return {"gFEAT_HISTtotal": "4"}
            values = {"PROF_LIMITS": profile, "LIMITS": [9.5, 4.5, 35.5, 15.5]}[field]
            return {"g" + field + k: v for k, v in zip(("xmin", "ymin", "xmax", "ymax"), values)}

        c.do_info.side_effect = info
        return c

    def test_orig_without_profile_measures_net_outline_including_arc_extreme(self):
        for profile in ([0, 0, 0, 0], [4, 1, 2, 3], [0, 3, 2, 3], [0, 0, float("inf"), 2],
                        [0, float("nan"), 3, 5]):
            with self.subTest(profile=profile):
                data = harness.snapshot(self.client(profile), batch.TWO, "orig")
                self.assertIsNone(data["profile"])
                self.assertEqual(data["size"], [25, 10])
                self.assertEqual(data["gko"], [9.5, 4.5, 35.5, 15.5])

    def test_valid_orig_keeps_profile_and_edit_still_requires_one(self):
        profile = [1, 2, 51, 32]
        data = harness.snapshot(self.client(profile), batch.TWO, "orig")
        self.assertEqual(data["profile"], profile)
        self.assertEqual(data["size"], [50, 30])
        with self.assertRaises(AssertionError):
            harness.snapshot(self.client([0, 0, 0, 0]), batch.TWO, "edit")

    def test_dirty_origin_builds_distinct_rectangle_without_initial_profile(self):
        c = Mock()
        c.list_steps.return_value = ["orig"]
        c.isolated_layer_scope.side_effect = lambda *args, **kwargs: nullcontext()
        c.checked_com.return_value = "4"
        data = dict(profile=None, size=[120, 60], layers=["gko"], hist={"gko": {"gFEAT_HISTtotal": "4"}})
        with patch.dict("sys.modules", vm_e2e_batch1=batch), patch.object(batch, "_frame_profile") as create, \
                patch.object(harness, "snapshot", return_value=data), patch.object(harness, "outline", return_value={}), \
                patch.object(harness, "bounds", return_value=[0, 0, 123, 63]):
            result = harness.dirty_origin(c, batch.TWO, "orig")
        create.assert_called_once_with(c, batch.TWO, [0, 0, 123, 63])
        self.assertEqual(result["profile"], [0, 0, 123, 63])

    def test_origin_does_not_accept_net_size_without_rebuilt_profile(self):
        vm = harness.VM(Path("."))
        vm.shot = Mock()
        golden = dict(board=["gtl"], layers=["gtl", "gko"], profile=None, size=[100, 50], gko=[0, 0, 100, 50])
        dirty = dict(box=[17.35, -9.42, 117.35, 40.58], symbols=["r5"], issues=[], profile=[0, 0, 103, 53])
        broken = dict(dirty, issues=["未闭合"])
        clean = dict(symbols=["r1"], issues=[], origin=[0, 0])
        vm.fixture = Mock(side_effect=[clean, golden, dirty, dict(broken=broken, line={}), broken, dirty, clean, golden])
        with patch.object(batch, "origin_action") as action, self.assertRaisesRegex(AssertionError, "Profile"):
            batch.origin(vm)
        self.assertNotIn(call(vm, "copy_edit"), action.call_args_list)

    def test_natural_then_seeded_defects_stop_at_preview_before_clean_run(self):
        vm = harness.VM(Path("."))
        vm.shot = Mock()
        raw = dict(issues=[["分叉", 2, 4]], digest="raw")
        golden = dict(board=["gko"], layers=["gko"], hist={"gko": {"gFEAT_HISTtotal": 4}},
                      profile=[0, 0, 100, 50], size=[100, 50], gko=[0, 0, 100, 50])
        dirty = dict(box=[17.35, -9.42, 117.35, 40.58], symbols=["r5"], issues=[], profile=[0, 0, 103, 53])
        broken = dict(dirty, issues=["未闭合"])
        clean = dict(symbols=["r1"], issues=[], origin=[0, 0])
        previews = [Mock() for _ in range(5)]
        for service, issues in zip(previews, [("分叉",), ("未闭合",), (), (), ()]):
            service.load_context.return_value = SimpleNamespace(ready=True, step="orig", error_message="", target="edit")
            service.preview.return_value = SimpleNamespace(ok=True, token="proof", issues=issues, completed=(), message="")
            service.run.return_value = SimpleNamespace(ok=True, message="完成",
                                                        completed=("tidy_outline", "zero_point", "build_profile"))
        vm.service = Mock(side_effect=previews)
        replies = iter([raw, golden, golden, dirty, dict(broken=broken, line={}), broken, dirty, clean, golden, golden])

        def fixture(op, job, step, **kwargs):
            if op == "seed_clean_orig":
                previews[0].load_context.assert_called_once()
                previews[0].preview.assert_called_once()
                previews[0].run.assert_not_called()
                self.assertEqual(kwargs, {"original_digest": "raw"})
            elif op == "snapshot":
                vm.bind_editor.assert_called_once_with(batch.TWO, "orig")
            return next(replies)

        vm.fixture = Mock(side_effect=fixture)
        vm.bind_editor = Mock()
        vm.connect = Mock()
        vm.prepare = Mock()
        with patch.dict(os.environ, XYTD_SAMPLES_DIR="samples"), patch.object(batch, "line_check") as line, \
                patch.object(batch, "drawing") as drawing, patch.object(batch, "align"), \
                patch.object(batch, "negative_border"), patch.object(batch, "border"):
            batch.run_batch(vm)
        line.assert_called_once_with(vm)
        self.assertEqual(drawing.call_args_list, [call(vm, False), call(vm, True)])
        self.assertEqual([item.args[0] for item in vm.fixture.call_args_list],
                         ["outline", "seed_clean_orig", "snapshot", "dirty", "break", "outline", "repair",
                          "outline", "snapshot", "snapshot"])
        self.assertEqual([s.run.call_count for s in previews], [0, 0, 1, 1, 1])
        self.assertEqual(vm.golden["natural_orig"], raw)
        self.assertEqual(vm.golden["orig"], vm.golden["edit"])
        self.assertTrue(harness.report_ok(vm.records))

    def test_natural_preview_must_report_issues_without_completed_stages(self):
        for issues, done in [((), ()), (("轮廓交叉",), ("tidy_outline",))]:
            vm = harness.VM(Path("."))
            vm.fixture = Mock(return_value=dict(issues=["轮廓交叉"], digest="raw"))
            vm.service = Mock()
            service = vm.service.return_value
            service.load_context.return_value = SimpleNamespace(ready=True, step="orig", error_message="")
            service.preview.return_value = SimpleNamespace(issues=issues, completed=done, message="异常")
            with self.assertRaisesRegex(AssertionError, "天然脏稿"):
                batch.origin(vm)
            service.run.assert_not_called()
            vm.fixture.assert_called_once_with("outline", batch.TWO, "orig")
            self.assertNotIn("edit", vm.golden)

    def test_clean_edit_seeds_unopened_orig(self):
        c = self.client([10, 5, 35, 15])
        cleaned = c.do_info_text.return_value
        raw = cleaned.rsplit("\n", 1)[0]
        c.do_info_text.return_value = raw
        digest = harness.outline(c, f"{batch.TWO}/orig")["digest"]
        c.get_active_context.return_value = (batch.TWO, "orig")
        c.list_steps.side_effect = [("orig", "edit"), ("edit",), ("orig", "edit")]
        c.do_info_text.side_effect = [raw, cleaned, cleaned]
        state = {"page": True}
        result = harness.seed_clean_orig(c, batch.TWO, state, digest)
        self.assertEqual(result["size"], [25, 10])
        self.assertFalse(state["page"])
        self.assertEqual(c.checked_com.call_args_list, [
            call("editor_page_close"), call("delete_entity", job=batch.TWO, type="step", name="orig"),
            call("copy_entity", type="step", source_job=batch.TWO, source_name="edit",
                 dest_database="", dest_job=batch.TWO, dest_name="orig")])
        c.aux.assert_not_called()
        self.assertIn("/orig/gko", c.do_info.call_args.args[0])

    def test_crossed_edit_seeds_orig_from_t_profile_and_reads_back_clean_statistics(self):
        c = self.client([-8, -55, 16, 0])
        points = [(0, -55), (8, -55), (8, -8), (16, -8), (16, 0), (-8, 0), (-8, -8), (0, -8), (0, -55)]

        def contour(layer, dy=0):
            lines = [f"#L {x} {y+dy} {r} {t+dy} r1 P 0" for (x, y), (r, t) in zip(points, points[1:])]
            return "\n".join([f"### Layer - {layer} features data ###", *lines])

        raw = contour("gko") + "\n#L -10 -20 20 -20 r1 P 0"
        c.do_info_text.return_value = raw
        original = harness.outline(c, f"{batch.TWO}/orig")
        self.assertTrue(original["issues"])
        tmp = "e2e_b1_prof"
        step = "e2e_orig_tmp"
        c.list_steps.return_value = ("orig", "edit", step)
        with self.assertRaisesRegex(AssertionError, "临时 Step 冲突"):
            harness.seed_clean_orig(c, batch.TWO, {"page": True}, original["digest"])
        c.checked_com.assert_not_called()
        c.do_info_text.reset_mock()
        c.do_info_text.side_effect = [raw, raw, contour(tmp), contour("gko"), contour("gko"), contour("gko", 55)]
        c.get_active_context.side_effect = [(batch.TWO, "orig"), (batch.TWO, step)]
        steps = ("orig", "edit")
        c.list_steps.side_effect = [steps, (*steps, step), ("edit", step), (*steps, step), steps]
        c.checked_com.return_value = "9"
        c.aux.return_value = ("0", "")
        c.metric_units.return_value = nullcontext()
        limits = [-8.0005, -55.0005, 16.0005, 0.0005]
        info = c.do_info.side_effect

        def read(query, units):
            if query.endswith("FEAT_HIST"):
                return {"gFEAT_HISTtotal": "9" if "/edit/" in query else "8"}
            if query.endswith(" LIMITS") and "/orig/" in query:
                return dict(zip(("gLIMITSxmin", "gLIMITSymin", "gLIMITSxmax", "gLIMITSymax"), limits))
            return info(query, units)

        c.do_info.side_effect = read
        state = {"page": True}
        golden = harness.seed_clean_orig(c, batch.TWO, state, original["digest"])
        self.assertFalse(state["page"])
        c.metric_units.assert_called_once_with()
        self.assertEqual(c.checked_com.call_args_list, [
            call("editor_page_close"),
            call("copy_entity", type="step", source_job=batch.TWO, source_name="edit",
                 dest_database="", dest_job=batch.TWO, dest_name=step),
            call("open_entity", job=batch.TWO, type="step", name=step, iconic="no"),
            call("profile_to_rout", layer=tmp, width=1),
            call("copy_layer", source_job=batch.TWO, source_step=step, source_layer=tmp,
                 dest="layer_name", dest_layer="gko", mode="replace", invert="no"),
            call("delete_layer", layer=tmp), call("editor_page_close"),
            call("delete_entity", job=batch.TWO, type="step", name="orig"),
            call("copy_entity", type="step", source_job=batch.TWO, source_name=step,
                 dest_database="", dest_job=batch.TWO, dest_name="orig"),
            call("delete_entity", job=batch.TWO, type="step", name=step)])
        self.assertIn(f"/{step}/{tmp}", c.do_info_text.call_args_list[2].args[0])
        self.assertIn(f"/{step}/gko", c.do_info_text.call_args_list[3].args[0])
        self.assertEqual(golden["hist"], {"gko": {"gFEAT_HISTtotal": "8"}})
        self.assertEqual(golden["gko"], limits)
        clean = harness.outline(c, f"{batch.TWO}/orig")
        x, y, r, t = clean["net_box"]
        self.assertLess(x, 0)
        self.assertEqual(list(clean["origin"]), [0, 0])
        self.assertEqual([r - x, t - y], golden["size"])

    def test_profile_export_rejects_conflict_and_cleans_up_invalid_contours(self):
        tmp = "e2e_b1_prof"
        c = self.client([10, 5, 35, 15])
        c.metric_units.side_effect = nullcontext
        c.list_layers.return_value.append(SimpleNamespace(name=tmp))
        with self.assertRaisesRegex(AssertionError, "临时层冲突"):
            harness._rebuild_orig_gko(c, batch.TWO, "e2e_orig_tmp", [10, 5, 35, 15], tmp)
        c.checked_com.assert_not_called()
        c.list_layers.return_value.pop()
        text = c.do_info_text.return_value.replace("gko", tmp)
        for rows in (text, text.rsplit("\n", 1)[0]):
            c.do_info_text.return_value = rows
            c.checked_com.reset_mock()
            with self.assertRaises(AssertionError):
                harness._rebuild_orig_gko(c, batch.TWO, "e2e_orig_tmp", [10, 5, 36, 15], tmp)
            self.assertEqual(c.checked_com.call_args_list, [
                call("profile_to_rout", layer=tmp, width=1), call("delete_layer", layer=tmp)])

    def test_bad_edit_or_changed_orig_preserves_original_step(self):
        for profile, changed in [([0, 0, 0, 0], False), ([10, 5, 10, 15], False), ([10, 5, 35, 15], True)]:
            c = self.client(profile)
            clean = c.do_info_text.return_value
            raw = clean.rsplit("\n", 1)[0]
            c.do_info_text.return_value = raw
            digest = harness.outline(c, f"{batch.TWO}/orig")["digest"]
            c.list_steps.return_value = ("orig", "edit")
            c.do_info_text.side_effect = [raw, clean]
            state = {"page": True}
            with self.assertRaisesRegex(AssertionError, "已变化" if changed else "PROF_LIMITS"):
                harness.seed_clean_orig(c, batch.TWO, state, "stale" if changed else digest)
            c.checked_com.assert_not_called()
            self.assertTrue(state["page"])


class TemplateAndBorderTests(unittest.TestCase):
    def test_template_without_profile_or_mk_uses_target_five_points(self):
        for job, step, template, inset, count in [
            (batch.TWO, "pnl_align", "mb", 2.5, 4), (batch.FOUR, "pnl_align4", "mb+4", 3.5, 32),
        ]:
            c = Mock()
            c.metric_units.return_value = nullcontext()
            c.get_active_context.return_value = (job, step)
            c.list_layers.return_value = [SimpleNamespace(name="t", context="board")]
            c.do_info.return_value = dict(gPROF_LIMITSxmin=0, gPROF_LIMITSymin=0,
                                          gPROF_LIMITSxmax=250, gPROF_LIMITSymax=350)
            with patch.object(batch, "_frame_import") as copy, patch.object(batch, "_frame_profile") as write:
                def read_target(query, units):
                    copy.assert_called_once_with(c, job, step, template)
                    self.assertEqual((query, units), (f"-t layer -e {job}/{step}/t -d FEATURES", "mm"))
                    return template_text(inset)

                c.do_info_text.side_effect = read_target
                base = batch.align_fixture(c, job, step, template)
                write.assert_called_once_with(c, job, [0, 0, 250, 350])
            for query in c.do_info.call_args_list:
                self.assertEqual(query.args[0], f"-t step -e {job}/{step} -d PROF_LIMITS")
            self.assertEqual(base["profile"], [0, 0, 250, 350])
            self.assertEqual(base["frames"] or base["reference_layers"], ["t"])
            self.assertEqual(len(base["holes"]), count)
            self.assertEqual(sum(hole[2] for hole in base["holes"]), count // 2)

    def test_missing_conflicting_and_too_small_references_fail(self):
        c = Mock()
        c.list_layers.return_value = [SimpleNamespace(name=n) for n in ("t", "b")]
        for a, b in [("", ""), (template_text(2.5), template_text(2.5, 251)),
                     (template_text(2.5, 99), template_text(2.5, 99))]:
            c.do_info_text.side_effect = [a, b]
            with self.assertRaises(AssertionError):
                batch._template_geometry(c, batch.TWO, "pnl_align")

    def test_sr_envelope_margin_and_fallback(self):
        profile = [0, 0, 100, 80]
        sr = dict(gSRxmin=["12", "60"], gSRymin=[14, 10], gSRxmax=[40, 90], gSRymax=[70, 67])
        self.assertEqual(harness.border_boxes(profile, sr),
                         [(0, 0, 100, 9.8), (0, 70.2, 100, 80), (0, 0, 11.8, 80), (90.2, 0, 100, 80)])
        self.assertEqual(harness.border_boxes(profile, {}),
                         [(0, 0, 100, 8), (0, 72, 100, 80), (0, 0, 8, 80), (92, 0, 100, 80)])
        with self.assertRaises(AssertionError):
            harness.border_boxes(profile, {**sr, "gSRxmax": [90]})

    def test_strip_only_selected_positive_copper_and_allow_zero(self):
        c = Mock()
        c.isolated_layer_scope.side_effect = lambda *a, **kw: nullcontext()
        counts = iter(["0", "1"])
        c.checked_com.side_effect = lambda cmd, **kw: next(counts) if cmd == "get_select_count" else ""
        before = dict(profile=[0, 0, 100, 80], sr={"gSRstep": ["edit"]},
                      features={"gtl": {}, "gbl": {"copper": 1}, "t": {"#T": 1}})
        after = deepcopy(before)
        after["features"]["gbl"] = {}
        with patch.object(harness, "snapshot", side_effect=[before, after]), \
                patch.object(harness, "features", return_value=["#S P 0", "#SE"]) as selected:
            result = harness.strip_border(c, batch.TWO, "set_fb", ["gtl", "gbl"])
        self.assertEqual(result["stripped"], {"gtl": 0, "gbl": 1})
        selected.assert_called_once_with(c, f"{batch.TWO}/set_fb/gbl", True)
        self.assertEqual(c.checked_com.call_args_list.count(call("sel_delete")), 1)
        boxes = [v.kwargs for v in c.checked_com.call_args_list if v.args[0] == "filter_area_end"]
        self.assertEqual(len(boxes), 8)
        self.assertTrue(all(b["inside_area"] == "yes" and b["intersect_area"] == "yes" for b in boxes))
        filters = [v.kwargs for v in c.checked_com.call_args_list if v.args[0] == "filter_set"]
        self.assertEqual(len(filters), 2)
        self.assertTrue(all(f["feat_types"] == "surface" and f["polarity"] == "positive" for f in filters))

    def test_pnl_requires_copper_and_rejects_mixed_or_negative_selections(self):
        before = dict(profile=[0, 0, 100, 80], sr={"gSRstep": ["set"]}, features={"gtl": {"copper": 1}})
        for extra in ("", "#P 2 2 r100 P 0", "#L 0 0 1 1 r5 P 0", "#T 2 3 text", "#S N 0"):
            c = Mock()
            c.isolated_layer_scope.return_value = nullcontext()
            c.checked_com.return_value = "1" if extra else "0"
            rows = ["#S P 0", "#SE", extra] if extra else []
            with self.subTest(extra=extra), patch.object(harness, "snapshot", return_value=deepcopy(before)), \
                    patch.object(harness, "features", return_value=rows), self.assertRaises(AssertionError):
                harness.strip_border(c, batch.TWO, "pnl_fb_solid", ["gtl"])
            self.assertNotIn(call("sel_delete"), c.checked_com.call_args_list)

    def test_continuous_surface_spanning_all_borders_is_removed_once(self):
        c = Mock()
        c.isolated_layer_scope.return_value = nullcontext()
        c.checked_com.return_value = "1"
        before = dict(profile=[0, 0, 100, 80], sr={"gSRstep": ["set"]}, features={"gtl": {"copper": 1}})
        after = deepcopy(before)
        after["features"]["gtl"] = {}
        rows = ["#S P 0", "#OB 1 1 I", "#OS 99 1", "#OS 99 79", "#OS 1 79", "#OE",
                "#OB 7 7 H", "#OS 7 73", "#OS 93 73", "#OS 93 7", "#OE", "#SE"]
        with patch.object(harness, "snapshot", side_effect=[before, after]), \
                patch.object(harness, "features", return_value=rows):
            result = harness.strip_border(c, batch.TWO, "pnl_fb_solid", ["gtl"])
        self.assertEqual(result["stripped"], {"gtl": 1})
        self.assertEqual(c.checked_com.call_args_list.count(call("sel_delete")), 1)


class BatchChecksTests(unittest.TestCase):
    def test_polygon_counts_use_consecutive_long_diagonal_edges_without_joining_contours(self):
        rows = ["#S P 0", "#OB 0 0 I", "#OS 2 2", "#OS 4 0", "#OS 1 0", "#OE",
                "#OB 2 1 H", "#OS 1 2", "#OS 0 1", "#OE", "#SE",
                "#S N 0", "#OB 0 0 I", "#OS 0.3 0.3", "#OS 1.3 1.32", "#OS 2.3 2.325", "#OE", "#SE"]
        stats = harness.feature_stats(rows)
        self.assertEqual((stats["poly_45"], stats["poly_135"]), (3, 2))
        self.assertEqual((stats["#S"], stats["copper"]), (2, 1))
        self.assertNotIn("#L", stats)

    def test_vent_polygons_require_correct_angle_and_an_increase_in_surface_count(self):
        vm = harness.VM(Path("."))
        empty = harness.feature_stats([])
        prior = harness.feature_stats(["#S P 0", "#OB 0 0 I", "#OS 1 0", "#OS 1 1", "#OE", "#SE"])
        for angle, other, y in (("45", "135", -2), ("135", "45", 2)):
            rows = ["#S P 0", "#OB 0 0 I", f"#OS 2 {y}", "#OS 2 0", "#OE", "#SE"]
            new = harness.feature_stats(rows)
            with self.subTest(angle=angle):
                batch.check_copper(vm, "gtl", "vent:" + angle, empty, new)
                with self.assertRaises(AssertionError):
                    batch.check_copper(vm, "gtl", "vent:" + other, empty, new)
                with self.assertRaises(AssertionError):
                    batch.check_copper(vm, "gtl", "vent:" + angle, prior, new)
                line = harness.feature_stats([f"#L 0 0 2 {y} r200 P 0"])
                batch.check_copper(vm, "gtl", "vent:" + angle, empty, line)

    def test_mesh_accepts_polygon_and_line_directions_but_still_requires_both(self):
        vm = harness.VM(Path("."))
        old = harness.feature_stats([])
        rising = ["#S P 0", "#OB 0 0 I", "#OS 2 2", "#OS 2 0", "#OE", "#SE"]
        falling = ["#S P 0", "#OB 2 0 I", "#OS 0 2", "#OS 0 0", "#OE", "#SE"]
        for extra in (falling, ["#L 0 2 2 0 r200 P 0"]):
            batch.check_copper(vm, "gtl", "mesh", old, harness.feature_stats(rising + extra))
        with self.assertRaises(AssertionError):
            batch.check_copper(vm, "gtl", "mesh", old, harness.feature_stats(rising))

    def test_negative_preview_stops_even_when_tidy_is_available(self):
        vm = harness.VM(Path("."))
        service = Mock()
        vm.service = Mock(return_value=service)
        service.load_context.return_value = SimpleNamespace(ready=True, step="orig", error_message="")
        preview = SimpleNamespace(ok=True, issues=("未闭合",), completed=(), message="暂停归零")
        service.preview.return_value = preview
        batch.origin_action(vm, "prepare_origin", negative=True)
        service.run.assert_not_called()
        preview.issues = ()
        preview.ok = False
        with self.assertRaises(AssertionError):
            batch.origin_action(vm, "prepare_origin", negative=True)
        service.run.assert_not_called()

    def test_confirmed_plus_deletion_uses_fresh_token(self):
        vm = harness.VM(Path("."))
        vm.service = Mock()
        service = vm.service.return_value
        service.load_context.return_value = SimpleNamespace(ready=True, step="orig", error_message="")
        service.preview.return_value = SimpleNamespace(ok=True, token="proof", issues=(), message="")
        service.run.return_value = SimpleNamespace(ok=True, message="完成")
        batch.origin_action(vm, "delete_plus_layers")
        self.assertFalse(service.preview.call_args.args[0].confirmed)
        request = service.run.call_args.args[0]
        self.assertEqual((request.confirmed, request.token, request.layers), (True, "proof", batch.PLUS))

    @patch.object(harness.time, "sleep")
    @patch.object(harness, "_nudge_editor_home")
    @patch("xytd_cam.core.genesis_session.resolve_context")
    def test_gateway_binding_reuses_opens_or_promotes_without_closing(self, resolve, home, sleep):
        root = Path(__file__).resolve().parents[1] / f"tmp-bind-{uuid4().hex}"
        root.mkdir()
        self.addCleanup(shutil.rmtree, root, True)
        vm = harness.VM(root)
        vm.gateway = Mock()
        vm.fixture = Mock()
        vm.instance = SimpleNamespace(session="42@vm")
        reply = SimpleNamespace(returncode=0, stdout="0\n", stderr="")
        vm.gateway._run.return_value = reply
        resolve.return_value.group_for.side_effect = ["0", "", "0", "", "", "", "", "17", ""]
        vm.bind_editor(batch.TWO, "orig")
        vm.gateway._run.assert_not_called()
        vm.bind_editor(batch.TWO, "orig")
        vm.gateway._run.assert_called_once_with(
            "42@vm", f"COM open_entity,job={batch.TWO},type=step,name=orig,iconic=no", timeout=20)
        home.assert_not_called()
        vm.pages.append((batch.TWO, "edit"))
        vm.bind_editor(batch.TWO, "edit")
        home.assert_called_once_with(vm.instance)
        self.assertEqual(sleep.call_args_list, [call(1), call(1), call(1), call(0.8), call(0.8)])
        self.assertEqual(vm.pages, [(batch.TWO, "orig"), (batch.TWO, "edit")])
        self.assertEqual(resolve.call_args_list, [call(vm.gateway, root / "rpc", allow_display=False)] * 8)
        vm.fixture.assert_not_called()
        reply.returncode = 17
        with self.assertRaisesRegex(AssertionError, "编辑组绑定失败"):
            vm.bind_editor(batch.TWO, "edit")

    def test_home_requires_guest_session_and_confirmed_editor_focus(self):
        instance = SimpleNamespace(windows_session=2)
        with patch.object(harness, "HERE", harness.PAYLOAD), patch.dict(os.environ, USERNAME="S01Lab"), \
                patch("xytd_cam.core.genesis_session.editor_windows") as windows, patch("ctypes.WinDLL") as dll:
            with self.assertRaisesRegex(AssertionError, "Session 1"):
                harness._nudge_editor_home(instance)
            windows.assert_not_called()
            instance.windows_session = 1
            windows.return_value = SimpleNamespace(editors={11, 22, 33}, iconic={33})
            user = dll.return_value
            user.GetForegroundWindow.side_effect = [33, 33, 11, 11]
            with self.assertRaisesRegex(AssertionError, "前台"):
                harness._nudge_editor_home(instance)
            user.keybd_event.assert_not_called()
            harness._nudge_editor_home(instance)
            self.assertEqual(user.SetForegroundWindow.call_args_list, [call(22), call(11)])
            self.assertEqual(user.keybd_event.call_args_list, [call(36, 71, 1, 0), call(36, 71, 3, 0)])

    def test_partial_geometry_and_mesh_do_not_pass_as_complete(self):
        vm = harness.VM(Path("."))
        old = harness.feature_stats([])
        rising = "#L 0 0 10 10 r200 P 0"
        falling = "#L 0 10 10 0 r200 P 0"
        mesh = harness.feature_stats([rising, falling])
        batch.check_copper(vm, "gtl", "mesh", old, mesh)
        with self.assertRaises(AssertionError):
            batch.check_copper(vm, "gtl", "mesh", old, harness.feature_stats([rising]))
        with self.assertRaises(AssertionError):
            batch.check_copper(vm, "gbl", "vent:45", old, harness.feature_stats([rising]))
        with self.assertRaises(AssertionError):
            batch.check_copper(vm, "gtl", "solid", old, harness.feature_stats(["#S N 0"]))

    def test_step_histograms_match_each_layer_and_profile_exactly(self):
        baseline = {"layers": ["gtl", "gbl"], "profile": [0, 0, 100, 50],
                    "hist": {"gtl": {"total": 2}, "gbl": {"total": 3}}}
        harness.compare_steps(baseline, deepcopy(baseline))
        for field, value in (("layers", ["gtl"]), ("profile", [0, 0, 100.001, 50]),
                             ("hist", {"gtl": {"total": 3}, "gbl": {"total": 2}})):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                harness.compare_steps(baseline, {**baseline, field: value})

    def test_geometry_tolerances_are_strict_and_shapes_match(self):
        harness.near([[0, 0], [2, 3]], [[0.0199, 0], [2, 3]])
        for actual in ([[0.02, 0]], [[-0.02, 0]], [[0, 0, 0]], [], [[float("nan"), 0]]):
            with self.subTest(actual=actual), self.assertRaises(AssertionError):
                harness.near(actual, [[0, 0]])

    def test_hole_group_can_translate_but_cannot_stretch(self):
        before = harness.relative_distances([[0, 0], [3, 0], [0, 4]])
        self.assertEqual(sorted(before), [3, 4, 5])
        after = harness.relative_distances([[10, -2], [13, -2], [10, 2]])
        harness.near(after, before, 0.001)
        with self.assertRaises(AssertionError):
            harness.near(harness.relative_distances([[10, -2], [13.002, -2], [10, 2]]), before, 0.001)

    def test_frame_requires_static_spares_updated_spec_and_preserved_hole_spacing(self):
        vm = Mock()
        vm.check.side_effect = lambda ok, label, *detail: self.assertTrue(ok, (label, detail))
        base = dict(profile=[0, 0, 250, 350], reference_layers=["t"], frames=["mk"], specs=[("t", 250, 350, 4)],
                    bottom=[("t", 20, -5)], spare=[("b", "P", 20, -26)], units="inch",
                    holes=[("drl", True, False, 244, 140), ("drl", True, False, 244, 144)])
        target = [0, 0, 260, 350]
        after = dict(base, profile=target, specs=[("t", 260, 350, 4)],
                     holes=[("drl", True, False, 254, 140), ("drl", True, False, 254, 144)])
        batch._check_frame(vm, base, after, target, 4)
        for change in (dict(bottom=[("t", 20, -4.998)]), dict(spare=[("b", "P", 20, -26.002)]),
                       dict(units="mm"), dict(specs=base["specs"]), dict(frames=[]),
                       dict(holes=[("drl", True, False, 254, 139.9992),
                                   ("drl", True, False, 254, 144.0008)])):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                batch._check_frame(vm, base, {**after, **change}, target, 4)

    def test_report_cannot_hide_previous_failure(self):
        self.assertTrue(harness.report_ok([{"ok": True}, {"ok": True}]))
        self.assertFalse(harness.report_ok([]))
        self.assertFalse(harness.report_ok([{"ok": True}, {"ok": False, "error": "断框未拦截"}, {"ok": True}]))
