"""合成工单、历史钻带与字体，核实逐件来源对照不授予同版或工艺放行结论。"""

import io
import json
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.drl_geometry import _revision
from scripts.drl_phase4_samples import catalog
from scripts.drl_phase4_sources import archive_revision, audit_candidate
from xytd_cam.modules.drl.selection import compare_holes
from tests.temp_paths import temp_dir


_HEADER = "X_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n"
_REPEAT = ("STEP-REPEAT {\nNAME=edit\nX=0\nY=0\nDX=0\nDY=0\n"
           "NX=1\nNY=1\nANGLE=0\nMIRROR=NO\n}\n")
_TOOL = "TOOLS {\nNUM=7\nSHAPE=HOLE\nTYPE=PLATED\nFINISH_SIZE=-1\nDRILL_SIZE=10\n}\n"
_PAD = "$0 r10\n@0 .drill_first_last\nP 1 1 0 P 7 0;0=2\n"
_SLOT = "X50.800Y25.400G85X-25.400Y50.800"
_HOLE = "X25.400Y25.400"


def _drl(*ops, tools=("T03C0.254", "T09C0.254")):
    return "\n".join(("M48", "METRIC,LZ", "VER,1", "FMAT,2", *tools, "DETECT,ON",
                      "ATC,ON", "%", "G93X0Y0", *ops, "M30", "")).encode("ascii")


class Phase4SourcesTests(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).absolute()
        self.prepare_version("2S12345A0")
        self.drl.write_bytes(_drl("T09", _SLOT, "T03", _HOLE))
        self.files = {
            "matrix/matrix": "".join(f"LAYER {{\nCONTEXT=BOARD\nTYPE=SIGNAL\nNAME={n}\n}}\n" for n in ("T", "B")),
            "steps/pnl/stephdr": _HEADER + _REPEAT.replace("edit", "set"),
            "steps/pnl/layers/f01/tools": _TOOL,
            "steps/pnl/layers/f01/features": _PAD,
            "steps/set/stephdr": _HEADER + _REPEAT,
            "steps/set/layers/f01/tools": "",
            "steps/set/layers/f01/features": "",
            "steps/edit/stephdr": _HEADER,
            "steps/edit/layers/f01/tools": _TOOL.replace("NUM=7", "NUM=42").replace("HOLE", "SLOT"),
            "steps/edit/layers/f01/features": "$0 r10\nL 2 1 -1 2 0 P 42\n",
            "misc/非钻层.txt": "other",
        }

    def prepare_version(self, job):
        self.job = job
        version = self.root / job / "A0"
        self.tgz = version / "CAM" / (job.lower() + ".tgz")
        self.drl = version / "DRL" / (job + " F01.DRL")
        self.tgz.parent.mkdir(parents=True)
        self.drl.parent.mkdir()

    def write_archive(self):
        with tarfile.open(self.tgz, "w:gz", format=tarfile.GNU_FORMAT, encoding="gbk") as tar:
            for name, text in self.files.items():
                info = tarfile.TarInfo("./" + self.job.lower() + "/" + name)
                data = text.encode("ascii")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))

    def audit(self, group="candidates", font=None):
        self.write_archive()
        inv = catalog([self.root], font=font)
        row, = inv[group]
        return audit_candidate(row, inv["font"], roots=[self.root])

    def test_revision_reproduces_windows_snapshot_including_non_drill_and_gbk_paths(self):
        self.write_archive()
        source = self.root / "fw" / "jobs" / self.job.lower()
        for name, text in self.files.items():
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("ascii"))
        revision = archive_revision(self.tgz)
        self.assertEqual(revision, _revision(source))
        self.files["misc/非钻层.txt"] = "changed"
        self.write_archive()
        self.assertNotEqual(revision, archive_revision(self.tgz))

    def test_reject_ambiguous_or_unsafe_archive_members(self):
        for invalid in ("../other", "misc/other.", "matrix/MATRIX", "matrix/matrix/file", "misc/AUX", "DI:R"):
            with self.subTest(invalid):
                self.files[invalid] = "x"
                self.write_archive()
                with self.assertRaises(ValueError):
                    archive_revision(self.tgz)
                del self.files[invalid]

    def test_source_numbers_sections_direction_tail_and_five_digit_scale_are_independent(self):
        scaled = self.drl.with_name(self.job + " F01_X+0.1Y+3.0.DRL")
        scaled.write_bytes(_drl("T09", "X50.801Y25.408G85X-25.401Y50.815", "T03", "X25.400Y25.408"))
        result = self.audit()
        self.assertEqual(result, json.loads(json.dumps(result)))
        self.assertEqual(result["archive"]["revision_sha256"], archive_revision(self.tgz))
        records = {v["kind"]: v for v in result["variants"]}
        original = records["original"]
        self.assertEqual((original["hits"], original["matched"], original["negative"], original["slots"]),
                         (2, 2, 1, 1))
        self.assertEqual(original["source_directed_sha256"], original["directed_sha256"])
        self.assertFalse(original["source_order_equal"])
        self.assertEqual(original["unique_tail_tool_hits"], {"T03": 1})
        self.assertEqual([t["number"] for t in original["tool_table"]], ["T03", "T09"])
        self.assertEqual([s["number"] for s in original["sections"]], ["T09", "T03"])
        steps = original["source_steps"]
        self.assertEqual(steps["set"]["repeats"][0]["step"], "edit")
        self.assertEqual(steps["edit"]["tools"][0]["number"], 42)
        self.assertEqual(steps["edit"]["tools"][0]["fields"]["DRILL_SIZE"], "10")
        self.assertEqual(steps["pnl"]["tools"][0]["fields"]["TYPE"], "PLATED")
        other = records["scaled"]
        self.assertEqual(other["scale"], ["1.00001", "1.0003"])
        self.assertEqual(other["differences"], {"rounding_delta": 1})
        self.assertNotEqual(other["source_directed_sha256"], other["directed_sha256"])
        self.assertEqual(other["difference_details"][0]["actual"]["tool"], "T09")

    def test_reversed_slot_retains_direction_warning_and_differs_in_directed_digest(self):
        self.drl.write_bytes(_drl("T09", "X-25.400Y50.800G85X50.800Y25.400", "T03", _HOLE))
        entry, = self.audit("review")["variants"]
        self.assertEqual(entry["matched"], 2)
        self.assertEqual(entry["warnings"], {"slot_reversed": 1})
        self.assertNotEqual(entry["source_directed_sha256"], entry["directed_sha256"])

    def test_control_duplicate_and_zero_number_stay_visible_without_guessing_a_tail_tool(self):
        self.prepare_version("2S42969A0")
        self.drl.write_bytes(_drl("T09", _SLOT, "T03", _HOLE, _HOLE))
        self.files["steps/pnl/layers/f01/features"] = _PAD + "P 1 1 0 P 0 0\n"
        report = self.audit("controls")
        self.assertTrue(report["control"])
        record, = report["variants"]
        self.assertEqual((record["matched"], record["duplicate_hits"]), (3, 1))
        self.assertEqual(record["warnings"], {"duplicate": 1, "source_tool": 1})
        self.assertEqual(record["source_directed_sha256"], record["directed_sha256"])
        self.assertFalse(record["unique_tail_tool_hits"])

    def test_font_and_unique_text_tool_hits(self):
        font = self.root / "canned_57"
        chars = self.job + " F01_ -FK"
        rows = ["XSIZE 0.060000", "YSIZE 0.088800", "OFFSET 0.000000"]
        for c in sorted(set(chars) - {" "}):
            rows.extend((f"CHAR {c}", "LINE 0.000000 0.000000 0.000000 0.000000 P R 0.012000", "ECHAR"))
        font.write_text("\n".join(rows), encoding="ascii")
        self.files["steps/pnl/layers/f01/features"] += "T 0 0 canned_57 P 0 0.119 0.166 1.31234 '$$job $$layer -FK' 1\n"
        dots = [f"X{0.2 + i * 2.413:.3f}Y0.200" for i, c in enumerate(chars) if c != " "]
        self.drl.write_bytes(_drl("T09", _SLOT, "T03", _HOLE, "T04", *dots,
                                  tools=("T03C0.254", "T09C0.254", "T04C0.400")))
        result = self.audit(font=font)
        item, = result["variants"]
        self.assertEqual(item["unique_text_tool_hits"], {"T04": len(dots)})
        self.assertEqual(item["warnings"], {"text_fit": 1})
        row, = catalog([self.root], font=font)["candidates"]
        font.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "字体"):
            audit_candidate(row, result["font"], roots=[self.root])

    def test_missing_fr4_is_unverified_and_dxf_is_bound(self):
        self.drl.with_name(self.job + " FR4-F01.DRL").write_bytes(self.drl.read_bytes())
        dxf = self.drl.parents[1] / "JG" / "FR4.dxf"
        dxf.parent.mkdir()
        dxf.write_bytes(b"x")
        result = self.audit()
        item, = (v for v in result["variants"] if v["kind"] == "fr4")
        self.assertTrue(item["unverified"])
        self.assertIsNone(item["matched"])
        self.assertIsNone(item["differences"])
        row, = catalog([self.root])["candidates"]
        dxf.write_bytes(b"y")
        with self.assertRaisesRegex(ValueError, "DXF"):
            audit_candidate(row, None, roots=[self.root])

    def test_unapproved_root_stamp_drift_and_mutated_inventory_rejected(self):
        self.write_archive()
        row, = catalog([self.root])["candidates"]
        with self.assertRaisesRegex(ValueError, "授权目录"):
            audit_candidate(row, None, roots=[self.root / "elsewhere"])
        for key, replacement in (("version", "../A0"), ("family", "another"), ("control", "other"),
                                 ("source", dict(row["source"], matched=True))):
            with self.subTest(key), self.assertRaises(ValueError):
                audit_candidate(dict(row, **{key: replacement}), None, roots=[self.root])
        raw = self.drl.read_bytes()
        self.drl.write_bytes(raw.replace(b"25.400", b"25.401"))
        with self.assertRaisesRegex(ValueError, "DRL"):
            audit_candidate(row, None, roots=[self.root])
        self.drl.write_bytes(raw)
        self.files["misc/非钻层.txt"] = "other2"
        self.write_archive()
        with self.assertRaisesRegex(ValueError, "TGZ"):
            audit_candidate(row, None, roots=[self.root])

    def test_history_replaced_during_source_comparison_cannot_be_reported(self):
        self.write_archive()
        row, = catalog([self.root])["candidates"]

        def changed(*args):
            self.drl.write_bytes(_drl("T03", _HOLE, "T09", _SLOT))
            return compare_holes(*args)

        with patch("scripts.drl_phase4_sources.compare_holes", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "复核后的历史 DRL"):
                audit_candidate(row, None, roots=[self.root])
