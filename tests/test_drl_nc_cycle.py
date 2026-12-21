"""合成一次完整的五次配刀与输出，覆盖两个版本的临时文件生命周期。"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from scripts.drl_run_check import check_runs
from test_drl_nc_report import _COMMANDS, _DRL, _META, _OUTPUT, _STATION, _SUMMARY, _TABLE, _TRANSCRIPT


def _fields(data):
    return "".join(f"set {key}=({' '.join(values)})\n" for key, values in data.items()).encode()


def _make(folder, lt=False):
    reports = folder / "reports"
    reports.mkdir(parents=True)
    blocks = folder / "blocks"
    blocks.mkdir()
    calls = []
    machine = "lt_excellon" if lt else "xytd_excellon_proto"
    meta = dict(_META, machine=machine, calls=calls, job="demo", layer="f01_", ncset="f01_", step="pnl",
                revision="test", drlopti=True)
    names = [f"genflex{100 + i}.113" for i in range(17)]
    paths = ["D:/lab/sample/lt/tmp/" + name for name in names]
    events = [[1, "start.watch"]]
    for n in range(6):
        pos = f"{n + 1:03d}"
        start = 2 * n
        hook = "set_table" if n < 5 else "out_file"
        call = dict(hook=hook, argv=paths[start:start + (2 if n < 5 else 1)], exit_code=0, program_exit_code=0)
        calls.append(call)
        group = names[start:start + (2 if n < 5 else 3)]
        if lt:
            events.extend([[1, group[0]], [2, group[0]]])
            group = group[1:]
        events.extend([[action, name] for action in (1, 2) for name in group])
        if n == 5:
            break
        call.update(evidence_dir=pos, diameters_mm=["1", "1", ".201"])
        d = folder / pos
        d.mkdir()
        data = dict(ncMACHINE=(machine,), ncLAYER=("f01_",), ncSET=("f01_+1" if n in (1, 3) else "f01_",),
                    ncTHICKNESS=("0",), ncSIZE=("1000", "1000", "201"), ncFINISH_SIZE=("1000", "1000", "201"),
                    ncSHAPE=("hole", "slot", "hole"), ncSLOTLEN=("0", "1000", "0"),
                    ncTYPE=("Plate",) * 3, ncCOUNT=("1",) * 3)
        (d / "set_table.csh").write_bytes(_fields(data))
        (d / "set_table.txt").write_bytes(_TABLE)
        (d / "set_table.log").write_bytes(b"ok\n")
    events.append([1, "stop.watch"])
    output = dict(_OUTPUT, ncMACHINE=(machine,), ncLAYER=("f01_",), ncSET=("f01_",), ncSTAGE=("1",),
                  ncSPLIT=("1",), ncNUM_STAGES=("1",), ncNUM_SPLITS=("1",), ncTOOL_SIZE2=(".2010", "1.0000"),
                  ncHEADER_PATH=paths[11:12], ncEOF_PATH=paths[12:13], ncTOOL_NIBBLE=("no", "no"),
                  ncTOOL_SLOT=("no", "yes"),
                  ncTOOL_CHANGE=paths[13:15], ncTOOL_FINISH=paths[15:17])
    (folder / "run.json").write_text(json.dumps(meta), encoding="utf8")
    (folder / "out_file.csh").write_bytes(_fields(output))
    (folder / "out_file.log").write_bytes(b"ok\n")
    raw = "".join(line.text + line.ending for line in _DRL.lines).encode()
    (folder / "output.DRL").write_bytes(raw)
    (blocks / names[11]).write_bytes(raw[:raw.index(b"T01\n")])
    (blocks / names[12]).write_bytes(b"M30\r\n")
    snapshot = dict(before={names[10]: [1, 1, 1]}, after={name: [1, 1, 1] for name in names[11 if lt else 10:13]})
    snapshot["after"][names[11]] = [2, raw.index(b"T01\n"), 2]
    snapshot["after"][names[12]] = [3, 5, 3]
    (reports / "events.json").write_text(json.dumps(dict(events=events, errors=[])), encoding="utf8")
    (reports / "tmp.json").write_text(json.dumps(snapshot), encoding="utf8")
    (reports / "station.log").write_bytes(_STATION)
    (reports / "summary.txt").write_bytes(_SUMMARY)
    (reports / "tools-mm.txt").write_bytes(_fields(dict(
        gTOOLcount=("1",) * 3, gTOOLshape=("hole", "slot", "hole"), gTOOLtype=("plated",) * 3,
        gTOOLdrill_size=("1000", "1000", "201"), gTOOLfinish_size=("1000", "1000", "201"))))
    (reports / "table.txt").write_bytes(_fields(dict(
        ncrepTOOL=("1", "2", "2"), ncrepSIZE=("201", "1000", "1000"), ncrepHITS=("1",) * 3,
        ncrepTYPE=("Plate",) * 3, ncrepSHAPE=("hole", "hole", "slot"), ncrepSTEP=(".overlay",) * 3,
        ncrepFINISH_SIZE=("201", "1000", "1000"))))
    commands = (
        ("select", "ncset_cur,ncset=,layer=f01_,step=pnl,job=demo"),
        ("set", "ncset_cur,ncset=f01_,layer=f01_,step=pnl,job=demo"),
        ("confirm", "ncd_get_current"), ("machine", f"ncd_set_machine,thickness=0,machine={machine}"),
        ("mm1", "ncset_units,units=mm"), ("auto", "ncd_auto_all,create_drill=no"),
        ("register", "ncd_register,xscale=1.00001,yscale=1.0003,version=1,angle=0,mirror=no,xorigin=0,"
                     "yorigin=0,xoff=0,yoff=0,xscale_o=0,yscale_o=0"), ("generate", "ncd_cre_drill"))
    body = "start\n"
    for label, cmd in commands:
        body += f"send {label} COM {cmd}\n"
        for i in {"machine": (1, 2), "auto": (3, 4), "generate": (5, 6)}.get(label, ()):
            (reports / f"{i:03d}.pending").write_bytes(body.encode())
        body += label + (" 0 demo pnl f01_ f01_\n" if label == "confirm" else " 0 \n")
    (reports / "lab_export.txt").write_bytes(body.encode() + _TRANSCRIPT + b"finish\n")
    (folder / "trace.log").write_bytes("".join(f"COM {cmd} status=0\n" for _, cmd in commands).encode()
                                       + b"COM " + _COMMANDS[0] + b" status=0\n")


class CycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "sample"
        self.reports = self.root / "reports"
        _make(self.root)

    def issues(self):
        return "\n".join(check_runs(self.root, reports=True).issues)

    def test_full_evidence_required_for_alternating_set_and_unused_paths(self):
        for root in (self.root, self.root.parent / "lt"):
            if root != self.root:
                _make(root, lt=True)
            self.assertEqual(len(check_runs(root).issues), 6)
            report = check_runs(root, reports=True)
            self.assertEqual(report.issues, [])
            self.assertIn("4 个换刀", "\n".join(report.details))

    def test_alternation_is_exact_and_out_file_must_return_to_original(self):
        for name in ("001/set_table.csh", "002/set_table.csh", "out_file.csh"):
            path = self.root / name
            raw = path.read_bytes()
            orig, other = b"ncSET=(f01_)", b"ncSET=(f01_+1)"
            path.write_bytes(raw.replace(orig, other) if orig in raw else raw.replace(other, orig))
            self.assertIn("ncSET", self.issues())
            path.write_bytes(raw)

    def test_other_call_status_or_mismatched_prefix_prevents_set_and_block_exemptions(self):
        for name, old, new in (("reports/004.pending", b"auto COM", b"other COM"),
                               ("reports/lab_export.txt", b"auto 0", b"auto 1"),
                               ("trace.log", b"xscale=1.00001", b"xscale=1.0000"),
                               ("run.json", b'"program_exit_code": 0', b'"program_exit_code": 2')):
            path = self.root / name
            raw = path.read_bytes()
            path.write_bytes(raw.replace(old, new, 1))
            issues = self.issues()
            self.assertIn("调用时序未核实", issues)
            self.assertIn("配刀 002 set_table.csh ncSET", issues)
            self.assertIn("非空路径缺少对应分块", issues)
            path.write_bytes(raw)

    def test_missing_or_short_lived_blocks_and_invalid_event_streams_are_not_ignored(self):
        path = self.reports / "events.json"
        original = json.loads(path.read_bytes())
        events = original["events"]
        for rows in (events[1:], events[:-1], events[:4] + events[5:],
                     events[:-1] + [[1, "GENFLEX113.113"], [2, "genflex113.113"]] + events[-1:],
                     events[:-1] + [[4, "renamed"]] + events[-1:]):
            path.write_text(json.dumps(dict(events=rows, errors=[])), encoding="utf8")
            self.assertIn("非空路径缺少对应分块", self.issues())
        path.write_text(json.dumps(dict(events=events, errors=["overflow"])), encoding="utf8")
        self.assertIn("目录监测报错", self.issues())

    def test_conflicting_snapshot_wrong_pid_and_missing_head_stay_visible(self):
        snap = self.reports / "tmp.json"
        data = json.loads(snap.read_bytes())
        data["after"]["genflex112.113"][1] = 4
        snap.write_text(json.dumps(data), encoding="utf8")
        self.assertIn("头尾字节数与成品不符", self.issues())
        data["after"]["genflex112.113"][1] = 5
        data["after"]["genflex113.113"] = [1, 2, 3]
        snap.write_text(json.dumps(data), encoding="utf8")
        self.assertIn("快照", self.issues())
        (self.root / "blocks/genflex111.113").unlink()
        path = self.root / "out_file.csh"
        path.write_bytes(path.read_bytes().replace(b"genflex113.113", b"genflex113.114"))
        issues = self.issues()
        self.assertIn("PID 不符", issues)
        self.assertIn("ncHEADER_PATH 非空路径缺少", issues)

    def test_missing_and_hardlinked_evidence_is_never_silently_used(self):
        path = self.reports / "003.pending"
        path.unlink()
        self.assertIn("调用时序未核实", self.issues())
        os.link(self.reports / "004.pending", path)
        self.assertIn("拒绝链接", self.issues())
