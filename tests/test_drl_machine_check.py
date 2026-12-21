from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts import check_drl_deployment as deployment
from scripts.drl_machine_check import compare_machines

if __package__:
    from .machine_runtime_cases import _MACHINE, _MachineRuntimeCases
else:
    from machine_runtime_cases import _MACHINE, _MachineRuntimeCases


class MachineCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(tmp.cleanup)
        self.left = Path(tmp.name) / "reference"
        self.right = Path(tmp.name) / "candidate"
        self.left.write_bytes(_MACHINE.encode("ascii"))

    def compare(self, data):
        self.right.write_bytes(data.encode("utf-8"))
        return compare_machines(self.left, self.right)

    def test_static_comparison_ignores_comments_and_numeric_spelling_without_writing(self):
        left = "# 注释\n".encode("gbk") + self.left.read_bytes()
        self.left.write_bytes(left)
        right = "\ufeff" + _MACHINE.replace("-0.5", "-.500").replace(" = ", "=").replace("\n", "\r\n")
        right += "# hook_units=inch\r\n# panel {\r\n"
        self.assertEqual(self.compare(right), ())
        self.assertEqual(self.left.read_bytes(), left)
        self.assertEqual(self.right.read_bytes(), right.encode("utf-8"))

    def test_different_settings_and_same_diameter_fixed_tools_keep_their_positions(self):
        data = (_MACHINE.replace("1.00001", "1.00002").replace("decimal = yes", "decimal=no")
                .replace("iterations = 4", "iterations=2").replace("hook_units = mm", "hook_units=inch")
                .replace("tool = 7", "tool = 9").replace("size = 44", "size = 30", 1)
                .replace("end = no\n    }", "end = yes\n    }").replace("tool_finish = no", "tool_finish=yes"))
        self.assertEqual(self.compare(data), (
            "reg.xscale  基准=1.00001  对照=1.00002", "format.decimal  基准=yes  对照=no",
            "optimize.iterations  基准=4  对照=2", "hook_units  基准=mm  对照=inch",
            "tools_assign.tool_entry[1].tool  基准=7  对照=9",
            "tools_assign.tool_entry[1].size  基准=44  对照=30",
            "start_end.split[1].end  基准=no  对照=yes", "out_hook.tool_finish  基准=no  对照=yes",
        ))

    def test_missing_settings_are_not_inferred_even_when_both_are_absent(self):
        data = _MACHINE.replace("hook_units = mm", "").replace("tool = 8", "")
        self.left.write_text(data, encoding="ascii")
        self.assertEqual(self.compare(data.replace("tool_units = mm", "")), (
            "format.tool_units  基准=mm  对照=缺失", "tools_assign.tool_entry[2].tool  基准=缺失  对照=缺失",
            "hook_units  基准=缺失  对照=缺失",
        ))

    def test_conditional_panel_overrides_do_not_replace_global_or_previous_panel_settings(self):
        panel = "panel {\n xsize=8\n ysize=12\n reg {\n angle=180\n }\n}\n"
        data = _MACHINE + panel + panel.replace("xsize=8", "xsize=9")
        self.left.write_text(data, encoding="ascii")
        self.assertEqual(self.compare(data), ("panel  基准=有  对照=有  需按拼板尺寸人工核对实际生效值",))
        diff = self.compare(data.replace("angle=180", "angle=270", 1))
        self.assertEqual(diff[0], "panel[1].reg.angle  基准=180  对照=270")
        self.assertEqual(len(diff), 2)

    def test_unreadable_or_malformed_settings_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "candidate"):
            compare_machines(self.left, self.right)
        for data in ("", "# empty", "other=1", _MACHINE + "}", _MACHINE + "panel {\n",
                     _MACHINE + "hook_units=inch", _MACHINE + "format {\n}\n",
                     _MACHINE + "source $1", _MACHINE + "units = $(command)", _MACHINE + "x=\x00"):
            with self.subTest(data=data[-20:]), self.assertRaisesRegex(ValueError, "candidate"):
                self.compare(data)


class DeploymentTests(_MachineRuntimeCases, unittest.TestCase):
    """合成证据中的脚本、二进制文件均只用于静态核对。"""

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("ascii"))

    @staticmethod
    def read(path):
        return json.loads(path.read_bytes())

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.ref = Path(temp.name) / "baseline"
        self.site = Path(temp.name) / "sample" / "lt"
        self.ncd = self.site / "sys/hooks/ncd"
        self.python = self.site / "python/python.exe"
        for root, machine in ((self.ref, "lt_excellon"), (self.site, "xytd_excellon_proto")):
            self.write(root / "sys/hooks/ncd/config/machines" / machine, _MACHINE.encode("ascii"))
            for name in deployment._COMMON:
                self.write(root / name, b"generic")
        for hook, echo in (("set_table", b'\techo "this machine is $ncMACHINE"'),
                           ("out_file", b'   echo "autocam"')):
            start = b"set source_script = $1\nsource $source_script\n"
            end = b"echo generic\n"
            lt = (b"if ( $ncMACHINE == 'lt_excellon') then\n" + echo + b"\n\t$GENESIS_DIR/AutoCAM.LT/ncd_"
                  + hook.encode() + b".LT.exe $source_script $out_file\n\texit\nendif\n")
            branch = deployment._BRANCH % (self.python.as_posix().encode(), self.site.as_posix().encode(),
                                           hook.encode())
            self.write(self.ref / f"captures/{hook}.original", start + lt + end)
            self.write(self.site / f"captures/{hook}.original", start + end)
            self.write(self.ncd / hook, start + branch + end)
        for name in deployment._HELPERS:
            data = self.site.as_posix().encode() if name == "trial.txt" else b"raise RuntimeError('must not execute')"
            self.write(self.site / "captures" / name, data)
            if name in ("capture.py", "drl_hook_input.py"):
                self.write(self.ref / "captures" / name, data)
        for root in (self.site, self.ref):
            self.write(root / "logs/inputs.json", {
                p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in root.rglob("*") if p.is_file()
            })
        self.write(self.python, b"stub")
        for name in deployment._PROGRAMS:
            self.write(self.site / name, b"stub")
        (self.site / "tmp").mkdir()

    def update(self, path, **changes):
        self.write(path, dict(self.read(path), **changes))

    def replace_input(self, path, data):
        self.write(path, data)
        key = path.relative_to(self.site).as_posix()
        self.update(self.site / "logs/inputs.json", **{key: hashlib.sha256(data).hexdigest()})

    def runtime(self, private=False):
        shared = dict(run_id="sample", job="job1", machine="xytd_excellon_proto", revision="v1",
                      machine_source=hashlib.sha256(_MACHINE.encode("ascii")).hexdigest(), genesis_version="v")
        events = [dict(pid=n, image=str(self.site / name))
                  for n, name in enumerate(deployment._PROGRAMS, 1) if name != deployment._SHELL]
        if private:
            head = str(self.site / deployment._HEAD)
            events[:0] = [dict(pid=101, image=str(self.python)), dict(pid=102, image=str(self.python))]
            events.insert(3, dict(pid=103, image="C:/Windows/System32/cmd.exe"))
            events.extend((dict(pid=104, image=head), dict(pid=105, image=head)))
        calls = []
        for n, name in enumerate(["set_table"] * 5 + ["out_file"], 1):
            folder = self.site / f"captures/{n:03d}"
            args = [(self.site / f"tmp/genflex{n}{i}.123").as_posix() for i in range(2 if n <= 5 else 1)]
            calls.append(dict(hook=name, argv=args, exit_code=0, program_exit_code=0))
            self.write(folder / "call.json", dict(hook=name, program="candidate.py", parent_pid=n+10, argv=args))
            self.write(folder / "exit_code", b"0")
            self.write(folder / "program_exit_code", b"0")
            if private:
                events.append(dict(pid=109+n, image=head))
            events.extend((dict(pid=n+10, image=str(self.site / deployment._SHELL)),
                           dict(pid=n+20, image=str(self.python))))
            if private:
                events.append(dict(pid=119+n, image=str(self.python)))
        if private:
            for n, event in enumerate(events, 1):
                event["at"] = n
        self.write(self.site / "logs/images.jsonl", b"\n".join(json.dumps(e).encode() for e in events))
        self.write(self.site / "logs/gnd.log", b"License drlopti opened\nLicense drlopti closed\n")
        self.write(self.site / "evidence/reports/license-installed.txt", b"drlopti 1\n")
        self.write(self.site / "evidence/run.json", dict(shared, calls=calls, drlopti=True, layer="f01_", step="pnl"))
        (self.site / "home/.genesis").mkdir(parents=True)
        (self.site / "share/.comms").mkdir(parents=True)
        self.write(self.site / "session.json", dict(
            shared, initial_sessions=0, sessions=1, who_after_close=0, permissions_ok=True,
            accounting=dict(started=len(events), active=0, terminated_by_limit=0), client_remaining=False,
            group_empty=True, login_absent=True, site_check=True, share_restored=True, unchanged=True,
            temporary_layer_absent=True, detached=True, markers_absent=True,
        ))
        rows = [
            ("open", "open_job,job=job1", ""), ("units", "get_units", "inch"), ("work", "get_work_layer", ""),
            ("machine", "ncd_set_machine,thickness=0,machine=xytd_excellon_proto", ""),
            ("generate", "ncd_cre_drill", ""), ("export", "ncd_ncf_export", ""),
            ("restore", "work_layer,name=f01", ""), ("work_check", "get_work_layer", "f01"),
            ("delete", "delete_layer,layer=f01_", ""), ("reset", "units,type=inch", ""),
            ("units_check", "get_units", "inch"), ("hide", "editor_page_close", ""),
            ("close", "close_job,job=job1", ""),
        ]
        if private:
            self.update(self.site / "session.json", launcher_pid=103, gnd_pid=2, gfx_pid=4,
                        images={"3": "gfx.exe", "4": "get.exe"})
            evidence = (self.site / "evidence").as_posix()
            self.write(self.site / "evidence/reports/station.log",
                       b"***********COMMAND 123 GFX 4 1 03.05(187654)(05) Windows\n"
                       + f"ncd_ncf_export,stage=1,name=output.DRL,dir={evidence},split=1 (0)\n".encode("ascii"))
            rows[5:6] = [
                ("export", f"ncd_ncf_export,stage=1,name=output.DRL,dir={evidence},split=1", ""),
                ("summary", f"ncd_tool_sum_report,stage=1,split=1,path={evidence}/reports/summary.txt", ""),
                ("table", f"ncd_tools_table,stage=1,split=1,path={evidence}/reports/table.txt", ""),
            ]
            rows[1:1] = [
                ("installed", f"license,op=installed,name=drlopti,out_file={evidence}/reports/license-installed.txt", ""),
                ("tools", f"info,out_file={evidence}/reports/tools-mm.txt,write_mode=replace,units=mm,"
                          "args= -t layer -e job1/pnl/f01_ -d TOOL -o break_sr", ""),
            ]
        commands = [dict(label=k, command="COM "+v, status="0", answer=a) for k, v, a in rows]
        for phase in ("probe", "export"):
            self.write(self.site / f"evidence/{phase}.json", dict(ok=True, version="v", finished=True,
                       error="", errors=[], commands=commands if phase == "export" else commands[:1]))

    def issues(self, preflight=False):
        return "\n".join(deployment.check_deployment(self.ref, self.site, preflight=preflight).issues)

    def _runtime_files(self):
        digest = lambda b: hashlib.sha256(b).hexdigest()
        files = {}
        for name in deployment._RUNTIME:
            data = b"python38.zip\n.\n" if name.endswith("._pth") else b"stub"
            self.write(self.site / name, data)
            files[name] = digest(data)
        self.write(self.site / "logs/runtime.json", files)
        self.replace_input(self.site / "captures/capture.py", b"raise ValueError('observer stub')")
        files.update({"captures/" + n: digest((self.site / "captures" / n).read_bytes())
                      for n in deployment._HELPERS if n.endswith(".py")})
        modules = ["python/python38.zip/abc.py", "captures/candidate.py"]
        files["modules_sha256"] = digest(json.dumps(modules, separators=(",", ":")).encode("ascii"))
        ref = self.site.parent / "runtime-reference.json"
        self.write(ref, files)
        return ref, modules

    def private_runtime(self):
        self.runtime(private=True)
        ref, modules = self._runtime_files()
        paths = [str(self.site / name) for name in ("captures", "python/python38.zip", "python")]
        for n in range(1, 7):
            self.write(self.site / f"captures/{n:03d}/modules.json",
                       dict(pid=20+n, executable=str(self.python), paths=paths, isolated=1, no_site=1, modules=modules))
        return ref

    def generic_runtime(self, *, after):
        ref, _ = self._runtime_files()
        if not after:
            # 只移除本例 setUp 在临时目录创建的专用夹具，保留两份原始通用脚本。
            for hook in deployment._HOOKS:
                self.write(self.ncd / hook, (self.site / f"captures/{hook}.original").read_bytes())
            for name in (*deployment._ORIGINALS, *("captures/" + n for n in deployment._HELPERS),
                         "logs/inputs.json", f"{deployment._MACHINES}/{deployment._NAME}"):
                (self.site / name).unlink()
            (self.site / "captures").rmdir()
        events = [(101, self.python), (102, self.python), (103, "C:/Windows/System32/cmd.exe")]
        events.extend((n, self.site / name) for n, name in enumerate(deployment._PROGRAMS, 1)
                      if name != deployment._SHELL)
        for i in range(8):
            events.extend(((10+i, self.site / deployment._SHELL), (20+i, self.site / deployment._HEAD)))
        self.write(self.site / "logs/images.jsonl", b"\n".join(
            json.dumps(dict(at=i, pid=pid, image=str(image))).encode("ascii")
            for i, (pid, image) in enumerate(events, 1)))
        self.write(self.site / "logs/gnd.pid", b"2\n")
        self.write(self.site / "logs/gnd.log", b"License drlopti opened\nLicense drlopti closed\n")
        self.write(self.site / "evidence/reports/license-installed.txt", b"drlopti 1\n")
        marker = b"***********COMMAND 123 GFX 4 1 03.05(187654)(05) Windows\n"
        folder = (self.site / "evidence").as_posix()
        self.write(self.site / "evidence/gfx.log",
                   marker + b"ncd_set_machine,thickness=0,machine=default_excellon (0)\n" + marker
                   + f"ncd_ncf_export,stage=1,name=output.DRL,dir={folder},split=1 (0)\n".encode("ascii"))
        self.write(self.site / "session.json", dict(
            run_id="sample", machine="default_excellon", machine_source=hashlib.sha256(b"generic").hexdigest(),
            initial_sessions=0, sessions=1, who_after_close=0, permissions_ok=True, client_remaining=False,
            group_empty=True, login_absent=True, site_check=True, share_restored=True, unchanged=True,
            temporary_layer_absent=True, detached=True, markers_absent=True, launcher_pid=103, gnd_pid=2,
            gfx_pid=4, images={"3": "gfx.exe", "4": "get.exe"},
            accounting=dict(started=len(events), active=0, terminated_by_limit=0)))
        (self.site / "home/.genesis").mkdir(parents=True)
        (self.site / "share/.comms").mkdir(parents=True)
        return ref

    def test_generic_before_has_no_capture_helpers_or_dedicated_machine(self):
        ref = self.generic_runtime(after=False)

        def issues():
            return str(deployment.check_generic_runtime(self.site, ref, after=False).issues)

        self.assertEqual(issues(), "[]")
        self.assertTrue(deployment.check_generic_runtime(self.site, ref, after=True).issues)
        with self.assertRaises(ValueError):
            deployment.check_generic_runtime(self.site, None, after=False)
        for name in ("captures/candidate.py", "logs/inputs.json", "AutoCAM.LT/ncd_set_table.LT.exe",
                     f"{deployment._NCD}/out_file.exe", f"{deployment._MACHINES}/lt_excellon",
                     f"{deployment._MACHINES}/{deployment._NAME}"):
            with self.subTest(name=name):
                path = self.site / name
                self.write(path, b"stub")
                self.assertIn("副本清单", issues())
                path.unlink()
                if name == "captures/candidate.py":
                    path.parent.rmdir()
        self.write(self.ncd / "out_file", b"out_file.exe $source_script")
        self.assertIn("通用脚本", issues())
        self.write(self.site / "python/python38.zip", b"changed")
        self.assertIn("运行文件", issues())

    def test_generic_after_has_known_but_unused_helpers_and_no_extra_entry(self):
        ref = self.generic_runtime(after=True)

        def issues():
            return str(deployment.check_generic_runtime(self.site, ref, after=True).issues)

        self.assertEqual(issues(), "[]")
        self.assertTrue(deployment.check_generic_runtime(self.site, ref, after=False).issues)
        for name in ("captures/001", "captures/slot_reference.txt", "captures/unexpected.py",
                     f"{deployment._NCD}/set_table.exe", f"{deployment._MACHINES}/custom"):
            with self.subTest(name=name):
                path = self.site / name
                self.write(path, b"stub")
                self.assertIn("副本清单", issues())
                path.unlink()
        self.replace_input(self.site / "captures/candidate.py", b"changed")
        self.assertIn("运行文件", issues())
        self.replace_input(self.ncd / "set_table", b"set_table.exe $source_script")
        self.assertIn("专名分支", issues())
        self.write(self.ncd / "set_table", b"changed")
        self.assertIn("启动前摘要", issues())
