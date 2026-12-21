"""合成不同路径下的跨站实录。只调用静态解析，测试脚本和试验机台均不执行。"""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import call, patch

from scripts import check_drl_deployment as deploy
from scripts import drl_lab_nc as nc
from scripts import drl_nc_report
from scripts import drl_station_baseline as baseline
from scripts import drl_station_suite as suite
from test_drl_lab_nc import _EXPORT, _PROBE, _responses
from test_drl_nc_cycle import _make
from test_drl_station_baseline import _change, _snapshot


_MACHINE = b"synthetic machine"
_COMMON = b"generic script"
_GENERIC = b"# sample\nsource $source_script\necho generic\n"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("ascii"))


def _install(site, reference=False, after=True):
    files = {k: _COMMON for k in deploy._COMMON}
    location = site.as_posix().encode("ascii")
    if after:
        files[f"{deploy._MACHINES}/{deploy._NAME}"] = _MACHINE
        for name in deploy._HELPERS:
            files["captures/" + name] = location if name == "trial.txt" else b"raise AssertionError"
    for hook, echo in (("set_table", b'\techo "this machine is $ncMACHINE"'), ("out_file", b'   echo "autocam"')):
        if reference and not after:
            branch = (b"if ( $ncMACHINE == 'lt_excellon') then\n" + echo + b"\n\t$GENESIS_DIR/AutoCAM.LT/ncd_"
                      + hook.encode() + b".LT.exe $source_script $out_file\n\texit\nendif\n")
            files[f"captures/{hook}.original"] = _GENERIC.replace(deploy._SOURCE, deploy._SOURCE + branch)
        elif after:
            branch = deploy._BRANCH % (location + b"/python/python.exe", location, hook.encode())
            files[f"captures/{hook}.original"] = _GENERIC
            files[f"{deploy._NCD}/{hook}"] = _GENERIC.replace(deploy._SOURCE, deploy._SOURCE + branch)
        else:
            files[f"{deploy._NCD}/{hook}"] = _GENERIC
    for name, data in files.items():
        _write(site / name, data)
    if after:
        _write(site / "logs/inputs.json", {name: suite._digest(data) for name, data in files.items()})


def _generic(site, tool_report, reference, after):
    _install(site, reference, after)
    trial = nc.Trial()
    _write(site / "session.json", dict(
        run_id=site.parent.name, machine=suite._GENERIC, job=trial.job, revision="c" * 64, x=trial.x, y=trial.y,
        machine_source=suite._digest(_COMMON), genesis_version=nc._VERSION, units=1, initial_sessions=0, sessions=1,
        who_after_close=0, client_remaining=False, permissions_ok=True, group_empty=True, login_absent=True,
        site_check=True, share_restored=True, unchanged=True, temporary_layer_absent=True, detached=True,
        markers_absent=True))
    for phase, answers in (("probe", _PROBE), ("export", _EXPORT)):
        body, commands = nc._script(site, phase, 1, suite._GENERIC, trial)
        replies = _responses(body.decode("ascii"), answers)
        _write(site / f"sys/scripts/lab_{phase}.csh", body)
        _write(site / f"tmp/lab_{phase}.txt", replies)
        _write(site / f"evidence/{phase}.json", nc._parse(replies, commands, phase, trial))
        if phase == "export":
            raw = "".join(commands[k] + " status=0\n" for k in suite._TRACE)
            _write(site / "evidence/trace.log", raw.encode("ascii"))
    _write(site / "evidence/reports/tools-mm.txt", tool_report)
    _write(site / "evidence/reports/summary.txt", b"summary")
    _write(site / "evidence/reports/table.txt", b"table")
    _write(site / "evidence/output.DRL", b"X" * 26870)


class StationSuiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # 合成样本沿用完整的五次配刀、报告与目录事件，仅将实物机台摘要与样本规模绑定到测试夹具。
        profiles = {k: (*v[:2], 2, 3, 1, 151) for k, v in suite._PROFILES.items()}
        source = drl_nc_report._MACHINE_SHA256
        target = suite._digest(_MACHINE)
        for setting in (patch.object(suite, "_PROFILES", profiles),
                        patch.object(drl_nc_report, "_MACHINE_SHA256", target),
                        patch.object(nc, "_short_path", lambda p: p.as_posix())):
            setting.start()
            self.addCleanup(setting.stop)
        self.manifests, self.dedicated = [], []
        for i, job in enumerate(("alpha", "beta", nc.Trial().job)):
            for lt in (True, False):
                name = ("source" if lt else "private") + str(i)
                folder = self.root / name / "lt/evidence"
                _make(folder, lt=lt)
                _change(folder, source.encode(), target.encode())
                _change(folder, b'"revision": "test"', b'"revision": "' + bytes([97 + i]) * 64 + b'"')
                _change(folder, b"sample", name.encode())
                _change(folder, b"demo", job.encode())
                if i:
                    _change(folder, b"xscale=1.00001", b"xscale=1.0000")
                    _change(folder, b"yscale=1.0003", b"yscale=1.0000")
                    _change(folder, b"X1.000Y0.000", b"X1.00%dY0.000" % i)
                if lt:
                    path = self.root / (name + ".json")
                    path.write_text(baseline.export_baseline(folder), encoding="utf-8-sig")
                    self.manifests.append(path)
                else:
                    _install(folder.parent)
                    self.dedicated.append(folder)
        self.old = [self.root / role / "lt/evidence" for role in ("refA", "refB")]
        self.new = [self.root / role / "lt/evidence" for role in ("before", "after")]
        tools = (self.dedicated[-1] / "reports/tools-mm.txt").read_bytes()
        for pair in (self.old, self.new):
            for i, folder in enumerate(pair):
                _generic(folder.parent, tools, pair is self.old, bool(i))
        self.raw = suite.export_suite(self.manifests, self.old)

    def cli(self, *args, stdin=None):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("sys.stdin", StringIO(stdin or self.raw)):
            code = suite.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def verify(self):
        return self.cli("verify", "-", *self.dedicated, *self.new)

    def test_full_export_and_verify_are_read_only_and_never_print_source_material(self):
        before = _snapshot(self.root)
        self.assertEqual(self.cli("export", *self.manifests, *self.old), (0, self.raw + "\n", ""))
        for private in ("alpha", "beta", nc.Trial().job, "source0", "private1", "default_excellon", "script",
                        self.root.name, "X1.00", "summary", "trial", "lt_excellon", "/"):
            self.assertNotIn(private, self.raw)
        code, message, _ = self.verify()
        self.assertEqual(code, 0)
        self.assertIn("未核对运行环境", message)
        self.assertEqual(before, _snapshot(self.root))
        path = self.root / "bundle.json"
        path.write_text(self.raw, encoding="utf-8-sig")
        self.assertEqual(self.cli("verify", path, *self.dedicated, *self.new)[0], 0)
        embedded = self.dedicated[2] / "bundle.json"
        embedded.write_text(self.raw, encoding="utf-8-sig")
        self.assertEqual(self.cli("verify", embedded, *self.dedicated, *self.new)[0], 2)
        os.link(path, self.root / "linked.json")
        self.assertEqual(self.cli("verify", path, *self.dedicated, *self.new)[0], 2)

    def test_wrong_order_or_reused_directory_fails_for_both_sides(self):
        for command, samples, generic in ((["export"], self.manifests, self.old),
                                          (["verify", "-"], self.dedicated, self.new)):
            for group, pair in ((samples[::-1], generic), ([samples[0]] * 3, generic),
                                (samples, generic[::-1]), (samples, [generic[0]] * 2)):
                with self.subTest(command=command, group=group, pair=pair):
                    self.assertEqual(self.cli(*command, *group, *pair)[:2], (2, ""))
        _change(self.dedicated[1], b"X1.001Y0.000", b"X1.008Y0.000")
        self.assertEqual(self.verify()[0], 1)

    def test_manifest_and_runtime_reference_must_be_outside_actual_site_directories(self):
        site = self.new[0].parent
        alias = site.with_name("lt.") if os.name == "nt" else site
        self.assertTrue(alias.samefile(site))
        (site / "bundle.json").write_text(self.raw, encoding="utf-8")
        self.assertEqual(self.cli("verify", alias / "bundle.json", *self.dedicated, *self.new)[:2], (2, ""))
        with patch.object(deploy, "check_station_runtime", return_value=deploy.Report()) as runtime:
            args = ("verify", "-", *self.dedicated, *self.new, "--runtime-reference")
            self.assertEqual(self.cli(*args, alias / "evidence/runtime.json")[:2], (2, ""))
            runtime.assert_not_called()

    def test_nested_site_is_rejected_even_under_an_alias_of_the_parent(self):
        tools = (self.dedicated[-1] / "reports/tools-mm.txt").read_bytes()
        for after in (False, True):
            outer = self.new[int(after)].parent
            alias = outer.with_name("lt.") if os.name == "nt" else outer
            self.assertTrue(alias.samefile(outer))
            inner = alias / "nested/lt"
            _generic(inner, tools, reference=False, after=not after)
            pair = [outer / "evidence", inner / "evidence"]
            if after:
                pair.reverse()
            with self.subTest(after=after):
                self.assertEqual(self.cli("verify", "-", *self.dedicated, *pair)[:2], (2, ""))

    def test_generic_pair_in_agreement_cannot_override_earlier_trusted_reference(self):
        for name in ("output.DRL", "reports/table.txt", "reports/summary.txt"):
            paths = [folder / name for folder in self.new]
            initial = paths[0].read_bytes()
            for p in paths:
                p.write_bytes(b"!" + initial[1:])
            code, message, error = self.verify()
            self.assertEqual((code, error), (1, ""))
            self.assertIn("通用成品和报告", message)
            for p in paths:
                p.write_bytes(initial)
        (self.old[0] / "reports/table.txt").write_bytes(b"wrong")
        self.assertEqual(self.cli("export", *self.manifests, *self.old)[:2], (2, ""))

    def test_missing_or_malformed_evidence_never_exposes_paths_in_cli_errors(self):
        for path in (self.new[0] / "reports/summary.txt", self.new[1] / "trace.log",
                     self.new[1].parent / "tmp/lab_export.txt", self.new[1] / "probe.json",
                     self.dedicated[1] / "reports/events.json", self.dedicated[2] / "003/set_table.txt"):
            original = path.read_bytes()
            path.write_bytes(b"")
            code, out, error = self.verify()
            self.assertEqual((code, out), (2, ""))
            self.assertNotIn(self.root.name, error)
            path.write_bytes(original)
        (self.new[1].parent / "captures/001").mkdir()
        self.assertEqual(self.verify()[:2], (2, ""))

    def test_changed_deployment_cannot_hide_behind_updated_startup_manifest(self):
        for site, name in ((self.new[1].parent, "sys/hooks/ncd/set_table"),
                           (self.dedicated[0].parent, "captures/candidate.py")):
            file = site / name
            manifest = site / "logs/inputs.json"
            data, raw = file.read_bytes(), manifest.read_bytes()
            file.write_bytes(data + b"\n")
            _write(manifest, {**json.loads(raw), name: suite._digest(file.read_bytes())})
            self.assertEqual(self.verify()[:2], (2, ""))
            file.write_bytes(data)
            manifest.write_bytes(raw)

    def test_invalid_batch_duplicate_fields_unknown_keys_and_cross_station_run_reuse(self):
        ref = json.loads(self.raw)
        ref["runs"][2] = suite._digest(self.new[0].parent.parent.name)
        for raw in (json.dumps(ref), '{"format":"extra",' + self.raw[1:], self.raw[:-1] + ',"job":"private"}',
                    self.raw + " " * 16384):
            self.assertEqual(self.cli("verify", "-", *self.dedicated, *self.new, stdin=raw)[:2], (2, ""))
        sample = json.loads(self.manifests[0].read_bytes())
        _write(self.manifests[0], dict(sample, slots=True))
        self.assertEqual(self.cli("export", *self.manifests, *self.old)[:2], (2, ""))

    def synthetic_programs(self):
        self.assertEqual(set(suite._GENESIS_SHA256), set(deploy._PROGRAMS))
        hashes = {name: suite._digest(name.encode("ascii")) for name in deploy._PROGRAMS}
        for folder in (*self.dedicated, *self.new):
            for name in hashes:
                _write(folder.parent / name, name.encode("ascii"))
        return patch.object(suite, "_GENESIS_SHA256", hashes)

    def test_runtime_reference_checks_every_dedicated_site_and_redacts_errors(self):
        ref = self.root / "runtime.json"
        args = ("verify", "-", *self.dedicated, *self.new, "--runtime-reference")
        with self.synthetic_programs(), patch.object(deploy, "check_station_runtime") as runtime, \
                patch.object(deploy, "check_generic_runtime", return_value=deploy.Report()) as generic:
            runtime.return_value = deploy.Report()
            code, message, _ = self.cli(*args, ref)
            self.assertEqual(code, 0)
            self.assertIn("运行环境已核对", message)
            expected = [call(path.parent, ref) for path in self.dedicated]
            self.assertEqual(runtime.call_args_list, expected)
            self.assertEqual(generic.call_args_list, [call(self.new[0].parent, ref, after=False),
                                                      call(self.new[1].parent, ref, after=True)])
            runtime.reset_mock()
            failure = deploy.Report()
            failure.issues.append(self.root.name)
            runtime.side_effect = [deploy.Report(), failure, deploy.Report()]
            generic.side_effect = [failure, failure]
            code, message, error = self.cli(*args, ref)
            self.assertEqual(runtime.call_args_list, expected)
            self.assertEqual(code, 1)
            self.assertIn("有向槽运行环境", message)
            self.assertIn("通用部署前运行环境", message)
            self.assertIn("通用部署后运行环境", message)
            self.assertNotIn(self.root.name, message + error)
            self.assertEqual(self.cli(*args, self.new[0] / "runtime.json")[:2], (2, ""))

    def test_same_replacement_in_all_copies_does_not_become_a_trusted_executable(self):
        args = ("verify", "-", *self.dedicated, *self.new, "--runtime-reference", self.root / "runtime.json")
        with self.synthetic_programs(), patch.object(deploy, "check_station_runtime", return_value=deploy.Report()), \
                patch.object(deploy, "check_generic_runtime", return_value=deploy.Report()):
            for folder in (*self.dedicated, *self.new):
                _write(folder.parent / deploy._SHELL, b"replacement")
            self.assertEqual(self.verify()[0], 0)  # 未指定运行核对时只查批次。
            code, message, error = self.cli(*args)
            self.assertEqual((code, error), (1, ""))
            for label in ("五位涨缩", "有向槽", "共刀", "通用部署前", "通用部署后"):
                self.assertIn(label + "运行环境", message)
            self.assertNotIn(self.root.name, message)
