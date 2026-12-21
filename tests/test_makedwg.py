import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from test_makedwg_frame import genesis_dxf
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.makedwg_frame import (
    build_reference_frame_segments, compute_frame_placement, encode_dxf_unicode, inject_native_dxf_frame,
    save_makedwg_frame_config,
)
from xytd_cam.modules.makedwg import MakeDwgService, build_adaptive_layout_plan, build_layout_preview
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgFrameConfig, MakeDwgRequest, MakeDwgResult, TOOL_SPECS,
)


def bounds(width, height):
    return {"gLIMITSxmin": "-10", "gLIMITSxmax": str(width - 10),
            "gLIMITSymin": "5", "gLIMITSymax": str(height + 5)}


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.calls = []
        self.special_layers = {"gko"}
        self.contents = {"gko": ["#L 0 0 100 0 r10 P 0"], "a": ["#P 3 4 r100 P 0 0 N"]}
        self.work_layer = "a"
        self.affected = {"a", "b"}
        self.selection_writes = []
        self.symbol_writes = []
        self.profile_length = 0.0
        self.outline = bounds(100, 40)
        self.output = bounds(600, 400)
        self.cells = []
        self.cell_limits = {}
        self.moved_cells = []
        self.matrix = {
            "gROWname": ["a", "", "b", "mask", "pi-b", "c", "d", "e"],
            "gROWcontext": ["board", "", "misc"] + ["misc"] * 5,
            "gROWlayer_type": ["signal", "", "signal", "solder_mask", "signal", "signal", "signal", "signal"],
            "gROWside": ["top", "", "bottom"] + ["none"] * 5,
        }
        self.errors = {}
        self.export_names = ()
        self.export_data = {}
        self.drawing_features = "5"
        self.other_step_counts = {}
        self.list_steps_error = None
        self.input_params = {}
        self.input_dxf = None
        self.import_suffixes = ("",)
        self.get_active_context = Mock(side_effect=RuntimeError("未检测到当前打开的编辑器窗口"))

    def com(self, command, **params):
        self.calls.append((command, params))
        if command == "input_manual":
            self.input_dxf = Path(self.input_params["path"]).read_text(encoding="ascii")
            self.special_layers.update(self.input_params["layer"] + suffix for suffix in self.import_suffixes)
            for suffix in self.import_suffixes:
                self.contents[self.input_params["layer"] + suffix] = ["#L 0 0 300 0 r10 P 0"]
        reply = self.errors.get((command, params.get("layer")))
        if reply:
            return reply
        if command == "get_units":
            return "0", "mm"
        if command == "get_affect_layer":
            return "0", " ".join(self.affected)
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            elif params["affected"] == "yes":
                self.affected.add(params["name"])
            else:
                self.affected.discard(params["name"])
        elif command == "clear_layers":
            self.work_layer = ""
        elif command == "work_layer":
            self.work_layer = params["name"]
        elif command in ("sel_transform", "sel_surf2outline", "sel_move_other"):
            self.selection_writes.append((command, set(self.affected)))
            if (command == "sel_move_other" and params["target_layer"].endswith("new") and self.output is None
                    and len(self.affected) == 1 and self.affected <= self.cell_limits.keys()):
                cell = self.cell_limits[next(iter(self.affected))]
                dx, dy = params["dx"], params["dy"]
                self.moved_cells.append((float(cell["gLIMITSxmin"]) + dx, float(cell["gLIMITSymin"]) + dy,
                                         float(cell["gLIMITSxmax"]) + dx, float(cell["gLIMITSymax"]) + dy))
        elif command == "profile_to_rout":
            self.special_layers.add(params["layer"])
            self.contents[params["layer"]] = ["#L 0 0 100 0 r1 P 0"]
        elif command == "sel_change_sym":
            self.symbol_writes.append((params["symbol"], set(self.affected)))
        elif command == "delete_layer":
            self.special_layers.remove(params["layer"])
            self.contents.pop(params["layer"], None)
        elif command == "sel_delete":
            for name in self.affected:
                self.contents[name] = []
        elif command in ("create_layer", "sel_copy_other"):
            self.special_layers.add(params.get("layer") or params["target_layer"])
            if command == "create_layer":
                self.contents[params["layer"]] = []
        elif command == "input_manual_set":
            self.input_params = params
        elif command == "output":
            for filename in self.export_names:
                (Path(params["dir_path"]) / filename).write_bytes(self.export_data.get(filename, filename.encode("ascii")))
        if command in ("sel_copy_other", "sel_move_other"):
            for source in self.affected:
                self.contents.setdefault(params["target_layer"], []).extend(self.contents.get(source, []))
                if command == "sel_move_other":
                    self.contents[source] = []
        return "0", ""

    def do_info_text(self, args, units="mm"):
        self.calls.append(("features", (args, units)))
        _, _, _, entity, _, field = args.split()
        layer = entity.split("/")[-1]
        assert field == "FEATURES" and units == "mm" and layer in self.special_layers
        return "\n".join([f"### Layer - {layer} features data ###", *self.contents.get(layer, [])])

    def aux(self, command, **params):
        self.calls.append((f"AUX {command}", params))
        return self.errors.get((f"AUX {command}", None), ("0", ""))

    def vof(self):
        self.calls.append(("VOF", {}))

    def von(self):
        self.calls.append(("VON", {}))

    def do_info(self, args, units="mm"):
        self.calls.append(("info", (args, units)))
        _, _, _, entity, _, field = args.split()[:6]
        layer = entity.split("/")[-1]
        if field == "PROF_LENGTH":
            return {"gPROF_LENGTH": self.profile_length}
        if field == "PROF_LIMITS":
            return {k.replace("gLIMITS", "gPROF_LIMITS"): v for k, v in self.outline.items()}
        if field == "ROW":
            extra = sorted(self.special_layers)
            suffix = {"gROWname": extra, "gROWcontext": ["misc"] * len(extra),
                      "gROWlayer_type": ["signal"] * len(extra), "gROWside": ["none"] * len(extra)}
            return {key: values + suffix[key] for key, values in self.matrix.items()}
        if field == "FEAT_HIST":
            if entity.split("/")[1] == "set":
                return {"gFEAT_HISTtotal": self.other_step_counts.get(layer, "0")}
            if layer in self.contents:
                return {"gFEAT_HISTtotal": str(len(self.contents[layer]))}
            return {"gFEAT_HISTtotal": self.drawing_features}
        if field == "LIMITS":
            if layer.endswith("gko"):
                return self.outline
            if layer in ("edit-dwg", "edit-smt") or layer.endswith("new"):
                if self.output is not None:
                    return self.output
                xs, ys, rights, tops = zip(*self.moved_cells)
                return dict(gLIMITSxmin=min(xs), gLIMITSymin=min(ys), gLIMITSxmax=max(rights), gLIMITSymax=max(tops))
            cell = self.cells.pop(0) if self.cells else bounds(101, 45)
            self.cell_limits[layer] = cell
            return cell
        raise AssertionError(args)

    def list_steps(self, job):
        if self.list_steps_error is not None:
            raise self.list_steps_error
        return ("edit", "set")

    def set_layers(self, names):
        self.matrix = {"gROWname": list(names), "gROWlayer_type": ["signal"] * len(names),
                       "gROWside": ["none"] * len(names), "gROWcontext": ["board"] * len(names)}

    def params(self, command):
        return [p for c, p in self.calls if c == command]


class MakeDwgTests(unittest.TestCase):
    def setUp(self):
        self.cam = FakeGenesis()
        self.service = MakeDwgService(self.cam, "JobX", "edit", 42)
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).absolute()
        prefs = patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.scratch / "dock_prefs.json"),
                                       "TEMP": str(self.scratch)})
        staging = patch("xytd_cam.modules.makedwg._GENESIS_TEMP_ROOT", self.scratch)
        for setting in (prefs, staging):
            setting.start()
            self.addCleanup(setting.stop)

    def generate(self, *names, add_frame=False, frame_config=None):
        return self.service.run(MakeDwgRequest("JobX", "edit", names, add_frame, frame_config))

    def test_export_dwg_uses_recorded_commands_and_archives_to_dwg(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            root = Path(scratch).absolute()
            target = root / "中文料号" / "2S43556A0"
            self.cam.special_layers.add("edit-dwg")
            self.cam.export_names = ("EDIT-DWG.DXF", "other.dxf")
            self.cam.export_data = {"EDIT-DWG.DXF": genesis_dxf()}
            with patch.dict(os.environ, {"TEMP": str(root)}):
                result = self.service.export_dwg(MakeDwgExportRequest("2S43556A0", "edit", "edit-dwg", str(target)))
            self.assertTrue(result.ok, result.message)
            expected = target / "A0" / "DWG" / "edit-dwg.dxf"
            self.assertEqual(result.output_dir, expected.parent.as_posix())
            self.assertEqual(result.exported_file, expected.as_posix())
            self.assertEqual(result.sorted_paths, (expected.as_posix(),))
            self.assertEqual(expected.read_bytes(), self.cam.export_data["EDIT-DWG.DXF"])
            self.assertFalse((target / "A0" / "JG").exists())

            commands = [(name, params) for name, params in self.cam.calls if name != "info"]
            self.assertEqual([name for name, _ in commands],
                             ["open_entity", "output_layer_reset", "output_layer_set", "output"])
            self.assertEqual(commands[2][1], dict(
                layer="edit-dwg", angle=0, mirror="no", x_scale=1, y_scale=1, comp=0,
                polarity="positive", setupfile="", setupfiletmp="", line_units="inch", gscl_file="", step_scale="no",
            ))
            output_args = dict(commands[3][1])
            staging = Path(output_args.pop("dir_path"))
            self.assertEqual(staging.parent, root)
            self.assertFalse(staging.exists())
            self.assertEqual(output_args, dict(
                job="2S43556A0", step="edit", format="DXF", prefix="", suffix=".dxf",
                break_sr="yes", break_symbols="yes", break_arc="no", scale_mode="all",
                surface_mode="fill", min_brush=1, units="mm", x_anchor=0, y_anchor=0, x_offset=0, y_offset=0,
                line_units="inch", override_online="yes", pads_2circles="no", draft="no", contour_to_hatch="no",
                pad_outline="no", output_files="multiple", file_ver="autocad2002",
            ))

    def test_export_dwg_direct_uses_only_changed_file_and_canonical_name(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            target = Path(scratch).absolute()
            self.cam.special_layers.add("drawing")
            self.cam.export_names = ("generated.dxf",)
            self.cam.export_data = {"generated.dxf": genesis_dxf()}
            (target / "drawing.dxf").write_bytes(b"old export")
            (target / "edit-dwg.dxf").write_bytes(b"old single drawing")
            result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "drawing", str(target), False))
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.output_dir, target.as_posix())
            self.assertEqual(result.exported_file, (target / "edit-dwg.dxf").as_posix())
            self.assertEqual(result.sorted_paths, ())
            self.assertEqual((target / "edit-dwg.dxf").read_bytes(), self.cam.export_data["generated.dxf"])
            self.assertEqual((target / "drawing.dxf").read_bytes(), b"old export")
            self.assertFalse((target / "generated.dxf").exists())
            staging = Path(self.cam.params("output")[0]["dir_path"])
            self.assertNotEqual(staging, target)
            self.assertFalse(staging.exists())

    def test_failed_export_preserves_existing_drawing_with_or_without_sorting(self):
        self.cam.special_layers.add("edit-dwg")
        name = "edit-dwg.dxf"
        original = genesis_dxf()
        start = original.index(b"  0\r\nLINE")
        end = original.index(b"  0\r\nENDSEC", start)
        for auto_sort in (False, True):
            target = self.scratch / "JobX"
            old = target / "A0" / "DWG" / name if auto_sort else target / name
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_bytes(b"previous drawing")
            for data, frame, reason in (
                (b"", False, "为空"),
                (b"BAD DXF", False, "组码"),
                (b"BAD DXF", True, "组码"),
                (original[:-10], False, "EOF"),
                (original + b"\r\njunk", False, "EOF"),
                (original[:start] + original[end:], True, "不含图元"),
                (original.replace(b"AC1015", b"AC1009"), False, "AC1015"),
                (original.replace(b"\r\nSTYLE\r\n", b"\r\nOTHER\r\n"), True, "STYLE"),
            ):
                with self.subTest(auto_sort=auto_sort, frame=frame, reason=reason):
                    self.cam.export_names = (name,)
                    self.cam.export_data = {name: data}
                    result = self.service.export_dwg(
                        MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(target), auto_sort, add_frame=frame))
                    self.assertFalse(result.ok)
                    self.assertIn(reason, result.message)
                    self.assertEqual(old.read_bytes(), b"previous drawing")
                    staging = Path(self.cam.params("output")[-1]["dir_path"])
                    self.assertFalse(staging.exists())

    def test_missing_or_ambiguous_output_does_not_reuse_previous_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "edit-dwg.dxf"
        old.write_bytes(genesis_dxf())
        for names in ((), ("a.dxf", "b.dxf")):
            with self.subTest(names=names):
                self.cam.export_names = names
                self.cam.export_data = {name: genesis_dxf(seed="BB") for name in names}
                result = self.service.export_dwg(
                    MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False))
                self.assertFalse(result.ok)
                self.assertIn("唯一定位", result.message)
                self.assertEqual(old.read_bytes(), genesis_dxf())
                self.assertEqual(list(self.scratch.glob("*.dxf")), [old])

    def test_direct_export_restores_previous_drawing_if_delivery_fails(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "edit-dwg.dxf"
        old.write_bytes(b"previous drawing")
        self.cam.export_names = (old.name,)
        self.cam.export_data = {old.name: genesis_dxf()}
        rename = Path.rename

        def fail_publish(source, target):
            if target == old and source.suffix == ".tmp":
                raise OSError("模拟写回失败")
            return rename(source, target)

        with patch.object(Path, "rename", fail_publish):
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False))
        self.assertFalse(result.ok)
        self.assertIn("模拟写回失败", result.message)
        self.assertEqual(old.read_bytes(), b"previous drawing")
        self.assertEqual(list(self.scratch.iterdir()), [old])

    def test_invalid_framed_output_is_checked_before_replacing_previous_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "edit-dwg.dxf"
        old.write_bytes(b"previous drawing")
        self.cam.export_names = (old.name,)
        self.cam.export_data = {old.name: genesis_dxf()}

        def truncate(path, **kwargs):
            path.write_bytes(path.read_bytes()[:-10])

        with patch("xytd_cam.modules.makedwg.inject_native_dxf_frame", side_effect=truncate):
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False, add_frame=True))
        self.assertFalse(result.ok)
        self.assertIn("EOF", result.message)
        self.assertEqual(old.read_bytes(), b"previous drawing")

    def test_export_with_frame_uses_latest_bounds_and_injects_before_archiving(self):
        self.cam.special_layers.update({"edit-dwg", "edit-dwg-frame"})
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data = {"edit-dwg.dxf": genesis_dxf()}
        self.cam.output = dict(gLIMITSxmin=750, gLIMITSymin=-220, gLIMITSxmax=1950, gLIMITSymax=404)
        save_makedwg_frame_config(MakeDwgFrameConfig(revision="A5"))
        explicit = MakeDwgFrameConfig(revision="B3", drawer="张工")
        target = self.scratch / "2S43600A0"
        with patch.dict(os.environ, {"TEMP": str(self.scratch)}), patch(
            "xytd_cam.modules.makedwg.inject_native_dxf_frame", wraps=inject_native_dxf_frame,
        ) as inject:
            result = self.service.export_dwg(
                MakeDwgExportRequest("2S43600A0", "edit", "edit-dwg", str(target),
                                     add_frame=True, frame_config=explicit),
            )
        self.assertTrue(result.ok, result.message)
        staging = Path(self.cam.params("output")[0]["dir_path"])
        self.assertEqual(self.cam.params("output_layer_set")[0]["layer"], "edit-dwg")
        self.assertIn(("-t layer -e 2S43600A0/edit/edit-dwg -d LIMITS", "mm"), self.cam.params("info"))
        inject.assert_called_once_with(staging / "edit-dwg.dxf", job="2S43600A0", config=explicit,
                                      placement=compute_frame_placement((750, -220, 1950, 404)))
        self.assertFalse(staging.exists())
        self.assertEqual(result.exported_file, (target / "A0" / "DWG" / "edit-dwg.dxf").as_posix())
        output = Path(result.exported_file).read_bytes()
        for value in (b"XYTD_FRAME_BORDER", b"AcDbText", b"B3", encode_dxf_unicode("张工").encode("ascii")):
            self.assertIn(value, output)
        self.assertIn(b"91.25", output)

    def test_export_without_frame_preserves_ac1015_byte_for_byte(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.export_names = ("edit-dwg.dxf",)
        original = genesis_dxf()
        self.cam.export_data = {"edit-dwg.dxf": original}
        with patch("xytd_cam.modules.makedwg.inject_native_dxf_frame") as inject:
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False, add_frame=False),
            )
        self.assertTrue(result.ok, result.message)
        inject.assert_not_called()
        self.assertFalse(any(" -d LIMITS" in args for args, _ in self.cam.params("info")))
        self.assertEqual(Path(result.exported_file).read_bytes(), original)

    def test_export_dwg_rejects_missing_layer_and_step_before_staging(self):
        for step, message in (("edit", "缺少单体图层"), ("unknown", "不存在 Step")):
            with self.subTest(step=step), patch("xytd_cam.modules.makedwg.run_staged_export") as staging:
                result = self.service.export_dwg(MakeDwgExportRequest("JobX", step, "edit-dwg", "output"))
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assertEqual(self.cam.params("open_entity"), [])
                self.assertEqual(self.cam.params("output"), [])
                staging.assert_not_called()

    def test_export_checks_step_content_even_if_matrix_has_the_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.drawing_features = "0"
        with patch("xytd_cam.modules.makedwg.run_staged_export") as staging:
            result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        self.assertFalse(result.ok)
        self.assertIn("为空", result.message)
        self.assertIn(("-t layer -e JobX/edit/edit-dwg -d FEAT_HIST", "mm"), self.cam.params("info"))
        self.assertFalse(self.cam.params("open_entity"))
        staging.assert_not_called()

    def test_resume_uses_live_editor_instead_of_stale_environment_without_cleanup(self):
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("JobX", "SET")
        with patch.dict(os.environ, {"JOB": "other", "STEP": "edit"}):
            ctx = MakeDwgService(self.cam).load_context(resume_keys=(("other", "edit"),))
        self.assertEqual((ctx.job, ctx.step), ("JobX", "set"))
        self.cam.get_active_context.assert_called_once_with(live=True)
        self.assertFalse(self.cam.params("delete_unused_sym"))

    def test_resume_existing_drawing_without_outline_never_regenerates_it(self):
        self.cam.special_layers = {"edit-dwg"}
        ctx = self.service.load_context(resume_keys=(("jobx", "edit"),))
        self.assertIn("edit-dwg", [layer.name for layer in ctx.layers])
        with self.assertRaisesRegex(RuntimeError, "gko"):
            self.service.load_context(resume_keys=(("jobx", "set"),))
        self.assertFalse(self.generate("a").ok)
        self.assertFalse(self.cam.params("delete_layer"))
        self.cam.drawing_features = None
        result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        self.assertFalse(result.ok)
        self.assertIn("无法核实", result.message)
        self.assertFalse(self.cam.params("output"))

    def test_active_job_switch_blocks_both_generation_and_export(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("AnotherJob", "edit")
        service = MakeDwgService(self.cam)
        generated = service.run(MakeDwgRequest("JobX", "edit", ("a",)))
        exported = service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        for result in (generated, exported):
            self.assertFalse(result.ok)
            self.assertIn("活动料号已切换", result.message)
        self.assertFalse(self.cam.params("open_entity"))
        self.assertFalse(self.cam.params("delete_layer"))
        self.assertFalse(self.cam.params("output"))

    def test_context_contract_order_and_matrix_defaults(self):
        self.assertIs(TOOL_SPECS["makedwg"].service, type(self.service))
        context = self.service.load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.steps, ("edit", "set"))
        self.assertEqual([layer.name for layer in context.layers],
                         ["a", "b", "mask", "pi-b", "c", "d", "e", "gko"])
        self.assertEqual(self.cam.calls[0], ("delete_unused_sym", {"job": "JobX"}))
        self.assertEqual(self.cam.params("info"), [
            ("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", "mm"),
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

    def test_custom_gaps_and_max_cols_keep_exact_offsets_without_auto_stretch(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        plan = build_adaptive_layout_plan(layers, 100, 55, col_gap_mm=10, row_gap_mm=20, max_cols=4)
        self.assertEqual([(layer.name, x, y) for layer, x, y in plan], [
            ("gtl", 0, 0), ("gbl", 110, 0), ("ct", 220, 0), ("cb", 330, 0),
            ("gts", 0, -75), ("gbs", 110, -75), ("drl", 220, -75), ("gko", 330, -75),
        ])
        plan = build_adaptive_layout_plan(layers, 100, 55, col_gap_mm=5, row_gap_mm=10, max_cols=2)
        self.assertEqual([(layer.name, x, y) for layer, x, y in plan], [
            ("gtl", 0, 0), ("gbl", 105, 0), ("ct", 0, -65), ("cb", 105, -65),
            ("gts", 0, -130), ("gbs", 105, -130), ("drl", 0, -195), ("gko", 105, -195),
        ])
        # 仅锁定列数、间距留自动时仍按板尺寸自适应
        auto_cols = build_adaptive_layout_plan(layers, 100, 55, max_cols=4)
        self.assertEqual([layer.name for layer, _, _ in auto_cols][:4], ["gtl", "gbl", "ct", "cb"])
        with self.assertRaisesRegex(ValueError, "列数"):
            build_adaptive_layout_plan(layers, 100, 55, max_cols=-1)

    def test_layout_preview_cells_follow_custom_parameters_and_metadata(self):
        metas = (
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gbs", "board", "solder_mask", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "bottom"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
        )
        sizes = {layer.name: (100.0, 55.0) for layer in metas}
        preview = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=4,
            rotation_deg=90, outline_size=(100.0, 55.0),
        )
        self.assertTrue(preview.ok)
        self.assertEqual(preview.rotation_deg, 90)
        self.assertEqual((preview.width, preview.height), (430.0, 130.0))
        self.assertEqual((preview.columns, preview.rows), (4, 2))
        self.assertEqual((preview.outline_width, preview.outline_height), (100.0, 55.0))
        self.assertEqual(
            [(cell.name, cell.x, cell.y) for cell in preview.cells],
            [("gtl", 0.0, 0.0), ("gbl", 110.0, 0.0), ("ct", 220.0, 0.0), ("cb", 330.0, 0.0),
             ("gts", 0.0, 75.0), ("gbs", 110.0, 75.0), ("drl", 220.0, 75.0), ("gko", 330.0, 75.0)],
        )
        by_name = {cell.name: cell for cell in preview.cells}
        self.assertTrue(all(cell.rotated for cell in preview.cells))
        self.assertTrue(by_name["gbl"].mirrored)
        self.assertFalse(by_name["gtl"].mirrored)
        self.assertEqual(by_name["gtl"].group, "线路层")
        self.assertEqual(by_name["gts"].group, "阻焊油墨")
        empty = build_layout_preview((), {}, rotation_deg=0, outline_size=(10.0, 20.0))
        self.assertTrue(empty.ok)
        self.assertEqual(empty.cells, ())
        self.assertEqual((empty.width, empty.height, empty.outline_width, empty.outline_height),
                         (0.0, 0.0, 10.0, 20.0))
        self.assertFalse(preview.frame_applied)
        self.assertEqual(preview.frame_segments, ())

    def test_layout_preview_includes_scaled_standard_frame_around_content(self):
        metas = (
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gts", "board", "solder_mask", "top"),
        )
        sizes = {layer.name: (100.0, 55.0) for layer in metas}
        framed = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=2,
            rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
        )
        self.assertEqual((framed.width, framed.height), (210.0, 130.0))
        self.assertTrue(framed.frame_applied)
        placement = compute_frame_placement((0.0, 0.0, 210.0, 130.0))
        self.assertEqual(framed.frame_scale, round(placement.scale, 6))
        self.assertEqual(framed.frame_outer_width, round(placement.outer_bounds[2] - placement.outer_bounds[0], 4))
        self.assertEqual(framed.frame_outer_height, round(placement.outer_bounds[3] - placement.outer_bounds[1], 4))
        self.assertEqual(len(framed.frame_segments), len(build_reference_frame_segments(placement)))
        xs = [x for seg in framed.frame_segments for x in seg[::2]]
        ys = [y for seg in framed.frame_segments for y in seg[1::2]]
        self.assertAlmostEqual(min(xs), placement.outer_bounds[0], places=3)
        self.assertAlmostEqual(max(xs), placement.outer_bounds[2], places=3)
        self.assertAlmostEqual(min(ys), 130.0 - placement.outer_bounds[3], places=3)
        self.assertAlmostEqual(max(ys), 130.0 - placement.outer_bounds[1], places=3)
        for col_gap, row_gap in ((3, 20), (10, 3)):
            with self.subTest(col_gap=col_gap, row_gap=row_gap):
                tight = build_layout_preview(
                    metas, sizes, col_gap_mm=col_gap, row_gap_mm=row_gap, max_cols=2,
                    rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
                )
                self.assertAlmostEqual(tight.frame_outer_width, (200 + col_gap) * 1189 / (1117 * 0.86), places=3)
                self.assertAlmostEqual(tight.frame_outer_height, (110 + row_gap) * 841 / (522 * 0.86), places=3)
        # 内容应落在图框净空区内
        clear_x0, clear_y0, clear_x1, clear_y1 = placement.clear_bounds
        self.assertGreaterEqual(0.0, clear_x0 - 1e-6)
        self.assertLessEqual(210.0, clear_x1 + 1e-6)
        self.assertGreaterEqual(0.0, 130.0 - clear_y1 - 1e-6)
        self.assertLessEqual(130.0, 130.0 - clear_y0 + 1e-6)
        disabled = build_layout_preview(
            metas, sizes, add_frame=True, frame_config=MakeDwgFrameConfig(enabled=False),
        )
        self.assertFalse(disabled.frame_applied)
        self.assertEqual(disabled.frame_segments, ())
        custom = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=2,
            rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
            frame_config=MakeDwgFrameConfig(max_fill_ratio=0.72),
        )
        self.assertEqual(custom.frame_scale, round(
            compute_frame_placement((0.0, 0.0, 210.0, 130.0), max_fill_ratio=0.72).scale, 6))

    def test_profile_clipped_once_per_cell_before_combined_mirror_and_rotation(self):
        self.cam.profile_length = 280.0
        self.cam.cells = [bounds(40, 100)] * 3
        req = MakeDwgRequest("JobX", "edit", ("a", "b", "mask"), False, col_gap_mm=12, row_gap_mm=8,
                             max_cols=2, rotation_deg=270, mirror_mode="y_mirror")
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.rotated_90)
        self.assertEqual(self.cam.params("profile_to_rout"), [{"layer": "42gko", "width": 1}])
        self.assertFalse(self.cam.params("sel_change_sym"))
        self.assertEqual(self.cam.params("lyr_profile_create"),
                         [dict(apply_to="layers", layers="42gko", oper="replace")])
        for name in ("42_2", "42", "42_3"):
            self.assertIn(dict(apply_to="layers", layers=name, from_layer="42gko"),
                          self.cam.params("lyr_profile_copy"))
            self.assertIn(dict(layers_mode="layer_name", layer=name, area="lyr_profile", area_type="rectangle",
                               inout="outside", contour_cut="no", margin=0), self.cam.params("clip_area_end"))
        self.assertEqual(len(self.cam.params("clip_area_end")), 3)
        self.assertEqual([(p["oper"], p["angle"]) for p in self.cam.params("sel_transform")],
                         [("y_mirror", 0), ("rotate", 270), ("rotate", 270), ("rotate", 270)])
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(0, 0), (0, -108), (52, -108)])
        operations = [c for c, _ in self.cam.calls]
        self.assertLess(operations.index("clip_area_end"), operations.index("sel_transform"))
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_clip_disabled_retains_profile_and_uses_manual_rotation(self):
        self.cam.profile_length = 280
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False,
                                                rotation_deg=180, clip_outside=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.params("sel_transform")[0]["angle"], 180)
        self.assertTrue(self.cam.params("profile_to_rout"))
        for command in ("clip_area_end", "lyr_profile_copy", "lyr_profile_create"):
            self.assertFalse(self.cam.params(command))
        self.assertIn("#L 0 0 100 0 r1 P 0", self.cam.contents["edit-dwg"])

    def test_bad_parameters_rejected_before_any_write(self):
        req = MakeDwgRequest("JobX", "edit", ("a",))
        for fields in (dict(rotation_deg=45), dict(max_cols=True), dict(col_gap_mm=float("nan")),
                       dict(mirror_mode="x"), dict(clip_outside=1), dict(row_gap_mm=-1),
                       dict(frame_config=MakeDwgFrameConfig(max_fill_ratio=0.15))):
            with self.subTest(fields=fields):
                value = replace(req, **fields)
                self.assertFalse(self.service.preview_layout(value).ok)
                self.assertFalse(self.service.run(value).ok)
        self.assertFalse(self.cam.calls)

    def test_invalid_profile_or_clip_failure_preserves_previous_canvas(self):
        previous = self._manually_adjusted()
        for value in (None, -1, float("nan"), "bad", float("inf")):
            self.cam.profile_length = value
            result = self.generate("a")
            self.assertFalse(result.ok)
            self.assertIn("PROFILE", result.message)
        self.assertFalse(self.cam.params("sel_change_sym"))
        self.cam.profile_length = 0
        self.cam.errors["clip_area_end", "42"] = ("13", "clip failed")
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("clip failed", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        for layer, content in previous.items():
            self.assertEqual(self.cam.contents[layer], content)

    def test_preview_read_only_matches_clipped_bounds_and_shows_unclipped_offsets(self):
        req = MakeDwgRequest("JobX", "edit", ("b",), True, MakeDwgFrameConfig(max_fill_ratio=0.72),
                             rotation_deg=90, mirror_mode="y_mirror")
        self.cam.cells = [bounds(140, 45)]
        preview = self.service.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertTrue(preview.outline_segments)
        self.assertEqual((preview.width, preview.height), (40, 100))
        self.assertEqual(preview.frame_scale, round(100 / (522 * 0.72), 6))
        other = self.service.preview_layout(replace(req, clip_outside=False))
        self.assertEqual((other.width, other.height), (45, 140))
        self.assertEqual((other.cells[0].outline_x, other.cells[0].outline_y), (5, 0))
        self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info", "features"})

    def test_preview_only_uses_saved_profile_with_matching_extents_and_length(self):
        self.cam.profile_length = 280
        path = self.scratch / "profile"
        path.write_text("UNITS=MM\nOB -10 5 I\nOS 90 5\nOS 90 45\nOS -10 45\nOE\n", encoding="ascii")
        req = MakeDwgRequest("JobX", "edit", ("a",), False)
        with patch("xytd_cam.modules.stretch_edge._find_profile_path", return_value=path):
            result = self.service.preview_layout(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(len(result.outline_segments), 4)
            self.cam.profile_length = 300
            result = self.service.preview_layout(req)
            self.assertTrue(result.ok)
            self.assertFalse(result.outline_segments)
            self.assertIn("外接矩形", result.message)
        self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info"})

    def _cleanup_request(self, frame=True):
        result = self.generate("a", add_frame=frame)
        self.assertTrue(result.ok, result.message)
        self.cam.calls.clear()
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data["edit-dwg.dxf"] = genesis_dxf()
        return MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False,
                                    canvas_digest=result.canvas_digest,
                                    frame_digest=result.frame_digest, created_layers=result.created_layers)

    def test_export_deletes_only_new_matrix_layers_after_delivery(self):
        req = self._cleanup_request()
        self.assertTrue(self.service.export_dwg(replace(req, cleanup_after_export=False)).ok)
        self.assertFalse(self.cam.params("sel_delete"))
        second = genesis_dxf(seed="BB")
        self.cam.export_data["edit-dwg.dxf"] = second
        result = self.service.export_dwg(req)
        self.assertTrue(result.ok and result.cleaned, result.message)
        self.assertEqual(Path(result.exported_file).read_bytes(), second)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame", "edit-dwg"))
        for name in result.deleted_layers:
            self.assertNotIn(name, self.cam.special_layers)
            self.assertNotIn(name, self.cam.contents)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": n} for n in result.deleted_layers])
        self.assertFalse(self.cam.params("sel_delete"))

    def test_cleanup_deletes_exported_edits_but_keeps_modified_reference(self):
        req = self._cleanup_request()
        self.cam.contents["edit-dwg-frame"].append("#P 0 0 r10 P 0 0 N")
        self.cam.contents["edit-dwg"].append("#P 5 5 r10 P 0 0 N")
        frame = list(self.cam.contents["edit-dwg-frame"])
        result = self.service.export_dwg(req)
        self.assertTrue(result.ok and result.cleaned, result.message)
        self.assertEqual(result.deleted_layers, ("edit-dwg",))
        self.assertEqual(self.cam.contents["edit-dwg-frame"], frame)
        self.assertNotIn("edit-dwg", self.cam.special_layers)
        self.assertIn("已保留微调", result.message)
        self.assertFalse(self.cam.params("sel_delete"))

    def test_cleanup_skips_unverified_or_shared_matrix_layers(self):
        req = self._cleanup_request(frame=False)
        for i, request in enumerate((replace(req, canvas_digest=""), replace(req, created_layers=("a",)), req)):
            self.cam.export_data["edit-dwg.dxf"] = genesis_dxf(seed=f"C{i}")
            if request == req:
                self.cam.other_step_counts["edit-dwg"] = "1"
            result = self.service.export_dwg(request)
            self.assertTrue(result.ok, result.message)
            self.assertFalse(result.cleaned)
            self.assertIn("清理未完成", result.message)
        self.assertFalse(self.cam.params("delete_layer"))
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_cleanup_preserves_preexisting_matrix_rows(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.contents["edit-dwg"] = ["#L 10 10 50 50 r10 P 0"]
        req = self._cleanup_request()
        self.assertEqual(req.created_layers, ("edit-dwg-frame",))
        result = self.service.export_dwg(req)
        self.assertTrue(result.cleaned, result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "edit-dwg-frame"}])
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_edits_during_export_prevent_layer_deletion(self):
        req = self._cleanup_request()
        send = self.cam.com

        def edit(command, **params):
            reply = send(command, **params)
            if command == "output":
                self.cam.contents["edit-dwg"].append("#P 5 5 r10 P 0 0 N")
            return reply

        with patch.object(self.cam, "com", side_effect=edit):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok)
        self.assertFalse(result.cleaned)
        self.assertFalse(self.cam.params("delete_layer"))
        self.assertIn("画布已变化", result.message)

    def test_layer_delete_requires_readback_and_stops_before_next_layer(self):
        req = self._cleanup_request()
        send = self.cam.com

        def no_effect(command, **params):
            if command == "delete_layer":
                self.cam.calls.append((command, params))
                return "0", ""
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=no_effect):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok)
        self.assertFalse(result.cleaned)
        self.assertIn("删除未确认", result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "edit-dwg-frame"}])
        self.assertEqual(result.deleted_layers, ())
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_export_switch_after_frame_deletion_does_not_delete_canvas(self):
        req = self._cleanup_request()
        service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = lambda **kw: (
            "JobX", "set" if self.cam.params("delete_layer") else "edit")
        result = service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame",))
        self.assertIn("已切换", result.message)
        self.assertTrue(self.cam.contents["edit-dwg"])
        self.assertTrue(Path(result.exported_file).is_file())

    def test_invalid_dxf_preserves_previous_file_and_skips_requested_cleanup(self):
        req = self._cleanup_request()
        old = self.scratch / "edit-dwg.dxf"
        original = genesis_dxf(seed="AF")
        old.write_bytes(original)
        layers = {name: list(self.cam.contents[name]) for name in ("edit-dwg", "edit-dwg-frame")}
        self.cam.export_data[old.name] = genesis_dxf()[:-10]
        result = self.service.export_dwg(req)
        self.assertFalse(result.ok)
        self.assertIn("EOF", result.message)
        self.assertFalse(result.cleaned)
        self.assertEqual(old.read_bytes(), original)
        self.assertFalse(self.cam.params("sel_delete"))
        for name, rows in layers.items():
            self.assertEqual(self.cam.contents[name], rows)

    def test_invalid_entities_cannot_replace_old_file_or_trigger_cleanup(self):
        request = self._cleanup_request()
        original = genesis_dxf()
        start = original.index(b"  0\r\nLINE\r\n")
        end = original.index(b"  0\r\nENDSEC\r\n", start)
        saved = {name: list(self.cam.contents[name]) for name in ("edit-dwg", "edit-dwg-frame")}
        for sorted_output in (False, True):
            folder = self.scratch / "A0" / "DWG" if sorted_output else self.scratch
            folder.mkdir(parents=True, exist_ok=True)
            old = folder / "edit-dwg.dxf"
            old.write_bytes(original)
            for frame in (False, True):
                for record in (b"  0\r\nLINE\r\n", b"  0\r\nENDTAB\r\n",
                               original[start:end].replace(b"91.25", b"nan"),
                               original[start:end] + b"  0\r\nLINE\r\n"):
                    with self.subTest(auto_sort=sorted_output, frame=frame, record=record):
                        self.cam.export_data[old.name] = original[:start] + record + original[end:]
                        result = self.service.export_dwg(replace(request, auto_sort=sorted_output, add_frame=frame))
                        self.assertFalse(result.ok)
                        self.assertFalse(result.cleaned)
                        self.assertEqual(old.read_bytes(), original)
                        for name, data in saved.items():
                            self.assertEqual(self.cam.contents[name], data)
                        self.assertFalse(self.cam.params("sel_delete"))

    def test_incomplete_matrix_blocks_preview_and_generation_before_writes(self):
        req = MakeDwgRequest("JobX", "edit", ("a", "b", "mask"), False)
        for column in ("gROWlayer_type", "gROWside"):
            with self.subTest(column=column), patch.dict(self.cam.matrix, {column: ["top"]}):
                for operation in (self.service.preview_layout, self.service.run):
                    result = operation(req)
                    self.assertFalse(result.ok)
                    self.assertIn(column, result.message)
        self.assertEqual({key for key, _ in self.cam.calls}, {"info"})

    def test_switch_after_temporary_creation_stops_before_copy(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com
        after_switch = []

        def switch(command, **params):
            if active.return_value[1] == "set":
                after_switch.append(command)
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "42":
                active.return_value = ("JobX", "set")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("已切换", result.message)
        self.assertFalse(set(after_switch) & {"sel_copy_other", "affected_layer", "delete_layer", "clear_layers"})

    def test_copy_refuses_extra_affected_layer_before_first_write(self):
        self.cam.errors["get_affect_layer", None] = ("0", "gko other")
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("复制来源", result.message)
        self.assertFalse(self.cam.params("sel_copy_other"))
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_export_cleanup_cannot_delete_other_affected_layers(self):
        request = self._cleanup_request()
        original = list(self.cam.contents["a"])
        self.cam.affected.add("a")
        result = self.service.export_dwg(request)
        self.assertTrue(result.cleaned, result.message)
        self.assertEqual(self.cam.contents["a"], original)

    def test_switch_after_creating_draft_stops_before_outline(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com

        def switch(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "42new":
                active.return_value = ("JobY", "edit")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("42new", result.message)
        self.assertEqual([p["layer"] for p in self.cam.params("create_layer")], ["42new"])
        self.assertFalse(self.cam.params("delete_layer"))

    def test_live_generation_avoids_adjacent_queries_but_checks_each_write_boundary(self):
        self.service = MakeDwgService(self.cam, pid=42)

        def current(**kwargs):
            self.assertTrue(kwargs["live"])
            self.cam.calls.append(("live", {}))
            return "JobX", "edit"

        self.cam.get_active_context.side_effect = current
        for stage in ("first", "rebuild"):
            with self.subTest(stage=stage):
                self.cam.calls.clear()
                result = self.generate("a", "b")
                self.assertTrue(result.ok, result.message)
                commands = [name for name, _ in self.cam.calls]
                self.assertNotIn(("live", "live"), list(zip(commands, commands[1:])))
                for i, name in enumerate(commands):
                    if name in ("create_layer", "sel_copy_other", "sel_delete"):
                        self.assertEqual(commands[i - 1], "live")
                    if name == "sel_copy_other":
                        self.assertEqual(commands[i - 2], "get_affect_layer")
                        self.assertEqual(commands[i + 1], "live")
                self.assertEqual(commands.count("features"), 4 if stage == "first" else 9)

    def test_preview_reuses_only_its_own_gko_bounds_without_profile(self):
        req = MakeDwgRequest("JobX", "edit", ("gko", "a"), False, clip_outside=False)
        for width, length in ((100, 0), (120, 0), (140, 200)):
            self.cam.calls.clear()
            self.cam.outline = bounds(width, 50)
            self.cam.profile_length = length
            with patch("xytd_cam.modules.stretch_edge._find_profile_path", return_value=None):
                result = self.service.preview_layout(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.outline_width, width)
            limits = [args for args, _ in self.cam.params("info") if args.endswith(" -d LIMITS")]
            self.assertEqual(sum("/gko " in args for args in limits), 1)
            self.assertEqual(sum("/a " in args for args in limits), 1)
            self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info"} if length else {"info", "features"})

    def test_switch_mid_cleanup_leaves_remaining_layers_on_original_page(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com

        def switch(command, **params):
            reply = send(command, **params)
            if command == "delete_layer":
                active.return_value = ("JobY", "edit")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a", "b")
        self.assertFalse(result.ok)
        self.assertIn("42_2", result.message)
        self.assertIn("42new", result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "42gko"}])

    def test_first_publish_failure_after_create_rolls_back_empty_target(self):
        send = self.cam.com

        def fail_clear(command, **params):
            if command == "clear_layers" and "edit-dwg" in self.cam.special_layers:
                return "17", "clear failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_clear):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("clear failed", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_first_drawing_never_publishes_partial_layout(self):
        send = self.cam.com

        def fail_second(command, **params):
            if command == "sel_move_other" and self.cam.params(command):
                return "37", "second move failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_second):
            result = self.generate("a", "b")
        self.assertFalse(result.ok)
        self.assertIn("second move failed", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertNotIn("edit-dwg", self.cam.contents)
        self.assertNotIn({"layer": "edit-dwg"}, self.cam.params("delete_layer"))

    def test_first_drawing_rolls_back_both_targets_on_display_failure(self):
        self.cam.errors["zoom_home", None] = ("17", "zoom error")
        result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("zoom error", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertEqual([p["layer"] for p in self.cam.params("delete_layer") if "dwg" in p["layer"]],
                         ["edit-dwg-frame", "edit-dwg"])

    def test_incomplete_surface_with_matching_histogram_stops_before_rebuild(self):
        self._manually_adjusted()
        for bad in ("#S P 0", "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OE", "#S P 0\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE\n#OB 1 1 H\n#OC 1 1 2 1 Y",
                    "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OE\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OC 0 0 1 0 WRONG\n#OE\n#SE",
                    "#P 0 0 r10 P 0 0 N\n#SE", "#L nan 0 1 2 r10 P 0"):
            with self.subTest(bad=bad):
                self.cam.contents["edit-dwg"] = [bad]
                result = self.generate("a")
                self.assertFalse(result.ok)
                self.assertEqual(self.cam.contents["edit-dwg"], [bad])
                self.assertFalse(self.cam.params("create_layer"))
                self.assertFalse(self.cam.params("sel_delete"))

    def test_draft_accepts_closed_surfaces_without_se_before_next_surface_and_line(self):
        surfaces = [
            "#S P 0 ;.tag=keep\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OS 0 4\n#OE\n"
            "#OB 1 1 H\n#OC 1 1 1.5 1 Y\n#OE",
            "#S N 0\n#OB 5 5 I\n#OS 6 5\n#OS 5 6\n#OE",
        ]
        self.cam.contents["a"] = surfaces.copy()
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], surfaces + self.cam.contents["gko"])

    def test_closed_surface_without_se_at_end_can_be_backed_up_and_replaced(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = ["#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], self.cam.contents["a"] + self.cam.contents["gko"])

    def test_open_hole_before_next_feature_stops_draft_before_replacement(self):
        previous = self._manually_adjusted()
        self.cam.contents["a"] = [
            "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE\n#OB 1 1 H\n#OC 1 1 2 1 Y",
        ]
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("42new 面图元", result.message)
        self.assertIn("第 8 条 L，前一条 OC", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer, rows in previous.items():
            self.assertEqual(self.cam.contents[layer], rows)

    def test_valid_surface_with_hole_can_be_backed_up_and_replaced(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = [
            "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OS 0 4\n#OE\n"
            "#OB 1 1 H\n#OC 2 1 1.5 1 Y\n#OS 1 1\n#OE\n#SE"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)

    def test_empty_export_and_cleanup_failure_preserve_generated_layers(self):
        req = self._cleanup_request()
        with patch.dict(self.cam.export_data, {"edit-dwg.dxf": b""}):
            self.assertFalse(self.service.export_dwg(req).ok)
        self.assertFalse(self.cam.params("sel_delete"))
        previous = {layer: list(self.cam.contents[layer]) for layer in ("edit-dwg", "edit-dwg-frame")}
        send = self.cam.com

        def fail_frame(command, **params):
            if command == "delete_layer" and params["layer"] == "edit-dwg-frame":
                return "11", "locked"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_frame):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertIn("locked", result.message)
        for name, rows in previous.items():
            self.assertEqual(self.cam.contents[name], rows)

    def test_wrong_temporary_isolation_stops_before_clipping(self):
        send = self.cam.com

        def wrong_outline(command, **params):
            if command == "get_affect_layer" and self.cam.affected == {"42gko"}:
                return "0", "42gko gko"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=wrong_outline):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertEqual(self.cam.params("sel_copy_other")[0]["target_layer"], "42gko")
        self.assertFalse(self.cam.params("sel_all_feat"))
        self.assertFalse(self.cam.params("clip_area_end"))

    def test_cleanup_rechecks_live_step_after_file_delivery(self):
        req = self._cleanup_request(frame=False)
        service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = [("JobX", "edit"), ("JobX", "set")]
        result = service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertIn("已切换", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_profile_read_failure_cannot_create_even_a_first_drawing(self):
        info = self.cam.do_info

        def read_field(args, units):
            if "PROF_LENGTH" in args:
                raise RuntimeError("PROFILE query failed")
            return info(args, units)

        with patch.object(self.cam, "do_info", side_effect=read_field):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("query failed", result.message)
        self.assertFalse(self.cam.params("create_layer"))
        self.assertFalse(self.cam.params("sel_copy_other"))

    def test_landscape_grid_and_finish(self):
        names = ("a", "b", "mask", "pi-b", "gko")
        result = self.generate(*names)
        self.assertRegex(result.canvas_digest, r"^[0-9a-f]{64}$")
        self.assertEqual(result, MakeDwgResult(True, "edit-dwg", ("b", "gko", "a", "mask", "pi-b"),
                                               "单体图生成完成", False, canvas_digest=result.canvas_digest,
                                               created_layers=("edit-dwg",)))
        self.assertEqual(self.cam.calls[:5], [
            ("info", ("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", "mm")),
            ("open_entity", dict(name="edit", type="step", iconic="no", job="JobX")),
            ("get_units", {}), ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
        ])
        self.assertEqual([args.split()[5] for args, _ in self.cam.params("info")], [
            "ROW", "PROF_LENGTH", *(["LIMITS"] * 6), "ROW", *(["FEAT_HIST"] * 4),
        ])
        self.assertEqual([args.split()[3].split("/")[-1] for args, _ in self.cam.params("features")],
                         ["42new", "edit-dwg", "edit-dwg", "edit-dwg"])
        self.assertEqual(self.cam.params("sel_copy_other")[-1]["target_layer"], "edit-dwg")
        self.assertEqual(self.cam.params("sel_change_sym"), [dict(symbol="r10", reset_angle="no")])
        self.assertEqual(self.cam.params("sel_transform"), [
            dict(x_offset=0, mode="anchor", angle=0, x_scale=1, y_offset=0, y_scale=1,
                 x_anchor=40, oper="mirror", duplicate="no", y_anchor=25)
        ])
        self.assertEqual(self.cam.params("sel_surf2outline"), [{"width": 0}])
        self.assertEqual(self.cam.params("sel_move_other"), [
            dict(rotation=0, x_anchor=0, dy=dy, mirror="none", target_layer="42new",
                 dx=dx, invert="no", y_anchor=0, size=0)
            for dx, dy in [(0, 0), (236, 0), (0, -70), (236, -70), (0, -140)]
        ])
        self.assertEqual(self.cam.selection_writes, [
            ("sel_transform", {"42_2"}), ("sel_surf2outline", {"42_3"}),
            *[("sel_move_other", {name}) for name in ("42_2", "42_5", "42", "42_3", "42_4")],
        ])
        self.assertEqual(self.cam.work_layer, "edit-dwg")
        self.assertFalse(self.cam.affected)
        end = self.cam.calls.index(("zoom_home", {}))
        self.assertEqual(self.cam.calls[end-2:], [
            ("display_layer", dict(number=1, name="edit-dwg", display="yes")),
            ("work_layer", {"name": "edit-dwg"}), ("zoom_home", {}),
            ("VOF", {}), ("delete_layer", {"layer": "42new"}), ("VON", {}),
        ])
        publish = self.cam.calls.index(("get_units", {}), 3) + 1
        self.assertEqual(self.cam.calls[publish-11:publish], [
            ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
            ("VOF", {}), *[("delete_layer", {"layer": name})
                           for name in ("42gko", "42", "42_2", "42_3", "42_4", "42_5")],
            ("VON", {}), ("get_units", {}),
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
                         [(0, 0), (76.677231, -1), (0, -31), (76.677231, -42)])

    def test_rebuild_existing_layers(self):
        originals = {"edit-dwg", "42", "42gko", "42frm", "42frm.frame"}
        self.cam.special_layers.update(originals)
        self.cam.contents["edit-dwg"] = ["#P 0 1 r50 P 0 0 N"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.special_layers, originals | {"gko"})
        self.assertFalse(originals.intersection(p["layer"] for p in self.cam.params("delete_layer")))
        self.assertEqual(self.cam.contents["edit-dwg"], self.cam.contents["a"] + self.cam.contents["gko"])
        commands = [c for c, _ in self.cam.calls]
        self.assertLess(commands.index("sel_move_other"), commands.index("sel_delete"))
        self.assertEqual(self.cam.work_layer, "edit-dwg")

    def test_middle_failure_and_cleanup_failure(self):
        self.cam.errors["sel_move_other", None] = ("37", "failed")
        self.cam.errors["delete_layer", "42gko"] = ("9", "locked")
        with self.assertLogs("xytd_cam", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertRegex(result.message, "sel_move_other.*37")
        self.assertIn("locked", result.message)
        self.assertEqual(self.cam.calls[-8:], [
            ("VOF", {}), ("delete_layer", {"layer": "42gko"}),
            ("delete_layer", {"layer": "42"}), ("VON", {}), ("get_units", {}),
            ("VOF", {}), ("delete_layer", {"layer": "42new"}), ("VON", {}),
        ])

    def test_bad_limits_cleanup(self):
        self.cam.outline = {}
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("LIMITS", result.message)
        self.assertEqual(self.cam.calls[-5:], [("VON", {}), ("get_units", {}), ("VOF", {}),
                                               ("delete_layer", {"layer": "42new"}), ("VON", {})])
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "42gko"}, {"layer": "42new"}])

    def test_rebuild_invalid_gko_never_touches_existing_canvas_or_frame(self):
        originals = {"edit-dwg", "edit-dwg-frame"}
        current = self.cam.special_layers | originals
        for outline in ({}, bounds(0, 10), bounds(10, 0)):
            with self.subTest(outline=outline):
                self.cam.special_layers = current.copy()
                self.cam.contents.update({"edit-dwg": ["#P 2 3 r10 P 0 0 N ;.manual=yes"],
                                          "edit-dwg-frame": ["#L 0 0 20 0 r30 P 0"]})
                self.cam.calls.clear()
                self.cam.outline = outline
                result = self.generate("a")
                self.assertFalse(result.ok)
                self.assertIn("LIMITS", result.message)
                self.assertEqual(self.cam.special_layers, current)
                self.assertEqual(self.cam.contents["edit-dwg"], ["#P 2 3 r10 P 0 0 N ;.manual=yes"])
                self.assertEqual(self.cam.contents["edit-dwg-frame"], ["#L 0 0 20 0 r30 P 0"])
                self.assertFalse([p for command, p in self.cam.calls if command in
                                  ("delete_layer", "create_layer", "sel_copy_other", "sel_move_other")
                                  and (p.get("layer") or p.get("target_layer")) in originals])

    def _manually_adjusted(self):
        previous = {"edit-dwg": ["#P 0.001 2 r200 P 0 0 N ;.manual=yes", "#P 0.001 2 r100 N 0 0 N"],
                    "edit-dwg-frame": ["#L 0 0 100.002 0 r20 P 0"]}
        self.cam.special_layers.update(previous)
        self.cam.contents.update({layer: rows.copy() for layer, rows in previous.items()})
        return previous

    def test_rebuild_rejects_reordered_backup_before_clearing_either_original(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def reorder(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old0_"):
                self.cam.contents[params["target_layer"]].reverse()
            return reply

        with patch.object(self.cam, "com", side_effect=reorder):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("备份复核失败", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_frame_write_error_restores_manual_adjustments_and_frame(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg-frame" and "42ref" in self.cam.affected:
                return "18", "frame merge failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("frame merge failed", result.message)
        self.assertNotIn("恢复未确认", result.message)
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])
        self.assertEqual(len(self.cam.params("sel_delete")), 3)

    def test_rebuild_rollback_keeps_concurrent_manual_adjustment_and_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        manual = "#P 2 4 r200 P 0 0 N ;.manual=yes"

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg-frame" and "42ref" in self.cam.affected:
                self.cam.contents["edit-dwg"].append(manual)
                return "18", "frame merge failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn(manual, self.cam.contents["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])
        backup, = self.cam.special_layers.difference({"gko", *previous})
        self.assertIn(backup, result.message)
        self.assertIn("保留现场", result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])

    def test_rebuild_refuses_wrong_affected_layers_before_clear(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def wrong_output(command, **params):
            if (command == "get_affect_layer" and self.cam.affected == {"edit-dwg"}
                    and any(p["target_layer"].startswith("xytd_old0_") for p in self.cam.params("sel_copy_other"))):
                return "0", "edit-dwg other"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=wrong_output):
            result = self.generate("a")
        self.assertTrue(self.cam.params("sel_move_other"))
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertIn("停止清空", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_refuses_truncated_old_record_even_when_count_matches(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = ["#P"]
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("图元记录", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertFalse(self.cam.params("create_layer"))

    def test_rebuild_no_commands_to_another_job_after_backup(self):
        previous = self._manually_adjusted()
        self.service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("JobX", "edit")
        send = self.cam.com
        calls_after_switch = []

        def switch(command, **params):
            if self.cam.get_active_context.return_value != ("JobX", "edit"):
                calls_after_switch.append(command)
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old0_"):
                self.cam.get_active_context.return_value = ("JobB", "pnl")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("已切换", result.message)
        self.assertFalse(calls_after_switch)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])

    def test_rebuild_missing_canvas_with_new_manual_edit_is_preserved(self):
        previous = self._manually_adjusted()
        self.cam.special_layers.remove("edit-dwg")
        self.cam.contents.pop("edit-dwg")
        send = self.cam.com
        manual = "#P 2 4 r200 P 0 0 N ;.manual=yes"

        def change(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "edit-dwg":
                self.cam.contents["edit-dwg"].append(manual)
            return reply

        with patch.object(self.cam, "com", side_effect=change):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.contents["edit-dwg"], [manual])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_unknown_backup_creation_reports_exact_name(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def lose_reply(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"].startswith("xytd_old0_"):
                self.cam._communication_error = "reply lost"
                raise GenesisCommunicationError("reply lost")
            return reply

        with patch.object(self.cam, "com", side_effect=lose_reply):
            result = self.generate("a")
        self.assertFalse(result.ok)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"])
        self.assertFalse(self.cam.params("sel_delete"))

    def test_rebuild_detects_adjustment_during_layout_before_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        pad = "#P 0 0 r300 P 0 0 N"

        def change(command, **params):
            reply = send(command, **params)
            if command == "sel_move_other" and params["target_layer"] == "42new":
                self.cam.contents["edit-dwg"].append(pad)
            return reply

        with patch.object(self.cam, "com", side_effect=change):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("排版期间", result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"] + [pad])
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertFalse([p for p in self.cam.params("create_layer") if p["layer"].startswith("xytd_old")])

    def test_rebuild_broken_restore_preserves_named_verified_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg":
                return "18", "cannot write"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a")
        self.assertFalse(result.ok)
        backup, = self.cam.special_layers.difference({"gko", *previous})
        self.assertIn(backup, result.message)
        self.assertIn("恢复未确认", result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_import_error_and_unrelated_new_layer_do_not_claim_old_graphics(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "input_manual":
                self.cam.special_layers.add("someone_else")
                self.cam.contents["someone_else"] = ["#P 0 2 r900 P 0 0 N"]
            return send(command, **params)

        self.cam.errors["input_manual", None] = ("12", "invalid DXF")
        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("invalid DXF", result.message)
        self.assertEqual(self.cam.special_layers, {"gko", *previous, "someone_else"})
        self.assertFalse(self.cam.params("sel_delete"))
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_lost_reply_keeps_backup_without_sending_more_commands(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def disconnect(command, **params):
            if self.cam.communication_failed:
                self.fail(f"断管后仍下发 {command}")
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg":
                self.cam._communication_error = "reply lost"
                raise GenesisCommunicationError("reply lost")
            return reply

        with patch.object(self.cam, "com", side_effect=disconnect):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("恢复未确认", result.message)
        self.assertIn("不要重复生成", result.message)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_cannot_overwrite_adjustment_after_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        pad = "#P 0 0 r300 P 0 0 N"

        def adjust(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old1_"):
                self.cam.contents["edit-dwg"].append(pad)
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("微调", result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"] + [pad])
        self.assertFalse(self.cam.params("sel_delete"))

    def test_full_ten_group_disorder_sorting(self):
        from xytd_cam.modules.makedwg import group_layers_for_makedwg, sort_layers_for_makedwg
        names = ("gbl", "steel", "gto", "cb", "gtl", "ym-2", "gbs", "tape", "ly2", "drl",
                 "gko", "ct", "gts", "gbo", "l10", "l2", "l3", "gtp", "gbp", "ly1", "ym-1",
                 "f02", "f01", "mk", "3", "2", "t", "b")
        layers = [LayerMeta(name) for name in names]
        self.assertEqual([layer.name for layer in sort_layers_for_makedwg(layers)], [
            "gtl", "t", "l2", "2", "l3", "3", "l10", "gbl", "b",
            "ct", "cb", "gts", "gbs", "ly1", "ly2", "gto", "gbo", "gtp", "gbp",
            "ym-1", "ym-2", "drl", "f01", "f02", "gko", "mk", "steel", "tape",
        ])
        grouped = group_layers_for_makedwg(layers)
        self.assertEqual([gid for gid, _, _ in grouped],
                         ["signal", "solder_mask_cover", "solder_mask_ink", "green_oil",
                          "silk_screen", "solder_paste", "emi", "drill", "rout", "other"])
        self.assertEqual([layer.name for layer in grouped[1][2]], ["ct", "cb"])
        self.assertEqual([layer.name for layer in grouped[2][2]], ["gts", "gbs"])
        self.assertEqual([layer.name for layer in grouped[3][2]], ["ly1", "ly2"])
        self.assertEqual([layer.name for layer in grouped[6][2]], ["ym-1", "ym-2"])
        self.assertEqual([layer.name for layer in grouped[9][2]], ["steel", "tape"])

    def test_self_named_layers_always_fall_to_other(self):
        from xytd_cam.modules.makedwg import classify_makedwg_layer
        for name in ("fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl", "steel", "tape"):
            for layer_type, side in (("signal", "bottom"), ("signal", "top"), ("rout", "bottom"), ("solder_mask", "top")):
                with self.subTest(name=name, layer_type=layer_type, side=side):
                    self.assertEqual(classify_makedwg_layer(LayerMeta(name, layer_type=layer_type, side=side))[0], 9)

    def test_real_job_layout_puts_signal_top_and_self_named_bottom(self):
        from xytd_cam.modules.makedwg import build_layout_plan, group_layers_for_makedwg
        layers = [
            LayerMeta("gtl", layer_type="signal", side="top"),
            LayerMeta("gbl", layer_type="signal", side="bottom"),
            LayerMeta("fr4-b", context="misc", layer_type="signal", side="bottom"),
            LayerMeta("pi-b", layer_type="signal", side="bottom"),
            LayerMeta("cad-t", layer_type="signal", side="top"),
            LayerMeta("gko1", layer_type="signal", side="bottom"),
            LayerMeta("gko-gtl", layer_type="rout", side="bottom"),
            LayerMeta("fr4-b", context="board", layer_type="signal", side="bottom"),
            LayerMeta("ct", layer_type="solder_mask", side="top"),
            LayerMeta("cb", layer_type="solder_mask", side="bottom"),
            LayerMeta("gto", layer_type="silk_screen", side="top"),
            LayerMeta("gbo", layer_type="silk_screen", side="bottom"),
            LayerMeta("f01", layer_type="drill"),
            LayerMeta("gko", layer_type="rout"),
            LayerMeta("mk", layer_type="rout"),
        ]
        grouped = group_layers_for_makedwg(layers)
        self.assertEqual([gid for gid, _, _ in grouped],
                         ["signal", "solder_mask_cover", "silk_screen", "drill", "rout", "other"])
        self.assertEqual([layer.name for layer in grouped[-1][2]],
                         ["fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl", "fr4-b"])
        plan = build_layout_plan(layers)
        max_row = max(row for _, row, _ in plan)
        signal_rows = {row for layer, row, _ in plan if layer.name in ("gtl", "gbl")}
        self_named_rows = {row for layer, row, _ in plan if layer.name in ("fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl")}
        self.assertEqual(signal_rows, {0})
        self.assertEqual(max(self_named_rows), max_row)
        self.assertTrue(min(self_named_rows) > max(signal_rows))

    def test_layout_plan_group_rows_and_wrapping(self):
        from xytd_cam.modules.makedwg import build_layout_plan
        layers = [
            LayerMeta("gtl", layer_type="signal", side="top"),
            LayerMeta("l2", layer_type="signal"),
            LayerMeta("l3", layer_type="signal"),
            LayerMeta("l4", layer_type="signal"),
            LayerMeta("gbl", layer_type="signal", side="bottom"),
            LayerMeta("gts", layer_type="solder_mask"),
            LayerMeta("gbs", layer_type="solder_mask"),
            LayerMeta("steel"),
            LayerMeta("tape"),
        ]
        self.assertEqual([(layer.name, row, col) for layer, row, col in build_layout_plan(layers)], [
            ("gtl", 0, 0), ("l2", 0, 1), ("l3", 0, 2), ("l4", 0, 3),
            ("gbl", 1, 0), ("gts", 2, 0), ("gbs", 2, 1), ("steel", 3, 0), ("tape", 3, 1),
        ])
        with self.assertRaisesRegex(ValueError, "max_cols"):
            build_layout_plan(layers, max_cols=0)

    def test_group_rows_wrap_and_negative_dy_end_to_end(self):
        self.cam.matrix = {
            "gROWname": ["gtl", "gbl", "l2", "l3", "l4", "gts", "gbs", "steel", "tape"],
            "gROWcontext": ["board"] * 9,
            "gROWlayer_type": ["signal", "signal", "signal", "signal", "signal", "solder_mask", "solder_mask", "document", "document"],
            "gROWside": ["top", "bottom", "", "", "", "", "", "", ""],
        }
        result = self.generate("gtl", "gbl", "l2", "l3", "l4", "gts", "gbs", "steel", "tape")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers,
                         ("gtl", "l2", "l3", "l4", "gbl", "gts", "gbs", "steel", "tape"))
        self.assertEqual([p["dy"] for p in self.cam.params("sel_move_other")],
                         [0, 0, 0, -70, -70, -140, -140, -210, -210])

    def test_disordered_selected_layers_end_to_end_correction(self):
        self.cam.matrix = {
            "gROWname": ["gbl", "gbs", "gtl", "gts"],
            "gROWcontext": ["board"] * 4,
            "gROWlayer_type": ["signal", "solder_mask", "signal", "solder_mask"],
            "gROWside": ["bottom", "bottom", "top", "top"],
        }
        result = self.generate("gko", "gbl", "gbs", "gtl", "gts")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers, ("gtl", "gbl", "gts", "gbs", "gko"))
        self.assertEqual([p["dy"] for p in self.cam.params("sel_move_other")],
                         [0, 0, -70, -70, -140])

    def test_explicit_gaps_keep_original_offsets(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        expected = [
            ("gtl", 0, 0), ("gbl", 120, 0), ("ct", 260, 0), ("cb", 380, 0),
            ("gts", 0, -75), ("gbs", 120, -75), ("drl", 260, -75), ("gko", 400, -75),
        ]
        for spacing in ({"gap_mm": 20}, {"group_gap_mm": 40}, {"gap_mm": 20, "group_gap_mm": 40}):
            with self.subTest(spacing=spacing):
                plan = build_adaptive_layout_plan(layers, 100, 55, **spacing)
                self.assertEqual([(layer.name, x, y) for layer, x, y in plan], expected)

    def test_auto_layout_joins_short_groups_with_aligned_columns_and_caps_vertical_gap(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        expected = [
            ("gtl", 0, 0), ("gbl", 125, 0), ("ct", 270, 0), ("cb", 415, 0),
            ("gts", 0, -142.5), ("gbs", 125, -142.5), ("drl", 270, -142.5), ("gko", 415, -142.5),
        ]
        self.cam.set_layers([layer.name for layer in layers if layer.name != "gko"])
        self.cam.cells = [bounds(100, 55) for _ in layers]
        result = self.generate(*(layer.name for layer in layers))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers, tuple(name for name, _, _ in expected))
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(x, y) for _, x, y in expected])

    def test_auto_layout_spreads_moderate_extra_space_to_match_target_aspect(self):
        layers = [LayerMeta(name) for name in ("gtl", "l2", "l3", "gbl")]
        for cell_h, expected_gap_x, expected_gap_y in ((45, 30, 25), (35, 25, 42.5)):
            with self.subTest(cell_height=cell_h):
                plan = build_adaptive_layout_plan(layers, 100, cell_h, target_aspect=2)
                offsets = [(x, y) for _, x, y in plan]
                right, bottom = 100 + expected_gap_x, -(cell_h + expected_gap_y)
                self.assertEqual(offsets, [(0, 0), (right, 0), (0, bottom), (right, bottom)])
                self.assertAlmostEqual((right + 100) / (cell_h - bottom), 2)

    def test_nine_long_boards_keep_true_size_and_fill_clear_area_with_annotation_gaps(self):
        names = ("gtl", "gbl", "ct", "cb", "gts", "gbs", "gto", "gtp", "gbp")
        self.cam.set_layers(names)
        self.cam.outline = bounds(504.5, 122)
        self.cam.cells = [bounds(504.5, 122) for _ in names]
        self.cam.output = None
        self.cam.import_suffixes = (".frame",)
        with patch("xytd_cam.modules.makedwg.build_reference_frame_segments", wraps=build_reference_frame_segments) as render:
            result = self.generate(*names, add_frame=True)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        self.assertEqual(result.processed_layers, names)
        self.assertEqual(len(self.cam.moved_cells), len(names))
        for x0, y0, x1, y1 in self.cam.moved_cells:
            self.assertAlmostEqual(x1 - x0, 504.5)
            self.assertAlmostEqual(y1 - y0, 122)
        xs, ys, rights, tops = zip(*self.cam.moved_cells)
        columns = sorted(set(xs))
        rows = sorted(set(tops))
        self.assertEqual((len(columns), len(rows)), (2, 5))
        self.assertAlmostEqual(columns[1] - columns[0] - 504.5, 40.4 + 504.5 * 0.45)
        for lower, upper in zip(rows, rows[1:]):
            self.assertAlmostEqual(upper - lower - 122, 30.5)
        placement = render.call_args.args[0]
        left, bottom, right, top = placement.clear_bounds
        fill_x = (max(rights) - min(xs)) / (right - left)
        fill_y = (max(tops) - min(ys)) / (top - bottom)
        for fill in (fill_x, fill_y):
            self.assertGreaterEqual(fill, 0.72)
            self.assertLessEqual(fill, 0.86 + 1e-10)
        self.assertAlmostEqual(fill_x, 0.86)
        self.assertAlmostEqual(fill_y, 0.86)

    def test_imports_reference_frame_separately_displays_both_layers_and_cleans_temporary_resources(self):
        config = MakeDwgFrameConfig(drawer="存档绘图员", revision="B1")
        save_makedwg_frame_config(config)
        with patch("xytd_cam.modules.makedwg.build_reference_frame_segments", wraps=build_reference_frame_segments) as render:
            result = self.service.run(MakeDwgRequest("2s43600a0", "edit", ("a",)))
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        placement = compute_frame_placement((-10, 5, 590, 405))
        self.assertEqual(result.frame_scale, round(placement.scale, 6))
        render.assert_called_once_with(placement)
        self.assertIn(("-t layer -e 2s43600a0/edit/42new -d LIMITS", "mm"), self.cam.params("info"))
        staging = Path(self.cam.input_params["path"])
        self.assertEqual(staging.name, "frame.dxf")
        self.assertFalse(staging.parent.exists())
        self.assertEqual(self.cam.input_dxf.count("0\nLINE\n8\n42frm\n"), 44)
        self.assertNotIn("TEXT", self.cam.input_dxf)
        self.assertEqual(self.cam.params("input_manual_set"), [dict(
            path=staging.as_posix(), job="2s43600a0", step="edit", format="DXF", data_type="ascii", units="mm",
            coordinates="absolute", zeroes="none", nf1=2, nf2=4, decimal="no", separator="*",
            tool_units="inch", wheel="", wheel_template="", nf_comp=0, multiplier=1, text_line_width=0.0024,
            signed_coords="no", break_sr="yes", drill_only="no", merge_by_rule="no", threshold=200,
            resolution=3, layer="42frm",
        )])
        self.assertEqual([(command, params) for command, params in self.cam.calls if command.startswith("input_manual")],
                         [("input_manual_reset", {}), ("input_manual_set", self.cam.input_params),
                          ("input_manual", {"script_path": ""})])
        self.assertEqual(self.cam.params("sel_change_sym")[-1], dict(symbol="r10", reset_angle="no"))
        self.assertEqual([move["target_layer"] for move in self.cam.params("sel_move_other")],
                         ["42new", "42ref"])
        self.assertEqual([p["target_layer"] for p in self.cam.params("sel_copy_other")[-2:]],
                         ["edit-dwg", "edit-dwg-frame"])
        self.assertEqual(self.cam.params("sel_move_other")[-1], dict(
            rotation=0, x_anchor=0, dy=0, mirror="none", target_layer="42ref",
            dx=0, invert="no", y_anchor=0, size=0,
        ))
        self.assertEqual(self.cam.selection_writes[-1], ("sel_move_other", {"42frm"}))
        self.assertEqual(self.cam.params("delete_layer")[-3:],
                         [{"layer": name} for name in ("42frm", "42new", "42ref")])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg", "edit-dwg-frame"})
        self.assertEqual(self.cam.params("display_layer"), [
            {"number": 1, "name": "edit-dwg", "display": "yes"},
            {"number": 2, "name": "edit-dwg-frame", "display": "yes"},
        ])
        self.assertEqual(self.cam.calls[-6:], [
            ("work_layer", {"name": "edit-dwg"}), ("zoom_home", {}), ("VOF", {}),
            ("delete_layer", {"layer": "42new"}), ("delete_layer", {"layer": "42ref"}), ("VON", {}),
        ])

    def test_merges_and_deletes_all_layers_created_with_dxf_suffixes(self):
        self.cam.import_suffixes = (".frame", ".part")
        self.cam.special_layers.update({"42frm", "42frm.frame", "other.frame"})
        self.cam.output = bounds(4200, 1800)
        result = self.generate("a", add_frame=True)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        imported = self.cam.input_params["layer"]
        self.assertNotEqual(imported, "42frm")
        self.assertEqual(self.cam.symbol_writes[-2:], [("r10", {imported + ".frame"}), ("r10", {imported + ".part"})])
        self.assertEqual(self.cam.selection_writes[-2:],
                         [("sel_move_other", {imported + ".frame"}), ("sel_move_other", {imported + ".part"})])
        for move in self.cam.params("sel_move_other")[-2:]:
            self.assertEqual((move["target_layer"], move["dx"], move["dy"]), (imported[:-3] + "ref", 0, 0))
        self.assertFalse({"42frm", "42frm.frame"}.intersection(p["layer"] for p in self.cam.params("delete_layer")))
        self.assertEqual(self.cam.params("delete_layer")[-4:], [
            {"layer": imported + ".frame"}, {"layer": imported + ".part"},
            {"layer": imported[:-3] + "new"}, {"layer": imported[:-3] + "ref"},
        ])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg", "edit-dwg-frame", "other.frame", "42frm", "42frm.frame"})
        self.assertFalse(Path(self.cam.input_params["path"]).exists())

    def test_skips_frame_when_request_or_saved_preference_disables_it(self):
        save_makedwg_frame_config(MakeDwgFrameConfig(enabled=False))
        saved_result = self.generate("a", add_frame=True)
        self.assertTrue(saved_result.ok, saved_result.message)
        self.assertFalse(saved_result.frame_applied)
        self.cam.special_layers.add("edit-dwg-frame")
        self.cam.contents["edit-dwg-frame"] = ["#L 0 0 100 0 r10 P 0"]
        self.cam.calls.clear()
        with patch("xytd_cam.modules.makedwg.load_makedwg_frame_config") as load:
            result = self.generate("a", add_frame=False, frame_config=MakeDwgFrameConfig())
            load.assert_not_called()
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.frame_applied)
        self.assertEqual(result.frame_scale, 0.0)
        self.assertNotIn({"layer": "edit-dwg-frame"}, self.cam.params("delete_layer"))
        self.assertIn("edit-dwg-frame", self.cam.special_layers)
        self.assertEqual(self.cam.contents["edit-dwg-frame"], [])
        self.assertEqual(self.cam.params("display_layer"), [{"number": 1, "name": "edit-dwg", "display": "yes"}])
        self.assertFalse(self.cam.params("input_manual_reset"))
        self.assertFalse(self.cam.params("input_manual_set"))
        self.assertFalse(any("edit-dwg -d LIMITS" in args for args, _ in self.cam.params("info")))

    def test_explicit_config_wins_and_unsafe_preferred_temp_falls_back(self):
        save_makedwg_frame_config(MakeDwgFrameConfig(enabled=False))
        preferred = self.scratch / "with spaces"
        preferred.mkdir()
        self.cam.output = bounds(12, 8)
        config = MakeDwgFrameConfig(revision="C1")
        with patch("xytd_cam.modules.makedwg._GENESIS_TEMP_ROOT", preferred), patch(
            "xytd_cam.modules.makedwg.tempfile.gettempdir", return_value=str(self.scratch),
        ):
            result = self.generate("a", add_frame=True, frame_config=config)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        self.assertAlmostEqual(result.frame_scale, 8 / (522 * 0.86), places=6)
        self.assertEqual(self.cam.params("sel_change_sym")[-1], {"symbol": "r10", "reset_angle": "no"})
        directory = Path(self.cam.input_params["path"]).parent
        self.assertEqual(directory.parent, self.scratch)
        self.assertFalse(directory.exists())
        self.assertFalse(list(preferred.iterdir()))

    def test_failed_frame_import_cleans_partial_layer_and_temporary_files(self):
        self.cam.import_suffixes = (".frame", ".part")
        self.cam.errors["input_manual", None] = ("12", "invalid DXF")
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertEqual(result.frame_scale, 0.0)
        self.assertRegex(result.message, "input_manual.*12.*invalid DXF")
        self.assertFalse(Path(self.cam.input_params["path"]).parent.exists())
        self.assertEqual(self.cam.params("delete_layer")[-3:],
                         [{"layer": name} for name in ("42frm.frame", "42frm.part", "42new")])
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertFalse(self.cam.affected)

    def test_failed_frame_merge_cleans_every_detected_import_layer(self):
        self.cam.import_suffixes = (".frame", ".part")
        checked_com = self.cam.checked_com

        def fail_frame_move(command, **params):
            if command == "sel_move_other" and self.cam.affected == {"42frm.frame"}:
                raise RuntimeError("图框合层失败")
            return checked_com(command, **params)

        with patch.object(self.cam, "checked_com", side_effect=fail_frame_move), self.assertLogs(
            "xytd_cam.modules.makedwg", "ERROR",
        ):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertIn("图框合层失败", result.message)
        self.assertEqual({entry["layer"] for entry in self.cam.params("delete_layer")},
                         {"42gko", "42", "42new", "42ref", "42frm.frame", "42frm.part"})
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertFalse(self.cam.affected)

    def test_rejects_selected_frame_layer_before_deleting_it(self):
        for name in ("42frm", "42frm.frame", "edit-dwg-frame"):
            with self.subTest(layer=name):
                self.cam.special_layers.add(name)
                result = self.generate(name, add_frame=True)
                self.assertFalse(result.ok)
                self.assertIn("重名", result.message)
                self.assertFalse(self.cam.params("delete_layer"))

    def test_import_without_detectable_layer_reports_error(self):
        self.cam.import_suffixes = ()
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertIn("图框 DXF 导入后未检测到新图层。", result.message)
        self.assertEqual(self.cam.symbol_writes, [("r10", {"42gko"})])
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_default_request_uses_dwg_variant_without_touching_smt_canvas(self):
        self.cam.special_layers.add("edit-smt")
        self.cam.contents["edit-smt"] = ["#L 5 5 15 5 r10 P 0"]
        req = MakeDwgRequest("JobX", "edit", ("a",), False)
        self.assertEqual(req.frame_variant, "dwg")
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertEqual(self.cam.contents["edit-smt"], ["#L 5 5 15 5 r10 P 0"])
