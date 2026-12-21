"""合成 TGZ 与历史成品，验证选样和实机验收的边界。"""

import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts.drl_phase4_samples import catalog


def _file(*ops):
    return "\n".join(("M48", "METRIC,LZ", "VER,1", "FMAT,2", "T01C0.254", "DETECT,ON",
                      "ATC,ON", "%", "G93X0Y0", "T01", *ops, "M30", "")).encode("ascii")


class Phase4SamplesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).absolute()

    def sample(self, job="2S12345A0", *, x=1, names=("GTL", "GBL"), archived=None):
        home = self.root / job / job[-2:]
        dest = home / "DRL" / "nested"
        dest.mkdir(parents=True)
        (home / "CAM").mkdir()
        (dest / (job + " F01_.DRL")).write_bytes(_file(f"X{x * 25.4:.3f}Y25.400"))
        matrix = "".join("LAYER {\nCONTEXT=BOARD\nTYPE=SIGNAL\nNAME=" + n + "\n}\n" for n in names)
        contents = {
            "matrix/matrix": matrix + "LAYER {\nCONTEXT=MISC\nTYPE=SIGNAL\nNAME=test\n}\n",
            "steps/pnl/stephdr": "X_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n",
            "steps/pnl/layers/f01/tools": "TOOLS {\nNUM=7\nSHAPE=HOLE\nFINISH_SIZE=-1\nDRILL_SIZE=10\n}\n",
            "steps/pnl/layers/f01/features": f"$0 r10\n@0 .drill_first_last\nP {x} 1 0 P 7 0;0=2\n",
            "steps/edit/layers/gbl/features": "",
        }
        with tarfile.open(home / "CAM" / (job + ".tgz"), "w:gz") as tar:
            for name, text in contents.items():
                record = tarfile.TarInfo((archived or job).lower() + "/" + name)
                record.size = len(text)
                tar.addfile(record, io.BytesIO(text.encode("ascii")))
        return dest

    def test_geometry_is_exact_and_reproducible_without_claiming_the_scale(self):
        d = self.sample()
        (d / "2S12345A0 F01_X+0.1Y+3.0.DRL").write_bytes(_file("X25.400Y25.408"))
        inventory = catalog([self.root])
        self.assertEqual(inventory, catalog([self.root]))
        self.assertEqual(inventory["shortfall"], 29)
        row, = inventory["candidates"]
        self.assertEqual(row["board_copper_layers"], ["GTL", "GBL"])
        self.assertEqual(row["edit_feature_counts"], {"gbl": 0})
        self.assertEqual(row["source"]["matched_tails"], 1)
        self.assertFalse(row["source"]["differences"])
        scaled, = [r for r in row["history"] if r["kind"] == "scaled"]
        self.assertEqual(scaled["scale_from_name"], ["1.00001", "1.0003"])
        self.assertEqual(len(row["archive"]["sha256"]), 64)

    def test_revisions_and_identical_products_are_not_extra_parts(self):
        self.sample()
        self.sample("2S12345B0", x=2)
        self.sample("2S12346A0")
        result = catalog([self.root])
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(len(result["reserve"]), 2)

    def test_known_case_separate_even_if_matching(self):
        self.sample("2S43600A0")
        result = catalog([self.root])
        self.assertEqual(result["shortfall"], 30)
        self.assertIn("FR4-3", result["controls"][0]["control"])

    def test_single_sided_label_and_extra_matrix_entries_need_review(self):
        self.sample("1S12345A0")
        self.sample("2S12346A0", names=("GTL", "GBL", "GW-GKO"))
        result = catalog([self.root])
        self.assertEqual(len(result["review"]), 2)
        self.assertFalse(result["candidates"])

    def test_reject_one_micrometre_difference_and_corrupt_history(self):
        d = self.sample()
        f = d / "2S12345A0 F01_.DRL"
        f.write_bytes(_file("X25.401Y25.400"))
        row, = catalog([self.root])["review"]
        self.assertEqual(row["source"]["differences"], {"rounding_delta": 1})
        f.write_bytes(b"M48\n")
        row, = catalog([self.root])["review"]
        self.assertIn("error", row["history"][0])

    def test_duplicate_or_wrong_archive_root_cannot_be_used(self):
        d = self.sample()
        (d / "2S12345A0 F01_.DRL").write_bytes(_file("X25.400Y25.400", "X25.400Y25.400"))
        self.sample("2S12346A0", archived="2S12347A0")
        result = catalog([self.root])
        self.assertFalse(result["candidates"])
        self.assertEqual(result["review"][0]["history"][0]["duplicate_hits"], 1)
        self.assertIn("归档工单根", result["review"][1]["issues"][-1])

    def test_separate_fr4_evidence_includes_negative_g85_endpoint(self):
        d = self.sample()
        (d / "2S12345A0 FR4-B-F01.DRL").write_bytes(_file("X25.400Y25.400", "X0.000Y0.000G85X-1.000Y2.000"))
        row, = catalog([self.root])["candidates"]
        extra, = [r for r in row["history"] if r["kind"] == "fr4"]
        self.assertEqual((extra["negative"], extra["diagonal"], extra["mixed_tools"]), (1, 1, ["T01"]))
        self.assertEqual(row["source"]["matched"], 1)

    def test_no_tgz_or_history_is_not_a_candidate(self):
        (self.root / "2S12345A0" / "A0" / "DRL").mkdir(parents=True)
        result = catalog([self.root])
        self.assertFalse(result["candidates"])
        self.assertEqual(len(result["review"][0]["issues"]), 2)
        with self.assertRaises(ValueError):
            catalog([self.root], count=0)
