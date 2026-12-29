"""沙箱临时目录隔离与清理回归。"""

import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.temp_paths import temp_dir, test_tmp_dir


class TempPathTests(unittest.TestCase):
    def test_normal_token_leaves_tempfile_untouched(self):
        original = tempfile._os
        with patch("tests.temp_paths._restricted_token", return_value=False), temp_dir():
            self.assertIs(tempfile._os, original)

    def test_nested_tempfile_and_readonly_cleanup_on_error(self):
        base = Path(__file__).resolve().parents[1] / "build" / "test_tmp"
        self.assertEqual(test_tmp_dir(), base)
        with self.assertRaisesRegex(RuntimeError, "probe"):
            with temp_dir() as folder:
                root = Path(folder)
                self.assertEqual(root.parent, base)
                child = Path(tempfile.mkdtemp(dir=root))
                file = child / "object"
                file.write_bytes(b"test")
                file.chmod(stat.S_IREAD)
                raise RuntimeError("probe")
        self.assertFalse(root.exists())

    def test_overlapping_fixtures_can_close_in_any_order(self):
        first = temp_dir()
        self.addCleanup(first.cleanup)
        second = temp_dir()
        self.addCleanup(second.cleanup)
        self.assertNotEqual(first.name, second.name)
        first.cleanup()
        self.assertFalse(Path(first.name).exists())
        with tempfile.TemporaryDirectory(dir=second.name) as child:
            (Path(child) / "probe").touch()
        self.assertFalse(Path(child).exists())
