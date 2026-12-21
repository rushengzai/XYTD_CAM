"""合成 LT 完整实录与隔离站单层结果。测试不启动 Genesis，不读取真实工单。"""

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.drl_lab_nc import Trial, _script
from scripts.drl_phase4_acceptance import reconcile
from scripts.drl_phase4_pair import build_reference, drill_matrix, verify_pair
from scripts.drl_phase4_sources import archive_revision
from test_drl_lab_nc import _EXPORT, _responses
from test_drl_nc_cycle import _make
from test_drl_station_baseline import _change, _snapshot


def _write(path, obj):
    path.write_text(json.dumps(obj), "ascii")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).absolute()
        self.lt = base / "20261220_C4P01a/lt/evidence"
        _make(self.lt, lt=True)
        _change(self.lt, b"D:/lab/sample/lt/evidence", self.lt.as_posix().encode())
        _change(self.lt, b"sample", b"20261220_C4P01a")
        self.archive = base / "demo.tgz"
        with tarfile.open(self.archive, "w:gz") as tar:
            item = tarfile.TarInfo("demo/misc/info")
            item.size = 4
            tar.addfile(item, io.BytesIO(b"test"))
            item = tarfile.TarInfo("demo/matrix/matrix")
            item.size = len(b"    NAME=F01\n")
            tar.addfile(item, io.BytesIO(b"    NAME=F01\n"))
        self.history = base / "历史成品.DRL"
        self.history.write_bytes((self.lt / "output.DRL").read_bytes())
        self.params = dict(job="demo", archive_sha256=_sha(self.archive), history_sha256=_sha(self.history),
                           xscale="1.00001", yscale="1.0003")
        (self.lt.parent / "archive.sha256").write_bytes(_sha(self.archive).encode())
        self.trial = Trial("demo", "1.00001", "1.0003")
        _change(self.lt, b'"revision": "test"', b'"revision": "' + archive_revision(self.archive).encode() + b'"')
        script, commands = _script(self.lt.parent, "export", 1, "lt_excellon", self.trial)
        answers = dict(_EXPORT, editor="0", confirm="demo pnl f01_ f01_")
        data = _responses(script.decode(), answers).replace(b"group=17", b"group=0")
        reports = self.lt / "reports"
        (reports / "lab_export.txt").write_bytes(data)
        for i, label in enumerate(("machine", "machine", "auto", "auto", "generate", "generate"), 1):
            start = data.index(f"send {label} ".encode())
            (reports / f"{i:03d}.pending").write_bytes(data[:data.index(b"\r\n", start) + 2])
        labels = list(commands)
        nc = labels[labels.index("select"):labels.index("export") + 1]
        (self.lt / "trace.log").write_bytes("".join(commands[k] + " status=0\n" for k in nc).encode())
        self.run_id = "20261220_DV40"
        self.root = base / self.run_id / "lt"

    def build(self, **params):
        return build_reference(self.lt, self.archive, self.history, **dict(self.params, **params))

    def test_lt_reference_is_independent_read_only_and_includes_full_tables_and_reports(self):
        old = _snapshot(self.lt.parent.parent.parent)
        ref = self.build()["ref"]
        self.assertEqual(ref["operations"], 3)
        self.assertEqual(ref["slots"], 1)
        self.assertEqual(ref["revision_sha256"], archive_revision(self.archive))
        self.assertEqual(ref["diameters"], [["1", "1", ".201"]] * 5)
        for key, name in (("tool_report", "tools-mm.txt"), ("nc_table", "table.txt"), ("summary", "summary.txt")):
            self.assertEqual(ref[key + "_sha256"], _sha(self.lt / "reports" / name))
        self.assertEqual(_snapshot(self.lt.parent.parent.parent), old)

    def test_lt_reference_rejects_wrong_input_or_mismatched_history_even_with_same_counts(self):
        for changes in (dict(xscale="1.0000"), dict(step="edit"), dict(job="other"),
                        dict(history_sha256="0" * 64), dict(archive_sha256="1" * 64)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.build(**changes)
        self.history.write_bytes(self.history.read_bytes().replace(b"X1.000", b"X1.001"))
        with self.assertRaisesRegex(ValueError, "历史件"):
            self.build(history_sha256=_sha(self.history))
        self.history = self.lt / "output.DRL"
        with self.assertRaisesRegex(ValueError, "独立"):
            self.build()

    def test_no_reference_from_proto_wrong_revision_or_incomplete_reports(self):
        for name, before, after in (("run.json", b"lt_excellon", b"xytd_excellon_proto"),
                                    ("run.json", archive_revision(self.archive).encode(), b"0" * 64),
                                    ("reports/001.pending", b"send ", b"bad "),
                                    ("reports/lab_export.txt", b"close 0 ", b"close 1 ")):
            path = self.lt / name
            original = path.read_bytes()
            self.assertIn(before, original)
            path.write_bytes(original.replace(before, after))
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.build()
            path.write_bytes(original)

    def test_original_drill_layer_is_preserved_and_temporary_layers_are_rejected(self):
        path = self.root / "fw/jobs/demo/matrix/matrix"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"    NAME=F01\r\n    NAME=F02-JG\r\n    OLD_NAME=F02\r\n")
        self.assertEqual(drill_matrix(self.root, "demo"), ["f01", "f02-jg"])
        for value in (b"F01_", b"F01+++", b"F02", b"F01", b"F02-JG"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                path.write_bytes(b"    NAME=F01\n    NAME=F02-JG\n    NAME=" + value + b"\n")
                drill_matrix(self.root, "demo")

    def station(self, steps=("edit", "pnl"), dependencies=()):
        self.entry = dict(self.build(), run_id=self.run_id)
        self.entry["dependencies"] = list(dependencies)
        ref = self.entry["ref"]
        ref["modules_sha256"] = "f" * 64
        logs = self.root / "logs"
        reports = self.root / "evidence/reports"
        job = self.root / "fw/jobs/demo/misc"
        target = self.root / "evidence/delivery/A0/DRL/DEMO F01 X+0.1Y+3.0.DRL"
        for folder in (logs, reports, job, target.parent, self.root / "tmp"):
            folder.mkdir(parents=True)
        (self.root / "archive.sha256").write_bytes(_sha(self.archive).encode())
        (job / "info").write_bytes(b"test")
        (job.parent / "matrix").mkdir()
        (job.parent / "matrix/matrix").write_bytes(b"    NAME=F01\n")
        target.write_bytes(self.history.read_bytes())
        (reports / "generated0.DRL").write_bytes(self.history.read_bytes())
        for name in ("tools-mm.txt", "summary.txt", "table.txt"):
            (reports / name).write_bytes((self.lt / "reports" / name).read_bytes())
        result = dict(ok=True, exported_files=[target.name], sorted_paths=[target.as_posix()])
        service = dict(runner=42, generated=[_sha(target)], digests=[_sha(target)], files=[target.name],
                       result=result, register=[self.trial.register], matrix=["f01"], staging=[],
                       blocked_before_com=3, dedup=len(steps))
        self.checks = dict(issues=[], calls=6, python_pids=list(range(100, 106)), runner=42)
        for k in ("table_inputs_sha256", "table_results_sha256", "output_options_sha256", "header_sha256",
                  "eof_sha256", "drl_sha256", "drl_bytes"):
            self.checks[k] = ref[k]
        self.audit = dict(issues=[], nonzero=[], captures=6, python=12, observed=50, exited=50)
        summary = dict(issues=[], revision=True, initial_sessions=0, sessions=1, final_sessions=0,
                       license_delta=[1, 1], original_machines=38, gfx_pid=11, get_pid=12, processes={},
                       checks=self.checks, audit=self.audit, service=service,
                       temp_names=dict(arguments=11, blocks=2, total=13, events=[], other=[]))
        _write(logs / "summary.json", summary)
        _write(logs / "service.json", service)
        _write(logs / "module_samples.json",
               dict(hits={"42": 1}, images={"42": ["d:/python38.dll"]}, unexpected=[], errors=[]))
        (logs / "pass.txt").write_bytes(b"SERVICE_OK")
        folder = reports.as_posix()
        commands = []
        for step in steps:
            commands.extend([
                f"open_entity,name={step},type=step,iconic=no,job=demo",
                "affected_layer,affected=no,mode=all", "affected_layer,affected=yes,mode=single,name=f01",
                "clear_layers", "chklist_single,show=no,action=valor_dfm_nfpr",
                "chklist_cupd,params=((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)"
                "(pp_drill=PTH;NPTH;Via;PTH - Pressfit;Via - Laser;Via - Photo)"
                "(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove)),mode=regular,nact=1,chklist=valor_dfm_nfpr",
                "chklist_run,area=global,nact=1,chklist=valor_dfm_nfpr",
                "affected_layer,affected=no,mode=all", "chklist_close,mode=hide,chklist=valor_dfm_nfpr",
                "delete_layer,layer=f01+++",
            ])
        commands.extend(f"update_dependent_step,job=demo,step={dep}" for dep in dependencies)
        commands.extend([
            "open_entity,name=pnl,type=step,iconic=no,job=demo",
            "flatten_layer,target_layer=f01_,source_layer=f01",
            f"info,out_file={folder}/tools-mm.txt,write_mode=replace,units=mm,args= -t layer -e demo/pnl/f01_ -d TOOL -o break_sr",
            "ncset_cur,ncset=,layer=f01_,step=pnl,job=demo", "ncset_cur,ncset=f01_,layer=f01_,step=pnl,job=demo",
            "ncd_set_machine,thickness=0,machine=xytd_excellon_proto", "ncset_units,units=mm",
            "ncd_auto_all,create_drill=no", self.trial.register, "ncd_cre_drill",
            f"ncd_ncf_export,stage=1,name={target.name},dir={self.root.as_posix()}/tmp/xytd_export_demo,split=1",
            f"ncd_tool_sum_report,stage=1,split=1,path={folder}/summary.txt",
            f"ncd_tools_table,stage=1,split=1,path={folder}/table.txt", "delete_layer,layer=f01_"])
        wire = [["VOF", "", []]]
        for cmd in commands:
            if cmd.startswith("open_entity,"):
                wire.extend([["COM", cmd, ["0", " 17 "]], ["AUX", "set_group,group=17", ["0", ""]]])
            else:
                wire.append(["COM", cmd, ["0", ""]])
        wire.append(["VON", "", []])
        (logs / "wire.jsonl").write_text("".join(json.dumps(row) + "\n" for row in wire), "ascii")
        # 现场采集器不随项目提供。模拟其复验返回，宿主和客户机的其余证据均在磁盘独立取证。
        modules = dict(svverify=SimpleNamespace(verify=lambda *args: dict(self.checks)),
                       svcheck=SimpleNamespace(inspect_run=lambda *args: self.audit))
        mock = patch.dict("sys.modules", modules)
        mock.start()
        self.addCleanup(mock.stop)
        return target

    def verify(self):
        return verify_pair(self.entry, self.root, run_id=self.run_id)

    def test_same_counts_wrong_step_layer_checklist_or_group_cannot_pass(self):
        self.station()
        self.verify()
        path = self.root / "logs/wire.jsonl"
        original = path.read_bytes()
        for before, after in ((b"name=edit", b"name=orig"), (b"name=edit", b"name=pnl"),
                              (b"job=demo", b"job=other"), (b"group=17", b"group=9"),
                              (b"single,name=f01", b"single,name=f02-jg"),
                              (b"affected=no,mode=all", b"affected=yes,mode=all"),
                              (b"pp_delete=Duplicate", b"pp_delete=All"),
                              (b"chklist_run,area=global", b"chklist_run,area=profile")):
            with self.subTest(after=after):
                self.assertIn(before, original)
                path.write_bytes(original.replace(before, after, 1))
                with self.assertRaises(ValueError):
                    self.verify()

    def test_wire_requires_scoped_commands_and_ordered_synchronization(self):
        self.station(dependencies=("edit_rot45", "edit_rot90"))
        self.verify()
        path = self.root / "logs/wire.jsonl"
        rows = path.read_bytes().splitlines(keepends=True)
        a, b = [i for i, row in enumerate(rows) if b"update_dependent_step" in row]
        flatten = next(i for i, row in enumerate(rows) if b"flatten_layer" in row)
        for changed in (rows[1:], rows[:-1], rows[:1] + rows, rows + rows[-1:],
                        [rows[-1]] + rows[1:-1] + [rows[0]], rows[:a] + rows[b:a-1:-1] + rows[b+1:],
                        rows[:1] + rows[a:b+1] + rows[1:a] + rows[b+1:],
                        rows[:a] + rows[b+1:flatten+1] + rows[a:b+1] + rows[flatten+1:],
                        rows[:3] + rows[4:]):
            with self.subTest(prefix=changed[:2]):
                path.write_bytes(b"".join(changed))
                with self.assertRaises(ValueError):
                    self.verify()

    def test_mixed_panel_requires_independently_selected_steps_in_exact_order(self):
        steps = ("pcs-2", "edit", "pnl")
        self.station(steps)
        with self.assertRaisesRegex(ValueError, "清重孔次数"):
            self.verify()
        approved = self.build(dedup_steps=steps)
        self.entry["dedup_steps"] = approved["dedup_steps"]
        self.assertEqual(self.verify()["job"], "demo")
        self.entry["dedup_steps"] = ["edit", "pcs-2", "pnl"]
        with self.assertRaisesRegex(ValueError, "清孔工单"):
            self.verify()
        for bad in ([], "edit", ["orig", "pnl"], ["edit", "edit", "pnl"], ["pnl", "edit"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.build(dedup_steps=bad)

    def test_alias_must_be_explicit_even_if_count_matches_history(self):
        self.station(("pcs", "pnl"))
        with self.assertRaisesRegex(ValueError, "清孔工单"):
            self.verify()
        self.entry["dedup_steps"] = self.build(dedup_steps=("pcs", "pnl"))["dedup_steps"]
        self.assertEqual(self.verify()["job"], "demo")

    def test_host_receipt_needs_independent_evidence_and_the_right_variant(self):
        self.station()
        receipt = self.verify()
        raw = json.dumps(receipt, ensure_ascii=True, sort_keys=True, indent=2).encode("ascii")
        record = dict(job="DEMO", lt_run_id=receipt["lt_run_id"], run_id=self.run_id,
                      history_sha256=_sha(self.history), receipt_sha256=hashlib.sha256(raw).hexdigest())
        original = dict(kind="original", sha256="a" * 64, differences={},
                        directed_sha256="geom", source_directed_sha256="geom")
        scaled = dict(kind="scaled", sha256=_sha(self.history), path=str(self.history),
                      unverified=None, duplicate_hits=0, source_hits=3, hits=3, slots=1,
                      tools=receipt["tool_count"], bytes=receipt["drl_bytes"], scale=["1.00001", "1.0003"],
                      differences={"rounding_delta": 1})
        row = dict(job="DEMO", family="D", issues=[], control=None, variants=[original, scaled],
                   archive=dict(path=str(self.archive), sha256=_sha(self.archive),
                                revision_sha256=archive_revision(self.archive)))
        lab = self.archive.parent
        self.assertEqual(reconcile([row], [], lab)["matched"], 0)
        report = reconcile([row], [record], lab)
        self.assertEqual(report["matched"], 1, report)
        self.assertEqual(report["jobs"][0]["verified"][0]["receipt"], receipt)
        for changed in (dict(run_id="20261220_DV16"), dict(run_id="20261220_DV42"),
                        dict(history_sha256="1"*64), dict(receipt_sha256="0"*64)):
            self.assertEqual(reconcile([row], [dict(record, **changed)], lab)["matched"], 0)
        for rows, records in (([row, row], []), ([dict(row, control="反例")], []),
                              ([row], [record, record]), ([row], [dict(record, job="OTHER")])):
            with self.assertRaises(ValueError):
                reconcile(rows, records, lab)
        scaled["differences"] = {"missing": 1}
        self.assertEqual(reconcile([row], [record], lab)["matched"], 0)
        scaled["differences"] = {}
        (self.lt / "reports/table.txt").write_bytes(b"changed")
        self.assertEqual(reconcile([row], [record], lab)["matched"], 0)

    def test_recheck_binds_approved_id_job_and_reports_and_rejects_previous_rounds(self):
        target = self.station()
        old = _snapshot(self.root)
        self.assertEqual(self.verify()["delivery_sha256"], _sha(target))
        self.assertEqual(old, _snapshot(self.root))
        for invalid in ("20261220_DV16", "20261220_DV41", self.entry["lt_run_id"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                verify_pair(self.entry, self.root, run_id=invalid)
        for key, value in (("run_id", "20261220_DV41"), ("history_sha256", "e" * 64), ("job", "other")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_pair(dict(self.entry, **{key: value}), self.root, run_id=self.run_id)
        ref = self.entry["ref"]
        for changes in (dict(mirror="yes"), dict(angle="90"), dict(yscale="1.0002"), dict(extra="1")):
            changed = dict(ref, options=dict(ref["options"], **changes))
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "注册"):
                verify_pair(dict(self.entry, ref=changed), self.root, run_id=self.run_id)
        with self.assertRaisesRegex(ValueError, "分块"):
            verify_pair(dict(self.entry, ref=dict(ref, header_sha256="f"*64)), self.root, run_id=self.run_id)
        self.checks["issues"].append("bad table")
        with self.assertRaisesRegex(ValueError, "配刀"):
            self.verify()
        self.checks["issues"].clear()
        self.audit["nonzero"].append("unexpected")
        with self.assertRaisesRegex(ValueError, "进程"):
            self.verify()

    def test_rejects_report_delivery_or_source_changes_without_trusting_logged_digests(self):
        target = self.station()
        for path in (target, self.root / "fw/jobs/demo/misc/info", self.root / "archive.sha256",
                     *(self.root / "evidence/reports").iterdir()):
            old = path.read_bytes()
            path.write_bytes(old + b"!")
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.verify()
            path.write_bytes(old)
        (target.parent / ".xytd_drl.txn").write_bytes(b"pending")
        with self.assertRaisesRegex(ValueError, "事务"):
            self.verify()

    def test_rejects_missing_status_wrong_registration_report_path_and_incomplete_shutdown(self):
        self.station()
        for filename, src, dst in (("wire.jsonl", b'xscale=1.00001', b'xscale=1.0001'),
                                   ("wire.jsonl", b'/tools-mm.txt', b'/unrelated.txt'),
                                   ("wire.jsonl", b'["0", ""]', b'[]'),
                                   ("summary.json", b'"final_sessions": 0', b'"final_sessions": 1'),
                                   ("module_samples.json", b'd:/python38.dll', b'c:/other.lt.exe')):
            path = self.root / "logs" / filename
            original = path.read_bytes()
            self.assertIn(src, original)
            path.write_bytes(original.replace(src, dst, 1))
            with self.subTest(src=src), self.assertRaises(ValueError):
                self.verify()
            path.write_bytes(original)
        (self.root / "tmp/genflex111.12").touch()
        with self.assertRaisesRegex(ValueError, "残留"):
            self.verify()
