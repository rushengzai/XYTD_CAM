"""在测试目录模拟 Genesis 临时文件，验证独立入口进程、分块和批次回执。"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl import drl_machine_hook as hook
from xytd_cam.modules.drl.drl_machine import MACHINE, output, table
from xytd_cam.modules.drl.machine_runtime import machine_cycle
from xytd_cam.modules.drl.drl_machine_input import parse_fields
from tests.temp_paths import temp_dir

if __package__:
    from .drl_lab_fixture import _output, _table
else:
    from drl_lab_fixture import _output, _table


def _script(fields):
    return "".join(f"set {key} = ({' '.join(values)})\r\n" for key, values in fields.items()).encode("ascii")


class HookInputTests(unittest.TestCase):
    def test_literal_arrays_allow_comments_quotes_and_continuation(self):
        raw = b"#!/bin/csh\r\n  # comment\r\nset ncSET=('f01_+1')\r\nset ncSIZE = (201 \\\r\n\"400\" 2010)\r\n"
        self.assertEqual(parse_fields(raw), {"ncSET": ("f01_+1",), "ncSIZE": ("201", "400", "2010")})

    def test_non_literal_or_partial_input_is_rejected(self):
        for raw in (b"", b"# comment", b"set ncSET=()", b"set ncSET=(1)\nset ncSET=(2)",
                    b"set ncSET=(1)\x00", b"set ncSET=(\xff)", b"set ncSET=(1)\recho x",
                    b"set ncSET=($other)", b"set ncSET=('val)", b"set ncSET=(1)\nexit 0",
                    b"set ncSET=(1); echo x", b"set ncSET=(1 \\\n# comment\n2)", b"set ncSET=(1 \\"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse_fields(raw)


class MachineHookTests(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.drl = self.root / "test.DRL"
        self.lock = self.tmp / hook.LOCK
        self.enterContext(patch.dict(os.environ, GENESIS_DIR=str(self.root), GENESIS_TMP=str(self.tmp)))
        self.table_data = dict(_table(), ncMACHINE=(MACHINE,))
        self.out_data = dict(_output(), ncMACHINE=(MACHINE,),
                             ncHEADER_PATH=(self.file(4).as_posix(),), ncEOF_PATH=(self.file(5).as_posix(),),
                             ncTOOL_CHANGE=tuple(self.file(i).as_posix() for i in (6, 7, 8)),
                             ncTOOL_FINISH=tuple(self.file(i).as_posix() for i in (9, 10, 11)))
        self.file(1).write_bytes(_script(self.table_data))
        self.file(3).write_bytes(_script(self.out_data))
        self.set_args = ["set_table", "2", "x" + str(self.file(1)), "x" + str(self.file(2))]
        self.out_args = ["out_file", "1", "x" + str(self.file(3))]

    def file(self, number, pid=334):
        return self.tmp / f"genflex{number:x}.{pid}"

    def cycle(self):
        return machine_cycle(MACHINE, self.root, (self.drl.name,))

    def folder(self):
        return self.tmp / ("xytd_excellon_" + self.lock.read_text("ascii"))

    def check_clean(self):
        self.assertFalse(self.lock.exists())
        self.assertEqual(list(self.tmp.glob("xytd_excellon_*")), [])

    def install_cli(self):
        site = self.root / "sys/hooks/ncd/xytd_excellon.d"
        site.mkdir(parents=True)
        for name in ("drl_machine_hook.py", "drl_machine_input.py", "drl_machine.py"):
            shutil.copyfile(Path(hook.__file__).with_name(name), site / name)
        self.script = site / "drl_machine_hook.py"

    def cli(self, args, *, flags=("-I", "-B", "-S"), root=None):
        return subprocess.run([sys.executable, *flags, str(self.script), *args], timeout=15,
                              cwd=self.root, capture_output=True,
                              env=dict(os.environ, GENESIS_DIR=str(root or self.root)))

    def assemble(self):
        self.drl.write_bytes(self.file(4).read_bytes() + b"T01\nX1.000Y1.000\n" + self.file(5).read_bytes())

    def table_calls(self, second=None):
        yield self.set_args
        for number, ncset in ((12, "f01_+1"), (14, "f01_"), (16, "f01_+1"), (18, "f01_")):
            data = second if number == 12 and second is not None else self.table_data
            path = self.file(number)
            path.write_bytes(_script(dict(data, ncSET=(ncset,))))
            yield ["set_table", "2", "x" + str(path), "x" + str(self.file(number + 1))]

    def run_tables(self, second=None):
        for args in self.table_calls(second):
            hook.execute(args)

    def clear_blocks(self):
        for index in (2, 4, 5, 13, 15, 17, 19):
            self.file(index).unlink()

    def test_real_isolated_cli_generates_only_table_and_header_trailer(self):
        self.install_cli()
        with self.cycle():
            for args in (*self.table_calls(), self.out_args):
                result = self.cli(args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b"")
            self.assertEqual(self.file(2).read_bytes(), table(self.table_data))
            self.assertEqual((self.file(4).read_bytes(), self.file(5).read_bytes()), output(self.out_data))
            self.assertFalse(any(self.file(i).exists() for i in range(6, 12)))
            calls = ((1, (2,)), (12, (13,)), (14, (15,)), (16, (17,)), (18, (19,)), (3, (4, 5)))
            for order, (index, blocks) in enumerate(calls, 1):
                source = self.file(index)
                record = json.loads((self.folder() / (source.name + ".json")).read_bytes())
                self.assertEqual(record["index"], order)
                self.assertEqual(record["ncset"], "f01_+1" if order in (2, 4) else "f01_")
                self.assertEqual(record["input"], sha256(source.read_bytes()).hexdigest())
                self.assertEqual(record["blocks"], [sha256(self.file(i).read_bytes()).hexdigest() for i in blocks])
                self.assertEqual(record["sizes"], [201, 2010, 400])
            self.assemble()
        self.assertFalse((self.script.parent / "__pycache__").exists())
        self.check_clean()

    def test_real_cli_requires_lock_isolation_and_matching_root(self):
        self.install_cli()
        self.assertNotEqual(self.cli(self.set_args).returncode, 0)
        with self.assertRaisesRegex(ValueError, "会话"):
            with self.cycle():
                self.assertNotEqual(self.cli(self.set_args, flags=("-B", "-S")).returncode, 0)
                self.assertNotEqual(self.cli(self.set_args, root=self.tmp).returncode, 0)
                self.assertEqual(list(self.folder().iterdir()), [])
        self.assertFalse(self.file(2).exists())
        self.check_clean()

    def test_real_cli_failure_is_visible_even_if_calling_engine_ignores_status(self):
        self.install_cli()
        self.file(1).write_bytes(b"set ncMACHINE=(xytd_excellon)\nexit 0\n")
        with self.assertRaisesRegex(RuntimeError, "Hook"):
            with self.cycle():
                result = self.cli(self.set_args)
                self.assertEqual(result.returncode, 1)
                self.assertIn(b"xytd_excellon:", result.stderr)
                self.assertTrue((self.folder() / "failure.json").exists())
                self.assertFalse(self.file(2).exists())
        self.check_clean()

    def test_first_hook_failure_survives_later_errors_and_engine_failure(self):
        with self.assertRaisesRegex(RuntimeError, "NC engine failed.*Hook 拒绝输出.*已占用"):
            with self.cycle():
                self.file(2).write_bytes(b"previous")
                with self.assertRaisesRegex(ValueError, "已占用"):
                    hook.execute(self.set_args)
                with self.assertRaisesRegex(ValueError, "实参"):
                    hook.execute([])
                raise RuntimeError("NC engine failed")
        self.assertEqual(self.file(2).read_bytes(), b"previous")
        self.check_clean()

    def test_bad_hook_arguments_and_foreign_paths_cannot_write(self):
        outside = self.root / self.file(2).name
        foreign = self.file(2, pid=335)
        for args in ([], ["set_table", "1", self.set_args[2]], [*self.out_args, "x"],
                     [*self.set_args[:3], str(self.file(2))],
                     [*self.set_args[:3], "x" + str(outside)], [*self.set_args[:3], "x" + str(foreign)],
                     [*self.set_args[:3], self.set_args[2]], [*self.set_args[:3], "x" + str(self.tmp / "file.334")]):
            with self.subTest(args=args):
                with self.assertRaisesRegex(RuntimeError, "Hook"):
                    with self.cycle():
                        with self.assertRaises(ValueError):
                            hook.execute(args)
                self.assertFalse(any(p.exists() for p in (outside, foreign, self.file(2))))
                self.assertEqual(self.file(1).read_bytes(), _script(self.table_data))
                self.check_clean()

    def test_occupied_result_or_optional_block_prevents_any_write(self):
        for index, args in ((2, self.set_args), (5, self.out_args), (11, self.out_args)):
            with self.subTest(index=index):
                target = self.file(index)
                target.write_bytes(b"existing")
                with self.assertRaisesRegex(RuntimeError, "Hook"):
                    with self.cycle():
                        with self.assertRaises(ValueError):
                            hook.execute(args)
                self.assertFalse(self.file(4).exists())
                self.assertEqual(target.read_bytes(), b"existing")
                target.unlink()
                self.check_clean()

    def test_lock_excludes_competing_export_and_preserves_stale_lock(self):
        def second_export():
            with self.cycle():
                self.fail("第二批不得进入清孔")

        with self.cycle():
            token = self.lock.read_bytes()
            with ThreadPoolExecutor(max_workers=1) as pool, self.assertRaisesRegex(RuntimeError, "锁"):
                pool.submit(second_export).result(timeout=5)
            self.assertEqual(self.lock.read_bytes(), token)
            self.run_tables()
            hook.execute(self.out_args)
            self.assemble()
        self.check_clean()
        self.lock.write_bytes(b"previous")
        with self.assertRaisesRegex(RuntimeError, "锁"):
            second_export()
        self.assertEqual(self.lock.read_bytes(), b"previous")
        with self.assertRaises(ValueError):
            hook.execute(self.set_args)

    def test_table_and_output_receipts_must_share_one_session(self):
        with self.assertRaisesRegex(ValueError, "会话"):
            with self.cycle():
                self.run_tables()
                other = self.file(3, pid=335)
                other.write_bytes(self.file(3).read_bytes().replace(b".334", b".335"))
                hook.execute(["out_file", "1", "x" + str(other)])
                self.drl.write_bytes(self.file(4, 335).read_bytes() + self.file(5, 335).read_bytes())
        self.check_clean()

    def test_multiple_table_calls_must_agree_with_output_groups(self):
        with self.assertRaisesRegex(ValueError, "刀组"):
            with self.cycle():
                sizes = ("201", "300", "400", "2010")
                self.run_tables(dict(self.table_data, ncSIZE=sizes, ncFINISH_SIZE=sizes, ncTYPE=("Plate",) * 4))
                hook.execute(self.out_args)
                self.assemble()
        self.check_clean()

    def test_missing_reordered_or_tampered_receipts_stop_matching_output(self):
        for key, value, error in (("index", 1, "序号"), ("index", True, "序号"), ("index", 7, "序号"),
                                  ("index", None, "序号"), ("ncset", "f01_", "顺序"), ("hook", "out_file", "顺序"),
                                  ("input", "0" * 64, "摘要"), ("blocks", ["1" * 64], "刀组"),
                                  ("sizes", [201.0, 2010, 400], "内容异常"), ("missing", None, "五次配刀")):
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, error):
                    with self.cycle():
                        self.run_tables()
                        hook.execute(self.out_args)
                        self.assemble()
                        path = self.folder() / (self.file(12).name + ".json")
                        if key == "missing":
                            path.unlink()
                        else:
                            item = json.loads(path.read_bytes())
                            if value is None:
                                item.pop(key)
                            else:
                                item[key] = value
                            path.write_bytes(json.dumps(item).encode("ascii"))
                self.check_clean()
                self.clear_blocks()

    def test_one_table_or_four_tables_are_incomplete_even_with_matching_output(self):
        for count in (1, 4):
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "顺序"):
                    with self.cycle():
                        for args in list(self.table_calls())[:count]:
                            hook.execute(args)
                        hook.execute(self.out_args)
                        self.assemble()
                self.check_clean()
                for index in (2, 4, 5):
                    self.file(index).unlink()

    def test_changed_header_or_eof_stops_batch(self):
        for before, after in ((b"M48", b"M49"), (b"M30\r\n", b"M30\n")):
            with self.subTest(before=before):
                with self.assertRaisesRegex(ValueError, "分块"):
                    with self.cycle():
                        self.run_tables()
                        hook.execute(self.out_args)
                        self.assemble()
                        self.drl.write_bytes(self.drl.read_bytes().replace(before, after))
                self.check_clean()
                self.clear_blocks()

    def test_matching_wrong_sizes_in_all_receipts_do_not_bypass_header_check(self):
        with self.assertRaisesRegex(ValueError, "刀径"):
            with self.cycle():
                self.run_tables()
                hook.execute(self.out_args)
                self.assemble()
                for receipt in self.folder().iterdir():
                    data = json.loads(receipt.read_bytes())
                    data["sizes"][-1] = 401
                    receipt.write_bytes(json.dumps(data).encode("ascii"))
        self.check_clean()

    def test_unknown_file_keeps_entire_batch_and_first_error(self):
        with self.assertRaisesRegex(RuntimeError, "engine failed.*收尾失败.*未知文件"):
            with self.cycle():
                hook.execute(self.set_args)
                receipt = self.folder() / (self.file(1).name + ".json")
                original = receipt.read_bytes()
                foreign = self.folder() / "foreign"
                foreign.write_bytes(b"other")
                raise RuntimeError("engine failed")
        self.assertTrue(self.lock.exists())
        self.assertEqual(receipt.read_bytes(), original)
        self.assertEqual(foreign.read_bytes(), b"other")

    def test_lost_lock_does_not_delete_receipts_or_replacement_lock(self):
        with self.assertRaisesRegex(RuntimeError, "首错.*收尾失败.*批次锁"):
            with self.cycle():
                hook.execute(self.set_args)
                receipt = self.folder() / (self.file(1).name + ".json")
                original = receipt.read_bytes()
                self.lock.write_bytes(b"x" * 32)
                raise RuntimeError("首错")
        self.assertEqual(self.lock.read_bytes(), b"x" * 32)
        self.assertEqual(receipt.read_bytes(), original)

    def test_engine_failure_releases_own_lock_and_lt_does_not_take_it(self):
        with self.assertRaisesRegex(RuntimeError, "engine failed"):
            with self.cycle():
                hook.execute(self.set_args)
                raise RuntimeError("engine failed")
        self.check_clean()
        with patch.dict(os.environ, GENESIS_TMP=""):
            with machine_cycle("lt_excellon", self.root, (self.drl.name,)):
                self.assertFalse(self.lock.exists())
            with self.assertRaises(RuntimeError):
                with self.cycle():
                    self.fail("缺少 GENESIS_TMP 不得启动")
