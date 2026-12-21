"""Slot tool fake."""

from __future__ import annotations

if __package__:
    from .fakes import EditorFake, FakeTransport
else:
    from fakes import EditorFake, FakeTransport
from xytd_cam.ui.contracts import LayerMeta


_DRILL = "drill"


def _tool(shape: str, drill: int, finish: int = 0, type_: str = "plated",
          type2: str = "standard", bit: str = "", slot_len: int = 0) -> dict:
    return {
        "shape": shape, "type": type_, "type2": type2, "min_tol": "0", "max_tol": "0",
        "bit": bit, "user_des": "", "finish_size": str(finish),
        "drill_size": str(drill), "slot_len": str(slot_len),
    }


class FakeGenesis(EditorFake):
    """按 Genesis 刀具表语义模拟 info 回显与 tools_tab_* 写入。"""

    def __init__(self) -> None:
        self.units = "inch"
        self.steps = ("edit", "pnl")
        self.layers = (
            LayerMeta("f01", "board", _DRILL, "none"),
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("gtl", "board", "signal", "top"),
        )
        self.tables = {
            "f01": [_tool("hole", 200, 200), _tool("hole", 2000), _tool("slot", 501, 500)],
            "1.txt": [_tool("hole", 200)],
        }
        self.buffer = []
        self.commands = []
        self.ignore_set = False

    # --- 读取面 ---
    def list_layers(self, job):
        return self.layers

    def do_info(self, args: str, units="mm"):
        layer = args.split("-e ")[1].split(" ")[0].split("/")[-1]
        rows = self.tables.get(layer, [])
        return {
            "gTOOLnum": [str(row.get("num", i)) for i, row in enumerate(rows, 1)],
            "gTOOLcount": [str(row.get("count", 1)) for row in rows],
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

    # --- 写入面 ---
    def com(self, command, **params):
        self.commands.append((command, params))
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
            return "0", ""
        if command == "tools_tab_reset":
            self.buffer = []
            return "0", ""
        if command == "tools_tab_add":
            self.buffer.append({
                "num": params["num"],
                "shape": params["shape"], "type": params["type"],
                "type2": params.get("type2", "standard"),
                "min_tol": params["min_tol"], "max_tol": params["max_tol"],
                "bit": params.get("bit", ""), "user_des": params.get("user_des", ""),
                "finish_size": str(params["finish_size"]),
                "drill_size": str(params["drill_size"]),
                "slot_len": str(params.get("slot_len", "0")),
            })
            return "0", ""
        if command == "tools_set":
            if not self.ignore_set:
                counts = {row.get("num", i): row.get("count", 1)
                          for i, row in enumerate(self.tables[params["layer"]], 1)}
                self.tables[params["layer"]] = [
                    {"num": row["num"], "count": counts.get(row["num"], 0),
                     "shape": row["shape"], "type": "plated" if row["type"] == "plate" else row["type"],
                     "type2": row["type2"], "min_tol": row["min_tol"], "max_tol": row["max_tol"],
                     "bit": row["bit"], "user_des": row["user_des"], "finish_size": row["finish_size"],
                     "drill_size": row["drill_size"], "slot_len": row["slot_len"]}
                    for row in self.buffer
                ]
            return "0", ""
        return "0", ""
