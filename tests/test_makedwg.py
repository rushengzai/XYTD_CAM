import os
import unittest
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgRequest, MakeDwgResult, MakeDwgServiceProtocol,
)


def bounds(width, height):
    return {"gLIMITSxmin": "-10", "gLIMITSxmax": str(width - 10),
            "gLIMITSymin": "5", "gLIMITSymax": str(height + 5)}


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.calls = []
        self.special_layers = {"gko"}
        self.outline = bounds(100, 40)
        self.cells = []
        self.matrix = {
            "gROWname": ["a", "", "b", "mask", "pi-b", "c", "d", "e"],
            "gROWcontext": ["board", "", "misc"],
            "gROWlayer_type": ["signal", "", "signal", "solder_mask", "signal", "signal", "signal", "signal"],
            "gROWside": ["top", "", "bottom"],
        }
        self.errors = {}
        self.list_steps_error = None
        self.get_active_context = Mock(side_effect=RuntimeError("未检测到当前打开的编辑器窗口"))

    def com(self, command, **params):
        self.calls.append((command, params))
        reply = self.errors.get((command, params.get("layer")))
        if reply:
            return reply
        if command == "get_units":
            return "0", "mm"
        if command == "delete_layer":
            self.special_layers.remove(params["layer"])
        elif command in ("create_layer", "sel_copy_other"):
            self.special_layers.add(params.get("layer") or params["target_layer"])
        return "0", ""

    def aux(self, command, **params):
        self.calls.append((f"AUX {command}", params))
        return self.errors.get((f"AUX {command}", None), ("0", ""))

    def vof(self):
        self.calls.append(("VOF", {}))

    def von(self):
        self.calls.append(("VON", {}))

    def do_info(self, args, units="mm"):
        self.calls.append(("info", (args, units)))
        _, _, _, entity, _, field = args.split()
        layer = entity.split("/")[-1]
        if field == "ROW":
            return dict(self.matrix, gROWname=self.matrix["gROWname"] + sorted(self.special_layers))
        if field == "LIMITS":
            if layer == "42gko":
                return self.outline
            return self.cells.pop(0) if self.cells else bounds(101, 45)
        raise AssertionError(args)

    def list_steps(self, job):
        if self.list_steps_error is not None:
            raise self.list_steps_error
        return ("edit", "set")

    def params(self, command):
        return [p for c, p in self.calls if c == command]


class MakeDwgTests(unittest.TestCase):
    def setUp(self):
        self.cam = FakeGenesis()
        self.service: MakeDwgServiceProtocol = MakeDwgService(self.cam, "JobX", "edit", 42)

    def generate(self, *names):
        return self.service.run(MakeDwgRequest("JobX", "edit", names))

    def test_context_contract_order_and_matrix_defaults(self):
        self.assertIn(MakeDwgServiceProtocol, type(self.service).__mro__)
        context = self.service.load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.steps, ("edit", "set"))
        self.assertEqual(context.layers[:2], (
            LayerMeta("a", "board", "signal", "top"), LayerMeta("b", "misc", "signal", "bottom"),
        ))
        self.assertEqual(self.cam.calls[0], ("delete_unused_sym", {"job": "JobX"}))
        self.assertEqual(self.cam.params("info"), [
            ("-t matrix -e JobX/matrix -d ROW", "mm"),
        ])
        del self.cam.matrix["gROWcontext"]
        with patch.dict(os.environ, {"job": "Test", "step": "Edit"}, clear=True):
            context = MakeDwgService(self.cam).load_context()
            self.assertEqual((context.job, context.step), ("Test", "Edit"))
            self.assertEqual(context.layers[1].context, "misc")

    def test_no_environment(self):
        for env in ({}, {"JOB": "job"}, {"STEP": "edit"}, {"JOB": " ", "STEP": "edit"}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(RuntimeError, "未检测到当前打开的编辑器窗口"):
                    MakeDwgService(self.cam).load_context()
        self.assertFalse(self.cam.calls)
        self.assertEqual(self.cam.get_active_context.call_count, 4)

    def test_missing_environment_loads_active_context(self):
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("1s42843a0", "edit")
        with patch.dict(os.environ, {}, clear=True):
            context = MakeDwgService(self.cam).load_context()
        self.assertEqual((context.job, context.step), ("1s42843a0", "edit"))
        self.cam.get_active_context.assert_called_once_with()
        self.assertEqual(self.cam.calls[0], ("delete_unused_sym", {"job": "1s42843a0"}))

    def test_explicit_context_takes_precedence_and_empty_values_fail(self):
        with patch.dict(os.environ, {"STEP": " EnvStep "}, clear=True):
            context = MakeDwgService(self.cam, job="ExplicitJob").load_context()
        self.assertEqual((context.job, context.step), ("ExplicitJob", "EnvStep"))
        with patch.dict(os.environ, {}, clear=True):
            for kwargs in ({"job": ""}, {"step": " "}):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaisesRegex(RuntimeError, "未检测到 Genesis 环境变量 JOB/STEP"):
                        MakeDwgService(self.cam, **kwargs).load_context()
        self.cam.get_active_context.assert_not_called()

    def test_no_gko(self):
        self.cam.special_layers.clear()
        with self.assertRaisesRegex(RuntimeError, "当前 STEP 缺少外形层 gko"):
            self.service.load_context()
        self.assertEqual(len(self.cam.calls), 2)

    def test_load_context_fills_steps_and_falls_back_on_list_error(self):
        context = self.service.load_context()
        self.assertEqual(context.steps, ("edit", "set"))
        self.cam.list_steps_error = RuntimeError("boom")
        context = self.service.load_context()
        self.assertEqual(context.steps, ("edit",))

    def test_no_selection(self):
        self.assertEqual(self.generate(), MakeDwgResult(False, message="未选择任何图层。"))
        self.assertFalse(self.cam.calls)

    def test_set_group_follows_open_entity(self):
        self.cam.errors["open_entity", None] = ("0", "  17  ")
        self.assertTrue(self.generate("a").ok)
        self.assertEqual([name for name, _ in self.cam.calls[:4]], [
            "info", "open_entity", "AUX set_group", "get_units",
        ])
        self.assertEqual(self.cam.params("AUX set_group"), [{"group": "17"}])

    def test_blank_group_skips_aux(self):
        self.cam.errors["open_entity", None] = ("0", "  ")
        self.assertTrue(self.generate("a").ok)
        self.assertFalse(self.cam.params("AUX set_group"))

    def test_group_selection_failure_leaves_layers_untouched(self):
        self.cam.errors["open_entity", None] = ("0", "17")
        self.cam.errors["AUX set_group", None] = ("12", "invalid group")
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "AUX set_group.*12.*invalid group")
        self.assertEqual([name for name, _ in self.cam.calls], ["info", "open_entity", "AUX set_group"])

    def test_landscape_grid_and_finish(self):
        names = ("a", "b", "mask", "pi-b", "gko")
        result = self.generate(*names)
        self.assertEqual(result, MakeDwgResult(True, "edit-dwg", names, "单体图生成完成", False))
        self.assertEqual(self.cam.calls[:5], [
            ("info", ("-t matrix -e JobX/matrix -d ROW", "mm")),
            ("open_entity", dict(name="edit", type="step", iconic="no", job="JobX")),
            ("get_units", {}), ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
        ])
        self.assertEqual([args.split()[-1] for args, _ in self.cam.params("info")], ["ROW"] + ["LIMITS"] * 6)
        self.assertEqual(self.cam.params("sel_change_sym"), [dict(symbol="r10", reset_angle="no")])
        self.assertEqual(self.cam.params("sel_transform"), [
            dict(x_offset=0, mode="anchor", angle=0, x_scale=1, y_offset=0, y_scale=1,
                 x_anchor=40, oper="mirror", duplicate="no", y_anchor=25)
        ])
        self.assertEqual(self.cam.params("sel_surf2outline"), [{"width": 0}])
        self.assertEqual(self.cam.params("sel_move_other"), [
            dict(rotation=0, x_anchor=0, dy=dy, mirror="none", target_layer="edit-dwg",
                 dx=dx, invert="no", y_anchor=0, size=0)
            for dx, dy in [(0, 0), (121, 0), (242, 0), (0, 65), (121, 65)]
        ])
        self.assertEqual(self.cam.calls[-9:], [
            ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
            ("VOF", {}), ("delete_layer", {"layer": "42gko"}), ("delete_layer", {"layer": "42"}),
            ("VON", {}), ("display_layer", dict(number=1, name="edit-dwg", display="yes")),
            ("work_layer", {"name": "edit-dwg"}), ("zoom_home", {}),
        ])

    def test_portrait_mirror_before_rotation(self):
        self.cam.outline = bounds(20, 80)
        result = self.generate("b", "a")
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.rotated_90)
        transforms = self.cam.params("sel_transform")
        self.assertEqual([(p["oper"], p["angle"]) for p in transforms],
                         [("mirror", 0), ("rotate", 90), ("rotate", 90)])
        self.assertTrue(all((p["x_anchor"], p["y_anchor"]) == (0, 45) for p in transforms))
        self.assertFalse(self.cam.params("sel_surf2outline"))

    def test_square_and_individual_cell_limits(self):
        self.cam.outline = bounds(10, 10)
        self.cam.cells = [bounds(10, 10), bounds(23.1234567, 11), bounds(18, 5), bounds(12, 16)]
        result = self.generate("a", "c", "d", "e")
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.cam.params("sel_transform"))
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(0, 0), (43.123457, 0), (76, 0), (0, 36)])

    def test_rebuild_existing_layers(self):
        self.cam.special_layers.update({"edit-dwg", "42", "42gko"})
        self.assertTrue(self.generate("a").ok)
        self.assertEqual([(c, p.get("layer") or p.get("target_layer")) for c, p in self.cam.calls
                          if c in {"create_layer", "delete_layer", "sel_copy_other"}][:6], [
            ("delete_layer", "42"), ("delete_layer", "42gko"), ("delete_layer", "edit-dwg"),
            ("create_layer", "edit-dwg"), ("create_layer", "42"), ("sel_copy_other", "42gko"),
        ])

    def test_middle_failure_and_cleanup_failure(self):
        self.cam.errors["sel_move_other", None] = ("37", "failed")
        self.cam.errors["delete_layer", "42gko"] = ("9", "locked")
        with self.assertLogs("xytd_cam", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertRegex(result.message, "sel_move_other.*37")
        self.assertIn("locked", result.message)
        self.assertEqual(self.cam.calls[-4:], [
            ("VOF", {}), ("delete_layer", {"layer": "42gko"}),
            ("delete_layer", {"layer": "42"}), ("VON", {}),
        ])

    def test_bad_limits_cleanup(self):
        self.cam.outline = {}
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("LIMITS", result.message)
        self.assertEqual(self.cam.calls[-1], ("VON", {}))
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "42gko"}, {"layer": "42"}])
