"""工单、命令应答和 trace 均为合成资料，不运行 C Shell 或 Genesis。"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import drl_lab_nc as nc
from scripts.drl_nc_trace import check_nc_selection, read_nc_trace


_VERSION = "V3.5(187654) (30Aug17)"
_PROBE = {"version": _VERSION, "current": "2s43456a0 pnl f01 ", "confirm": "2s43456a0 pnl f01 f01"}
_EXPORT = {"version": _VERSION, "editor": "17", "units": "mm", "inch_check": "inch",
           "confirm": "2s43456a0 pnl f01_ f01_", "work_check": "f01", "units_check": "mm"}


def _responses(script, answers, statuses=None, skip=()):
    """用脚本中实际发送的命令与指定应答，构造独立的应答文件。"""
    records = ["start"]
    for label, wire in re.findall(r'^echo "send (\w+) (.+)" >> \$dstfile$', script, re.M):
        if label in skip:
            continue
        wire = wire.replace("$editor_group", "17").replace("$old_units", "mm").replace("$restore", "f01")
        status = (statuses or {}).get(label, 0)
        records.extend([f"send {label} {wire}", f"{label} {status} {answers.get(label, '')}"])
    return ("\r\n".join(records + ["finish", ""])).encode("ascii")


class LabNcTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        lab = Path(tmp.name).absolute()
        setting = patch.object(nc, "_LAB", lab)
        setting.start()
        self.addCleanup(setting.stop)
        self.root = lab / "trial_01" / "lt"
        self.matrix = self.root / "fw/jobs/2s43456a0/matrix/matrix"
        for directory in ("tmp", "sys/scripts", "evidence", self.matrix.parent):
            (self.root / directory).mkdir(parents=True)
        self.matrix.write_bytes(b"LAYER {\n NAME=F01\n}\n")
        self.probe_path = self.root / "tmp/lab_probe.txt"
        self.export_path = self.root / "tmp/lab_export.txt"

    def probe(self):
        script = nc.prepare_nc(self.root, "probe").read_text("ascii")
        self.probe_path.write_bytes(_responses(script, _PROBE))
        return script

    def export(self, units=1, machine="lt_excellon"):
        self.probe()
        script = nc.prepare_nc(self.root, "export", units, machine).read_text("ascii")
        self.export_path.write_bytes(_responses(script, _EXPORT))
        return script

    def test_refuses_old_roots_nonlab_paths_and_command_injection(self):
        for root in (self.root / "tmp", self.root.parent / "native", self.root.parent.parent / "20261219_A/lt",
                     self.root.parent.parent / "20261220_b/lt", self.root.parent.parent / "bad name/lt"):
            with self.subTest(root=root), self.assertRaises(ValueError):
                nc.prepare_nc(root, "probe")
        for args in (("probe", True), ("../export", 1), ("export", 2), ("export", 3, "lt.exe"),
                     ("probe", 1, "bad,job=other"), ("probe", 1, "a\nexit"), ("probe", 1, "$JOB")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                nc.prepare_nc(self.root, *args)

    def test_seven_probe_commands_require_version_and_both_contexts(self):
        script = self.probe()
        self.assertIn(f'"$GENESIS_DIR" != "{self.root.as_posix()}"', script)
        self.assertIn(f'"$GENESIS_DIR" != "{nc._short_path(self.root)}"', script)
        result = nc.read_nc(self.root, "probe")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["version"], _VERSION)
        self.assertEqual([r["label"] for r in result["commands"]],
                         ["version", "open", "select", "current", "set", "confirm", "close"])
        self.assertEqual(result["commands"][3]["answer"], "2s43456a0 pnl f01 ")
        for label in ("version", "current", "confirm"):
            self.probe_path.write_bytes(_responses(script, {**_PROBE, label: "other"}))
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, label):
                nc.prepare_nc(self.root, "export")
        self.assertFalse((self.root / "evidence/reports").exists())

    def test_never_reuses_scripts_or_existing_targets(self):
        self.probe()
        with self.assertRaises(FileExistsError):
            nc.prepare_nc(self.root, "probe")
        target = self.root / "evidence/output.DRL"
        target.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            nc.prepare_nc(self.root, "export")
        self.assertEqual(target.read_bytes(), b"old")

    def test_preexisting_temp_or_missing_source_rejected_before_export(self):
        self.probe()
        for content in (b"NAME=f01\nNAME=f01_\n", b"NAME=foo\n", b"NAME=F01\nNAME=f01\n"):
            self.matrix.write_bytes(content)
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, "矩阵"):
                nc.prepare_nc(self.root, "export")

    def test_export_order_group_inch_trace_and_disposable_cleanup(self):
        script = self.export()
        self.assertIn("VOF\n", script)
        self.assertIn('VON\necho "finish"', script)
        self.assertNotIn("save_job", script)
        self.assertNotIn("op=usage", script)
        self.assertIn("op=installed,name=drlopti", script)
        self.assertIn("args= -t layer -e 2s43456a0/pnl/f01_ -d TOOL -o break_sr", script)
        self.assertIn('if ( "$STATUS" != "0" ) goto workdone\nset lab_created = 1', script)
        self.assertIn("if ( $lab_created == 1 ) then\n", script)
        self.assertIn('if ( "$READANS" != "2s43456a0 pnl f01_ f01_" ) goto workdone', script)
        result = nc.read_nc(self.root, "export")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["commands"][4]["command"], "AUX set_group,group=17")
        self.assertEqual([r["label"] for r in result["commands"]],
                         "version open installed editor group units work inch inch_check display source create "
                         "drill flatten show temp tools select set confirm machine mm1 auto register generate "
                         "export summary table redisplay restore work_check delete reset units_check hide close".split())
        self.check_trace(script, "single", "lt_excellon")

    def check_trace(self, script, expected, machine):
        path = self.root / "evidence/trace.log"
        lines = re.findall(r'^echo "(COM .+ status=)\$STATUS" >> \$tracefile$', script, re.M)
        self.assertEqual(len(lines), 9 if expected == "single" else 11)
        path.write_bytes("".join(line + "0\r\n" for line in lines).encode("ascii"))
        trace, = read_nc_trace(path)
        self.assertEqual(trace.sequence, expected)
        self.assertEqual(trace.machine, machine)
        self.assertFalse(trace.first_error or trace.missing_parameters)
        self.assertEqual(check_nc_selection(path, job="2s43456a0", step="pnl", layer="f01_", ncset="f01_"), ())

    def test_triple_units_and_control_machine_trace(self):
        script = self.export(3, "trial_machine")
        self.check_trace(script, "triple", "trial_machine")
        self.assertTrue(nc.read_nc(self.root, "export", 3, "trial_machine")["ok"])
        with self.assertRaisesRegex(ValueError, "约定"):
            nc.read_nc(self.root, "export")

    def test_job_and_five_decimal_registration_are_bound_to_this_export(self):
        trial = nc.Trial("sample-s", "1.00001", "1.0003")
        target = self.root / "fw/jobs/sample-s/matrix/matrix"
        target.parent.mkdir(parents=True)
        target.write_bytes(self.matrix.read_bytes())
        for phase, answers, path in (("probe", _PROBE, self.probe_path), ("export", _EXPORT, self.export_path)):
            script = nc.prepare_nc(self.root, phase, trial=trial).read_text("ascii")
            self.assertNotIn("2s43456a0", script)
            revised = {k: v.replace("2s43456a0", trial.job) for k, v in answers.items()}
            path.write_bytes(_responses(script, revised))
            self.assertTrue(nc.read_nc(self.root, phase, trial=trial)["ok"])
            with self.assertRaisesRegex(ValueError, "约定"):
                nc.read_nc(self.root, phase)
        self.assertIn("ncd_register,xscale=1.00001,", script)
        self.assertIn(",yscale=1.0003,", script)
        self.assertIn("sample-s/pnl/f01_", script)
        with self.assertRaisesRegex(ValueError, "约定"):
            nc.read_nc(self.root, "export", trial=nc.Trial(trial.job, "1.0001", "1.0003"))

    def test_rejects_unsafe_jobs_and_unverified_registration(self):
        for job in ("", "-foo", "../other", "genesislib", "x,job=other", "a\nb", "$HOME"):
            with self.subTest(job=job), self.assertRaises(ValueError):
                nc.Trial(job)
        for x, y in (("1", "1"), ("1.0000", "1.0003"), ("1.00001", "1.0003,mirror=yes")):
            with self.subTest(x=x, y=y), self.assertRaises(ValueError):
                nc.Trial("board", x, y)

    def test_registration_transform_is_limited_to_verified_original_scale(self):
        for mirror, angle in (("yes", "0"), ("no", "90"), ("yes", "90")):
            trial = nc.Trial(mirror=mirror, angle=angle)
            expected = nc.Trial().register.replace("mirror=no,angle=0", f"mirror={mirror},angle={angle}")
            with self.subTest(mirror=mirror, angle=angle):
                self.assertEqual(trial.register, expected)
                with self.assertRaises(ValueError):
                    nc.Trial("board", "1.00001", "1.0003", mirror=mirror, angle=angle)
        for mirror, angle in (("no", "45"), ("yes", "-90"), ("no", 90), ("yes", "90,xoff=1"),
                              (True, "0"), ("yes\nexit", "0")):
            with self.subTest(mirror=mirror, angle=angle), self.assertRaises(ValueError):
                nc.Trial(mirror=mirror, angle=angle)

    def test_registration_readback_distinguishes_rotation_from_mirror(self):
        self.probe()
        trial = nc.Trial(mirror="yes", angle="90")
        body = nc.prepare_nc(self.root, "export", trial=trial).read_text("ascii")
        self.assertIn("COM " + trial.register + "\n", body)
        self.export_path.write_bytes(_responses(body, _EXPORT))
        self.assertTrue(nc.read_nc(self.root, "export", trial=trial)["ok"])
        with self.assertRaisesRegex(ValueError, "约定"):
            nc.read_nc(self.root, "export", trial=nc.Trial(angle="90"))
        self.export_path.write_bytes(_responses(body.replace("angle=90", "angle=0"), _EXPORT))
        self.assertIn("register", nc.read_nc(self.root, "export", trial=trial)["error"])

    def test_rotated_dependency_is_verified_and_synced_before_opening_panel(self):
        self.probe()
        steps = self.matrix.parent.parent / "steps"
        for step in ("pnl", "set", "edit_rot45"):
            (steps / step).mkdir(parents=True)
        (steps / "pnl/stephdr").write_bytes(b" NAME=SET\n")
        (steps / "set/stephdr").write_bytes(b" NAME=EDIT_ROT45\n")
        attrs = steps / "edit_rot45/attrlist"
        trial = nc.Trial(dependent="edit_rot45")
        attrs.write_bytes(b".rotated_of = other\n")
        with self.assertRaisesRegex(ValueError, "旋转"):
            nc.prepare_nc(self.root, "export", trial=trial)
        good = (b".rotated_of = edit\n.source_name = edit\n.rotation_angle = 45.000000\n"
                b".transform_data = 45 0 0 0\n")
        for bad in (good.replace(b"name = edit", b"name = other"), good.replace(b"45.0", b"90.0"),
                    good.replace(b"45 0", b"45 1"), good + b".rotated_of = edit\n"):
            attrs.write_bytes(bad)
            with self.subTest(attrs=bad), self.assertRaisesRegex(ValueError, "旋转"):
                nc.prepare_nc(self.root, "export", trial=trial)
        attrs.write_bytes(good)
        script = nc.prepare_nc(self.root, "export", trial=trial).read_text("ascii")
        self.assertLess(script.index("COM update_dependent_step,job=2s43456a0,step=edit_rot45"),
                        script.index("COM open_entity"))
        self.export_path.write_bytes(_responses(script, _EXPORT, {"sync": 48025}))
        result = nc.read_nc(self.root, "export", trial=trial)
        self.assertFalse(result["ok"])
        self.assertIn("48025", result["error"])
        with self.assertRaises(ValueError):
            nc.Trial(dependent="edit_rot45,job=else")

    def test_mixed_panel_checks_both_rotated_sources_before_sending_any_sync(self):
        self.probe()
        pair = ("edit1_rot80", "edit2_rot10")
        trial = nc.Trial(dependent=pair)
        for bad in (pair[0], pair[::-1], (pair[0], pair[0]), ("edit1_rot80", "edit2_rot11"), list(pair)):
            with self.subTest(dependent=bad), self.assertRaises(ValueError):
                nc.Trial(dependent=bad)
        for extra in ({"x": "1.00001", "y": "1.0003"}, {"angle": "90"}, {"mirror": "yes"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                nc.Trial(dependent=pair, **extra)
        steps = self.matrix.parent.parent / "steps"
        for step in ("pnl", "set1", "set2", *pair):
            (steps / step).mkdir(parents=True)
        panel = steps / "pnl/stephdr"
        panel.write_bytes(b"NAME=SET1\nNAME=SET2\n")
        for i, name in enumerate(pair, 1):
            source, angle = name.split("_rot")
            group = steps / f"set{i}/stephdr"
            group.write_text(f"NAME={name.upper()}\n", "ascii")
            attrs = steps / name / "attrlist"
            attrs.write_text(f".rotated_of = {source}\n.source_name = {source}\n"
                             f".rotation_angle = {angle}.0\n.transform_data = {angle} 0 0 0\n", "ascii")
        for path, bad in ((panel, b"NAME=SET1\n"), (panel, b"NAME=SET1\nNAME=SET2\nNAME=SET3\n"),
                          (group, b"NAME=EDIT1_ROT80\n"), (group, b"NAME=EDIT2_ROT10\nNAME=EDIT2_ROT20\n"),
                          (attrs, attrs.read_bytes().replace(b"edit2", b"edit1"))):
            original = path.read_bytes()
            path.write_bytes(bad)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "旋转"):
                nc.prepare_nc(self.root, "export", trial=trial)
            self.assertFalse((self.root / "sys/scripts/lab_export.csh").exists())
            path.write_bytes(original)
        body = nc.prepare_nc(self.root, "export", trial=trial).read_text("ascii")
        self.assertEqual(re.findall(r"^COM update_dependent_step,job=2s43456a0,step=(\w+)$", body, re.M), list(pair))
        self.assertLess(body.index("step=edit2_rot10"), body.index("COM open_entity"))
        self.export_path.write_bytes(_responses(body, _EXPORT))
        self.assertTrue(nc.read_nc(self.root, "export", trial=trial)["ok"])
        for failed in ({"sync": 5}, {"sync2": 5}):
            self.export_path.write_bytes(_responses(body, _EXPORT, failed))
            self.assertFalse(nc.read_nc(self.root, "export", trial=trial)["ok"])

    def test_confirmation_requires_both_expected_layer_and_set_in_drawing_context(self):
        case = SimpleNamespace(current="board dwg fr4-1-2-f01")
        commands = {"confirm": "COM ncd_get_current"}
        head = b"start\nsend confirm COM ncd_get_current\nconfirm 0 board dwg fr4-1-2-f01_ "
        good = head + b"fr4-1-2-f01_\nfinish\n"
        self.assertTrue(nc._parse(good, commands, "export", case)["ok"])
        for bad in (head + b"f01_\nfinish\n", good.replace(b"dwg", b"pnl"),
                    good.replace(b"fr4-1-2-f01_", b"fr4-3-f01_", 1)):
            self.assertFalse(nc._parse(bad, commands, "export", case)["ok"])

    def test_first_error_kept_and_secondary_cleanup_failure_identified(self):
        script = self.export()
        self.export_path.write_bytes(_responses(script, _EXPORT, {"machine": 402003, "delete": 81},
                                                skip=("mm1", "auto", "register", "generate", "export",
                                                      "summary", "table")))
        result = nc.read_nc(self.root, "export")
        self.assertFalse(result["ok"])
        self.assertIn("402003", result["error"])
        self.assertIn("delete_layer", result["errors"][1])

    def test_interrupted_and_altered_records_cannot_pass(self):
        script = self.export()
        good = _responses(script, _EXPORT)
        pending = good[:good.index(b"\r\nexport 0")]
        self.export_path.write_bytes(pending)
        result = nc.read_nc(self.root, "export")
        self.assertFalse(result["finished"])
        self.assertIn("export", result["error"])
        self.assertIsNone(result["commands"][-1]["status"])
        for bad in (good.replace(b"job=2s43456a0", b"job=other", 1), good.replace(b"finish", b""),
                    good.replace(b"status", b"") + b"finish\n",
                    good.replace(b"work_check 0 f01", b"work_check 0 other"), b""):
            self.export_path.write_bytes(bad)
            self.assertFalse(nc.read_nc(self.root, "export")["ok"])

    def test_report_failures_separate_from_nc_status(self):
        script = self.export()
        self.export_path.write_bytes(_responses(script, _EXPORT, {"tools": 133, "summary": 7}))
        result = nc.read_nc(self.root, "export")
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["warnings"]), 2)
        self.assertIn("status=133", result["warnings"][0])
