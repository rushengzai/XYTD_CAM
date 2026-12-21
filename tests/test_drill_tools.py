"""钻孔处理三件套（drill_big_small / drill_resize / drill_analysis）与 chklist_utils 完整单测。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__:
    from .fakes import ChecklistFake
else:
    from fakes import ChecklistFake

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR,
    cleanup_probe_entries,
    parse_category_catalog,
    resolve_probe_dir,
)
from xytd_cam.modules import drill_analysis as da
from xytd_cam.modules.slot_add_one import SlotAddOneService
from xytd_cam.modules.drill_analysis import (
    BRD_DRILL_PARAMS,
    CHECKLIST as DRILL_CHECKLIST,
    DRILL_CATEGORIES,
    MAX_MEASUREMENTS_PER_CATEGORY,
    DrillAnalysisService,
    format_mm,
    parse_spacing_snapshot,
    spacing_categories,
)
from xytd_cam.modules.drill_big_small import (
    DrillBigSmallService,
    format_mm as diameter_mm,
    holes_in_layer,
    read_tool_rows,
)
from xytd_cam.modules.drill_clearance import Hole, clearances, select_safe, write_order
from xytd_cam.modules.drill_resize import (
    COMPENSATION_GRID_UM,
    DrillResizeService,
    compensated_size,
    needs_compensation,
    plan_compensation,
)
from xytd_cam.ui.contracts import (
    DrillAnalysisContext,
    DrillAnalysisRequest,
    DrillAnalysisResult,
    DrillBigSmallContext,
    DrillBigSmallRequest,
    DrillBigSmallResult,
    DrillClearance,
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizePick,
    DrillResizeRequest,
    DrillResizeResult,
    DrillSpacingFinding,
    LayerMeta,
    SlotAddOneRequest,
    SlotTool,
)

ROOT = Path(__file__).resolve().parents[1]
_DRILL = "drill"


def _tool(
    shape: str,
    drill: int,
    finish: int = 0,
    *,
    num: int = 0,
    count: int = 12,
    type_: str = "plated",
    type2: str = "standard",
    min_tol: str = "0",
    max_tol: str = "0",
    bit: str = "",
    user_des: str = "",
    slot_len: str = "0",
) -> dict:
    return {
        "num": str(num) if num > 0 else "",
        "count": str(count),
        "shape": shape,
        "type": type_,
        "type2": type2,
        "min_tol": str(min_tol),
        "max_tol": str(max_tol),
        "bit": bit,
        "user_des": user_des,
        "finish_size": str(finish),
        "drill_size": str(drill),
        "slot_len": str(slot_len),
    }


def _normalize_rows(rows):
    normalized = []
    for idx, row in enumerate(rows, 1):
        copy = dict(row)
        if not copy.get("num"):
            copy["num"] = str(idx)
        normalized.append(copy)
    return normalized


class FakeDrillGenesis(ChecklistFake):
    """同时模拟本层 TOOL 读写（含真实 gTOOLnum/gTOOLcount）与钻孔分析检查表。"""

    def __init__(self) -> None:
        self.units = "inch"
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = [
            LayerMeta("f01", "board", _DRILL, "none"),
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("gtl", "board", "signal", "top"),
        ]
        self.tables = {
            "f01": [
                _tool("hole", 200, 200, num=1, count=18),
                _tool("hole", 2000, 2000, num=2, count=4),
                _tool("slot", 500, 500, num=3, count=2, slot_len="1200"),
            ],
            "1.txt": [_tool("hole", 200, 200, num=1, count=6)],
        }
        self.info_args = []
        self.buffer = []
        self.commands = []
        self.deleted = []
        self.temp_layers = ()
        self.ignore_set = False
        self.mutate_after_set = None
        self.fail_layers = set()
        self.run_status = "0"
        self.run_answer = ""
        self.categories = {}
        self.snapshots = {}
        self.raw_snapshots = {}
        self.selected_key = ""
        self.fail_sel_categories = set()
        self.fail_goto_indices = set()
        self.snapshot_status = "0"
        self.snapshot_raise_on = None

    def open_step(self, job, step):
        self.commands.append(("open_step", {"job": job, "step": step}))

    def do_info(self, args: str, units="mm"):
        self.info_args.append(args)
        layer = args.split("-e ")[1].split(" ")[0].split("/")[-1]
        if layer in self.fail_layers:
            raise RuntimeError("读取刀具表失败")
        rows = _normalize_rows(self.tables.get(layer, []))
        return {
            "gTOOLnum": [row["num"] for row in rows],
            "gTOOLcount": [row["count"] for row in rows],
            "gTOOLshape": [row["shape"] for row in rows],
            "gTOOLtype": [row["type"] for row in rows],
            "gTOOLtype2": [row["type2"] for row in rows],
            "gTOOLmin_tol": [row["min_tol"] for row in rows],
            "gTOOLmax_tol": [row["max_tol"] for row in rows],
            "gTOOLbit": [row["bit"] for row in rows],
            "gTOOLuser_des": [row["user_des"] for row in rows],
            "gTOOLfinish_size": [row["finish_size"] for row in rows],
            "gTOOLdrill_size": [row["drill_size"] for row in rows],
            "gTOOLslot_len": [row["slot_len"] for row in rows],
        }

    def com(self, command, **params):
        if command == "tools_tab_reset":
            self.commands.append((command, params))
            self.buffer = []
            return "0", ""
        if command == "tools_tab_add":
            self.commands.append((command, params))
            self.buffer.append({
                "num": str(params["num"]),
                "shape": params["shape"],
                "type": params["type"],
                "type2": params.get("type2", "standard"),
                "min_tol": str(params["min_tol"]),
                "max_tol": str(params["max_tol"]),
                "bit": params.get("bit", ""),
                "user_des": params.get("user_des", ""),
                "finish_size": str(params["finish_size"]),
                "drill_size": str(params["drill_size"]),
                "slot_len": str(params.get("slot_len", "0")),
            })
            return "0", ""
        if command == "tools_set":
            self.commands.append((command, params))
            layer = params["layer"]
            if not self.ignore_set:
                old_counts = {
                    row["num"]: row["count"]
                    for row in _normalize_rows(self.tables.get(layer, []))
                }
                type_back = {"plate": "plated", "nplate": "non_plated", "via": "via"}
                rebuilt = [
                    {
                        "num": row["num"],
                        "count": old_counts.get(row["num"], "0"),
                        "shape": row["shape"],
                        "type": type_back.get(row["type"], row["type"]),
                        "type2": row["type2"],
                        "min_tol": row["min_tol"],
                        "max_tol": row["max_tol"],
                        "bit": row["bit"],
                        "user_des": row["user_des"],
                        "finish_size": row["finish_size"],
                        "drill_size": row["drill_size"],
                        "slot_len": row["slot_len"],
                    }
                    for row in self.buffer
                ]
                if callable(self.mutate_after_set):
                    self.mutate_after_set(layer, rebuilt)
                self.tables[layer] = rebuilt
            return "0", ""
        if command == "chklist_report_cat":
            self.commands.append((command, params))
            lines = [".checklist valor_analysis_brd_drill"]
            for key, (screen, total) in self.categories.items():
                lines.append(f".category '{key}' '{screen}' {total} 0 0 0 0 0")
            Path(str(params["out_file"])).write_text("\n".join(lines), encoding="utf-8")
            return "0", ""
        if command == "chklist_res_sel_category":
            self.commands.append((command, params))
            screen = str(params["category"])
            if screen in self.fail_sel_categories:
                return "9", "sel fail"
            self.selected_key = next(
                (key for key, (name, _) in self.categories.items() if name == screen), ""
            )
            return "0", ""
        if command == "chklist_res_goto_measure":
            self.commands.append((command, params))
            ind = int(params["ind"])
            if (self.selected_key, ind) in self.fail_goto_indices:
                return "7", "goto fail"
            return "0", ""
        if command == "chklist_res_snapshot":
            self.commands.append((command, params))
            goto = [c for c in self.commands if c[0] == "chklist_res_goto_measure"]
            index = int(goto[-1][1]["ind"]) if goto else 1
            stem = Path(str(params["dir_path"]))
            stem.mkdir(parents=True, exist_ok=True)
            if self.snapshot_raise_on == (self.selected_key, index):
                (stem / f"{stem.name}.txt").write_text("partial", encoding="utf-8")
                raise RuntimeError("snapshot exploded")
            if self.snapshot_status != "0":
                return self.snapshot_status, ""
            if (self.selected_key, index) in self.raw_snapshots:
                (stem / f"{stem.name}.txt").write_text(
                    self.raw_snapshots[(self.selected_key, index)], encoding="utf-8"
                )
                return "0", ""
            item = self.snapshots.get((self.selected_key, index))
            if item is None:
                return "0", ""
            layer, x, y, um = item
            text = (
                f"{DRILL_CHECKLIST} 1 {DRILL_CHECKLIST} {self.selected_key} "
                f"{layer} {x} {y} {um} R 200"
            )
            (stem / f"{stem.name}.txt").write_text(text, encoding="utf-8")
            return "0", ""
        return super().com(command, **params)

    def vof(self):
        self.commands.append(("VOF", {}))

    def von(self):
        self.commands.append(("VON", {}))

    def reply(self, command, params):
        if command == "get_units":
            return "0", self.units
        return "0", ""

    def command_names(self):
        return [name for name, _ in self.commands]


class ChklistUtilsAndIsolationTests(unittest.TestCase):
    def test_resolve_probe_dir_and_parse_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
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


class DrillBigSmallTests(unittest.TestCase):
    def test_context_lists_drill_layers_and_validates_step(self):
        service = DrillBigSmallService(FakeDrillGenesis())
        context = service.load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.layers, ("f01", "1.txt"))
        self.assertTrue(context.ready)
        bad = service.load_context("dwg")
        self.assertIn("不存在 Step dwg", bad.error_message)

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
        result = DrillBigSmallService(genesis).run(
            DrillBigSmallRequest("JobX", "edit", ("f01", "1.txt"))
        )
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all("-o break_sr" not in arg for arg in genesis.info_args))
        self.assertEqual((result.max_um, result.max_tool, result.max_layer), (1800, 25, "f01"))
        self.assertEqual((result.min_um, result.min_tool, result.min_layer), (250, 10, "f01"))
        self.assertEqual(result.tool_count, 2)
        self.assertIn("1.txt：无实际钻孔刀具", "\n".join(result.details))
        self.assertEqual(diameter_mm(1250), "1.250")
        self.assertEqual(genesis.units, "inch")

    def test_run_fails_when_any_selected_layer_read_fails(self):
        genesis = FakeDrillGenesis()
        genesis.fail_layers.add("1.txt")
        result = DrillBigSmallService(genesis).run(
            DrillBigSmallRequest("JobX", "edit", ("f01", "1.txt"))
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.layers, ("f01",))
        self.assertEqual(result.failed_layers, ("1.txt",))
        self.assertIn("1.txt", result.message)
        self.assertIn("1.txt：读取刀具表失败", "\n".join(result.details))

    def test_run_rejects_all_empty_count_layers(self):
        genesis = FakeDrillGenesis()
        genesis.tables["1.txt"] = [_tool("hole", 200, 200, num=3, count=0)]
        result = DrillBigSmallService(genesis).run(
            DrillBigSmallRequest("JobX", "edit", ("1.txt",))
        )
        self.assertFalse(result.ok)
        self.assertIn("无实际钻孔刀具", result.message)

    def test_holes_in_layer_binds_real_number_and_skips_zero_count(self):
        genesis = FakeDrillGenesis()
        genesis.tables["f01"] = [
            _tool("hole", 200, 200, num=7, count=0),
            _tool("hole", 450, 450, num=12, count=5),
        ]
        rows = read_tool_rows(genesis, "JobX", "edit", "f01")
        self.assertEqual(holes_in_layer("f01", rows), (("f01", 12, "hole", 450),))


class CheckedGenesis(FakeDrillGenesis):
    def __init__(self):
        super().__init__()
        self.categories = {"via2via": ("Via to Via", 0)}
        self.features = {}

    def list_layers(self, job, **kwargs):
        return super().list_layers(job)

    def do_info(self, args, units="mm"):
        if args.endswith("-d SR"):
            return {"gSRstep": []}
        return super().do_info(args, units)

    def do_info_text(self, args, units="mm"):
        layer = args.split("-e ")[1].split(" ")[0].split("/")[-1]
        if layer in self.features:
            return self.features[layer]
        lines = []
        x = 0 if layer == "f01" else 500
        for row in self.tables[layer]:
            for i in range(int(row["count"])):
                x += 5
                pos = f"#L {x} 0 {x} 2" if row["shape"] == "slot" else f"#P {x} 0"
                lines.append(f"{pos} r{row['drill_size']} P {row['num']}")
        return "\n".join(lines)


class CheckedCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        probe = patch.object(da, "PROBE_DIR", Path(temp.name))
        probe.start()
        self.addCleanup(probe.stop)

    def _apply(self, genesis, picks, preview=None):
        service = DrillResizeService(genesis)
        ctx = service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        request = DrillResizeRequest("JobX", "edit", picks, ctx.snapshot)
        return service.apply(request, preview=preview or dict(ctx.tools_by_layer))


class DrillTableRegressionTests(CheckedCase):
    def _batch(self, slot):
        client = CheckedGenesis()
        layers = ("f01", "1.txt")
        for name in layers:
            client.tables[name] = [
                _tool("slot" if slot else "hole", 321, 300, num=7, count=5, slot_len="123.45"),
                _tool("hole", 400, 400, num=23, count=3, type_="non_plated"),
            ]
        if slot:
            service = SlotAddOneService(client)
            request = SlotAddOneRequest("JobX", "edit", layers)
        else:
            service = DrillResizeService(client)
            request = DrillResizeRequest("JobX", "edit", tuple(DrillResizePick(name, 7) for name in layers),
                                         service.load_context().snapshot)
        preview = {name: service.load_tools("JobX", "edit", name) for name in layers}
        return client, service, request, preview

    def test_each_tool_keeps_its_preview_and_changes_only_the_planned_diameter(self):
        for slot, target in ((True, 323), (False, 300)):
            with self.subTest(slot=slot):
                client, service, request, preview = self._batch(slot)
                self.assertEqual(preview["f01"][0].new_drill_size_um, 323 if slot else 0)
                original = read_tool_rows(client, "JobX", "edit", "f01")
                self.assertEqual([row.tool.number for row in original], [7, 23])
                self.assertEqual(original[0].tool.drill_size_um, 321)
                result = service.apply(request, preview=preview)
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.layers, result.changed), (("f01", "1.txt"), 2))
                for layer in result.layers:
                    rows = read_tool_rows(client, "JobX", "edit", layer)
                    self.assertEqual(rows[1], original[1])
                    self.assertEqual(rows[0].tool.drill_size_um, target)
                    self.assertEqual((rows[0].count, rows[0].slot_len), (5, "123.45"))
                self.assertTrue(all(arg.endswith(" -d TOOL") for arg in client.info_args))
                self.assertEqual(client.units, "inch")

    def test_second_layer_drift_lost_reply_and_bad_readback_have_distinct_results(self):
        for slot in (True, False):
            for phase, sets, confirmed in (("写前复核", 1, 1), ("写入结果未知", 2, 1), ("写后复核", 2, 2)):
                with self.subTest(slot=slot, phase=phase):
                    client, service, request, preview = self._batch(slot)
                    com = client.com

                    def interfere(command, **params):
                        reply = com(command, **params)
                        if command == "tools_set":
                            if params["layer"] == "f01" and phase == "写前复核":
                                client.tables["1.txt"][0]["bit"] = "other"
                            if params["layer"] == "1.txt":
                                if phase == "写入结果未知":
                                    raise EOFError("lost")
                                client.tables["1.txt"][0]["count"] = "9"
                        return reply

                    client.com = interfere
                    result = service.apply(request, preview=preview)
                    self.assertFalse(result.ok)
                    self.assertIn(phase, result.message)
                    self.assertIn("不要重复执行", result.message)
                    self.assertEqual(result.layers, ("f01", "1.txt")[:confirmed])
                    self.assertEqual((result.changed, len(result.details)), (1, 1))
                    self.assertEqual(client.command_names().count("tools_set"), sets)
                    self.assertEqual(client.command_names().count("tools_tab_reset"), sets)
                    self.assertEqual(client.units, "inch")


class DrillResizeTests(CheckedCase):
    def test_all_drill_diameters_reuse_board_rows_without_changing_snapshot_or_writes(self):
        client = CheckedGenesis()
        client.layers.append(LayerMeta("aux", "misc", "drill"))
        client.tables["aux"] = [_tool("hole", 91, num=5, count=1)]
        client.tables["f01"] = [
            _tool("hole", 135, 120, num=7, count=1),
            _tool("slot", 1800, num=25, count=3, slot_len="900"),
            _tool("hole", 6000, num=30, count=0),
        ]
        client.tables["1.txt"] = [_tool("hole", 10, num=33, count=0)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.diameters, (("f01", ((7, 135), (25, 1800))), ("1.txt", ()), ("aux", ((5, 91),))))
        self.assertEqual([i.name for i in ctx.layers], ["f01", "1.txt"])
        self.assertEqual(set(dict(ctx.tools_by_layer)), {"f01", "1.txt"})
        self.assertEqual(len([arg for arg in client.info_args if arg.endswith("-d TOOL")]), 3)
        self.assertNotIn("tools_tab_reset", client.command_names())
        self.assertEqual(client.units, "inch")
        client.fail_layers.add("aux")
        partial = service.load_context()
        self.assertTrue(partial.ready, partial.error_message)
        self.assertIsNone(dict(partial.diameters)["aux"])
        self.assertEqual(ctx.snapshot, partial.snapshot)
        client.info_args.clear()
        result = service.apply(DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 7),), ctx.snapshot),
                               preview=dict(ctx.tools_by_layer))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.layers, ("f01",))
        self.assertFalse(any("/aux " in arg for arg in client.info_args))
        self.assertEqual([row["drill_size"] for row in client.tables["f01"]], ["150", "1800", "6000"])

    def test_switch_during_aux_read_invalidates_both_diameters_and_snapshot(self):
        client = CheckedGenesis()
        client.layers.append(LayerMeta("aux", "misc", "drill"))
        client.tables["aux"] = [_tool("hole", 91, num=5)]
        read = client.do_info

        def switch_editor(args, units="mm"):
            result = read(args, units)
            if "/aux -d TOOL" in args:
                client.get_active_context = lambda **kwargs: ("JobX", "pnl")
            return result

        with patch.object(client, "do_info", side_effect=switch_editor):
            ctx = DrillResizeService(client).load_context()
        self.assertFalse(ctx.ready)
        self.assertFalse(ctx.snapshot)
        self.assertFalse(ctx.diameters)
        self.assertIn("已切换", ctx.error_message)

    def test_incomplete_analysis_still_reports_diameters_without_enabling_resize(self):
        client = CheckedGenesis()
        client.categories.clear()
        client.tables["1.txt"] = [_tool("hole", 125, num=10, count=1)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertFalse(ctx.ready)
        self.assertFalse(ctx.snapshot)
        self.assertFalse(ctx.tools_by_layer)
        self.assertEqual(dict(ctx.diameters)["1.txt"], ((10, 125),))
        with patch.object(client, "get_active_context", return_value=("JobX", "pnl")):
            self.assertFalse(service.load_context("edit").diameters)
        self.assertNotIn("tools_tab_reset", client.command_names())

    def test_nearest_grid_and_same_diameter_preserves_numbers(self):
        self.assertEqual(COMPENSATION_GRID_UM, 50)
        self.assertEqual(compensated_size(220), 200)
        self.assertEqual(compensated_size(270), 250)
        self.assertEqual(compensated_size(125), 150)
        self.assertEqual(compensated_size(200), 200)
        self.assertTrue(needs_compensation(220))
        self.assertFalse(needs_compensation(200))

        tools = (
            SlotTool(10, "hole", 220, 220),
            SlotTool(20, "hole", 0, 2000),
            SlotTool(30, "slot", 270, 270),
        )
        planned, conflicts = plan_compensation(tools, (10,))
        self.assertEqual(conflicts, ())
        self.assertEqual(planned[0].new_drill_size_um, 200)
        self.assertTrue(planned[0].changed)
        self.assertFalse(planned[2].changed)

        for a, b in ((135, 150), (135, 145)):
            planned, errors = plan_compensation(
                (SlotTool(7, "hole", 0, a), SlotTool(26, "hole", 0, b)), (7, 26))
            self.assertEqual(errors, ())
            self.assertEqual([(t.number, t.new_drill_size_um or t.drill_size_um) for t in planned],
                             [(7, 150), (26, 150)])
        self.assertTrue(plan_compensation(tools, (30,))[1])

    def test_load_context_exposes_unread_layer_errors_instead_of_empty_table(self):
        genesis = CheckedGenesis()
        genesis.fail_layers.add("1.txt")
        context = DrillResizeService(genesis).load_context()
        self.assertFalse(context.ready)
        self.assertIn("未读全", context.error_message)
        self.assertEqual(context.unread_layers, ("1.txt",))
        self.assertIsNone(dict(context.diameters)["1.txt"])
        self.assertIn("1.txt", context.warning_message)
        tables = dict(context.tools_by_layer)
        self.assertIn("f01", tables)
        self.assertNotIn("1.txt", tables)

        genesis.fail_layers.add("f01")
        all_failed = DrillResizeService(genesis).load_context()
        self.assertFalse(all_failed.ready)
        self.assertIn("读取钻孔层刀具表失败", all_failed.error_message)

    def test_apply_preserves_all_fields_real_numbers_and_non_plated_type(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [
            _tool(
                "hole", 220, 220, num=10, count=33, type_="non_plated",
                min_tol="25", max_tol="25", bit="b1", user_des="npth_a",
            ),
            _tool("slot", 500, 500, num=22, count=5, type_="plated", slot_len="1250.5"),
        ]
        result = self._apply(genesis, (DrillResizePick("f01", 10),))
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all("-o break_sr" not in arg for arg in genesis.info_args))
        self.assertEqual(result.changed, 1)
        self.assertEqual(genesis.tables["f01"][0]["num"], "10")
        self.assertEqual(genesis.tables["f01"][0]["drill_size"], "200")
        self.assertEqual(genesis.tables["f01"][0]["finish_size"], "220")
        self.assertEqual(genesis.tables["f01"][0]["type"], "non_plated")
        self.assertEqual(genesis.tables["f01"][0]["count"], "33")
        self.assertEqual(genesis.tables["f01"][1]["slot_len"], "1250.5")
        add_calls = [params for name, params in genesis.commands if name == "tools_tab_add"]
        self.assertEqual(add_calls[0]["num"], 10)
        self.assertEqual(add_calls[0]["type"], "nplate")
        self.assertEqual(genesis.units, "inch")

    def test_apply_aborts_entire_batch_on_unsafe_clearance_with_zero_writes(self):
        genesis = CheckedGenesis()
        genesis.tables["1.txt"] = [_tool("hole", 125, 125, num=1, count=4)]
        genesis.tables["f01"] = [_tool("hole", 135, 135, num=1, count=2)]
        genesis.features["f01"] = "#P 0 0 r135 P 1\n#P .240 0 r135 P 1"
        result = self._apply(genesis, (DrillResizePick("1.txt", 1), DrillResizePick("f01", 1)))
        self.assertFalse(result.ok)
        self.assertIn("孔距不足", result.message)
        self.assertNotIn("tools_tab_reset", genesis.command_names())
        self.assertNotIn("tools_set", genesis.command_names())
        self.assertEqual(genesis.tables["1.txt"][0]["drill_size"], "125")

    def test_apply_detects_preserved_field_corruption_after_write(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [
            _tool("hole", 220, 220, num=1, count=15, type_="non_plated", min_tol="10"),
        ]
        genesis.mutate_after_set = lambda _layer, rows: rows[0].__setitem__("count", "14")
        result = self._apply(genesis, (DrillResizePick("f01", 1),))
        self.assertFalse(result.ok)
        self.assertIn("加工数", result.message)
        self.assertIn("不要重复执行", result.message)

    def test_apply_rejects_stale_preview_before_writing(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [_tool("hole", 220, 220, num=1, count=10)]
        stale_preview = {"f01": (SlotTool(1, "hole", 220, 210),)}
        result = self._apply(genesis, (DrillResizePick("f01", 1),), stale_preview)
        self.assertFalse(result.ok)
        self.assertIn("刀具表已变化", result.message)
        self.assertNotIn("tools_set", genesis.command_names())


class ClearanceTests(CheckedCase):
    def _context(self, sizes, edges, counts=()):
        tools = tuple(SlotTool(n, "hole", size, size) for n, size in enumerate(sizes, 1))
        return DrillResizeContext(
            "JobX", "edit", ("edit",), (DrillResizeLayerInfo("f01", len(tools), len(tools)),),
            (("f01", tools),), analysis=DrillAnalysisResult(True, "edit"), snapshot="ok",
            counts=tuple(("f01", n, c) for n, c in enumerate(counts, 1)),
            diameters=(("f01", tuple((n, size) for n, size in enumerate(sizes, 1)
                                     if not counts or counts[n - 1] > 0)),),
            clearances=tuple(DrillClearance(("f01", a), ("f01", b), gap, "xy")
                             for a, b, gap in edges))

    def test_priority_exact_boundary_and_exclusions(self):
        cases = (
            ((135, 185), 110, (1, 2), {2}),
            ((135, 185), 110, (2, 2), {1}),
            ((135, 195), 108, (999, 1), {2}),
            ((135, 185), 115, (1, 1), {1, 2}),
            ((135, 185), 114.9999, (1, 1), {1}),
            ((135, 165), 100, (1, 1), {1, 2}),
            ((110, 210), 90, (1, 1), {1, 2}),
            ((110, 210), 89, (1, 1), set()),
            ((24, 135), 120, (1, 0), set()),
        )
        for sizes, gap, counts, expected in cases:
            with self.subTest(sizes=sizes, gap=gap, counts=counts):
                ctx = self._context(sizes, [(1, 2, gap)], counts)
                selected, _ = select_safe(ctx, {("f01", 1), ("f01", 2)})
                self.assertEqual(selected, {("f01", n) for n in expected})

    def test_rejected_shrink_cascades_and_unrelated_tool_still_changes(self):
        ctx = self._context((110, 210, 310, 135), [(1, 2, 89), (2, 3, 90)])
        picked, reasons = select_safe(ctx, {("f01", n) for n in range(1, 5)})
        self.assertEqual(picked, {("f01", 4)})
        self.assertEqual(len(reasons), 3)
        self.assertIn("原稿异常", reasons[("f01", 3)])

    def test_cross_layer_order_and_slot_to_circle_minimum(self):
        a, b = ("f01", 1), ("1.txt", 1)
        holes = [Hole(a, 0, 0, 135), Hole(b, 250, 0, 165),
                 Hole(("f01", 2), -220, 0, 100, 0, 500)]
        edges = clearances(holes)
        self.assertEqual(sorted(e.gap_um for e in edges), [100., 102.5])
        ctx = DrillResizeContext("J", "edit", tools_by_layer=(
            ("f01", (SlotTool(1, "hole", 135, 135),)),
            ("1.txt", (SlotTool(1, "hole", 165, 165),))), clearances=edges)
        self.assertEqual(write_order(ctx, {a, b}, ("f01", "1.txt")), ("1.txt", "f01"))

    def test_same_diameter_preserves_real_numbers_and_slot_on_write(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", v, v, num=n, count=1)
                                for n, v in ((7, 135), (9, 145), (26, 150), (33, 165))]
        client.tables["f01"].append(_tool("slot", 502, 500, num=77, count=1, slot_len="1700"))
        result = self._apply(client, tuple(DrillResizePick("f01", n) for n in (7, 9, 33)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([(r["num"], r["drill_size"], r["finish_size"]) for r in client.tables["f01"]],
                         [("7", "150", "135"), ("9", "150", "145"), ("26", "150", "150"),
                          ("33", "150", "165"), ("77", "502", "500")])
        self.assertLess(client.command_names().index("chklist_run"), client.command_names().index("tools_set"))

    def test_missing_analysis_wrong_count_or_shifted_geometry_blocks_batch(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", 135, 135, num=1, count=1)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        request = DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 1),), ctx.snapshot)
        for feature in ("", "#P 2 3 r135 P 1", "#P 5 0 r135 P 0", "#P 5 0 r135 N 1"):
            client.features["f01"] = feature
            self.assertFalse(service.apply(request, preview=dict(ctx.tools_by_layer)).ok)
        client.features.clear()
        client.categories.clear()
        self.assertFalse(service.load_context().ready)
        self.assertFalse(service.apply(request, preview=dict(ctx.tools_by_layer)).ok)
        self.assertNotIn("tools_tab_reset", client.command_names())


class DrillAnalysisTests(unittest.TestCase):
    def _run_catalog(self, genesis, text):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)):
            service = DrillAnalysisService(genesis)
            with patch.object(service, "_category_catalog", return_value=text):
                result = service.run(DrillAnalysisRequest("JobX", "edit"))
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertIn("chklist_res_close", genesis.command_names())
            return result

    def test_missing_or_corrupt_spacing_catalog_is_not_zero(self):
        for catalog in (
            "", ".checklist valor_analysis_brd_drill", "invalid report",
            ".category 'npth2rout_p' 'NPTH to Rout %' 5 0 0",
            ".category 'via2via' 'Via to Via' BAD 0 0",
            ".category 'via2via' 'Via to Via' -1 0 0",
            ".category 'via2via' 'Via to Via'",
            ".category 'via2via' '' 0 0 0",
        ):
            with self.subTest(catalog=catalog):
                genesis = FakeDrillGenesis()
                result = self._run_catalog(genesis, catalog)
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
                self.assertEqual(result.finding_count, 0)
                self.assertTrue(result.notes)
                self.assertNotIn("未检出", result.message)
                self.assertNotIn("chklist_res_sel_category", genesis.command_names())

    def test_explicit_zero_is_complete_even_with_unrelated_categories(self):
        genesis = FakeDrillGenesis()
        result = self._run_catalog(genesis, (
            '.category "via2via" "Via to Via" 0 0 0\n'
            ".category 'npth2rout_p' 'NPTH to Rout %' 3 0 0\n"
            ".category 'unrelated' 'Other' BAD 0 0"
        ))
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.incomplete)
        self.assertIn("未检出", result.message)
        self.assertNotIn("chklist_res_sel_category", genesis.command_names())

    def test_damaged_target_never_promotes_other_category_to_global_minimum(self):
        for damaged in (
            ".category 'via2via' 'Via to Via' BAD 0 0",
            ".category 'via2via' 'Via to Via' 1.2 0",
            ".category 'via2via' 'Via to Via'",
            ".category 'via2via' 'Via to Via' 0 -1",
            ".category 'via2via' 'Via to Via' 0 ２",
            ".category 'via2via' 'Via to Via\" 0 0",
            ".category 'via2via' 'Via to Via' 0 0\n.category 'via2via' 'Via to Via' 1 0",
        ):
            with self.subTest(damaged=damaged):
                genesis = FakeDrillGenesis()
                genesis.categories = {"pth2pth": ("PTH to PTH", 1), "via2via": ("Via to Via", 1)}
                genesis.snapshots[("pth2pth", 1)] = ("f01", 10, 20, 300)
                genesis.snapshots[("via2via", 1)] = ("f01", 20, 30, 100)
                result = self._run_catalog(genesis, damaged + "\n.category 'pth2pth' 'PTH to PTH' 0 1")
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
                self.assertEqual((result.finding_count, result.min_distance_um), (1, 300))
                self.assertIn("via2via", "\n".join(result.notes))
                self.assertIn("局部参考", result.message)
                self.assertEqual(genesis.command_names().count("chklist_res_sel_category"), 1)

    def test_interrupted_snapshot_preserves_only_confirmed_readings(self):
        genesis = FakeDrillGenesis()
        genesis.categories = {"via2via": ("Via to Via", 3)}
        genesis.snapshots[("via2via", 1)] = ("f01", 1, 2, 254)
        genesis.snapshot_raise_on = ("via2via", 2)
        result = self._run_catalog(genesis, ".category 'via2via' 'Via to Via' 3 0 0")
        self.assertFalse(result.ok)
        self.assertTrue(result.incomplete)
        self.assertEqual((result.finding_count, result.min_distance_um), (1, 254))
        self.assertIn("snapshot exploded", result.message)
        self.assertIn("局部参考", result.message)
        self.assertEqual(genesis.command_names().count("chklist_res_snapshot"), 2)

    def test_failed_open_does_not_clean_unowned_layers_or_close_checklist(self):
        genesis = FakeDrillGenesis()

        def fail_open(job, step):
            genesis.layers.append(LayerMeta("user_new_signal", "board", "signal", "top"))
            raise RuntimeError("open_step failed")

        with patch.object(genesis, "open_step", fail_open), patch.object(da, "PROBE_DIR", ROOT):
            result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
        self.assertFalse(result.ok)
        self.assertEqual(genesis.deleted, [])
        self.assertNotIn("chklist_res_close", genesis.command_names())
        self.assertNotIn("chklist_close", genesis.command_names())

    def test_only_fresh_checklist_layers_with_known_names_and_types_are_removed(self):
        genesis = FakeDrillGenesis()
        genesis.layers.append(LayerMeta("1.txt+++", "board", "misc", "none"))
        genesis.temp_layers = ("f01+++", "user_new_signal", "other+++")
        service = DrillAnalysisService(genesis)

        def catalog(stamp):
            genesis.layers.append(LayerMeta("xytd+++", "board", "misc", "none"))
            return ".category 'via2via' 'Via to Via' 0 0 0"

        with patch.object(service, "_category_catalog", catalog), patch.object(da, "PROBE_DIR", ROOT):
            result = service.run(DrillAnalysisRequest("JobX", "edit"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(genesis.deleted, ["f01+++"])

    def test_checklist_name_alone_does_not_authorize_signal_layer_cleanup(self):
        genesis = FakeDrillGenesis()
        com = genesis.com

        def insert_signal(command, **params):
            if command == "chklist_run":
                genesis.layers.append(LayerMeta("f01+++", "board", "signal", "top"))
            return com(command, **params)

        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)), \
                patch.object(genesis, "com", insert_signal):
            result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
        self.assertEqual(genesis.deleted, [])
        self.assertIn("f01+++", "\n".join(result.notes))

    def test_cleanup_keeps_changed_layer_and_skips_switched_editor(self):
        for switched in (False, True):
            genesis = FakeDrillGenesis()
            genesis.temp_layers = ("f01+++",)
            service = DrillAnalysisService(genesis)

            def catalog(stamp):
                if switched:
                    genesis.get_active_context = lambda **kwargs: ("JobY", "edit")
                else:
                    genesis.layers[-1] = LayerMeta("f01+++", "board", "signal", "top")
                return ".category 'via2via' 'Via to Via' 0 0 0"

            with self.subTest(switched=switched), patch.object(service, "_category_catalog", catalog), \
                    patch.object(da, "PROBE_DIR", ROOT):
                result = service.run(DrillAnalysisRequest("JobX", "edit"))
                self.assertEqual(genesis.deleted, [])
                self.assertTrue(result.notes)
                if switched:
                    self.assertNotIn("chklist_close", genesis.command_names())
                    self.assertFalse(result.ok)

    def test_categories_exclude_percentage_and_strict_snapshot_parsing(self):
        keys = [key for key, _ in DRILL_CATEGORIES]
        self.assertEqual(
            keys,
            [
                "via2via", "via2pth", "via2npth", "via2rout",
                "pth2pth", "pth2npth", "pth2rout", "npth2npth", "npth2rout",
            ],
        )
        self.assertNotIn("npth2rout_p", keys)
        self.assertTrue(BRD_DRILL_PARAMS.startswith("((") and BRD_DRILL_PARAMS.endswith("))"))

        # 分类清单含 npth2rout_p 必须被过滤
        catalog = (
            ".category 'via2via' 'Via to Via' 2 0 0\n"
            ".category 'npth2rout_p' 'NPTH to Rout %' 5 0 0\n"
            ".category 'pth2pth' 'PTH to PTH' 0 0 0\n"
        )
        self.assertEqual(spacing_categories(catalog), (("via2via", "Via to Via", 2),))

        # 合法快照
        ok_text = "valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 12.3456 7.8900 254 R 200"
        finding = parse_spacing_snapshot(ok_text, "via2via", "Via to Via", 1)
        self.assertIsNotNone(finding)
        self.assertEqual((finding.distance_um, finding.layer), (254, "f01"))

        # 拒绝未知单位后缀、百分比、负数、NaN/Inf
        for bad_val in ("120mil", "0.25mm", "15%", "-10", "NaN", "inf", "abc"):
            bad_text = f"valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 1.0 2.0 {bad_val} R 200"
            self.assertIsNone(parse_spacing_snapshot(bad_text, "via2via", "Via to Via", 1), bad_val)

    def test_run_ignores_npth2rout_percentage_and_cleans_probes_and_temp_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            genesis = FakeDrillGenesis()
            genesis.categories = {
                "via2via": ("Via to Via", 2),
                "npth2rout_p": ("NPTH to Rout %", 1),
                "pth2pth": ("PTH to PTH", 1),
            }
            genesis.snapshots = {
                ("via2via", 1): ("f01", 10.0, 20.0, 330),
                ("via2via", 2): ("f01", 12.3456, 7.89, 254),
                ("npth2rout_p", 1): ("f01", 1.0, 1.0, 5),  # 百分比极小值绝不能进入竞争
                ("pth2pth", 1): ("1.txt", 30.0, 40.0, 305),
            }
            genesis.temp_layers = ("xytd+++",)
            with patch.object(da, "PROBE_DIR", probe_dir):
                result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertTrue(result.ok, result.message)
            self.assertFalse(result.incomplete)
            self.assertEqual(result.min_distance_um, 254)
            self.assertEqual(result.finding_count, 3)
            self.assertEqual(format_mm(254), "0.254")
            self.assertIn("xytd+++", genesis.deleted)
            self.assertEqual(genesis.units, "inch")
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

    def test_run_flags_incomplete_when_category_exceeds_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            genesis = FakeDrillGenesis()
            total = MAX_MEASUREMENTS_PER_CATEGORY + 5
            genesis.categories = {"via2via": ("Via to Via", total)}
            for idx in range(1, MAX_MEASUREMENTS_PER_CATEGORY + 1):
                genesis.snapshots[("via2via", idx)] = ("f01", 1.0, 2.0, 300 + idx)
            with patch.object(da, "PROBE_DIR", probe_dir):
                result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(result.ok)
            self.assertTrue(result.incomplete)
            self.assertEqual(result.finding_count, MAX_MEASUREMENTS_PER_CATEGORY)
            self.assertIn("截断", "\n".join(result.notes))
            self.assertIn("结果不完整", result.message)
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

    def test_run_flags_incomplete_on_bad_snapshot_or_sel_failure_and_cleans_on_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            # 1) 快照含非法单位后缀 -> incomplete=True, ok=False
            genesis = FakeDrillGenesis()
            genesis.categories = {"via2via": ("Via to Via", 1)}
            genesis.raw_snapshots[("via2via", 1)] = (
                "valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 1.0 2.0 120mil R 200"
            )
            with patch.object(da, "PROBE_DIR", probe_dir):
                bad_snap = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(bad_snap.ok)
            self.assertTrue(bad_snap.incomplete)
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

            # 2) 选择分类失败 -> incomplete=True, ok=False
            genesis2 = FakeDrillGenesis()
            genesis2.categories = {"via2via": ("Via to Via", 1), "pth2pth": ("PTH to PTH", 1)}
            genesis2.fail_sel_categories.add("PTH to PTH")
            genesis2.snapshots[("via2via", 1)] = ("f01", 1.0, 2.0, 250)
            with patch.object(da, "PROBE_DIR", probe_dir):
                sel_fail = DrillAnalysisService(genesis2).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(sel_fail.ok)
            self.assertTrue(sel_fail.incomplete)
            self.assertIn("选择失败", "\n".join(sel_fail.notes))

            # 3) 快照阶段抛出异常 -> finally 必须清理探针目录与关闭检查表
            genesis3 = FakeDrillGenesis()
            genesis3.categories = {"via2via": ("Via to Via", 1)}
            genesis3.snapshot_raise_on = ("via2via", 1)
            with patch.object(da, "PROBE_DIR", probe_dir):
                crashed = DrillAnalysisService(genesis3).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(crashed.ok)
            self.assertIn("chklist_res_close", genesis3.command_names())
            self.assertIn("chklist_close", genesis3.command_names())
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])


class DrillWindowsUiTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self._tracked = []

    def tearDown(self):
        for widget in reversed(self._tracked):
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass

    def _track(self, win):
        self._tracked.append(win)
        return win

    def test_no_qmessagebox_or_hardcoded_white_in_drill_windows(self):
        for rel in (
            "src/xytd_cam/ui/drill_big_small_window.py",
            "src/xytd_cam/ui/drill_widgets.py",
            "src/xytd_cam/ui/drill_resize_window.py",
            "src/xytd_cam/ui/drill_analysis_window.py",
        ):
            source = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("QMessageBox", source, rel)
            self.assertNotIn("#FFFFFF", source, rel)

    def test_drill_layer_mouse_targets_separate_preview_from_selection(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService, _PreviewSlotAddOneService
        from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow

        for dialog, name, initial in (
            (self._track(SlotAddOneWindow(_PreviewSlotAddOneService())), "pth", ("f01",)),
            (self._track(DrillResizeWindow(_PreviewDrillResizeService())), "1.txt", ()),
        ):
            with self.subTest(window=type(dialog).__name__):
                self.assertTrue(dialog.wait_for_idle())
                if isinstance(dialog, DrillResizeWindow):
                    dialog._clear_selection()
                row = dialog._rows[name]
                self.assertEqual(dialog._selected_layers(), initial)
                QTest.mouseClick(row, Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertEqual(dialog._preview_layer, name)
                self.assertTrue(row.is_previewing())
                self.assertFalse(dialog._rows["f01"].is_previewing())
                self.assertEqual(dialog._selected_layers(), initial)
                QTest.mouseClick(row.check_box, Qt.RightButton)
                self.assertFalse(row.is_checked())
                QTest.mouseClick(row.check_box, Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertEqual(dialog._selected_layers(), initial + (name,))
                self.assertTrue(row.is_checked())
                self.assertTrue(row.check_box.is_checked())
                QTest.mouseClick(dialog._rows["f01"], Qt.LeftButton)
                self.assertTrue(dialog.wait_for_idle())
                self.assertFalse(row.is_previewing())
                self.assertEqual(dialog._selected_layers(), initial + (name,))

    def test_drill_layer_badges_and_enablement_survive_busy_state(self):
        from xytd_cam.ui.contracts import SlotLayerInfo
        from xytd_cam.ui.drill_resize_window import _ResizeLayerRow
        from xytd_cam.ui.slot_add_one_window import _SlotLayerRow
        from xytd_cam.ui.window_utils import ensure_qt_app

        app = ensure_qt_app()
        slot = self._track(_SlotLayerRow(SlotLayerInfo("pth", 2, 0), False, False, None, None))
        info = DrillResizeLayerInfo("pth", 2, 2)
        resize = self._track(_ResizeLayerRow(info, 0, 2, False, False, False, None, None))
        for row in (slot, resize):
            row.setEnabled(False)
            self.assertFalse(row.check_box.isEnabled())
            row.setEnabled(True)
        self.assertEqual(slot.slot_badge.text(), "无槽孔刀")
        self.assertTrue(slot.check_box.isEnabled())
        self.assertEqual(resize.need_badge.text(), "无需补偿")
        self.assertFalse(resize.check_box.isEnabled())
        resize.set_metrics(info, 1, 2, unread=True)
        self.assertEqual(resize.need_badge.text(), "读取失败")
        self.assertFalse(resize.check_box.isEnabled())
        resize.set_metrics(info, 1, 2)
        self.assertEqual(resize.need_badge.text(), "需补偿 1")
        self.assertTrue(resize.check_box.isEnabled())
        app.processEvents()

    def test_drill_big_small_window_handles_success_and_partial_failure(self):
        from xytd_cam.ui.drill_big_small_window import DrillBigSmallWindow
        from xytd_cam.ui.preview import _PreviewDrillBigSmallService

        win = self._track(DrillBigSmallWindow(_PreviewDrillBigSmallService()))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.max_value_label.text(), "2.000")
        self.assertEqual(win.min_value_label.text(), "0.200")
        self.assertEqual(win.result_badge.property("badge"), "countActive")
        win.on_theme_changed("dark")

        class _PartialFailSvc:
            def load_context(self, step=None):
                return DrillBigSmallContext("JobX", "edit", ("edit",), ("f01", "1.txt"))

            def run(self, _req):
                return DrillBigSmallResult(
                    False, "edit", ("f01",), details=("1.txt：读取刀具表失败",),
                    failed_layers=("1.txt",), message="edit：部分钻孔层读取失败（1.txt）",
                )

        fail_win = self._track(DrillBigSmallWindow(_PartialFailSvc()))
        self.assertTrue(fail_win.wait_for_idle())
        self.assertEqual(fail_win.result_badge.property("badge"), "danger")
        self.assertFalse(fail_win.alert_banner.isHidden())
        self.assertEqual(fail_win.max_value_label.text(), "—")

    def test_diameter_projection_recomputes_extremes_and_browsing_preserves_picks(self):
        from dataclasses import replace
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        ctx = ClearanceTests()._context((135, 165), [])
        ctx = replace(ctx, diameters=ctx.diameters + (("aux", ((7, 140), (9, 160))), ("empty", ())))
        win = self._track(DrillResizeWindow(object(), ctx))
        (low, high), (local_low, local_high) = win.diameter_labels
        self.assertIn("0.135 → 0.140", low.text())
        self.assertIn("f01 #1 → aux #7", low.text())
        self.assertIn("0.165 → 0.160", high.text())
        self.assertIn("f01 #2 → aux #9", high.text())
        self.assertIn("0.135 → 0.150", local_low.text())
        self.assertIn("0.165 → 0.150", local_high.text())
        win.diameter_layer.setCurrentText("aux")
        self.assertIn("0.140", local_low.text())
        self.assertEqual(win._picked, {("f01", 1), ("f01", 2)})
        win.diameter_layer.setCurrentText("empty")
        self.assertIn("无在用刀具", local_high.text())
        win._on_preview_layer("f01")
        self.assertEqual(win.diameter_layer.currentText(), "f01")
        win._clear_selection()
        self.assertIn("0.135", low.text())
        self.assertIn("0.165", high.text())
        self.assertNotIn("→", high.text())
        win._display_context(replace(ctx, diameters=ctx.diameters + (("failed", None),)))
        self.assertEqual(low.text(), "—")
        self.assertIn("failed", win.diameter_scope.toolTip())
        self.assertIn("0.135", local_low.text())
        self.assertTrue(win.btn_ok.isEnabled())
        win._lock_after_failure("写后结果未知", "请刷新")
        self.assertEqual(local_low.text(), "—")
        self.assertFalse(win.diameter_layer.isEnabled())

    def test_resize_diameter_browsing_available_with_failed_spacing(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        ctx = DrillResizeContext("JobX", "edit", ("edit",), error_message="检查不完整",
                                 analysis=DrillAnalysisResult(False, "edit", incomplete=True),
                                 diameters=(("f01", ((7, 100),)), ("aux", ((25, 1600),))))
        win = self._track(DrillResizeWindow(object(), ctx))
        self.assertTrue(win.diameter_layer.isEnabled())
        win.diameter_layer.setCurrentText("aux")
        self.assertIn("1.600", win.diameter_labels[1][1].text())
        self.assertIn("0.100", win.diameter_labels[0][0].text())
        self.assertFalse(win.btn_ok.isEnabled())
        self.assertFalse(win._picked)

    def test_resize_index_reuses_context_and_preserves_matrix_and_numeric_order(self):
        from xytd_cam.ui import drill_resize_window as resize

        layers = (DrillResizeLayerInfo("b", 3, 3), DrillResizeLayerInfo("a", 1, 1))
        tools = tuple(SlotTool(n, "hole", 200, size) for n, size in ((25, 201), (9, 200), (3, 245)))
        context = DrillResizeContext("J", "edit", ("edit",), layers, (("a", tools[:1]), ("b", tools)),
                                     analysis=DrillAnalysisResult(True, "edit"), snapshot="preview")
        win = self._track(resize.DrillResizeWindow(object(), context))
        win._select_all()
        with patch.object(resize, "_need_numbers", wraps=resize._need_numbers) as scan:
            for _ in range(3):
                win._refresh_summary()
                self.assertEqual(win._picked_picks(), (DrillResizePick("b", 3), DrillResizePick("b", 25),
                                                       DrillResizePick("a", 25)))
            self.assertEqual(scan.call_count, 0)
        win._display_context(DrillResizeContext("J", "edit", ("edit",), layers,
                                               (("b", tools[1:2]), ("a", ())),
                                               analysis=DrillAnalysisResult(True, "edit"), snapshot="fresh"))
        win._select_all()
        self.assertEqual(win._picked_picks(), ())
        self.assertFalse(win.btn_ok.isEnabled())
        self.assertFalse(win._is_unread("a"))
        self.assertEqual(win._tools_of("b"), tools[1:2])

    def test_resize_partial_read_requires_full_recheck_before_write(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService

        service = _PreviewDrillResizeService()
        ctx = service.load_context()
        partial = DrillResizeContext(ctx.job, ctx.step, ctx.steps, ctx.layers,
                                     ctx.tools_by_layer[:1], "未读全", unread_layers=("1.txt",))
        win = self._track(DrillResizeWindow(service, partial))
        self.assertTrue(win._is_unread("1.txt"))
        self.assertFalse(win.btn_ok.isEnabled())
        with patch.object(service, "load_context", wraps=service.load_context) as rpc:
            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            self.assertFalse(win._is_unread("1.txt"))
            self.assertEqual(win._need_numbers("1.txt"), (1,))
            win._on_preview_layer("f01")
            self.assertEqual(win._need_numbers("f01"), (1,))
            win._on_preview_layer("1.txt")
            self.assertTrue(win.wait_for_idle())
            rpc.assert_called_once()

    def test_drill_resize_window_inline_confirm_failure_lock_and_step_reset(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService

        svc = _PreviewDrillResizeService()
        win = self._track(DrillResizeWindow(svc))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(win._picked_picks()), 2)
        self.assertIn("0.125 → 0.150", win.diameter_labels[0][0].text())
        self.assertTrue(win.btn_ok.isEnabled())
        win._clear_selection()
        self.assertFalse(win.btn_ok.isEnabled())

        # 全选可补偿 -> 首次点执行进入内联确认态（不直接写入）
        win._select_all()
        self.assertEqual(len(win._picked_picks()), 2)
        self.assertTrue(win.btn_ok.isEnabled())
        win._on_apply()
        self.assertTrue(win._confirming)
        self.assertFalse(win.confirm_bar.isHidden())
        self.assertEqual(win.btn_ok.text(), "确认写入")

        # 取消确认恢复
        win._cancel_confirm()
        self.assertFalse(win._confirming)
        self.assertTrue(win.confirm_bar.isHidden())
        self.assertEqual(win.btn_ok.text(), "执行补偿")

        # 再次点执行 -> 点确认写入 -> 完成写后刷新复核闭环
        win._on_apply()
        win._on_apply()
        self.assertTrue(win.wait_for_idle())
        self.assertFalse(win._needs_refresh)
        self.assertEqual(win.feedback_banner.level, "success")
        self.assertEqual(len(win._picked_picks()), 0)
        self.assertIn("0.150", win.diameter_labels[0][0].text())
        self.assertNotIn("0.125", win.diameter_labels[0][0].text())
        self.assertEqual(win._need_numbers("f01"), ())
        self.assertEqual(win._need_numbers("1.txt"), ())
        self.assertEqual([tool.drill_size_um for tool in win._tools_of("f01")], [200, 2000, 270])
        win.on_theme_changed("dark")

        # 写入失败后必须锁定按钮与勾选，直到用户点击刷新解锁
        class _FailApplySvc:
            def __init__(self):
                self.reloads = 0

            def load_context(self, step=None):
                self.reloads += 1
                tables = (("f01", (SlotTool(1, "hole", 220, 220),)),)
                return DrillResizeContext(
                    "JobX", step or "edit", ("edit", "pnl"),
                    (DrillResizeLayerInfo("f01", 1, 1),), tables,
                    analysis=DrillAnalysisResult(True, step or "edit"), snapshot="test",
                )

            def apply(self, _req, *, preview=None):
                return DrillResizeResult(False, "edit", ("f01",), 0, (), (), "写后复核失败，不要重复执行")

        fail_svc = _FailApplySvc()
        lock_win = self._track(DrillResizeWindow(fail_svc))
        lock_win._select_all()
        lock_win._on_apply()
        lock_win._on_apply()
        self.assertTrue(lock_win.wait_for_idle())
        self.assertTrue(lock_win._needs_refresh)
        self.assertFalse(lock_win.btn_ok.isEnabled())
        self.assertEqual(lock_win.feedback_banner.level, "danger")

        # 点刷新后解锁并重新自动勾选
        lock_win._on_refresh()
        self.assertTrue(lock_win.wait_for_idle())
        self.assertFalse(lock_win._needs_refresh)
        self.assertEqual(lock_win._picked, {("f01", 1)})

        # TypeError 也可能在写入之后抛出，禁止去掉预览快照再次写入。
        with patch.object(fail_svc, "apply", side_effect=TypeError("写入后异常")) as apply:
            lock_win._select_all()
            lock_win._on_apply()
            lock_win._on_apply()
            self.assertTrue(lock_win.wait_for_idle())
            apply.assert_called_once()
            self.assertIn("preview", apply.call_args.kwargs)
            self.assertTrue(lock_win._needs_refresh)
            self.assertFalse(lock_win.btn_ok.isEnabled())
        lock_win._on_refresh()
        self.assertTrue(lock_win.wait_for_idle())

        # 切 Step 后重新检查与勾选
        lock_win._select_all()
        self.assertEqual(len(lock_win._picked), 1)
        lock_win.step_combo.setCurrentText("pnl")
        self.assertTrue(lock_win.wait_for_idle())
        self.assertEqual(lock_win._picked, {("f01", 1)})

    def test_post_write_spacing_regression_locks_window(self):
        from dataclasses import replace
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.preview import _PreviewDrillResizeService
        service = _PreviewDrillResizeService()
        win = self._track(DrillResizeWindow(service))
        read = service.load_context

        def drift(step):
            edge = DrillClearance(("f01", 1), ("f01", 2), 99.99, "f01")
            return replace(read(step), clearances=(edge,))

        with patch.object(service, "load_context", side_effect=drift):
            win._on_apply()
            win._on_apply()
            self.assertTrue(win.wait_for_idle())
            self.assertTrue(win._needs_refresh)
            self.assertIn("写后孔距不足", win.feedback_banner.label.text())

    def test_cancel_shrink_rechecks_neighbors_and_cancels_confirmation(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow
        from xytd_cam.ui.tokens import get_active_theme, set_active_theme
        from PyQt5.QtWidgets import QApplication
        ctx = ClearanceTests()._context((135, 165), [(1, 2, 100)])
        win = self._track(DrillResizeWindow(object(), ctx))
        win.show()
        self.assertEqual(len(win._picked), 2)
        win._on_apply()
        win._on_toggle_tool("f01", 2, False)
        self.assertFalse(win._confirming)
        self.assertFalse(win._picked)
        self.assertFalse(win.btn_ok.isEnabled())
        row = win._preview_rows[0]
        self.assertIn("92.5000", row.toolTip())
        self.assertNotIn("→", win.diameter_labels[0][0].text())
        self.assertIn("0.135", win.diameter_labels[0][0].text())
        self.assertFalse(row.check_box.isEnabled())
        self.addCleanup(set_active_theme, get_active_theme())
        for theme in ("light", "dark"):
            set_active_theme(theme)
            win.on_theme_changed(theme)
            win.resize(win.minimumWidth(), win.minimumHeight())
            QApplication.processEvents()
            self.assertGreaterEqual(row.width(), row.minimumSizeHint().width())
            self.assertTrue(row.reason.isVisible())
        win._on_toggle_tool("f01", 2, True)
        self.assertEqual(len(win._picked), 2)
        self.assertTrue(row.check_box.isEnabled())
        win.close()
        win.deleteLater()
        self._tracked.remove(win)
        from PyQt5.QtCore import QEvent
        QApplication.sendPostedEvents(win, QEvent.DeferredDelete)

    def test_drill_analysis_window_incomplete_warning_and_repolish(self):
        from xytd_cam.ui.drill_analysis_window import DrillAnalysisWindow

        class _IncompleteSvc:
            def load_context(self, step=None):
                return DrillAnalysisContext("JobX", "edit", ("edit",), ("f01",))

            def run(self, _req):
                finding = DrillSpacingFinding("via2via", "Via to Via", "f01", "1.0000", "2.0000", 260, 1)
                return DrillAnalysisResult(
                    False, "edit", 260, "via2via", "Via to Via", "f01", "1.0000", "2.0000",
                    1, (finding,), "raw", ("Via to Via 共 90 处，超过单类上限 64 处，已截断",),
                    True, "edit：结果不完整",
                )

        win = self._track(DrillAnalysisWindow(_IncompleteSvc()))
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.result_badge.text(), "结果不完整")
        self.assertEqual(win.result_badge.property("badge"), "warn")
        self.assertEqual(win.alert_banner.level, "warn")
        self.assertFalse(win.alert_banner.isHidden())
        self.assertEqual(win.distance_value_label.text(), "0.260")
        win.on_theme_changed("dark")

    def test_drill_window_replaces_stale_distance_after_catalog_damage_and_recovers(self):
        from xytd_cam.ui.drill_analysis_window import DrillAnalysisWindow

        genesis = FakeDrillGenesis()
        genesis.categories = {"via2via": ("Via to Via", 1)}
        genesis.snapshots[("via2via", 1)] = ("f01", 1, 2, 180)
        context = DrillAnalysisContext("JobX", "edit", ("edit",), ("f01",))
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)):
            win = self._track(DrillAnalysisWindow(DrillAnalysisService(genesis), context))
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.distance_value_label.text(), "0.180")
            genesis.categories["via2via"] = ("Via to Via", "BAD")
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.result_badge.text(), "结果不完整")
            self.assertEqual(win.distance_value_label.text(), "—")
            self.assertEqual(win.alert_banner.level, "warn")
            self.assertIn("via2via", win.alert_banner.label.text())
            genesis.categories["pth2pth"] = ("PTH to PTH", 1)
            genesis.snapshots[("pth2pth", 1)] = ("f01", 3, 4, 300)
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.distance_value_label.text(), "0.300")
            self.assertIn("局部参考", win.distance_detail_label.text())
            self.assertEqual(win.result_badge.property("badge"), "warn")
            genesis.categories = {"via2via": ("Via to Via", 0)}
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win.result_badge.text(), "未检出")
            self.assertEqual(win.distance_value_label.text(), "—")
            self.assertTrue(win.alert_banner.isHidden())
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
