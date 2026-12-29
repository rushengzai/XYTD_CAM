"""钻孔检查、钻孔分析与 chklist_utils 单测。"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR, cleanup_probe_entries, parse_category_catalog, resolve_probe_dir,
)
from xytd_cam.modules import drill_analysis as da
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService
from xytd_cam.modules.drill_resize import DrillResizeService
from xytd_cam.modules.drill_table import format_mm, holes_in_layer, read_tool_rows
from xytd_cam.modules.gold_area import GoldAreaService
from tests.temp_paths import temp_dir

if __package__:
    from .drill_fakes import (
        CheckedCase, CheckedGenesis, FakeDrillGenesis, ROOT, _DRILL, _normalize_rows, _tool,
    )
    from .drill_resize_cases import ClearanceTests, DrillResizeTests, DrillTableRegressionTests
    from .drill_analysis_cases import DrillAnalysisTests
    from .drill_window_cases import DrillWindowsUiTests
else:
    from drill_fakes import (
        CheckedCase, CheckedGenesis, FakeDrillGenesis, ROOT, _DRILL, _normalize_rows, _tool,
    )
    from drill_resize_cases import ClearanceTests, DrillResizeTests, DrillTableRegressionTests
    from drill_analysis_cases import DrillAnalysisTests
    from drill_window_cases import DrillWindowsUiTests


def setUpModule():
    # 汇总运行时保留应用引用，避免各窗口用例之间销毁主题管理器。
    global _app
    from xytd_cam.ui.window_utils import ensure_qt_app
    _app = ensure_qt_app()


class ChklistUtilsAndIsolationTests(unittest.TestCase):
    def test_locate_ruler_and_point_fallback(self):
        from xytd_cam.modules.drill_resize import DrillResizeService
        from xytd_cam.ui.contracts import DrillAnalysisRequest, LayerMeta

        client = CheckedGenesis()
        service = DrillResizeService(client)
        request = DrillAnalysisRequest("JobX", "edit", "F01 / 1.txt", "f01",
                                       x1="1", y1="2", x2="1.2", y2="2")
        result = service.locate(request)
        self.assertTrue(result.ok, result.message)
        layer = result.ruler_layer
        self.assertRegex(layer, r"^xytd_lr_[0-9a-f]+$")
        self.assertIn("add_line", client.command_names())
        commands = client.command_names()
        first_slot = [i for i, name in enumerate(commands) if name == "display_layer"][-3]
        self.assertEqual(commands[first_slot - 1], "clear_layers")
        self.assertEqual([(p["name"], p["number"]) for c, p in client.commands if c == "display_layer"][-3:],
                         [("f01", "1"), ("1.txt", "2"), (layer, "3")])
        zoom = next(p for c, p in client.commands if c == "zoom_area")
        for value in zoom.values():
            self.assertRegex(value, r"^-?\d+\.\d{4}$")
        client.layers.append(LayerMeta(layer, "misc", "signal", "none"))
        self.assertTrue(service.clear_ruler("JobX", "edit", "f01").ok)
        self.assertFalse(client.deleted)
        self.assertTrue(service.clear_ruler("JobX", "edit", layer).ok)
        self.assertEqual(client.deleted, [layer])
        result = service.locate(DrillAnalysisRequest("JobX", "edit", "f01", x="3", y="4"))
        self.assertTrue(result.ok, result.message)
        self.assertIn(("zoom_area", dict(x1="1.0000", y1="2.0000", x2="5.0000", y2="6.0000")), client.commands)
        self.assertEqual(client.units, "inch")

    def test_resolve_probe_dir_and_parse_and_cleanup(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            tmp_dir = root / "tmp"
            tmp_dir.mkdir()
            self.assertEqual(resolve_probe_dir(DEFAULT_PROBE_DIR, roots=(root,)), tmp_dir)
            share_tmp = root / "share" / "tmp"
            share_tmp.mkdir(parents=True)
            self.assertEqual(resolve_probe_dir(DEFAULT_PROBE_DIR, roots=(root,)), share_tmp)
            custom = root / "custom"
            self.assertEqual(resolve_probe_dir(custom, roots=(root,)), custom)

            probe_file = share_tmp / "xytd_test.txt"
            probe_file.write_text("ok", encoding="utf-8")
            probe_dir = share_tmp / "xytd_test_dir"
            probe_dir.mkdir()
            (probe_dir / "a.txt").write_text("x", encoding="utf-8")
            cleanup_probe_entries((probe_file, probe_dir))
            self.assertFalse(probe_file.exists())
            self.assertFalse(probe_dir.exists())

        catalog = (
            ".category 'via2via' 'Via to Via' 1 2 0\n"
            ".category 'bad' 'Broken' x y\n"
            ".category 'pth2pth' 'PTH to PTH' 0 0\n"
        )
        self.assertEqual(
            parse_category_catalog(catalog),
            [("via2via", "Via to Via", 3), ("pth2pth", "PTH to PTH", 0)],
        )

    def test_drill_analysis_imports_without_shapely_or_line_deps(self):
        code = (
            "import builtins, sys\n"
            "real_import = builtins.__import__\n"
            "def guarded(name, *args, **kwargs):\n"
            "    if name == 'shapely' or name.startswith('shapely.') or name.endswith('line_check'):\n"
            "        raise ImportError(f'blocked: {name}')\n"
            "    return real_import(name, *args, **kwargs)\n"
            "builtins.__import__ = guarded\n"
            "import xytd_cam.core.chklist_utils as cu\n"
            "import xytd_cam.modules.drill_analysis as da\n"
            "import xytd_cam.modules.drill_resize\n"
            "assert 'PyQt5' not in sys.modules\n"
            "assert 'shapely' not in sys.modules\n"
            "assert len(da.DRILL_CATEGORIES) == 9\n"
            "print('ISOLATED_OK')\n"
        )
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("ISOLATED_OK", proc.stdout)


class StepContextTests(unittest.TestCase):
    def test_eof_handling_preserves_each_tools_read_boundary(self):
        for service in (DeleteDupHoleService, DrillResizeService, da.DrillAnalysisService, GoldAreaService):
            with self.subTest(service=service):
                client = Mock()
                client.resolve_context.return_value = client.get_active_context.return_value = ("JobX", "edit")
                client.resolve_step_context.side_effect = EOFError("管道中断")
                if service in (DeleteDupHoleService, DrillResizeService):
                    with self.assertLogs(service.__module__, level="ERROR"):
                        context = service(client).load_context(" set ")
                    self.assertEqual((context.job, context.step, context.error_message), ("JobX", "", "管道中断"))
                else:
                    with self.assertRaisesRegex(EOFError, "管道中断"):
                        service(client).load_context(" set ")
                client.resolve_step_context.assert_called_once_with("JobX", "edit", preferred="set", strict=True)
                client.list_layers.assert_not_called()

    def test_delete_dup_hole_requires_live_context_and_strict_layer_types(self):
        client = Mock()
        client.get_active_context.return_value = ("JobX", "edit")
        client.resolve_step_context.return_value = ("set", ("edit", "set"))
        client.list_layers.side_effect = RuntimeError("矩阵读取失败")
        with self.assertLogs(DeleteDupHoleService.__module__, level="ERROR"):
            context = DeleteDupHoleService(client).load_context("SET")
        client.get_active_context.assert_called_once_with(live=True)
        client.list_layers.assert_called_once_with("JobX", strict_types=True)
        self.assertEqual((context.job, context.step, context.error_message), ("JobX", "set", "矩阵读取失败"))


class DrillDiameterTests(unittest.TestCase):
    def test_uses_local_tool_info_real_tool_numbers_and_filters_zero_count_holes(self):
        genesis = FakeDrillGenesis()
        genesis.tables["f01"] = [
            _tool("hole", 50, 50, num=1, count=0),      # 空刀极小孔，必须忽略
            _tool("hole", 250, 250, num=10, count=8),   # 真实刀号 10
            _tool("slot", 1800, 1800, num=25, count=3, slot_len="900"),  # 真实刀号 25
            _tool("hole", 6000, 6000, num=30, count=0),  # 空刀极大孔，必须忽略
        ]
        genesis.tables["1.txt"] = [
            _tool("hole", 300, 300, num=5, count=0),    # 整层空刀
        ]
        rows = read_tool_rows(genesis, "JobX", "edit", "f01")
        empty = read_tool_rows(genesis, "JobX", "edit", "1.txt")
        self.assertEqual(holes_in_layer("f01", rows), (("f01", 10, "hole", 250), ("f01", 25, "slot", 1800)))
        self.assertEqual(holes_in_layer("1.txt", empty), ())
        self.assertTrue(all("-o break_sr" not in arg for arg in genesis.info_args))
        self.assertEqual(format_mm(1250), "1.250")
        self.assertEqual(genesis.units, "inch")

    def test_holes_in_layer_binds_real_number_and_skips_zero_count(self):
        genesis = FakeDrillGenesis()
        genesis.tables["f01"] = [
            _tool("hole", 200, 200, num=7, count=0),
            _tool("hole", 450, 450, num=12, count=5),
        ]
        rows = read_tool_rows(genesis, "JobX", "edit", "f01")
        self.assertEqual(holes_in_layer("f01", rows), (("f01", 12, "hole", 450),))


if __name__ == "__main__":
    unittest.main()
