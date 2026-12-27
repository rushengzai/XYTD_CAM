"""钻孔回归用例共用的表格数据与 Genesis 模拟。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules import drill_analysis as da
from xytd_cam.modules.drill_analysis import CHECKLIST as DRILL_CHECKLIST
from xytd_cam.modules.drill_resize import DrillResizeService
from xytd_cam.ui.contracts import DrillResizeRequest, LayerMeta

if __package__:
    from .fakes import ChecklistFake
else:
    from fakes import ChecklistFake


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

    list_layers = GenesisClient.list_layers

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
        self.measure_index = 0
        self.fail_sel_categories = set()
        self.severity = "3"
        self.fail_severities = set()
        self.fail_goto_indices = set()
        self.snapshot_status = "0"
        self.snapshot_raise_on = None

    def open_step(self, job, step):
        self.commands.append(("open_step", {"job": job, "step": step}))

    def do_info(self, args: str, units="mm"):
        if args.endswith("-d ROW -p name+context+layer_type+side"):
            return {"gROW" + key: [getattr(layer, key) for layer in self.layers]
                    for key in ("name", "context", "layer_type", "side")}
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
        if command == "chklist_res_set_severity":
            self.commands.append((command, params))
            severity = str(params["severity"])
            if severity in self.fail_severities:
                return "9", "severity fail"
            self.severity = severity
            return "0", ""
        if command == "chklist_res_sel_category":
            self.commands.append((command, params))
            key = str(params["category"])
            screen = self.categories.get(key, ("", 0))[0]
            if screen in self.fail_sel_categories:
                return "9", "sel fail"
            # E105 传显示名也报成功，但可能导出默认分类。
            self.selected_key = key if key in self.categories else "pth2rout"
            return "0", ""
        if command in ("chklist_res_goto_measure", "chklist_next_meas"):
            self.commands.append((command, params))
            ind = int(params["ind"]) if command == "chklist_res_goto_measure" else self.measure_index + 1
            if (self.selected_key, ind) in self.fail_goto_indices:
                return "7", "goto fail"
            self.measure_index = ind
            return "0", ""
        if command == "chklist_res_snapshot":
            self.commands.append((command, params))
            index = self.measure_index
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


class CheckedGenesis(FakeDrillGenesis):
    def __init__(self):
        super().__init__()
        self.categories = {"via2via": ("Via to Via", 0)}
        self.features = {}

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
