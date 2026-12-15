from __future__ import annotations

import unittest
from unittest.mock import patch

if __package__:
    from .fakes import EditorFake
else:
    from fakes import EditorFake
from xytd_cam.modules.slot_add_one import (
    SlotAddOneService,
    bump_drill_size,
    effective_drill_size,
    parse_tool_rows,
    plan_increment,
)
from xytd_cam.ui.contracts import LayerMeta, SlotAddOneRequest, SlotTool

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
                self.tables[params["layer"]] = [
                    {"shape": row["shape"], "type": "plated" if row["type"] == "plate" else row["type"],
                     "type2": row["type2"], "min_tol": row["min_tol"], "max_tol": row["max_tol"],
                     "bit": row["bit"], "user_des": row["user_des"], "finish_size": row["finish_size"],
                     "drill_size": row["drill_size"], "slot_len": row["slot_len"]}
                    for row in self.buffer
                ]
            return "0", ""
        return "0", ""


class SlotToolParsingTests(unittest.TestCase):
    def test_parse_rows_reads_size_shape_and_attributes(self):
        info = FakeGenesis().do_info("-t layer -e JobX/edit/f01 -d TOOL -o break_sr")
        rows = parse_tool_rows(info)
        self.assertEqual([row.tool.number for row in rows], [1, 2, 3])
        self.assertEqual([row.tool.shape for row in rows], ["hole", "hole", "slot"])
        self.assertEqual([row.tool.drill_size_um for row in rows], [200, 2000, 501])
        self.assertEqual([row.tool.finish_size_um for row in rows], [200, 0, 500])
        self.assertEqual(rows[0].type, "plated")

    def test_parse_rows_tolerates_missing_columns(self):
        rows = parse_tool_rows({"gTOOLshape": "slot", "gTOOLdrill_size": "1000"})
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].tool.shape, rows[0].tool.drill_size_um), ("slot", 1000))
        self.assertEqual(parse_tool_rows({}), ())

    def test_bump_only_touches_slot_tools(self):
        tools = (SlotTool(1, "hole", 200, 200), SlotTool(2, "slot", 500, 500), SlotTool(3, "slot", 1200, 1200))
        planned, conflicts = plan_increment(tools)
        self.assertEqual(conflicts, ())
        self.assertEqual([tool.drill_size_um for tool in planned], [200, 500, 1200])
        self.assertEqual([effective_drill_size(tool) for tool in planned], [200, 502, 1202])
        self.assertEqual([tool.changed for tool in planned], [False, True, True])
        self.assertEqual(bump_drill_size(2009), 2011)

    def test_collision_with_existing_size_is_reported(self):
        tools = (SlotTool(1, "hole", 0, 300), SlotTool(2, "slot", 0, 298), SlotTool(3, "slot", 0, 500))
        planned, conflicts = plan_increment(tools)
        self.assertEqual(len(conflicts), 1)
        self.assertIn("刀 2", conflicts[0])
        self.assertIn("300", conflicts[0])
        self.assertEqual([effective_drill_size(tool) for tool in planned], [300, 298, 502])
        self.assertFalse(planned[1].changed)
        self.assertTrue(planned[2].changed)

    def test_missing_drill_size_is_reported(self):
        planned, conflicts = plan_increment((SlotTool(1, "slot", 0, 0),))
        self.assertEqual(planned[0].drill_size_um, 0)
        self.assertIn("drill_size", conflicts[0])


class SlotAddOneServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeGenesis()
        self.service = SlotAddOneService(self.client)

    def _planned(self, layer):
        return [row.tool.drill_size_um for row in parse_tool_rows(
            self.client.do_info(f"-t layer -e JobX/edit/{layer} -d TOOL -o break_sr"))]

    def test_context_lists_only_drill_layers_and_defaults_to_slot_layers(self):
        context = self.service.load_context()
        self.assertEqual(context.job, "JobX")
        self.assertEqual(context.step, "edit")
        self.assertEqual([info.name for info in context.layers], ["f01", "1.txt"])
        self.assertEqual([(info.tool_count, info.slot_count) for info in context.layers], [(3, 1), (1, 0)])
        self.assertEqual(context.default_layers, ("f01",))
        self.assertEqual(dict(context.tools_by_layer)["f01"], self.service.load_tools("JobX", "edit", "f01"))
        self.assertTrue(context.ready)

    def test_context_rejects_unknown_step(self):
        context = self.service.load_context("nope")
        self.assertIn("不存在 Step", context.error_message)
        self.assertFalse(context.ready)

    def test_context_and_apply_use_listed_step_for_tool_reads_and_editor(self):
        self.client.steps = ("EDIT", "PNL")
        self.assertEqual(self.service.load_context().step, "EDIT")
        with patch.object(self.client, "do_info", wraps=self.client.do_info) as do_info:
            self.assertEqual(self.service.load_context(step="pnl").step, "PNL")
            result = self.service.apply(SlotAddOneRequest("JobX", "pnl", ("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.step, "PNL")
        self.assertIn(("open_step", {"job": "JobX", "step": "PNL"}), self.client.commands)
        self.assertTrue(do_info.call_args_list)
        for request in do_info.call_args_list:
            self.assertIn("JobX/PNL/", request.args[0])

    def test_load_tools_previews_new_sizes(self):
        tools = self.service.load_tools("JobX", "edit", "f01")
        self.assertEqual([tool.drill_size_um for tool in tools], [200, 2000, 501])
        self.assertEqual([effective_drill_size(tool) for tool in tools], [200, 2000, 503])
        self.assertEqual([tool.new_drill_size_um for tool in tools], [0, 0, 503])

    def test_apply_rewrites_slot_tool_only(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.layers, ("f01",))
        self.assertEqual(result.changed, 1)
        self.assertEqual(self._planned("f01"), [200, 2000, 503])
        self.assertEqual(self._planned("1.txt"), [200])
        self.assertIn("+2 µm", result.message)
        self.assertIn("501 → 503 µm", "\n".join(result.details))

        adds = [params for name, params in self.client.commands if name == "tools_tab_add"]
        self.assertEqual([params["num"] for params in adds], [1, 2, 3])
        self.assertEqual([params["type"] for params in adds], ["plate", "plate", "plate"])
        self.assertEqual([params["drill_size"] for params in adds], [200, 2000, 503])
        self.assertEqual([params["finish_size"] for params in adds], [200, 0, 500])
        self.assertEqual([params["shape"] for params in adds], ["hole", "hole", "slot"])
        sets = [params for name, params in self.client.commands if name == "tools_set"]
        self.assertEqual(sets, [{"layer": "f01", "thickness": 0, "slots": "yes", "user_params": ""}])
        self.assertEqual(self.client.units, "inch", "应恢复原始单位")

    def test_apply_skips_layers_without_slot_tools(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("1.txt",)))
        self.assertFalse(result.ok)
        self.assertEqual(result.skipped, ("1.txt",))
        self.assertIn("没有 shape=slot", result.message)
        self.assertFalse([name for name, _ in self.client.commands if name.startswith("tools_tab")])

    def test_conflict_anywhere_aborts_before_writing(self):
        self.client.tables["1.txt"] = [_tool("hole", 504), _tool("slot", 502, 500)]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("1.txt", "f01")))
        self.assertFalse(result.ok)
        self.assertIn("重复", result.message)
        self.assertEqual(self._planned("f01"), [200, 2000, 501])
        self.assertEqual(self._planned("1.txt"), [504, 502])
        self.assertFalse([name for name, _ in self.client.commands if name.startswith("tools_tab")])

    def test_unknown_layer_is_rejected(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("gtl",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在钻孔层", result.message)

    def test_empty_selection_is_rejected(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ()))
        self.assertFalse(result.ok)
        self.assertIn("至少勾选", result.message)

    def test_unsafe_attribute_fails_closed(self):
        self.client.tables["f01"] = [_tool("slot", 500, 500, bit="ab c")]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("刀具表", result.message)
        self.assertEqual(self._planned("f01"), [500])

    def test_unknown_tool_type_fails_closed(self):
        self.client.tables["f01"] = [_tool("slot", 500, 500, type_="mystery")]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertEqual(self._planned("f01"), [500])

    def test_readback_mismatch_is_reported(self):
        self.client.ignore_set = True
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("不一致", result.message)

    def test_multiple_layers_are_written_in_selection_order(self):
        self.client.tables["1.txt"] = [_tool("slot", 800, 800)]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("1.txt", "f01")))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.layers, ("1.txt", "f01"))
        self.assertEqual(self._planned("1.txt"), [802])
        self.assertEqual(self._planned("f01"), [200, 2000, 503])


if __name__ == "__main__":
    unittest.main()
