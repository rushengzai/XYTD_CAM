import json
import unittest
from dataclasses import dataclass
from unittest.mock import Mock

from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.core.rpc_codec import (
    RPC_PROTOCOL_VERSION, _DATACLASSES, decode_request, decode_response, decode_value,
    encode_request, encode_response, encode_value,
)
from xytd_cam import contracts as dto


class RpcCodecTests(unittest.TestCase):
    def test_contract_registration_preserves_unqualified_wire_names(self):
        for name, cls in _DATACLASSES.items():
            with self.subTest(name=name):
                self.assertIs(getattr(dto, name), cls)
                self.assertTrue(cls.__module__.startswith("xytd_cam.contracts."))
                self.assertTrue(cls.__dataclass_params__.frozen)
        wire = {"__dc__": "LayerMeta", "fields": {
            "name": "ct", "context": "misc", "layer_type": "document", "side": "none",
        }}
        self.assertEqual(encode_value(dto.LayerMeta("ct")), wire)
        self.assertEqual(decode_value(wire), dto.LayerMeta("ct"))

    def test_line_check_optional_spacing_limit(self):
        for cls, args in ((dto.LineCheckRequest, ("job", "edit")),
                          (dto.LineCheckResult, (True,)),
                          (dto.LineCheckLocateRequest, ("spacing",))):
            with self.subTest(cls=cls):
                record = cls(*args, spacing_limit_mm=.050)
                payload = encode_value(record)
                self.assertEqual(decode_value(payload), record)
                del payload["fields"]["spacing_limit_mm"]
                legacy = decode_value(payload)
                self.assertIsNone(legacy.spacing_limit_mm)
                self.assertEqual(decode_value(encode_value(legacy)), cls(*args))

    def test_lazy_hints_reused_and_checked(self):
        from xytd_cam.core import rpc_codec as codec
        from unittest.mock import patch
        data = encode_value(dto.LayerMeta("gtl"))
        with patch.dict(codec._HINTS_CACHE, clear=True), patch.object(
            codec, "get_type_hints", wraps=codec.get_type_hints
        ) as resolve:
            self.assertEqual(decode_value(data), dto.LayerMeta("gtl"))
            data["fields"]["name"] = 42
            with self.assertRaises(ValueError):
                decode_value(data)
            resolve.assert_called_once_with(dto.LayerMeta)

    @staticmethod
    def _drawing_and_export_samples(job, step, layer, directory):
        pair = dto.FengbianLayerStatus("ct", "ct++", "ct-pnl", target_exists=False)
        dxf = dto.DxfLayerOption("gko", mirror=True)
        gerber = dto.GerberLayerOption("ct", angle=90)
        mismatch = dto.NetlistMismatchGroup("short", ("net-a", "net-b"), ("net-c",))
        report = dto.NetlistCompareReport("orig", step, 1, 0, (mismatch,), "短路", True)
        preview_cell = dto.MakeDwgPreviewCell("gtl", 0.0, 0.0, 100.0, 55.0, True, False, "线路层")

        standard = dto.MakeDwgStandard("ct", "正面开窗", "top")
        material = dto.MakeDwgMaterial("补强", "fr4", "fr4-t", "fr4-b")
        rules = dto.MakeDwgRules((standard,), (material,))
        unit = dto.MakeDwgUnit(("ct",), "正面开窗", "top")
        label = dto.MakeDwgLabel("正面开窗", 1, 2, 23, 2, 4)
        edit = dto.MakeDwgOverride("ct", "新名称")
        return (
            standard, material, rules, unit, label, edit,
            dto.MakeDwgRequest(job, step, ("ct",), rules=rules, overrides=(edit,)),
            dto.MakeDwgResult(True, units=(unit,), labels=(label,)),
            dto.MakeDwgLayoutPreview(True, units=(unit,), labels=(label,)),
            dto.MakeDwgExportRequest(job, step, "pnl-dwg", directory, labels=(label,)),
            layer,
            dto.MakeDwgContext(job, step, (layer,), (step,)),
            dto.MakeDwgFrameConfig(drawer="王工程师"),
            dto.MakeDwgRequest(job, step, ("ct",)),
            dto.MakeDwgResult(True, "pnl-dwg", ("ct",), frame_applied=True, frame_scale=0.234567,
                              output_layers=("pnl-smt-silk", "pnl-smt-paste")),
            preview_cell,
            dto.MakeDwgLayoutPreview(True, (preview_cell,), 100.0, 55.0, 80.0, 40.0, 90, 1, 1, "预览完成",
                                     frame_applied=True, frame_scale=0.4567, frame_outer_width=542.7,
                                     frame_outer_height=383.9,
                                     frame_segments=((0.0, 0.0, 10.0, 5.0), (10.0, 5.0, 0.0, 0.0))),
            dto.MakeDwgExportRequest(job, step, "pnl-dwg", directory), dto.MakeDwgExportResult(True, directory),
            pair, dto.FengbianContext(job, step, "2l", "封边", (pair,)),
            dto.FengbianRequest(job, step, "4l"), dto.FengbianResult(True, "4l", ("ct-pnl",)),
            dto.FengbianRequest(job, step, "vent_pnl", (("gtl", "45"), ("gbl", "135")), True),
            dto.FengbianRequest(job, step, "complex", layer_styles=(("gtl", "mesh"), ("l2", "vent:135"))),
            dto.OutputTgzContext(job, step, directory, "job.tgz"), dto.OutputTgzRequest(job, directory),
            dto.OutputTgzResult(True, file_size_bytes=4321),
            dxf, dto.OutputDxfContext(job, step, (step,), (layer,)),
            dto.OutputDxfRequest(job, step, directory, (dxf,)), dto.OutputDxfResult(True),
            gerber, mismatch, report, dto.OutputGerberContext(job, step, (step,), (layer,)),
            dto.OutputGerberRequest(job, step, directory, (gerber,)),
            dto.OutputGerberResult(True, netlist_report=report),
            dto.NetlistCompareContext(job, step, (step,)),
            dto.NetlistCompareRequest(job, "orig", "edit"),
            dto.NetlistCompareResult(True, "orig", "edit", "通过", report=report),
            dto.OutputDrlContext(job, step, (step,), (layer,)), dto.OutputDrlRequest(job, step, directory, ("drl",)),
            dto.OutputDrlResult(True),
        )

    @staticmethod
    def _drill_samples(job, step, layer):
        slot_layer = dto.SlotLayerInfo("drl", 3, 1)
        slot_tool = dto.SlotTool(3, "slot", 500, 501, 502)
        gap_place = dto.DrillGapPlace("drl", "drl2", "0.875", "2", "1.125", "2", 250.0)
        ruler = "xytd_lr_ab12cd34"
        return (
            slot_layer, slot_tool,
            dto.SlotAddOneContext(job, step, (step,), (slot_layer,), ("drl",)),
            dto.SlotAddOneRequest(job, step, ("drl",)),
            dto.SlotAddOneResult(True, step, ("drl",), 1, ("刀3",)),
            dto.DeleteDupHoleContext(job, step, (step,), ("drl",)),
            dto.DeleteDupHoleRequest(job, step, ("drl",)),
            dto.DeleteDupHoleResult(True, step, ("drl",), "已删除", ("已清理临时层",)),
            dto.DrillClearance(("drl", 3), ("drl", 7), 102.5, "x=1"),
            dto.DrillResizeLayerInfo("drl", 3, 2),
            gap_place,
            dto.DrillResizeContext(job, step, (step,), (dto.DrillResizeLayerInfo("drl", 3, 2),), (("drl", (slot_tool,)),),
                                   analysis=dto.DrillAnalysisResult(True, step), snapshot="snap",
                                   min_gap_place=gap_place, clearance_margin_um=1500,
                                   counts=(("drl", 3, 8),),
                                   diameters=(("drl", ((3, 300),)), ("aux", None), ("empty", ())),
                                   clearances=(dto.DrillClearance(("drl", 3), ("drl", 7), 102.5, "x=1"),)),
            dto.DrillResizePick("drl", 3),
            dto.DrillResizePick("drl", 3, target_um=325),
            dto.DrillResizeRequest(job, step, (dto.DrillResizePick("drl", 3, target_um=325),)),
            dto.DrillResizeResult(True, step, ("drl",), 1, ("drl 刀3",)),
            dto.DrillSpacingFinding("pth2pth", "PTH to PTH", "drl", "1.0000", "2.0000", 250, 1),
            dto.DrillAnalysisContext(job, step, (step,), ("drl",)),
            dto.DrillAnalysisRequest(job, step),
            dto.DrillAnalysisRequest(job, step, layer="drl", layer2="drl2", x="1", y="2",
                                     x1="0.875", y1="2", x2="1.125", y2="2", size_mm="0.25", ruler_layer=ruler),
            dto.DrillAnalysisResult(True, step, message="已定位最小孔距。", ruler_layer=ruler),
            dto.DrillAnalysisResult(True, step, 250, "pth2pth", "PTH to PTH", "drl", "1.0000", "2.0000", 1,
                                    (dto.DrillSpacingFinding("pth2pth", "PTH to PTH", "drl", "1.0000", "2.0000", 250, 1),)),
        )

    def test_all_tool_dataclasses_survive_json_round_trip(self):
        layer = dto.LayerMeta("ct", "board", "solder_mask", "top")
        job, step, directory = "工单", "pnl", "D:/导出"
        selection = dto.CharSelectionInfo(
            work_layer="gto", selected_count=4, selection_token="gto:4:1234abcd", status="ok",
            source_kind="strokes", char_count=4, group_count=1, height=0.8, dot_diameter=0.12,
            spacing=0.1, orientation_label="横排 0°",
        )
        hole = dto.EndholePlacement("r500", 500, 20.5, -1)
        line = dto.AlignFrameLine(0, 3.5, 4, 60, True)
        target = dto.MarkSmtLayerTarget("copper", "gtl", True, "r1000", "r800", True)
        corner = dto.MarkSmtCorner("BR", "4", 13, 7, 14, 9, True)
        spacing_place = dto.LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", index=2,
                                          job=job, step=step, size_mm="0.064", span_mm="0.064")
        width_place = dto.LineCheckPlace("r99.611", "gtl", "9.0160", "16.3340",
                                        job=job, step=step, size_mm="2.530", span_mm="10.0000")
        impedance_place = dto.ImpedancePlace(job, step, "diff", 2.5, 1.2, "此段仅改宽")
        samples = (
            *self._drawing_and_export_samples(job, step, layer, directory),
            dto.ImpedanceContext(job, step, "diff", "selected", 8, 4),
            dto.ImpedanceRequest(job, step, "diff", "selected", 55, 95),
            impedance_place, dto.ImpedanceResult(True, "部分调整", (impedance_place,)),
            hole, dto.EndholeContext(job, step, (step,), (layer,), "drl", (500.0,)),
            dto.EndholeRequest(job, step, "drl"), dto.EndholeResult(True, "drl", (hole,)),
            line, dto.AlignFrameContext(job, step, vertical_lines=(line,)),
            dto.AlignFrameRequest(job, step, pcs_count=None), dto.AlignFrameResult(True),
            corner, target, dto.AddMarkSmtContext(job, step, targets=(target,)),
            dto.AddMarkSmtRequest(job, step), dto.AddMarkSmtResult(True, corners=(corner,)),
            dto.StretchEdgeContext(job, step, layers=(layer,)), dto.StretchEdgeRequest(job, step, "ct"),
            dto.StretchEdgeResult(True, modified_boxes=2),
            dto.GoldAreaContext(job, step, (step,), (layer,), True, active_sides=(("gtl", "ct"),)),
            dto.GoldAreaRequest(job, step),
            dto.GoldAreaResult(True, step, 1234.56, 0.123456, "mm2", "1234.56", ("已清理辅助层",)),
            *self._drill_samples(job, step, layer),
            dto.SmtBom((("位号", "规格"), ("C1", "0201")), (), "Sheet1!A1:B2"),
            dto.OriginContext(job, step, (step,), target="PCS"),
            dto.OriginRequest(job, step, "prepare_origin", outline="gko", stages=("zero_point",)),
            dto.OriginResult(True, segments=((0.0, 0.0, 1.0, 1.0),), completed=("zero_point",)),
            dto.LineCheckContext(job, step, (step,), ("GTL", "GBL"), empty_layers=("GBL",)),
            dto.LineCheckRequest(job, step, ("GTL",)),
            spacing_place,
            dto.LineFinding("spacing", "c2c", spacing_place, "自主几何"),
            dto.LineCheckResult(True, step, ("GTL", "GBL", "L2"), "0.064", 99, "2.530", 81,
                                findings=(dto.LineFinding("review", "c2c", spacing_place, "DFM", "临界", 2),),
                                states=("待复核",),
                                spacing_place=spacing_place, width_place=width_place,
                                empty_layers=("GBL",), no_trace_layers=("L2",), spacing_threshold_mm="0.508",
                                notes=("默认 0.254 mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测",),
                                warning_banner="空层无图元（GBL），结果仅基于非空线路层", warning_level="warn"),
            dto.LineCheckLocateRequest("spacing", spacing_place, job=job, step=step),
            dto.LineCheckLocateResult(True, "已在 Genesis 图形窗口显示最小线距位置"),
            dto.CopperContext(job, step, (step,), (layer,), "gtl", ("gtl", "gbl")),
            dto.CopperRequest(job, step, "mesh_to_copper", "whole", "gtl", ("gtl",), hole_threshold="500"),
            dto.CopperResult(True, "完成", action="mesh_to_copper", mode="whole", work_layer="gtl",
                             selected_count=12, cleanup_notes=("已清理临时层",)),
            selection,
            dto.CharEditContext(job, step, (layer,), (step,), "gto", 4, selection=selection),
            dto.CharEditRequest(job, step, "gto", 0.8, 0.12, 0.1, "X", 4),
            dto.CharEditResult(True, "gto", 4, "r120", "字符编辑完成", ("已清理临时层",)),
        )
        self.assertEqual({type(value) for value in samples}, set(_DATACLASSES.values()))
        for value in samples:
            with self.subTest(contract=type(value).__name__):
                wire = json.loads(encode_response(True, value))
                self.assertEqual(wire["result"]["__dc__"], type(value).__name__)
                self.assertEqual(decode_response(json.dumps(wire)), (True, value, "", ""))

    def test_makedwg_frame_config_survives_request_and_accepts_legacy_defaults(self):
        config = dto.MakeDwgFrameConfig(False, "绘图员", "审核员", "品质员", "批准人", "B2", "变更说明")
        for value in (config, None):
            request = dto.MakeDwgRequest("2s43600a0", "edit", ("ct",), True, value)
            wire = encode_request("makedwg", "run", (request,))
            self.assertEqual(decode_request(wire), ("makedwg", "run", (request,), {}))
            export = dto.MakeDwgExportRequest("2s43600a0", "edit", "edit-dwg", "D:/out",
                                              add_frame=True, frame_config=value)
            wire = encode_request("makedwg", "export_dwg", (export,))
            self.assertEqual(decode_request(wire), ("makedwg", "export_dwg", (export,), {}))
        data = encode_value(dto.MakeDwgRequest("job", "edit", ("ct",)))
        del data["fields"]["add_frame"], data["fields"]["frame_config"]
        self.assertEqual(decode_value(data), dto.MakeDwgRequest("job", "edit", ("ct",), True, None))
        old_export = dto.MakeDwgExportRequest("job", "edit", "edit-dwg", "D:/out")
        data = encode_value(old_export)
        del data["fields"]["add_frame"], data["fields"]["frame_config"]
        self.assertEqual(decode_value(data), old_export)
        self.assertEqual(decode_value({"__dc__": "MakeDwgResult", "fields": {"ok": True}}),
                         dto.MakeDwgResult(True))
        tuned = dto.MakeDwgRequest("job", "edit", ("ct",), False, None, 8.0, 15.0, 4, 90, False, "y_mirror")
        wire = encode_request("makedwg", "run", (tuned,))
        self.assertEqual(decode_request(wire), ("makedwg", "run", (tuned,), {}))
        wire = encode_request("makedwg", "preview_layout", (tuned,))
        self.assertEqual(decode_request(wire), ("makedwg", "preview_layout", (tuned,), {}))
        legacy_wire = encode_value(tuned)
        del legacy_wire["fields"]["col_gap_mm"]
        del legacy_wire["fields"]["row_gap_mm"]
        del legacy_wire["fields"]["max_cols"]
        del legacy_wire["fields"]["rotation_deg"]
        del legacy_wire["fields"]["clip_outside"]
        del legacy_wire["fields"]["mirror_mode"]
        del legacy_wire["fields"]["frame_variant"]
        self.assertEqual(decode_value(legacy_wire),
                         dto.MakeDwgRequest("job", "edit", ("ct",), False, None))
        smt_req = dto.MakeDwgRequest("2s43600a0", "edit", ("gw-gtp", "gw-gto"), frame_variant="smt")
        self.assertEqual(
            decode_request(encode_request("makedwg_smt", "run", (smt_req,))),
            ("makedwg_smt", "run", (smt_req,), {}),
        )
        smt_export = dto.MakeDwgExportRequest(
            "2s43600a0", "edit", "edit-smt-silk", "D:/out", add_frame=True, frame_variant="smt",
            output_layers=("edit-smt-silk", "edit-smt-paste"),
        )
        self.assertEqual(
            decode_request(encode_request("makedwg_smt", "export_dwg", (smt_export,))),
            ("makedwg_smt", "export_dwg", (smt_export,), {}),
        )
        legacy_export = encode_value(smt_export)
        del legacy_export["fields"]["frame_variant"]
        del legacy_export["fields"]["output_layers"]
        self.assertEqual(decode_value(legacy_export).frame_variant, "dwg")
        self.assertEqual(decode_value(legacy_export).output_layers, ())

    def test_request_envelope_and_nested_containers_preserve_exact_types(self):
        values = (None, True, False, 1, 0, 2.5, ["文字", (False, 0)], {"k": (1, True)})
        wire = encode_request("align_frame", "run", (values,), {"request": dto.AlignFrameRequest("工单", "pnl")})
        data = json.loads(wire)
        self.assertEqual(data["version"], RPC_PROTOCOL_VERSION)
        self.assertIsInstance(data["args"], list)
        self.assertIn("__tuple__", data["args"][0])
        tool, action, args, kwargs = decode_request(wire)
        self.assertEqual((tool, action, args), ("align_frame", "run", (values,)))
        self.assertEqual(kwargs, {"request": dto.AlignFrameRequest("工单", "pnl")})
        self.assertEqual(tuple(map(type, args[0])), tuple(map(type, values)))
        self.assertEqual(tuple(map(type, args[0][-2][1])), (bool, int))
        self.assertEqual(tuple(map(type, args[0][-1]["k"])), (int, bool))
        self.assertEqual(decode_response(encode_response(True)), (True, None, "", ""))
        self.assertEqual(
            decode_response(encode_response(False, error_type="ValueError", message="工单不存在")),
            (False, None, "ValueError", "工单不存在"),
        )

    def test_dictionary_keys_round_trip_without_colliding_with_type_tags(self):
        value = {"__dc__": "普通键", "__tuple__": [1], "__dict__": {}, 42: {(None, True): ["原值"]}}
        self.assertEqual(decode_value(json.loads(json.dumps(encode_value(value)))), value)

    def test_only_registered_class_identities_are_accepted(self):
        @dataclass(frozen=True)
        class LayerMeta:
            name: str

        for value in (LayerMeta("ct"), dto.DockToolItem("test", "工具", "分组"), object()):
            with self.subTest(value=value), self.assertRaises(ValueError):
                encode_value(value)
        for name in ("DockToolItem", "os.system", ["LayerMeta"]):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "未知"):
                decode_value({"__dc__": name, "fields": {}})

    def test_missing_default_fields_are_accepted_but_missing_required_fields_fail(self):
        self.assertEqual(
            decode_value({"__dc__": "MakeDwgContext", "fields": {"job": "job", "step": "pnl"}}),
            dto.MakeDwgContext("job", "pnl"),
        )
        self.assertEqual(
            decode_value({"__dc__": "LayerMeta", "fields": {"name": "ct"}}), dto.LayerMeta("ct"),
        )
        self.assertEqual(
            decode_value({"__dc__": "LineCheckContext", "fields": {"job": "job", "step": "edit"}}),
            dto.LineCheckContext("job", "edit"),
        )
        self.assertEqual(
            decode_value({"__dc__": "LineCheckResult", "fields": {"ok": True}}),
            dto.LineCheckResult(True),
        )
        with self.assertRaisesRegex(ValueError, "必填.*step"):
            decode_value({"__dc__": "MakeDwgContext", "fields": {"job": "job"}})

    def test_line_check_locate_decodes_legacy_request_and_place(self):
        legacy_place = {"__dc__": "LineCheckPlace", "fields": {
            "category": "Circuit to circuit", "layer": "gtl", "x": "7.5498", "y": "16.3389", "index": 3,
        }}
        legacy_request = {"__dc__": "LineCheckLocateRequest", "fields": {
            "kind": "spacing", "place": legacy_place, "index": 3,
        }}
        decoded = decode_value(legacy_request)
        self.assertEqual(decoded, dto.LineCheckLocateRequest(
            "spacing", dto.LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", 3), 3,
        ))
        self.assertEqual((decoded.job, decoded.step), ("", ""))
        place = decoded.place
        self.assertEqual((place.job, place.step, place.size_mm, place.span_mm), ("", "", "", ""))

    def test_legacy_and_nested_tool_fields(self):
        value = dto.LineCheckResult(True, "edit")
        data = encode_value(value)
        data["fields"]["report_path"] = "old"
        self.assertEqual(decode_value(data), value)
        context = dto.EndholeContext("job", "pnl", tools_by_layer=(("f01", (120.0, 300.0)),))
        self.assertEqual(decode_value(encode_value(context)), context)
        for pair in (("f01",), ("f01", (True,)), (1, (300,))):
            data = encode_value(context)
            data["fields"]["tools_by_layer"] = encode_value((pair,))
            with self.assertRaises(ValueError):
                decode_value(data)

    def test_line_check_proxy_forwards_close_results(self):
        bridge = Mock()
        proxy = create_rpc_service("line_check", bridge)
        self.assertIs(proxy.close_results("JobX", "edit"), bridge._call.return_value)
        bridge._call.assert_called_once_with("line_check", "close_results", ("JobX", "edit"), {}, owner=proxy)

    def test_rejects_damaged_fields_and_tagged_values(self):
        for value in (
            {"__dc__": "LayerMeta", "fields": []},
            {"__dc__": "LayerMeta", "fields": {"name": "ct", "other": False}},
            {"__dc__": "LayerMeta", "fields": {"name": 1}},
            {"__dc__": "MakeDwgResult", "fields": {"ok": 1}},
            {"__dc__": "AlignFrameRequest", "fields": {"job": "job", "step": "pnl", "pcs_count": True}},
            {"__dc__": "MakeDwgContext", "fields": {"job": "job", "step": "pnl", "layers": {"__tuple__": ["ct"]}}},
            {"__tuple__": "wrong"}, {"__tuple__": [1], "extra": False}, {"__dict__": [[[], 1]]},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_value(value)

    def test_rejects_damaged_json_and_invalid_envelopes(self):
        with self.assertRaisesRegex(ValueError, "关键字参数名"):
            encode_request("makedwg", "run", kwargs={1: "损坏的关键字"})
        for decode in (decode_request, decode_response):
            for value in ("{", "[]", "null", '{"version":true}', '{"version":2}', '{"version":1,"x":NaN}'):
                with self.subTest(decode=decode.__name__, value=value), self.assertRaises(ValueError):
                    decode(value)
        for value in (
            {"version": 1, "tool_id": "makedwg", "action": "run", "args": {}, "kwargs": {}},
            {"version": 1, "tool_id": "makedwg", "action": [], "args": [], "kwargs": {}},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_request(json.dumps(value))
        for value in (
            {"version": 1, "ok": 1, "result": None}, {"version": 1, "ok": True},
            {"version": 1, "ok": False, "error_type": "ValueError", "message": []},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_response(json.dumps(value))
