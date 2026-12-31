"""Preview exports."""

from __future__ import annotations

import os
from typing import Optional, Tuple
from xytd_cam.modules.export_format import build_dxf_output_suffix, build_gerber_output_suffix, is_scale_active
from xytd_cam.modules.drl.basics import build_drill_filename as format_drill_filename
from xytd_cam.contracts import (
    EndholeContext, EndholeRequest, EndholeResult, FengbianContext, FengbianLayerStatus, FengbianRequest,
    FENGBIAN_TITLES, FengbianResult, LayerMeta, NetlistCompareContext, NetlistCompareReport,
    NetlistCompareRequest, NetlistCompareResult, NetlistMismatchGroup, OutputDrlContext,
    OutputDrlRequest, OutputDrlResult, OutputDxfContext, OutputDxfRequest, OutputDxfResult,
    OutputGerberContext, OutputGerberRequest, OutputGerberResult, OutputTgzContext, OutputTgzRequest,
    OutputTgzResult,
)


class _PreviewFengbianService:
    """无 Genesis 环境下的封边窗体预览服务。"""

    def __init__(self, mode: str = "pnl", simulate_missing: bool = False) -> None:
        self._mode = mode if mode in FENGBIAN_TITLES else "pnl"
        self._simulate_missing = simulate_missing

    def load_context(self) -> FengbianContext:
        is_set = self._mode == "set"
        pairs = (
            FengbianLayerStatus("t", "t++", "gtl", True, True),
            FengbianLayerStatus("2", "2++", "l2", True, not self._simulate_missing),
            FengbianLayerStatus("3", "3++", "l3", True, True),
            FengbianLayerStatus("4", "4++", "l4", False, False),
            FengbianLayerStatus("5", "5++", "l5", False, False),
            FengbianLayerStatus("6", "6++", "l6", False, False),
            FengbianLayerStatus("7", "7++", "l7", False, False),
            FengbianLayerStatus("8", "8++", "l8", False, False),
            FengbianLayerStatus("9", "9++", "l9", False, False),
            FengbianLayerStatus("b", "b++", "gbl", True, True),
        )
        return FengbianContext(
            "4S43456A0",
            "SET" if is_set else "PNL",
            self._mode,
            FENGBIAN_TITLES[self._mode],
            pairs,
        )

    def run(self, request: FengbianRequest) -> FengbianResult:
        return FengbianResult(
            ok=True,
            mode=request.mode,
            message=f"预览执行成功：{request.job} / {request.step}（模式：{request.mode}）",
        )

    def run_if_ready(self) -> Tuple[FengbianContext, Optional[FengbianResult]]:
        ctx = self.load_context()
        if ctx.mode in ("vent_pnl", "complex") or ctx.missing_layers or not ctx.active_pairs:
            return ctx, None
        return ctx, self.run(FengbianRequest(ctx.job, ctx.step, ctx.mode))


class _PreviewOutputTgzService:
    """无 Genesis 环境下的导出 TGZ 预览服务。"""

    def load_context(self) -> OutputTgzContext:
        return OutputTgzContext(
            job="1s43463a0",
            step="pnl",
            default_output_dir="D:/job/1S43463A0/1S43463A0_CAM/",
            archive_filename="1s43463a0.tgz",
        )

    def run(self, request: OutputTgzRequest) -> OutputTgzResult:
        out_dir = request.output_dir.rstrip("/") + "/"
        return OutputTgzResult(
            ok=True,
            output_dir=out_dir,
            output_file=f"{out_dir}{request.job}.tgz",
            file_size_bytes=2_684_354,
            message="预览导出完成",
        )


class _PreviewOutputDxfService:
    """无 Genesis 环境下的 导出 DXF预览服务。"""

    def load_context(self) -> OutputDxfContext:
        layers = (
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "bottom"),
            LayerMeta("gts", "board", "document", "top"),
            LayerMeta("gbs", "board", "document", "bottom"),
            LayerMeta("ly1", "board", "silk_screen", "top"),
            LayerMeta("ly2", "board", "silk_screen", "bottom"),
            LayerMeta("ym-1", "board", "solder_mask", "top"),
            LayerMeta("ym-2", "board", "solder_mask", "bottom"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("f01", "board", "drill", "none"),
        )
        return OutputDxfContext(
            job="1s43463a0",
            step="pnl",
            steps=("edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/1S43463A0/1S43463A0_DXF/",
            default_prefix="1S43463A0-",
        )

    def run(self, request: OutputDxfRequest) -> OutputDxfResult:
        use_temp = request.outline_preprocess or is_scale_active(request.x_scale, request.y_scale)
        suffix = build_dxf_output_suffix(request.x_scale, request.y_scale)
        files = tuple(
            f"{request.prefix}{opt.name}{'-' if use_temp else ''}{suffix}"
            for opt in request.layers
        )
        return OutputDxfResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成",
        )


class _PreviewOutputGerberService:
    """无 Genesis 环境下的导出 GBR 预览服务。"""

    def load_context(self) -> OutputGerberContext:
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("l2", "board", "signal", "inner"),
            LayerMeta("l3", "board", "signal", "inner"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gbs", "board", "solder_mask", "bottom"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gbo", "board", "silk_screen", "bottom"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("f01", "board", "drill", "none"),
        )
        return OutputGerberContext(
            job="4s43456a0",
            step="pnl",
            steps=("orig", "edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/4S43456A0/4S43456A0/",
            default_prefix="4S43456A0-",
        )

    def run(self, request: OutputGerberRequest) -> OutputGerberResult:
        if request.netlist_check and os.environ.get("XYTD_PREVIEW_NETLIST_DEFECT") == "1":
            report = NetlistCompareReport(
                ref_step=request.netlist_ref_step,
                target_step=request.netlist_cur_step,
                short_count=3,
                broken_count=0,
                mismatches=(
                    NetlistMismatchGroup("short", ("NET00000", "NET00004"), ("NET00000",)),
                    NetlistMismatchGroup("short", ("NET00002", "NET00005"), ("NET00001",)),
                    NetlistMismatchGroup("short", ("NET00001", "NET00003"), ("NET00002",)),
                ),
                genesis_page_opened=True,
            )
            return OutputGerberResult(
                ok=False,
                output_dir=request.output_dir,
                exported_files=(),
                message="网络检测阻断 GBR 导出：短路 3 处，开路 0 处。已在 Genesis 打开比对页。",
                netlist_report=report,
            )
        files = tuple(
            f"{request.prefix}{opt.name}{build_gerber_output_suffix(opt.x_scale, opt.y_scale, request.suffix)}"
            for opt in request.layers
        )
        report = (
            NetlistCompareReport(request.netlist_ref_step, request.netlist_cur_step, 0, 0)
            if request.netlist_check
            else None
        )
        return OutputGerberResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成（网络检测通过）" if report is not None else "预览导出完成",
            netlist_report=report,
        )


class _PreviewNetlistCompareService:
    """无 Genesis 环境下的网络对比预览服务。"""

    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext:
        return NetlistCompareContext("4s43456a0", step or "edit", ("orig", "edit", "set", "pnl"))

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        defect = os.environ.get("XYTD_PREVIEW_NETLIST_DEFECT") == "1"
        if defect:
            report = NetlistCompareReport(
                request.ref_step, request.target_step, 3, 0,
                (
                    NetlistMismatchGroup("short", ("NET00000", "NET00004"), ("NET00000",)),
                    NetlistMismatchGroup("short", ("NET00002", "NET00005"), ("NET00001",)),
                    NetlistMismatchGroup("short", ("NET00001", "NET00003"), ("NET00002",)),
                ),
                genesis_page_opened=True,
            )
            message = "网络对比完成：短路 3 处，开路 0 处。已在 Genesis 打开 Netlist Compare 高亮视图。"
        else:
            report = NetlistCompareReport(request.ref_step, request.target_step)
            message = f"网络对比通过：{request.ref_step} ↔ {request.target_step}，0 短路 / 0 开路。"
        return NetlistCompareResult(True, request.ref_step, request.target_step, message, report)


class _PreviewOutputDrlService:
    """无 Genesis 环境下的导出钻带预览服务。"""

    def load_context(self) -> OutputDrlContext:
        layers = (
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("pth", "board", "drill", "none"),
            LayerMeta("npth", "board", "drill", "none"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
        )
        return OutputDrlContext(
            job="4s43456a0",
            step="pnl",
            steps=("edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/4S43456A0/4S43456A0_DRILL/",
            default_machine="lt_excellon",
        )

    def empty_drill_layers(self, request: OutputDrlRequest) -> tuple[str, ...]:
        return ()

    def run(self, request: OutputDrlRequest) -> OutputDrlResult:
        files = tuple(
            format_drill_filename(request.job, layer, request.x_scale, request.y_scale)
            for layer in request.layers
        )
        return OutputDrlResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成",
        )


class _PreviewEndholeService:
    """无 Genesis 环境下的加尾孔预览服务。"""

    _TOOLS = {
        "f01": (250.0, 300.0, 400.0, 500.0, 700.0, 850.0, 1000.0, 1200.0, 1600.0, 2200.0, 3175.0),
        "pth": (300.0, 500.0, 1000.0),
    }

    def load_context(self) -> EndholeContext:
        layers = (
            LayerMeta("f01", "board", "drill", "none"),
            LayerMeta("pth", "board", "drill", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
        )
        return EndholeContext(
            "2S42823A0",
            "pnl",
            ("edit", "set", "pnl"),
            layers,
            tools_by_layer=tuple(self._TOOLS.items()),
        )

    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        return self._TOOLS.get(drill_layer, self._TOOLS["f01"])

    def apply(self, request: EndholeRequest, *,
              expected_tool_sizes_um: Optional[Tuple[float, ...]] = None) -> EndholeResult:
        from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements

        sizes = self.load_tools(request.job, request.step, request.drill_layer)
        if expected_tool_sizes_um is not None and sizes != expected_tool_sizes_um:
            return EndholeResult(False, request.drill_layer, message="刀径已变化，请刷新并重新确认尾孔预览。")
        placements = compute_endhole_placements(
            sizes, request.start_x, request.start_y, request.gap_mm, request.direction
        )
        return EndholeResult(
            ok=True,
            drill_layer=request.drill_layer,
            placements=placements,
            message=f"预览写入 {len(placements)} 颗尾孔至 {request.drill_layer}",
        )
