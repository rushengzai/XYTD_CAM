"""Machine runtime cases."""

from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from scripts import check_drl_deployment as deployment


_MACHINE = """\
reg {
    angle = 90
    mirror = yes
    xoff = -0.5
    yoff = 0
    xorigin = 0
    yorigin = 0
    xscale = 1.00001
    yscale = 1
    xscale_o = 0
    yscale_o = 0
}
format {
    format = excellon2
    zeroes = leading
    units = mm
    tool_units = mm
    nf1 = 3
    nf2 = 3
    decimal = yes
    modal_coords = no
    incremental = no
    repetitions = sr
    single_sr = no
    sr_start_code = 25
    sr_zero_set = no
}
optimize {
    optimize = yes
    break_sr = yes
    xspeed = 120
    yspeed = 140
    iterations = 4
    reduction_percent = 3
    diag_mode = direct
}
hook_units = mm
no_touch_cpr = no
nibble {
    custom = no
}
slot {
    custom = no
    overlap = 6
    total_overlap = 9
}
tools_assign {
    mode = increasing_size
    use_hole_tol = yes
    choice_method = default_fit
    tool_entry {
        tool = 7
        size = 44
    }
    tool_entry {
        tool = 8
        size = 44
    }
}
start_end {
    split {
        start = no
        end = no
    }
}
out_hook {
    exists = yes
    header = yes
    eof = yes
    tool_change = yes
    tool_finish = no
    full_sr_start = no
    full_sr_end = no
}
"""


class _MachineRuntimeCases:
    def test_generic_process_record_rejects_external_program_and_extra_special_hook(self):
        ref = self.generic_runtime(after=True)
        path = self.site / "logs/images.jsonl"
        original = path.read_bytes()
        events = [json.loads(line) for line in original.splitlines()]
        for image, message in (("D:/other/AutoCAM.LT/ncd_set_table.LT.exe", "LT 程序"),
                               ("C:/external/set_table.exe", "副本外"),
                               ("//share/helper.exe", "共享路径"), (str(self.python), "启动顺序"),
                               (str(self.site / deployment._HEAD), "启动顺序")):
            with self.subTest(image=image):
                self.write(path, original + b"\n" + json.dumps(dict(at=999, pid=777, image=image)).encode())
                self.update(self.site / "session.json", accounting=dict(
                    started=len(events) + 1, active=0, terminated_by_limit=0))
                issues = deployment.check_generic_runtime(self.site, ref, after=True).issues
                self.assertIn(message, str(issues))
        self.write(path, original)
        self.update(self.site / "session.json", launcher_pid=501)
        issues = deployment.check_generic_runtime(self.site, ref, after=True).issues
        self.assertIn("会话进程", str(issues))
        self.assertIn("作业启动数", str(issues))

    def test_generic_actual_export_and_cleanup_are_checked_even_if_runtime_invalid(self):
        ref = self.generic_runtime(after=False)
        gfx = self.site / "evidence/gfx.log"
        data = gfx.read_bytes()
        for old, new in ((b"GFX 4", b"GFX 3"), (b"default_excellon", b"lt_excellon"),
                         (self.site.as_posix().encode(), b"C:/other")):
            with self.subTest(old=old):
                self.write(gfx, data.replace(old, new, 1))
                issues = deployment.check_generic_runtime(self.site, ref, after=False).issues
                self.assertIn("GFX", str(issues))
        self.write(self.site / "logs/gnd.pid", b"999")
        self.write(self.site / "logs/gnd.log", b"License drlopti opened\n")
        self.write(self.site / "logs/runtime.json", {})
        self.write(self.site / "home/.genesis/login", b"stub")
        self.write(self.site / "share/.comms/marker", b"stub")
        self.update(self.site / "session.json", temporary_layer_absent=False, sessions=2)
        issues = deployment.check_generic_runtime(self.site, ref, after=False).issues
        for message in ("运行文件", "GND", "GFX", "drlopti", "登录文件残留", "通信目录非空",
                        "temporary_layer_absent", "会话未按"):
            self.assertIn(message, str(issues))

    def test_station_runtime_rejects_unregistered_compensation_input(self):
        ref = self.private_runtime()
        self.write(self.site / "captures/slot_reference.txt", b"unexpected")
        self.assertIn("副本清单", str(deployment.check_station_runtime(self.site, ref).issues))

    def test_private_runtime_binds_each_shell_and_import_list_to_its_launch(self):
        ref = self.private_runtime()

        def issues():
            return str(deployment.check_deployment(self.ref, self.site, runtime_reference=ref).issues)

        self.assertEqual(issues(), "[]")
        first, last = (self.site / f"captures/{n:03d}/modules.json" for n in (1, 6))
        self.update(first, pid=26)
        self.update(last, pid=21)
        self.assertIn("第 1 次", issues())
        self.update(last, pid=26)
        for pid in (101, 120, 125):
            with self.subTest(pid=pid):
                self.update(first, pid=pid)
                self.assertIn("第 1 次", issues())
        self.update(first, pid=21)
        self.update(self.site / "captures/002/call.json", parent_pid=11)
        self.assertIn("第 2 次", issues())

    def test_private_runtime_checks_start_order_clients_and_real_pid_reuse(self):
        ref = self.private_runtime()

        def issues():
            return str(deployment.check_deployment(self.ref, self.site, runtime_reference=ref).issues)

        log = self.site / "logs/images.jsonl"
        starts = [json.loads(line) for line in log.read_bytes().splitlines()]

        def save():
            self.write(log, b"\n".join(json.dumps(e).encode() for e in starts))

        # 已退出的 head 和后续 Python 使用同一 PID，不影响本轮 Python 的唯一性。
        starts[-4]["pid"] = starts[-2]["pid"]
        save()
        self.assertEqual(issues(), "[]")
        starts[-4], starts[-3] = starts[-3], starts[-4]
        save()
        self.assertIn("时间", issues())
        starts[-4], starts[-3] = starts[-3], starts[-4]
        starts[-1]["image"], starts[-4]["image"] = starts[-4]["image"], starts[-1]["image"]
        save()
        self.assertIn("启动顺序", issues())
        starts[-1]["image"], starts[-4]["image"] = starts[-4]["image"], starts[-1]["image"]
        save()
        session = self.site / "session.json"
        original = session.read_bytes()
        for changed in (dict(images={"4": "gfx.exe", "3": "get.exe"}), dict(launcher_pid=99),
                        dict(gfx_pid=99), dict(gnd_pid=99)):
            with self.subTest(changed=changed):
                self.update(session, **changed)
                self.assertIn("会话进程", issues())
                self.write(session, original)
        self.update(session, gfx_pid=3)
        self.assertIn("GFX 实际导出进程", issues())
        self.write(session, original)
        starts.pop()
        save()
        self.update(session, accounting=dict(started=len(starts), active=0, terminated_by_limit=0))
        self.assertIn("启动顺序", issues())

    def test_private_runtime_rejects_external_export_and_report_paths(self):
        ref = self.private_runtime()
        path = self.site / "evidence/export.json"
        original = path.read_bytes()
        for label in ("installed", "tools", "export", "summary", "table"):
            with self.subTest(label=label):
                commands = self.read(path)["commands"]
                row = next(c for c in commands if c["label"] == label)
                row["command"] = row["command"].replace(self.site.as_posix(), "C:/foreign")
                self.update(path, commands=commands)
                issues = deployment.check_deployment(self.ref, self.site, runtime_reference=ref).issues
                self.assertIn("路径", str(issues))
                self.write(path, original)
        station = self.site / "evidence/reports/station.log"
        self.write(station, station.read_bytes().replace(self.site.as_posix().encode("ascii"), b"C:/foreign"))
        self.assertIn("路径", str(deployment.check_station_runtime(self.site, ref).issues))

    def test_station_runtime_needs_no_lt_copy_but_requires_full_private_evidence(self):
        ref = self.private_runtime()
        (self.ref / "logs/inputs.json").unlink()
        with self.assertRaisesRegex(ValueError, "独立运行文件基准"):
            deployment.check_station_runtime(self.site, None)
        self.assertFalse(deployment.check_station_runtime(self.site, ref).issues)
        self.assertIn("运行文件", str(deployment.check_station_runtime(self.site, ref.with_name("missing.json")).issues))
        self.write(self.site / "captures/foreign.py", b"pass")
        self.update(self.site / "captures/005/modules.json", pid=101)
        self.update(self.site / "session.json", who_after_close=1, launcher_pid=99)
        self.write(self.site / "captures/003/exit_code", b"7")
        commands = self.read(self.site / "evidence/export.json")["commands"]
        self.update(self.site / "evidence/export.json", commands=[c for c in commands if c["label"] != "summary"])
        report = deployment.check_station_runtime(self.site, ref)
        for issue in ("副本清单", "第 5 次", "会话未按", "会话进程", "第 3 次", "路径"):
            self.assertIn(issue, str(report.issues))

    def test_private_runtime_requires_external_reference_and_each_python_import_list(self):
        ref = self.private_runtime()
        self.assertIn("capture.py", self.issues())
        self.assertFalse(deployment.check_deployment(self.ref, self.site, runtime_reference=ref).issues)
        local = self.site / "logs/reference.json"
        self.write(local, ref.read_bytes())
        self.assertIn("副本以外", str(deployment.check_deployment(self.ref, self.site, runtime_reference=local).issues))
        if os.name == "nt":
            alias = self.site.with_name("lt.") / "logs/reference.json"
            self.assertTrue(local.samefile(alias))
            checked = deployment.check_deployment(self.ref, self.site, preflight=True, runtime_reference=alias)
            self.assertIn("副本以外", str(checked.issues))
        self.update(self.site / "captures/005/modules.json", modules=["python/../foreign.py"])
        self.assertIn("第 5 次", str(deployment.check_deployment(self.ref, self.site, runtime_reference=ref).issues))

    def test_private_runtime_rejects_injected_files_search_path_and_untrusted_libraries(self):
        ref = self.private_runtime()

        def errors():
            return str(deployment.check_deployment(self.ref, self.site, runtime_reference=ref, preflight=True).issues)

        self.assertEqual(errors(), "[]")
        candidate = self.site / "captures/candidate.py"
        initial = candidate.read_bytes()
        self.replace_input(candidate, b"pass")
        self.assertIn("candidate.py", errors())
        self.replace_input(candidate, initial)
        self.write(self.site / "python/site.py", b"pass")
        self.assertIn("额外文件", errors())
        self.write(self.site / "python/python38._pth", b".\nimport site\n")
        self.assertIn("python38._pth", errors())
        self.write(self.site / "e105/nt/bin/win32gnu.dll", b"replaced")
        self.assertIn("win32gnu.dll", errors())
        self.update(ref, **{"../other": "0" * 64})
        self.assertIn("摘要或文件名", errors())

    def test_preflight_and_full_review_do_not_modify_or_execute_inputs(self):
        self.assertEqual(self.issues(preflight=True), "")
        self.assertIn("session.json", self.issues())
        self.runtime()
        before = {p: p.read_bytes() for p in self.site.rglob("*") if p.is_file()}
        self.assertEqual(self.issues(), "")
        self.assertEqual(before, {p: p.read_bytes() for p in self.site.rglob("*") if p.is_file()})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(deployment.main([str(self.ref), str(self.site)]), 0)
            self.write(self.site / "AutoCAM.LT/ncd_out_file.LT.exe", b"stub")
            self.assertEqual(deployment.main([str(self.ref), str(self.site), "--preflight"]), 1)

    def test_changed_dispatch_or_generic_branch_rejected_even_with_updated_manifest(self):
        hook = self.ncd / "set_table"
        original = hook.read_bytes()
        for old, new in ((b"candidate.py", b"foreign.py"), (b"exit $status", b"exit 0"),
                         (b"xytd_excellon_proto", b"lt_excellon"), (b"echo generic", b"echo changed"),
                         (b"-I -B -S", b"-I -B"), (b"echo generic", b"//server/tool.exe")):
            with self.subTest(new=new):
                self.replace_input(hook, original.replace(old, new))
                self.assertIn("set_table", self.issues(True))

    def test_missing_or_linked_dependency_and_changed_manifest(self):
        helper = self.site / "captures/candidate.py"
        original = helper.read_bytes()
        self.write(helper, b"# modified")
        self.assertIn("摘要", self.issues(True))
        self.write(helper, original)
        os.link(helper, self.site / "alias.py")
        self.assertIn("链接", self.issues(True))
        (self.site / deployment._SHELL).unlink()
        self.assertIn("csh.exe", self.issues(True))
        self.update(self.site / "logs/inputs.json", **{"//server/share/file": "untrusted"})
        self.assertIn("清单", self.issues(True))

    def test_external_program_literals_and_changed_capture_are_reported_without_import(self):
        candidate = self.site / "captures/candidate.py"
        guard = b"check(not (root/'AutoCAM.LT').exists() and valid)\n"
        self.replace_input(candidate, guard)
        self.assertEqual(self.issues(True), "")
        for literal in ("//unknown/helper.py", "C:/other/helper.py", "ncd_set_table.LT.exe", "AutoCAM.LT"):
            self.replace_input(candidate, guard + f"execute({literal!r})".encode())
            self.assertIn("candidate.py", self.issues(True))
        self.replace_input(self.site / "captures/capture.py", b"execute()")
        self.assertIn("capture.py", self.issues(True))

    def test_slot_compensation_input_requires_a_matching_independent_reference(self):
        trusted = self.site.parent.parent / "unmodified" / "evidence"
        slot = self.site / "captures/slot_reference.txt"
        self.write(trusted / "reports/tools-mm.txt", b"same source")
        self.write(slot, b"same source")
        self.assertIn("启动清单", self.issues(True))
        self.replace_input(slot, b"same source")
        self.assertIn("--slot-reference", self.issues(True))
        with self.assertRaises(ValueError):
            deployment.check_deployment(self.ref, self.site, preflight=True, slot_reference=slot.parent)
        args = [str(self.ref), str(self.site), "--preflight", "--slot-reference", str(trusted)]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(deployment.main(args), 0)
            self.replace_input(slot, b"different source")
            self.assertEqual(deployment.main(args), 1)
        self.replace_input(slot, b"same source")
        self.write(slot, b"changed after capture")
        self.assertIn("摘要", self.issues(True))

    def test_rejects_alias_sites_and_shared_root_before_reading(self):
        for candidate in (self.ref, self.ref / "captures", Path("//invalid.example/site/lt"),
                          self.site / ".." / "lt"):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                deployment.check_deployment(self.ref, candidate)

    def test_local_stale_machine_and_host_interpreter_are_reported(self):
        self.replace_input(self.ncd / "config/machines/basic_excellon", b"changed")
        for name in ("set_table", "out_file"):
            hook = self.ncd / name
            self.replace_input(hook, hook.read_bytes().replace(self.python.as_posix().encode(),
                                                               b"C:/unverified/python.exe"))
        issues = self.issues(True)
        self.assertIn("通用机台", issues)
        self.assertIn("副本外 python.exe", issues)

    def test_incomplete_process_inventory_and_external_paths(self):
        self.runtime()
        images = self.site / "logs/images.jsonl"
        extra = [dict(pid=11, image=i) for i in ("D:/unrelated/AutoCAM.LT/ncd_out_file.LT.exe",
                 "//server/tool.exe", "D:/other/e105/get/get.exe", "")]
        self.write(images, images.read_bytes() + b"\n" + b"\n".join(json.dumps(e).encode() for e in extra))
        issues = self.issues()
        for text in ("作业启动数", "LT 程序", "共享路径", "get.exe", "父 PID", "路径不完整"):
            self.assertIn(text, issues)

    def test_call_status_mismatch_and_matching_external_arguments_still_fail(self):
        self.runtime()
        self.write(self.site / "captures/001/program_exit_code", b"17")
        path = self.site / "evidence/run.json"
        calls = self.read(path)["calls"]
        calls[-1]["argv"] = ["//server/tmp/genflex1.123"]
        self.update(path, calls=calls)
        self.update(self.site / "captures/006/call.json", argv=calls[-1]["argv"])
        issues = self.issues()
        self.assertIn("program_exit_code", issues)
        self.assertIn("本轮临时文件", issues)

    def test_reports_first_failure_and_cleanup_issues_despite_missing_run(self):
        self.runtime()
        (self.site / "evidence/run.json").unlink()
        path = self.site / "evidence/export.json"
        commands = self.read(path)["commands"]
        commands[4]["status"] = "402003"
        commands[-1]["status"] = "1"
        self.update(path, commands=commands, ok=False)
        self.update(self.site / "session.json", temporary_layer_absent=False, who_after_close=1)
        self.write(self.site / "home/.genesis/login", b"stub")
        self.write(self.site / "share/.comms/marker", b"stub")
        self.write(self.site / "logs/gnd.log", b"License drlopti opened\n")
        issues = self.issues()
        for text in ("402003", "generate", "收尾", "temporary_layer_absent", "会话未按", "登录文件残留",
                     "通信目录非空", "drlopti", "run.json"):
            self.assertIn(text, issues)
