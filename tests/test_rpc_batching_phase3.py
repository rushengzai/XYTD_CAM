"""Phase 3 高频连续 RPC 往返合并（线检与钻孔工具链）专项单测。"""

from __future__ import annotations

import json
import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.core.rpc_codec import (
    decode_request,
    decode_response,
    decode_value,
    encode_request,
    encode_response,
    encode_value,
)
from xytd_cam.modules.line_check import LineCheckService
from xytd_cam.ui.contracts import (
    DrillAnalysisResult,
    DrillResizeContext,
    DrillResizeLayerInfo,
    EndholeContext,
    LayerMeta,
    SlotAddOneContext,
    SlotLayerInfo,
    SlotTool,
)


class _StubLineCheckClient:
    """最小线检客户端替身：记录 resolve_step_context 调用次数与空层探测目标 Step。"""

    def __init__(self, steps=("orig", "edit", "set", "pnl"), empty_by_step=None):
        self.steps = tuple(steps)
        self.empty_by_step = dict(empty_by_step or {})
        self.resolve_calls = []
        self.hist_calls = []

    def resolve_context(self, job, step):
        return job or "JobX", step or "edit"

    def resolve_step_context(self, job, active_step, *, preferred="", strict=True):
        self.resolve_calls.append((job, active_step, preferred, strict))
        names = {name.casefold(): name for name in self.steps}
        return names.get(preferred.casefold(), names.get(active_step.casefold(), active_step)), self.steps

    def list_layers(self, job):
        return (
            LayerMeta("GTL", "board", "signal", "top"),
            LayerMeta("GBL", "board", "signal", "bottom"),
        )

    def do_info(self, args, units="inch"):
        self.hist_calls.append(args)
        parts = args.split()
        entity = parts[3] if len(parts) > 3 else ""
        _, step, layer = entity.split("/")
        empty = self.empty_by_step.get(step, ())
        total = "0" if layer in empty else "2"
        return {"gFEAT_HISTtotal": total, "gFEAT_HISTline": total, "gFEAT_HISTarc": "0"}


class LineCheckPreferredStepTests(unittest.TestCase):
    def test_valid_preferred_step_loads_directly_in_single_call(self):
        client = _StubLineCheckClient(
            steps=("ORIG", "EDIT", "SET", "PNL"),
            empty_by_step={"SET": ("GBL",)},
        )
        service = LineCheckService(client, job="JobX", step="EDIT")

        ctx = service.load_context(preferred_step="set")

        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual((ctx.job, ctx.step), ("JobX", "SET"))
        self.assertEqual(ctx.empty_layers, ("GBL",))
        self.assertEqual(len(client.resolve_calls), 1)
        self.assertTrue(all("/SET/" in call for call in client.hist_calls))

    def test_invalid_preferred_step_silently_falls_back_to_role_default(self):
        for origin, expected_step in ((False, "edit"), (True, "orig")):
            for bad in ("deleted_step", "", "   ", "bad/step", 123):
                with self.subTest(origin=origin, preferred_step=bad):
                    client = _StubLineCheckClient(steps=("orig", "edit", "pnl"))
                    service = LineCheckService(client, job="JobX", step="pnl", origin=origin)
                    ctx = service.load_context(preferred_step=bad)
                    self.assertTrue(ctx.ready, ctx.error_message)
                    self.assertEqual(ctx.step, expected_step)
                    self.assertEqual(len(client.resolve_calls), 1)

    def test_explicit_step_takes_precedence_over_preferred_step(self):
        client = _StubLineCheckClient(steps=("orig", "edit", "set", "pnl"))
        service = LineCheckService(client, job="JobX", step="edit")

        ctx = service.load_context("pnl", preferred_step="set")
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.step, "pnl")

        missing = service.load_context("missing_step", preferred_step="set")
        self.assertFalse(missing.ready)
        self.assertIn("不存在 Step missing_step", missing.error_message)

    def test_rpc_proxy_forwards_preferred_step_in_one_round_trip(self):
        client = _StubLineCheckClient(steps=("orig", "edit", "set"))

        def dispatch(tool_id, action, args, kwargs):
            wire = encode_request(tool_id, action, args, kwargs)
            _, method, dec_args, dec_kwargs = decode_request(wire)
            result = getattr(LineCheckService(client, job="JobX", step="edit"), method)(*dec_args, **dec_kwargs)
            ok, payload, _, err = decode_response(encode_response(True, result))
            self.assertTrue(ok, err)
            return payload

        bridge = Mock()
        bridge.call.side_effect = dispatch
        proxy = create_rpc_service("line_check", bridge)

        ctx = proxy.load_context(preferred_step="SET")
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.step, "set")
        bridge.call.assert_called_once_with("line_check", "load_context", (), {"preferred_step": "SET"})


class EndholeContextRpcCompatTests(unittest.TestCase):
    def test_endhole_context_round_trip_and_legacy_payload_without_tools_by_layer(self):
        layers = (
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("pth", "board", "drill", "none"),
        )
        ctx = EndholeContext(
            "2S42823A0",
            "pnl",
            ("edit", "pnl"),
            layers,
            tools_by_layer=(("f01", (200.0, 300.0)), ("pth", (500.0,))),
        )
        wire = encode_response(True, ctx)
        self.assertEqual(decode_response(wire), (True, ctx, "", ""))

        legacy_raw = encode_value(ctx)
        del legacy_raw["fields"]["tools_by_layer"]
        decoded = decode_value(json.loads(json.dumps(legacy_raw)))
        self.assertEqual(decoded, replace(ctx, tools_by_layer=()))
        self.assertEqual(decoded.tools_by_layer, ())


class DrillWindowsZeroRedundantLoadToolsTests(unittest.TestCase):
    def setUp(self):
        from xytd_cam.ui.window_utils import ensure_qt_app

        self._app = ensure_qt_app()
        self._tracked = []

    def tearDown(self):
        for win in reversed(self._tracked):
            win.close()
            win.deleteLater()
        self._app.processEvents()

    def _track(self, window):
        self._tracked.append(window)
        return window

    def test_endhole_window_uses_prefetched_tools_and_only_loads_uncached_targets(self):
        from xytd_cam.ui.endhole_window import EndholeWindow

        ctx = EndholeContext(
            job="JobX",
            step="pnl",
            steps=("edit", "pnl"),
            layers=(
                LayerMeta("f01", "board", "drill", "none"),
                LayerMeta("pth", "board", "drill", "none"),
                LayerMeta("npth", "board", "drill", "none"),
                LayerMeta("gtl", "board", "signal", "top"),
            ),
            tools_by_layer=(
                ("f01", (250.0, 400.0)),
                ("pth", (300.0, 500.0)),
            ),
        )
        service = Mock()
        service.load_context.return_value = ctx
        service.load_tools.side_effect = lambda job, step, layer: (600.0, 800.0)

        dlg = self._track(EndholeWindow(service))
        service.load_context.assert_called_once_with()
        service.load_tools.assert_not_called()

        # 点选预读层：直接命中缓存，0 次 load_tools
        dlg._on_select_layer("f01")
        self.assertEqual(dlg._tool_sizes, (250.0, 400.0))
        dlg._on_select_layer("pth")
        self.assertEqual(dlg._tool_sizes, (300.0, 500.0))
        service.load_tools.assert_not_called()

        # 点选未预读层（例如首次预读失败未进入 tools_by_layer）：正常触发 load_tools
        dlg._on_select_layer("npth")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._tool_sizes, (600.0, 800.0))
        service.load_tools.assert_called_once_with("JobX", "pnl", "npth")

        # 切换到未缓存 Step：正常触发 load_tools
        service.load_tools.reset_mock()
        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        service.load_tools.assert_called_once_with("JobX", "edit", "npth")

    def test_slot_add_one_window_zero_load_tools_on_open_and_retries_uncached_layer(self):
        from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow

        f01_tools = (
            SlotTool(1, "hole", 300, 300, 0),
            SlotTool(2, "slot", 500, 500, 502),
        )
        pth_tools = (SlotTool(1, "hole", 400, 400, 0),)
        ctx = SlotAddOneContext(
            job="JobX",
            step="edit",
            steps=("orig", "edit"),
            layers=(
                SlotLayerInfo("f01", 2, 1),
                SlotLayerInfo("pth", 1, 0),
                SlotLayerInfo("npth", 0, 0),
            ),
            default_layers=("f01",),
            tools_by_layer=(("f01", f01_tools), ("pth", pth_tools)),
        )
        service = Mock()
        service.load_context.return_value = ctx
        service.load_tools.return_value = (SlotTool(1, "slot", 600, 600, 602),)

        dlg = self._track(SlotAddOneWindow(service))
        service.load_context.assert_called_once_with()
        service.load_tools.assert_not_called()
        self.assertEqual(dlg._preview_layer, "f01")

        # 切换到已预读的其他钻孔层：仍为 0 次 load_tools
        dlg._on_preview_layer("pth")
        service.load_tools.assert_not_called()

        # 点击未在 tools_by_layer 中的读取失败层：按需触发 load_tools
        dlg._on_preview_layer("npth")
        self.assertTrue(dlg.wait_for_idle())
        service.load_tools.assert_called_once_with("JobX", "edit", "npth")

    def test_drill_resize_window_zero_load_tools_on_open_and_layer_switch(self):
        from xytd_cam.ui.drill_resize_window import DrillResizeWindow

        f01_tools = (
            SlotTool(1, "hole", 200, 210),
            SlotTool(2, "hole", 300, 300),
        )
        pth_tools = (SlotTool(1, "hole", 400, 415),)
        ctx = DrillResizeContext(
            job="JobX",
            step="edit",
            steps=("orig", "edit"),
            layers=(
                DrillResizeLayerInfo("f01", 2, 2),
                DrillResizeLayerInfo("pth", 1, 1),
            ),
            tools_by_layer=(("f01", f01_tools), ("pth", pth_tools)),
            analysis=DrillAnalysisResult(True, "edit", min_distance_um=250, finding_count=0),
            counts=(("f01", 1, 10), ("f01", 2, 8), ("pth", 1, 4)),
            snapshot="snap-phase3",
            diameters=(
                ("f01", ((1, 210.0), (2, 300.0))),
                ("pth", ((1, 415.0),)),
            ),
        )
        service = Mock()
        service.load_context.return_value = ctx

        dlg = self._track(DrillResizeWindow(service))
        service.load_context.assert_called_once_with()
        service.load_tools.assert_not_called()
        self.assertEqual(dlg._preview_layer, "f01")

        dlg._on_preview_layer("pth")
        self.assertEqual(dlg._preview_layer, "pth")
        service.load_tools.assert_not_called()


if __name__ == "__main__":
    unittest.main()
