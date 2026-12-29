"""已实测双单位组合的 Hook 边界。刀组由同批 TOOL 生成，不使用历史工单或 DRL。"""

from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.drl_machine import MACHINE, MEASURED_PAIRS, ordered_sizes, output, table
from xytd_cam.modules.drl.machine_runtime import bind_rounds, machine_cycle, pin_measured_receipts
from xytd_cam.modules.drl.drl_machine_hook import _process, _source
from tests.temp_paths import temp_dir

if __package__:
    from .drl_lab_fixture import _f01_output, _panel, _table
else:
    from drl_lab_fixture import _f01_output, _panel, _table


def _fixture(text):
    source = (
        (201000, "Plate", 3, "hole", 201000),
        (15011 if text else 50012, "Plate", 13, "hole", 15012 if text else 50013),
        (40000, "Plate", 1, "hole", 40000),
        (40000, "Nplate", 81, "hole", 40000),
        (20100, "Plate", 8, "hole", 20100),
        (200000, "Plate", 6, "hole", 200000),
        (100000, "Plate", 4, "hole", 100000),
    )
    rows = {k: v[:1] * 7 if len(v) == 4 else v for k, v in _table().items()}
    ordered = ("201", "2010", "150.11", "400", "1000", "2000") if text else (
        "201", "2010", "400", "500.12", "1000", "2000")
    rows.update(ncMACHINE=(MACHINE,), ncSIZE=("201", "400", "400", ordered[2 if text else 3], "1000", "2000", "2010"),
                ncTYPE=("Plate", "Plate", "Nplate") + ("Plate",) * 4,
                ncCOUNT=("8", "1", "1" if text else "81", "13", "4", "6", "3"),
                ncSHAPE=("hole", "hole", "text" if text else "hole") + ("hole",) * 4,
                ncSLOTLEN=("0", "0", "0.51" if text else "0") + ("0",) * 4)
    rows["ncFINISH_SIZE"] = ("201", "-1", "0" if text else "-1", *rows["ncSIZE"][3:])
    out = dict(_f01_output(ordered), ncMACHINE=(MACHINE,),
               ncTOOL_HITS=("8", "3", *(("13", "82") if text else ("82", "13")), "4", "6"),
               ncTOOL_SIZE2=(".2010", "2.0100", *((".1501", ".4000") if text else (".4000", ".5001")),
                             "1.0000", "2.0000"))
    children = ("set",) if text else ("edit",) * 8
    out.update({k: v for k, v in _panel(children, ("0",) * len(children)).items() if k.startswith("ncS")})
    return source, rows, out


def _replace(data, key, index, value):
    col = data[key]
    return {**data, key: (*col[:index], value, *col[index + 1:])}


class MeasuredPairTests(unittest.TestCase):
    def _live(self, change=""):
        groups, rows, out = _fixture(False)
        header, end = output(out, source=groups)
        expected = sha256(table(rows, source=groups)).hexdigest()
        with temp_dir() as work:
            base = Path(work).resolve()
            (base / "test.DRL").write_bytes(header + end)
            with patch("xytd_cam.modules.drl.machine_runtime.temporary", return_value=base), \
                    machine_cycle(MACHINE, base, ("test.DRL",)):
                bind_rounds("", precise=groups)
                folder = next(base.glob("xytd_excellon_*"))
                proof = _source(folder)[1]
                for i in range(1, 7):
                    name = f"genflex{i}.113"
                    blocks = ["0" * 64 if change == "same wrong table" else expected] if i < 6 else [
                        sha256(b).hexdigest() for b in (header, end)]
                    record = dict(index=i, source=name, tools=proof, blocks=blocks, exact=ordered_sizes(groups),
                                  sizes=[201, 2010, 400, 500, 1000, 2000], input=str(i % 2) * 64,
                                  ncset="f01_+1" if i in (2, 4) else "f01_",
                                  hook="out_file" if i == 6 else "set_table")
                    (folder / (name + ".json")).write_text(json.dumps(record), "ascii")
                    if i % 2 == 0 and change != "no snapshots":
                        pin_measured_receipts(i)
                    if change == "early swap" and i == 2:
                        path = folder / "genflex1.113.json"
                        data = json.loads(path.read_bytes())
                        path.write_text(json.dumps({**data, "input": "9" * 64}), "ascii")
                if change == "all sessions":
                    for path in list(folder.glob("*.113.json")):
                        name = path.stem.replace(".113", ".114")
                        data = json.loads(path.read_bytes())
                        path.unlink()
                        (folder / (name + ".json")).write_text(json.dumps({**data, "source": name}), "ascii")

    def test_live_five_column_receipts_cannot_be_swapped_or_agree_on_wrong_tables(self):
        self._live()
        for change in ("no snapshots", "early swap", "all sessions", "same wrong table"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self._live(change)

    def test_order_uses_nc_units_not_displayed_or_tool_values(self):
        self.assertEqual(MEASURED_PAIRS, {50013: ("19.69", 50012), 15012: ("5.91", 15011)})
        for text in (False, True):
            source, rows, out = _fixture(text)
            middle = [15011, 40000] if text else [40000, 50012]
            order = [20100, 201000, *middle, 100000, 200000]
            self.assertEqual(ordered_sizes(source[::-1]), order)
            result = table(rows, source=source)
            self.assertEqual(result, table(dict(rows, ncSET=("f01_+1",)), source=source[::-1]))
            rank = 3 if text else 4
            raw = "150.11" if text else "500.12"
            self.assertEqual(result.splitlines(keepends=True)[3],
                             f"4 {raw} n regular 300 85 machine 1 sep 500 4 {raw} {rank} {rank} 400 \r\n".encode())
            self.assertEqual(result.splitlines()[1].split()[12], result.splitlines()[2].split()[12])
            declarations = b"T03C0.150\r\nT04C0.400\r\n" if text else b"T03C0.400\r\nT04C0.500\r\n"
            self.assertEqual(output(out, source=source), (
                b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C2.010\r\n" + declarations
                + b"T05C1.000\r\nT06C2.000\r\nDETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n", b"M30\r\n"))
            for fn, data in ((table, rows), (output, out)):
                with self.assertRaises(ValueError):
                    fn(data)
                with self.assertRaises(ValueError):
                    fn(data, source=tuple(row[:4] for row in source))

    def test_malformed_or_ambiguous_evidence_cannot_bind(self):
        source, rows, out = _fixture(False)
        for replacement in ((50012, "Plate", 13, "hole", 50012), (50013, "Plate", 13, "hole", 50013),
                            (50012, "Nplate", 13, "hole", 50013), (50012, "Plate", 13, "slot", 50013),
                            (50012, "Plate", 13, "hole", 15012), (50012, "Plate", True, "hole", 50013),
                            (50012, "Plate", 13, "hole", 50013.0), (50012, "Plate", 13, "hole")):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                ordered_sizes((source[0], replacement, *source[2:]))
        for bad in (source[:-1], source[1:], source + (source[1],), (*source[:-1], source[1]),
                    (*source[:-1], (15011, "Plate", 8, "hole", 15012)),
                    (*source[:-1], (50000, "Plate", 8, "hole", 50000)),
                    (*source[:2], (40000, "Plate", 2, "hole", 40000), *source[3:])):
            for fn, data in ((table, rows), (output, out)):
                with self.subTest(bad=bad, fn=fn), self.assertRaises(ValueError):
                    fn(data, source=bad)

    def test_no_extra_rounding_or_substitution_between_text_and_pads(self):
        for text in (False, True):
            source, rows, out = _fixture(text)
            tool = "150.12" if text else "500.13"
            for key, index, value in (("ncSIZE", 3, tool), ("ncFINISH_SIZE", 3, tool),
                                      ("ncFINISH_SIZE", 3, "-1"), ("ncSHAPE", 3, "slot"),
                                      ("ncCOUNT", 3, "12"), ("ncTYPE", 3, "Nplate"),
                                      ("ncCOUNT", 2, "81" if text else "1"), ("ncSLOTLEN", 2, "0.49"),
                                      ("ncSHAPE", 2, "hole" if text else "text"), ("ncFINISH_SIZE", 1, "400")):
                with self.subTest(text=text, key=key, index=index), self.assertRaises(ValueError):
                    table(_replace(rows, key, index, value), source=source)
            target = 2 if text else 3
            for key, index, value in (("ncTOOL_SIZE", target, tool), ("ncTOOL_SIZE", target, "150.10"),
                                      ("ncTOOL_SIZE2", target, ".1502" if text else ".5002"),
                                      ("ncTOOL_SLOT", target, "yes"), ("ncTOOL_HITS", target, "12"),
                                      ("ncTOOL_HITS", 5 - target, "81"), ("ncTOOL_NUM", target, "1"),
                                      ("ncSR_ANGLE", 0, "90"), ("ncSR_MIRROR", 0, "1"),
                                      ("ncSR_NAME", 0, "edit" if text else "set")):
                with self.subTest(text=text, key=key, index=index), self.assertRaises(ValueError):
                    output(_replace(out, key, index, value), source=source)

    def test_receipt_keeps_both_nc_and_display_precision(self):
        for text in (False, True):
            source, rows, out = _fixture(text)
            with temp_dir() as work:
                base = Path(work).resolve()
                folder = base / "receipts"
                folder.mkdir()
                proof = folder / "rounds.txt"
                proof.write_text(json.dumps(source), "ascii")
                self.assertEqual(_source(folder)[0], source)

                def local(i):
                    return base / f"genflex{i:x}.113"

                def args(i, data):
                    raw = "".join(f"set {k}=({' '.join(v)})\n" for k, v in data.items())
                    local(i).write_bytes(raw.encode("ascii"))
                    return "x" + local(i).as_posix()

                data = dict(out, ncHEADER_PATH=(local(4).as_posix(),), ncEOF_PATH=(local(5).as_posix(),),
                            ncTOOL_CHANGE=tuple(local(i).as_posix() for i in range(6, 12)),
                            ncTOOL_FINISH=tuple(local(i).as_posix() for i in range(12, 18)))
                _process(base, folder, ["set_table", "2", args(1, rows), "x" + local(2).as_posix()])
                _process(base, folder, ["out_file", "1", args(3, data)])
                for i in (1, 3):
                    record = json.loads((folder / (local(i).name + ".json")).read_bytes())
                    self.assertEqual(record["tools"], _source(folder)[1])
                    self.assertEqual(record["exact"], ordered_sizes(source))
                    self.assertEqual(record["sizes"], [201, 2010, *([150, 400] if text else [400, 500]), 1000, 2000])
                proof.write_text(json.dumps((*source[:-1], source[1])), "ascii")
                with self.assertRaises(ValueError):
                    _source(folder)
