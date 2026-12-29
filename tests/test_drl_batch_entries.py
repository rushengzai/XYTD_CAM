"""仅用匿名驱动在隔离解释器里走实际入口，不触碰试验站、原件或光盘。"""

import hashlib
from pathlib import Path
import subprocess
import sys
import unittest

from scripts.drl_batch_entries import FILES, compile_entries, publish
from scripts.drl_inventory_phase import instrument_phase
from tests.temp_paths import temp_dir
from tests.test_drl_inventory_phase import _REFERENCE, _SOURCE


def _digest(data):
    return hashlib.sha256(data).hexdigest()


_SUPPORT = """
from pathlib import Path
P = Path(__file__).parent
ROOT = F = P
def need(condition, message):
    if not condition:
        raise ValueError(message)
def create(path, data):
    with path.open('xb') as stream:
        stream.write(data)
"""
_STATION = """
def phase(template, plan):
    s = template.decode('utf8')
    return s.encode('utf8')
def issue():
    body = phase((P/'input').read_bytes(), {})
    create(P/'phase.py', body)
if __name__ == '__main__':
    issue()
"""
_GUARD = """
FILES = ['phase.py']
def pinned(path, digest):
    return path.read_bytes()
def admission(phase_hash):
    phase = pinned(ROOT / FILES[0], phase_hash)
    return phase
if __name__ == '__main__':
    admission(None)
"""
_RESUME = """
def render_phase(plan):
    s = (P/'input').read_text('utf8').replace("'job list changed'", "'retained jobs checked'")
    return s.encode('utf8')
def issue():
    body = render_phase({})
    create(P/'phase.py', body)
if __name__ == '__main__':
    issue()
"""
_REVIEW = """
def guest(raw):
    return raw.replace("'job list changed'", "'retained jobs checked'").encode()
def admit():
    phase = guest((P/'input').read_text('utf8'))
    need((F/'phase.py').read_bytes() == phase, 'wrong guest')
if __name__ == '__main__':
    admit()
"""


def _drafts():
    pin = repr(_digest(b"approved"))
    guard = (_SUPPORT + _GUARD).encode()
    return {
        "station_build.py": (_SUPPORT + f"DBCHECK = {_REFERENCE!r}\n" + _STATION).encode(),
        "media_guard.py": guard,
        "resume_build.py": (_SUPPORT + "ISSUE = " + pin + "\n" + _RESUME).encode(),
        "resume_media.py": (_SUPPORT + f"FIRST = {pin}\nGUARD = {_digest(guard)!r}\n" + _REVIEW).encode(),
    }


class BatchEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.drafts = self.new("drafts")
        for name, data in _drafts().items():
            (self.drafts / name).write_bytes(data)

    def new(self, name):
        path = self.root / name
        path.mkdir()
        return path

    def run_script(self, folder, name, *, ok=True):
        proc = subprocess.run([sys.executable, "-I", "-B", "-S", str(folder / name)], cwd=folder,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=15)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        if not ok:
            self.assertIn("ValueError:", proc.stderr)

    def run_pair(self, folder, source, *, resume):
        (folder / "input").write_bytes(source)
        builder, guard = FILES[2:] if resume else FILES[:2]
        self.run_script(folder, builder)
        output = folder / "phase.py"
        data = output.read_bytes()
        self.assertEqual(data.count(b"class Inventory:"), 1)
        self.assertEqual(data.count(b"def catalog(suffix):"), 1)
        self.run_script(folder, guard)
        output.write_bytes(data.replace(b"duplicate inventory start", b"changed", 1))
        self.run_script(folder, guard, ok=False)
        output.write_bytes(_SOURCE)
        self.run_script(folder, guard, ok=False)
        return data

    def test_split_issue_from_legacy_or_optimized_first_with_independent_review(self):
        first = self.new("first")
        publish(self.drafts, first, mode="new")
        fresh = self.run_pair(first, _SOURCE, resume=False)
        self.assertEqual(fresh, instrument_phase(_SOURCE))
        for original, data in ((self.drafts, _SOURCE), (first, fresh)):
            with self.subTest(original=original.name):
                folder = self.new("next_" + original.name)
                publish(self.drafts, folder, mode="resume", first=original)
                expected = fresh.replace(b"'job list changed'", b"'retained jobs checked'")
                self.assertEqual(self.run_pair(folder, data, resume=True), expected)

    def test_both_bind_the_actual_guard_and_never_replace(self):
        target = self.new("paired")
        manifest = publish(self.drafts, target)
        self.assertEqual(set(manifest), set(FILES))
        guard = (target / "media_guard.py").read_bytes()
        self.assertIn(_digest(guard).encode(), (target / "resume_media.py").read_bytes())
        self.assertEqual(compile_entries(_drafts()), {n: (target / n).read_bytes() for n in FILES})
        with self.assertRaises(ValueError):
            publish(self.drafts, target)
        self.assertEqual(manifest, {n: _digest((target / n).read_bytes()) for n in FILES})

    def test_using_wired_templates_as_drafts_revalidates_without_stacking(self):
        templates = compile_entries(_drafts())
        self.assertEqual(compile_entries(templates), templates)
        for name, marker in (
            ("station_build.py", b"    _inventory_output(body, require=True)\n"),
            ("media_guard.py", b"    _inventory_output(phase, require=True)\n"),
            ("resume_build.py", b"    need((P/'phase.py').read_bytes()==body, 'phase readback')\n"),
            ("resume_media.py", b"def _inventory_output(raw, *, require=False):"),
        ):
            changed = templates.copy()
            self.assertEqual(changed[name].count(marker), 1)
            changed[name] = changed[name].replace(marker, b"")
            with self.subTest(name=name), self.assertRaises(ValueError):
                compile_entries(changed)

    def test_altered_or_incomplete_optimizer_and_missing_entrypoint_rejected(self):
        first = instrument_phase(_SOURCE)
        bad = first.replace(b"full = suffix", b"none = suffix")
        for i, data in enumerate((bad, first + first, _SOURCE.replace(b"st_nlink==1", b"st_nlink>=1"))):
            folder = self.new(str(i))
            publish(self.drafts, folder, mode="resume", first=self.drafts)
            (folder / "input").write_bytes(data)
            self.run_script(folder, "resume_build.py", ok=False)
            self.assertFalse((folder / "phase.py").exists())
        for name, before, after in (
            ("station_build.py", b"body = phase(", b"body = other("),
            ("resume_build.py", b"create(P/", b"alternate(P/"),
            ("resume_media.py", b"FIRST = '", b"FIRST = '0"),
            ("resume_media.py", b"read_bytes() == phase", b"read_bytes() != phase"),
            ("media_guard.py", b"phase = pinned", b"phase = other"),
        ):
            draft = _drafts()
            draft[name] = draft[name].replace(before, after)
            with self.subTest(name=name), self.assertRaises(ValueError):
                compile_entries(draft)

    def test_refuses_sealed_ancestor_and_drifted_prior_guard(self):
        sealed = self.new("sealed")
        (sealed / "first_issued.json").write_text("{}")
        empty = self.new("sealed/sub")
        with self.assertRaises(ValueError):
            publish(self.drafts, empty)
        self.assertFalse(list(empty.iterdir()))
        first = self.new("first")
        publish(self.drafts, first, mode="new")
        with (first / "media_guard.py").open("ab") as stream:
            stream.write(b"\n# changed\n")
        out = self.new("unchanged")
        with self.assertRaises(ValueError):
            publish(self.drafts, out, first=first, mode="resume")
        self.assertFalse(list(out.iterdir()))
