"""离线预览夹具（零 Genesis 连接，供 --preview 与 UI 冒烟复用）。"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, Tuple

from xytd_cam.modules.dock import GROUP_ORDER, TOOLS
from xytd_cam.modules.endhole import calculate_placements
from xytd_cam.modules.gold_area import format_area_pair
from xytd_cam.modules.output_dxf import build_dxf_output_suffix, is_scale_active
from xytd_cam.modules.output_gerber import build_gerber_output_suffix
from xytd_cam.modules.slot_add_one import plan_increment
from . import contracts as C
from .add_mark_smt_window import compute_mark_smt_corners
from .output_drl_window import format_drill_filename
from .tokens import APP_VERSION

_STEPS = ("orig", "edit", "set", "pnl")
_BOARD_LAYERS = tuple(C.LayerMeta(*x) for x in (
    ("gtl", "board", "signal", "top"), ("gbl", "board", "signal", "bottom"),
    ("ct", "board", "solder_mask", "top"), ("cb", "board", "solder_mask", "bottom"),
    ("gts", "board", "solder_mask", "top"), ("gbs", "board", "solder_mask", "bottom"),
    ("ym-1", "board", "solder_mask", "top"), ("ym-2", "board", "solder_mask", "bottom"),
    ("gto", "board", "silk_screen", "top"), ("gbo", "board", "silk_screen", "bottom"),
    ("f01", "board", "drill", "none"), ("pth", "board", "drill", "none"),
    ("gko", "board", "rout", "none"), ("fr4-b", "misc", "document", "none"), ("mk", "misc", "signal", "none"),
))
_ENDHOLE_TOOLS = {"f01": (200.0, 500.0, 1000.0), "pth": (300.0, 500.0, 1000.0)}
_LINE_LAYERS = ("GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11")
_MARK_TARGETS = (
    C.MarkSmtLayerTarget("drill", "f01", True, "r2000"),
    C.MarkSmtLayerTarget("copper", "t", True, "donut_r3200x2900", "donut_r2000x1000", True),
    C.MarkSmtLayerTarget("copper", "b", True, "donut_r3200x2900", "donut_r2000x1000", True),
    C.MarkSmtLayerTarget("solder_mask", "ct", True, "r2500", "r1500"),
    C.MarkSmtLayerTarget("emi", "ym-2", False, "r2500", "r2500"),
    C.MarkSmtLayerTarget("outline", "gko", True, "r2000", "r1000"),
)
_SLOT_TOOLS = {
    "f01": (C.SlotTool(1, "hole", 200, 200), C.SlotTool(2, "hole", 0, 2000), C.SlotTool(3, "slot", 500, 500)),
    "1.txt": (C.SlotTool(1, "hole", 0, 200),),
}
_svc = lambda **m: type("_PreviewService", (), {k: staticmethod(v) for k, v in m.items()})


_PreviewMockService = _svc(
    load_context=lambda: C.MakeDwgContext("2s43484a0", "edit", _BOARD_LAYERS, _STEPS),
    run=lambda req: C.MakeDwgResult(True, f"{req.step}-dwg", req.selected_layers, "预览生成完成"),
    export_dwg=lambda req: (lambda out: C.MakeDwgExportResult(True, out, f"{out}/{req.step}-dwg.dxf", (f"{out}/{req.step}-dwg.dxf",), "预览导出完成"))(
        f"{req.output_dir.rstrip('/')}/A0/DWG" if req.auto_sort else req.output_dir.rstrip("/")
    ),
)
_PreviewOutputTgzService = _svc(
    load_context=lambda: C.OutputTgzContext("2s43484a0", "pnl", "D:/job/2S43484A0/2S43484A0_CAM/", "2s43484a0.tgz"),
    run=lambda req: C.OutputTgzResult(True, req.output_dir, f"{req.output_dir.rstrip('/')}/{req.job}.tgz", 2_458_624, "预览导出完成"),
)
_PreviewOutputDxfService = _svc(
    load_context=lambda: C.OutputDxfContext("1s43463a0", "pnl", _STEPS, _BOARD_LAYERS, "D:/job/1S43463A0/1S43463A0_DXF/", "1S43463A0-"),
    run=lambda req: C.OutputDxfResult(True, req.output_dir, tuple(f"{req.prefix}{o.name}{'-' if is_scale_active(req.x_scale, req.y_scale) else ''}{build_dxf_output_suffix(req.x_scale, req.y_scale)}" for o in req.layers), "预览导出完成"),
)
_PreviewOutputGerberService = _svc(
    load_context=lambda: C.OutputGerberContext("4s43456a0", "pnl", _STEPS, _BOARD_LAYERS, "D:/job/4S43456A0/4S43456A0/", "4S43456A0-"),
    run=lambda req: C.OutputGerberResult(
        True, req.output_dir, tuple(f"{req.prefix}{o.name}{build_gerber_output_suffix(o.x_scale, o.y_scale, req.suffix)}" for o in req.layers),
        "预览导出完成", netlist_report=C.NetlistCompareReport(req.netlist_ref_step, req.netlist_cur_step, 0, 0) if req.netlist_check else None,
    ),
)
_PreviewOutputDrlService = _svc(
    load_context=lambda: C.OutputDrlContext("2s43484a0", "pnl", _STEPS, _BOARD_LAYERS, "D:/job/2S43484A0/2S43484A0_DRILL/"),
    run=lambda req: C.OutputDrlResult(True, req.output_dir, tuple(format_drill_filename(req.job, n, req.x_scale, req.y_scale) for n in req.layers), "预览导出完成"),
)
_PreviewEndholeService = _svc(
    load_context=lambda: C.EndholeContext("2S42823A0", "pnl", _STEPS, tuple(l for l in _BOARD_LAYERS if l.name in ("gtl", "gbl", "f01", "pth")), tools_by_layer=tuple(_ENDHOLE_TOOLS.items())),
    load_tools=lambda _j, _s, layer: _ENDHOLE_TOOLS.get(layer, (300.0, 500.0)),
    apply=lambda req: (lambda pl: C.EndholeResult(True, req.drill_layer, pl, f"预览已写入 {len(pl)} 颗尾孔"))(calculate_placements(_ENDHOLE_TOOLS.get(req.drill_layer, (300.0, 500.0)), req.start_x, req.start_y, req.gap_mm, req.direction)),
)
_PreviewGoldAreaService = _svc(
    load_context=lambda step=None: C.GoldAreaContext("2S43484A0", step or "pnl", _STEPS, _BOARD_LAYERS, True),
    compute=lambda req: C.GoldAreaResult(True, req.step, 12845.62, 1.284562, "mm2", "12845.62 35.1", (), f"{req.step} 裸露铜面积 {format_area_pair(12845.62)[1]} dm²（{format_area_pair(12845.62)[0]} mm²）"),
)
_PreviewNetlistCompareService = _svc(
    load_context=lambda step=None: C.NetlistCompareContext("2P43217A0", step or "edit", _STEPS),
    run=lambda req: C.NetlistCompareResult(True, req.job, message="已打开 Genesis 网络对比窗口（orig ↔ edit）。"),
)
_slot_tools = lambda _j, _s, layer: plan_increment(_SLOT_TOOLS.get(layer, (C.SlotTool(1, "hole", 300, 300), C.SlotTool(2, "hole", 0, 1000))))[0]
_PreviewSlotAddOneService = _svc(
    load_context=lambda step=None: (lambda ls, t: C.SlotAddOneContext("2P43217A0", t, ("edit", "set", "pnl"), ls, ("f01",), tools_by_layer=tuple((i.name, _slot_tools("2P43217A0", t, i.name)) for i in ls)))(
        (C.SlotLayerInfo("f01", 3, 1), C.SlotLayerInfo("1.txt", 1, 0), C.SlotLayerInfo("pth", 2, 0)), (step or "edit").strip() or "edit"
    ),
    load_tools=_slot_tools,
    apply=lambda req: C.SlotAddOneResult(True, req.step, tuple(req.layers), len(req.layers), tuple(f"{n} 刀3：500 → 501 µm" for n in req.layers), message=f"{req.step}：{len(req.layers)} 层已 +1 µm"),
)
_PreviewDeleteDupHoleService = _svc(
    load_context=lambda step=None: C.DeleteDupHoleContext("2P43217A0", (step or "edit").strip() or "edit", _STEPS, ("1.txt", "f01")),
    run=lambda req: C.DeleteDupHoleResult(True, req.step, tuple(req.layers), message=f"{req.step}：{'、'.join(req.layers)} 已执行删除重孔（Duplicate）"),
)
_PreviewLineCheckService = _svc(
    load_context=lambda step=None: C.LineCheckContext("2P43217A0", (step or "edit").strip() or "edit", _STEPS, _LINE_LAYERS),
    locate=lambda req: C.LineCheckLocateResult(True, f"已在 {req.step} / {req.place.layer} 高亮定位"),
    close_results=lambda _j="", _s="": None,
    run=lambda req: C.LineCheckResult(
        True, req.step, tuple(req.layers), "0.045", 99, "0.070", 81, notes=("预览结果",), message=f"{req.step}：已检查 {'、'.join(req.layers)}",
        spacing_place=C.LineCheckPlace("Circuit to circuit", "gtl", "7.5498", "16.3389", 1, req.job, req.step, "0.045", "0.045"),
        width_place=C.LineCheckPlace("r2.754", "gtl", "6.3129", "16.8303", 1, req.job, req.step, "0.070", "1.200"),
    ),
)
_PreviewInstallerService = _svc(
    load_context=lambda: C.InstallerContext("鑫盈通达 CAM", APP_VERSION, "D:/XYTD_CAM", "C:/genesis", ("C:/genesis",), "F10", "", False),
    inspect_genesis_dir=lambda path: (True, "已识别 Genesis 目录（预览）") if path.strip() else (False, "请指定 Genesis 根目录。"),
    install=lambda req, on_progress=None: (on_progress(100, "预览安装完成") if on_progress else None) or C.InstallResult(True, req.install_dir, req.genesis_dir, message="预览安装成功"),
    uninstall=lambda req, on_progress=None: (on_progress(100, "预览卸载完成") if on_progress else None) or C.InstallResult(True, req.install_dir, req.genesis_dir, message="预览卸载成功"),
)


def _PreviewFengbianService(mode: str = "2l", simulate_missing: bool = True):
    def load_context() -> C.FengbianContext:
        raw = [("t", "t++", "gtl"), ("b", "b++", "gbl")] if mode == "2l" else [("t", "t++", "gtl"), ("2", "2++", "l2"), ("3", "3++", "l3"), ("b", "b++", "gbl")]
        pairs = tuple(C.FengbianLayerStatus(s, t, d, True, not (simulate_missing and i == 0)) for i, (s, t, d) in enumerate(raw))
        return C.FengbianContext("2s43484a0", "pnl", mode, "2 层封边" if mode == "2l" else "4 层封边", pairs)
    run = lambda req: C.FengbianResult(True, req.mode, ("gtl", "gbl"), f"预览执行成功：{req.mode}")
    return SimpleNamespace(load_context=load_context, run=run, run_if_ready=lambda: (lambda c: (c, None) if c.missing_layers else (c, run(C.FengbianRequest(c.job, c.step, c.mode))))(load_context()))


def _PreviewAlignFrameService(mode: str = "grow"):
    def load_context(step: Optional[str] = None) -> C.AlignFrameContext:
        m = "missing" if step == "edit" else ("grow" if step == "pnl" else mode)
        if m == "missing":
            return C.AlignFrameContext("2S43484A0", step or "edit", "mk", False, 120.0, 80.0, 0.0, 80.0, board_layer_count=8, ready=False, error_message="当前 Step 缺少 mk 图层。", steps=_STEPS)
        ph, dy, aligned = {"aligned": (350.0, 0.0, True), "shrink": (280.0, -70.0, False)}.get(m, (645.0, 295.0, False))
        return C.AlignFrameContext(
            "2S43484A0", step or "pnl", "mk", True, 250.0, ph, 0.0, ph, 350.0, 350.0, dy, 10,
            (C.AlignFrameLine(5, 0.0, 0.0, 350.0, False), C.AlignFrameLine(7, 250.0, 0.0, 350.0, True)),
            True, aligned, detected_pcs=10, spec_text_layers=("t", "b", "gto", "gbo"), break_text_layers=("ct", "cb", "ym-1", "ym-2", "f01"),
            current_spec_sample="250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW", steps=_STEPS,
        )
    return SimpleNamespace(load_context=load_context, run=lambda req: C.AlignFrameResult(True, 295.0, 2, f"预览执行成功：{req.job}/{req.step}"))


def _PreviewAddMarkSmtService(mode: str = "set"):
    def load_context(step: Optional[str] = None) -> C.AddMarkSmtContext:
        m = "set" if step == "set" else ("non-set" if step and step != "set" else mode)
        if m == "missing":
            return C.AddMarkSmtContext("2S43484A0", step or "set", targets=tuple(C.MarkSmtLayerTarget(t.role, t.layer_name, False, t.smt_symbol, t.mark_symbol) for t in _MARK_TARGETS), ready=False, error_message="当前 Step 未定义有效板框。", steps=_STEPS)
        return C.AddMarkSmtContext("2S43484A0", step or ("pnl" if m == "non-set" else "set"), 0.0, 0.0, 240.0, 635.0, _MARK_TARGETS, True, f"当前 Step 为 {step or 'pnl'}（非 set），请确认。" if m == "non-set" else "", steps=_STEPS)
    def run(req: C.AddMarkSmtRequest) -> C.AddMarkSmtResult:
        ctx = load_context()
        corners, err = compute_mark_smt_corners(ctx.profile_xmin, ctx.profile_ymin, ctx.profile_xmax, ctx.profile_ymax, edge_side=req.edge_side, edge_x_mm=req.edge_x_mm, edge_y_mm=req.edge_y_mm)
        return C.AddMarkSmtResult(False, message=err) if err else C.AddMarkSmtResult(True, ctx.matched_layers, ctx.missing_layers, corners, 64, "预览完成")
    return SimpleNamespace(load_context=load_context, run=run)


def _PreviewStretchEdgeService(scenario: str = "ready"):
    return SimpleNamespace(
        load_context=lambda step=None: (lambda t, empty: C.StretchEdgeContext("1s43529a0", t, "ct", 0 if empty else 40, 0 if empty else 10, _BOARD_LAYERS, _STEPS, True, "disk_profile", not empty, error_message="当前工作层未选中图元。" if empty else ""))(step or "edit", scenario == "empty" or (step or "edit") == "pnl"),
        run=lambda req: C.StretchEdgeResult(True, req.work_layer, 10, 8, 2, 16, "预览完成：处理 10 个闭合框"),
    )


class _PreviewRecorderService:
    def __init__(self) -> None:
        self._t0, self._notes = 0.0, []
    load_context = lambda self: C.RecorderContext("C:/tmp", str(Path.home() / "Desktop"), 3, True, "已检测到 3 份 Genesis 日志")
    inspect_log_dir = lambda self, path: (True, "已检测到 3 份 Genesis 日志") if path.strip() else (False, "请指定日志目录。")
    start_recording = lambda self, _d: (setattr(self, "_t0", time.monotonic()), setattr(self, "_notes", []))[0]
    cancel_recording = lambda self: (setattr(self, "_t0", 0.0), setattr(self, "_notes", []))[0]
    poll_snapshot = lambda self: (lambda s: C.RecorderSnapshot(bool(self._t0), s, s + 5, min(s + 3, 18), len(self._notes), ("2s43462a0",), ("COM display_layer",)))(int(time.monotonic() - self._t0) if self._t0 else 0)
    def add_note(self, text: str) -> C.RecorderNote:
        note = C.RecorderNote("15:40:00", int(time.monotonic() - self._t0) if self._t0 else 0, text)
        self._notes.append(note)
        return note
    def stop_and_export(self, req: C.RecorderExportRequest) -> C.RecorderExportResult:
        self._t0 = 0.0
        return C.RecorderExportResult(True, f"{req.output_dir.rstrip('/')}/需求采集_{req.feature_name or '未命名需求'}.zip", req.output_dir, 12, 8, len(self._notes), ("2s43462a0",), ("edit",), "预览导出完成")


_DOCK_MAP = {
    "makedwg": _PreviewMockService, "fengbian_2l": lambda: _PreviewFengbianService("2l"), "fengbian_4l": lambda: _PreviewFengbianService("4l"),
    "output_tgz": _PreviewOutputTgzService, "output_dxf": _PreviewOutputDxfService, "output_gerber": _PreviewOutputGerberService,
    "output_drl": _PreviewOutputDrlService, "endhole": _PreviewEndholeService, "align_frame": _PreviewAlignFrameService,
    "add_mark_smt": _PreviewAddMarkSmtService, "stretch_edge": _PreviewStretchEdgeService, "gold_area": _PreviewGoldAreaService,
    "netlist_compare": _PreviewNetlistCompareService, "slot_add_one": _PreviewSlotAddOneService,
    "delete_dup_hole": _PreviewDeleteDupHoleService, "line_check": _PreviewLineCheckService,
}
_PreviewDockService = _svc(
    list_tools=lambda: TOOLS, list_groups=lambda: GROUP_ORDER,
    check_connection=lambda: C.GenesisConnectionStatus(True, "preview@local", "离线预览模式"),
    create_tool_service=lambda tid: _DOCK_MAP[tid](),
)


def main(target: str = "dock") -> int:
    from .dock_window import DockWindow
    svc = _PreviewDockService()
    if target == "dock":
        return DockWindow(svc, preview_mode=True).run()
    if target == "installer":
        from .installer_window import InstallerWindow
        return InstallerWindow(_PreviewInstallerService()).show_modal()
    if target == "recorder":
        from .recorder_window import RecorderWindow
        return RecorderWindow(_PreviewRecorderService()).show_modal()
    factory = DockWindow._window_factory(target)
    if not factory:
        raise SystemExit(f"未知工具：{target}")
    return factory(svc.create_tool_service(target)).show_modal()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dock"))
