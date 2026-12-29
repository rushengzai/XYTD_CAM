"""仅使用匿名临时库和已知 catalog。无需依赖本机 LAB、介质或 Genesis。"""

from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import unittest

from scripts.drl_inventory_phase import create_phase, instrument_phase
from tests.temp_paths import temp_dir

# 固定原批次的参考实现，和生成器锁定的指纹一起用于逐份对照。
_REFERENCE = """def catalog(suffix):
    result={}
    for d in db.iterdir():
        if not d.is_dir():continue
        plain(d,True)
        files={}
        dirs=[]
        for top,dirs_here,names in os.walk(d,onerror=lambda err: (_ for _ in ()).throw(err)):
            for name in dirs_here:
                p=Path(top)/name
                check(not p.lstat().st_file_attributes & 1024,'linked job directory')
                dirs.append(p.relative_to(d).as_posix())
            for name in names:
                p=Path(top)/name
                st=p.lstat()
                check(not st.st_file_attributes & 1024 and stat.S_ISREG(st.st_mode) and st.st_nlink==1,'linked job file')
                files[p.relative_to(d).as_posix()]=digest(p)
        st=d.stat()
        key=job_key(d.name)
        check(key not in result,'duplicate job')
        result[key]=sha256(json.dumps([d.name,st.st_ino,st.st_birthtime_ns,sorted(dirs),files],sort_keys=True).encode('ascii')).hexdigest()
    dump(r/'records'/('jobs_'+suffix+'.json'),result)
    print('INVENTORY',suffix,len(result),flush=True)
    return result
"""
_DRIVER = """
def inventory(items,st,when):
    proof=catalog(when)
    check(sorted(proof)==st['jobs'],'job list changed')
    return proof

def trial(items,st,after,end):
    first=inventory(items,st,'before')
    if rid==RUN:
        import_job()
        last=inventory(items,after,'after')
    else:
        last=inventory(items,end,'after')
    return first,last
"""
_SOURCE = (_REFERENCE + _DRIVER).encode()


def _digest(data):
    return sha256(data).hexdigest()


class InventoryPhaseTests(unittest.TestCase):
    def test_new_phase_only_and_readback(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        expected = instrument_phase(_SOURCE)
        self.assertEqual(create_phase(folder, _SOURCE), _digest(expected))
        with self.assertRaises(FileExistsError):
            create_phase(folder, _SOURCE)
        self.assertEqual((folder / "phase.py").read_bytes(), expected)

    def test_reject_modified_unknown_or_double_conversion(self):
        enhanced = instrument_phase(_SOURCE)
        self.assertEqual(instrument_phase(_SOURCE), enhanced)
        self.assertTrue(enhanced.endswith(_DRIVER.encode()))
        for invalid in (
            _SOURCE.replace(b"st_nlink==1", b"st_nlink>=1"),
            _SOURCE.replace(b"inventory(items,end,'after')", b"first"),
            _SOURCE + b"\nimport os as _job_scan\n",
            _SOURCE + b"\nInventory = None\n",
            enhanced,
        ):
            with self.subTest(source=len(invalid)), self.assertRaises(ValueError):
                instrument_phase(invalid)

    def _env(self, db, rid, output):
        def dump(path, obj):
            self.assertNotIn(path.name, output)
            output[path.name] = json.loads(json.dumps(obj))

        def add():
            (db / "b").mkdir()
            (db / "b" / "file").write_bytes(b"new")

        env = dict(db=db, rid=rid, r=db.parent, check=self.assertTrue, dump=dump, import_job=add,
                   APPLY=1, RUN=2, RESTORE=3, os=os, Path=Path, stat=stat, json=json, sha256=sha256,
                   plain=lambda p, _: self.assertTrue(p.is_dir()), digest=lambda p: _digest(p.read_bytes()),
                   job_key=lambda name: _digest(name.lower().encode()))
        return env

    def test_independent_phases_keep_all_checks_and_old_digests(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "jobs"
        (db / "A" / "layers").mkdir(parents=True)
        (db / "A" / "layers" / "empty").mkdir()
        (db / "A" / "layers" / "data").write_bytes(b"old")
        one = {"jobs": [_digest(b"a")]}
        both = {"jobs": sorted([_digest(b"a"), _digest(b"b")])}
        with redirect_stdout(io.StringIO()):
            for action in (1, 2, 3):
                records = {}
                env = self._env(db, action, records)
                ref = self._env(db, action, {})
                exec(instrument_phase(_SOURCE), env)
                exec(_SOURCE, ref)
                expected_start = ref["catalog"]("before")
                pre, post = env["trial"]([], both if action == 3 else one, both, one if action == 1 else both)
                self.assertEqual(pre, expected_start)
                self.assertEqual(post, ref["catalog"]("after"))
                self.assertIsNone(env["_job_scan"])
                for name, snap in (("before", pre), ("after", post)):
                    self.assertEqual(records[f"jobs_{name}.json"], snap)
                    stats = records[f"inventory_{name}.json"]
                    self.assertEqual(stats["jobs"], len(snap))
                    self.assertEqual(stats["hashed"] + stats["reused"], stats["files"])
                    self.assertEqual(stats["full"], name == "before" or action == 3)
                    if stats["full"]:
                        self.assertEqual(stats["reused"], 0)
                    if name == "after" and action == 2:
                        self.assertGreaterEqual(stats["hashed"], 1)
