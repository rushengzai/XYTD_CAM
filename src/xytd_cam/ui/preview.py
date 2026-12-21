"""集中离线预览服务与预览启动入口（零 Genesis 连接，供 --preview 与前端测试复用）。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

from xytd_cam.modules.dock import GROUP_ORDER, TOOLS
from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements
from xytd_cam.modules.gold_area import format_area_pair
from xytd_cam.modules.output_dxf import build_dxf_output_suffix, is_scale_active
from xytd_cam.modules.output_gerber import build_gerber_output_suffix
from xytd_cam.modules.drill_resize import compensated_size as compensate_drill_um
from xytd_cam.modules.slot_add_one import plan_increment

from .add_mark_smt_window import compute_mark_smt_corners
from .contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    AlignFrameContext,
    AlignFrameLine,
    AlignFrameRequest,
    AlignFrameResult,
    COPPER_TOOLS,
    CharEditContext,
    CharEditRequest,
    CharEditResult,
    CopperContext,
    CopperRequest,
    CopperResult,
    DeleteDupHoleContext,
    DeleteDupHoleRequest,
    DeleteDupHoleResult,
    DrillAnalysisContext,
    DrillAnalysisRequest,
    DrillAnalysisResult,
    DrillBigSmallContext,
    DrillBigSmallRequest,
    DrillBigSmallResult,
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizeRequest,
    DrillResizeResult,
    DrillSpacingFinding,
    DockToolItem, GEOMETRY_TOOLS, OPERATION_TOOLS, OriginContext, OriginResult,
    EndholeContext,
    EndholeRequest,
    EndholeResult,
    FengbianContext,
    FengbianLayerStatus,
    FengbianRequest,
    FengbianResult,
    GenesisConnectionStatus,
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
    InstallRequest,
    InstallResult,
    InstallerContext,
    LayerMeta,
    LineCheckContext,
    LineCheckLocateRequest,
    LineCheckLocateResult,
    LineCheckPlace,
    LineCheckRequest,
    LineCheckResult,
    LineFinding,
    line_check_level,
    MakeDwgContext,
    MakeDwgExportRequest,
    MakeDwgExportResult,
    MakeDwgLayoutPreview,
    MakeDwgRequest,
    MakeDwgResult,
    MarkSmtLayerTarget,
    NetlistCompareContext,
    NetlistCompareReport,
    NetlistCompareRequest,
    NetlistCompareResult,
    NetlistMismatchGroup,
    OutputDrlContext,
    OutputDrlRequest,
    OutputDrlResult,
    OutputDxfContext,
    OutputDxfRequest,
    OutputDxfResult,
    OutputGerberContext,
    OutputGerberRequest,
    OutputGerberResult,
    OutputTgzContext,
    OutputTgzRequest,
    OutputTgzResult,
    RecorderContext,
    RecorderExportRequest,
    RecorderExportResult,
    RecorderNote,
    RecorderSnapshot,
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
    StretchEdgeContext,
    StretchEdgeRequest,
    StretchEdgeResult,
)
from .output_drl_window import format_drill_filename
from .tokens import APP_VERSION

__all__ = [
    "_PreviewAddMarkSmtService",
    "_PreviewAlignFrameService",
    "_PreviewCharEditService",
    "_PreviewCopperScriptService",
    "_PreviewDeleteDupHoleService",
    "_PreviewDockService",
    "_PreviewDrillAnalysisService",
    "_PreviewDrillBigSmallService",
    "_PreviewDrillResizeService",
    "_PreviewEndholeService",
    "_PreviewFengbianService",
    "_PreviewGoldAreaService",
    "_PreviewInstallerService",
    "_PreviewLineCheckService",
    "_PreviewMockService",
    "_PreviewNetlistCompareService",
    "_PreviewOutputDrlService",
    "_PreviewOutputDxfService",
    "_PreviewOutputGerberService",
    "_PreviewOutputTgzService",
    "_PreviewRecorderService",
    "_PreviewSlotAddOneService",
    "_PreviewStretchEdgeService",
    "main",
]


class _PreviewMockService:
    """无 Genesis 环境下的生成单体图 / 生成贴片图预览服务。"""

    def __init__(self, *, frame_variant: str = "dwg"):
        self._step = "edit"
        self._outputs = set()
        self._frame_variant = frame_variant

    def load_context(self, *, resume_keys=()) -> MakeDwgContext:
        base_layers = (
            (
                LayerMeta("gw-gtp", "misc", "solder_paste", "top"),
                LayerMeta("gw-gto", "misc", "silk_screen", "top"),
                LayerMeta("gw-gbp", "misc", "solder_paste", "bottom"),
                LayerMeta("gw-gbo", "misc", "silk_screen", "bottom"),
                LayerMeta("gko", "board", "rout", "none"),
                LayerMeta("gtl", "board", "signal", "top"),
                LayerMeta("gbl", "board", "signal", "bottom"),
            )
            if self._frame_variant == "smt"
            else (
                LayerMeta("gbl", "board", "signal", "bottom"),
                LayerMeta("steel", "misc", "document", "none"),
                LayerMeta("gto", "board", "silk_screen", "top"),
                LayerMeta("cb", "board", "solder_mask", "bottom"),
                LayerMeta("gtl", "board", "signal", "top"),
                LayerMeta("ym-2", "board", "solder_mask", "bottom"),
                LayerMeta("gbs", "board", "solder_mask", "bottom"),
                LayerMeta("tape", "misc", "document", "none"),
                LayerMeta("ly2", "board", "solder_mask", "bottom"),
                LayerMeta("drl", "board", "drill", "none"),
                LayerMeta("gko", "board", "rout", "none"),
                LayerMeta("ct", "board", "solder_mask", "top"),
                LayerMeta("gts", "board", "solder_mask", "top"),
                LayerMeta("gbo", "board", "silk_screen", "bottom"),
                LayerMeta("l2", "board", "signal", "inner"),
                LayerMeta("ly1", "board", "solder_mask", "top"),
                LayerMeta("ym-1", "board", "solder_mask", "top"),
                LayerMeta("fr4-b", "misc", "signal", "bottom"),
            )
        )
        return MakeDwgContext(
            job="XYTD-2026-0088",
            step=self._step,
            layers=(
                *base_layers,
                *(LayerMeta(name, "misc", "signal") for name in sorted(self._outputs)),
            ),
            steps=("orig", "edit", "set", "pnl"),
        )

    def preview_layout(self, request: MakeDwgRequest) -> MakeDwgLayoutPreview:
        from dataclasses import replace
        from xytd_cam.core.makedwg_layout import build_layout_preview
        from xytd_cam.core.makedwg_rules import resolve_units

        names = tuple(dict.fromkeys(request.selected_layers))
        if not names:
            return MakeDwgLayoutPreview(False, message="未选择任何图层。")
        variant = getattr(request, "frame_variant", self._frame_variant)
        context = self.load_context()
        layers = {layer.name: layer for layer in context.layers}
        missing = [name for name in names if name not in layers]
        if missing:
            return MakeDwgLayoutPreview(False, message=f"Step {request.step} 缺少图层：{', '.join(missing)}")
        outline_w, outline_h = 180.0, 110.0
        angle = request.rotation_deg
        if angle < 0:
            angle = 90 if outline_h > outline_w else 0
        rotated = angle % 180 == 90
        sizes = {}
        for name in names:
            # 模拟部分层略超出外形边界，便于核对不等尺寸单元的排布
            extra_w = float((sum(map(ord, name)) % 3) * 6)
            extra_h = float((sum(map(ord, name)) % 2) * 5)
            width, height = ((outline_w, outline_h) if request.clip_outside else
                             (outline_w + extra_w, outline_h + extra_h))
            sizes[name] = (height, width) if rotated else (width, height)
        outline = (outline_h, outline_w) if rotated else (outline_w, outline_h)
        frame_enabled = bool(request.add_frame) and (
            request.frame_config is None or request.frame_config.enabled
        )
        try:
            units = ()
            if request.rules is not None and variant == "dwg":
                units = resolve_units([layers[name] for name in names], request.rules, request.overrides)
                for unit in units:
                    sizes[unit.members[0]] = tuple(max(axis) for axis in zip(*(sizes[n] for n in unit.members)))
                names = tuple(u.members[0] for u in units)
            return replace(build_layout_preview(
                [layers[name] for name in names], sizes, units=units, request=request,
                col_gap_mm=request.col_gap_mm if request.col_gap_mm > 0 else None,
                row_gap_mm=request.row_gap_mm if request.row_gap_mm > 0 else None,
                max_cols=request.max_cols, rotation_deg=angle, outline_size=outline,
                add_frame=frame_enabled, frame_config=request.frame_config,
                variant=variant, bom=request.bom,
            ), message="离线模拟尺寸", mirror_mode=request.mirror_mode,
                outline_segments=((0.0, 0.0, 0.8, 0.0), (0.8, 0.0, 0.8, 0.25),
                                  (0.8, 0.25, 1.0, 0.25), (1.0, 0.25, 1.0, 1.0),
                                  (1.0, 1.0, 0.0, 1.0), (0.0, 1.0, 0.0, 0.0)))
        except ValueError as exc:
            return MakeDwgLayoutPreview(False, message=f"排版预览失败：{exc}")

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        variant = getattr(request, "frame_variant", self._frame_variant)
        output_layer = f"{request.step}-smt" if variant == "smt" else f"{request.step}-dwg"
        self._step = request.step
        targets = (output_layer, output_layer + "-frame") if request.add_frame else (output_layer,)
        created = tuple(name for name in targets if name not in self._outputs)
        self._outputs.update(targets)
        return MakeDwgResult(
            ok=True,
            output_layer=output_layer,
            processed_layers=request.selected_layers,
            message="预览生成完成",
            frame_applied=bool(request.add_frame),
            frame_scale=0.65 if request.add_frame else 0.0,
            created_layers=created,
        )

    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        variant = getattr(request, "frame_variant", self._frame_variant)
        base = request.output_dir.rstrip("/\\")
        if variant == "smt":
            dst_dir = f"{base}/A0/SMT" if request.auto_sort else base
            dst_file = f"{dst_dir}/{request.job.upper()}-贴片图.dxf"
        else:
            dst_dir = f"{base}/A0/DWG" if request.auto_sort else base
            dst_file = f"{dst_dir}/{request.step}-dwg.dxf"
        deleted = request.created_layers if request.cleanup_after_export else ()
        self._outputs.difference_update(deleted)
        return MakeDwgExportResult(
            ok=True,
            output_dir=dst_dir,
            exported_file=dst_file,
            sorted_paths=(dst_file,),
            message="预览导出完成", cleaned=bool(deleted), deleted_layers=deleted,
        )


class _PreviewFengbianService:
    """无 Genesis 环境下的封边窗体预览服务。"""

    def __init__(self, mode: str = "pnl", simulate_missing: bool = False) -> None:
        self._mode = mode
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
            "set" if is_set else "pnl",
            "SET封边" if is_set else "PNL封边",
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
        if ctx.missing_layers or not ctx.active_pairs:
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


class _PreviewAlignFrameService:
    """无 Genesis 环境下的对齐模板框预览服务。"""

    def __init__(self, mode: str = "grow") -> None:
        self._mode = mode

    def load_context(self, step: Optional[str] = None) -> AlignFrameContext:
        lines = (
            AlignFrameLine(5, 0.0, 0.0, 350.0, False),
            AlignFrameLine(7, 250.0, 0.0, 350.0, True),
        )
        steps = ("orig", "edit", "set", "pnl")
        spec_layers = ("t", "b", "gto", "gbo", "gts", "gbs", "ly1", "ly2")
        break_layers = ("ct", "cb", "ym-1", "ym-2")
        sample = "250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW"
        reference_layers = ("f01", "gko", *spec_layers, *break_layers)

        mode = "missing" if step == "edit" else ("grow" if step == "pnl" else self._mode)
        if mode == "missing":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "edit",
                frame_layer="mk",
                frame_layer_exists=False,
                profile_width=120.0,
                profile_height=80.0,
                profile_ymin=0.0,
                profile_ymax=80.0,
                board_layer_count=8,
                all_layer_count=8,
                ready=False,
                error_message=f"当前 Step（{step or 'edit'}）未识别到模板定位点或框线，请检查所选 Step。",
                steps=steps,
            )
        if mode == "aligned":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=True,
                profile_width=250.0,
                profile_height=350.0,
                profile_ymin=0.0,
                profile_ymax=350.0,
                template_height=350.0,
                template_ymax=350.0,
                delta_y=0.0,
                board_layer_count=10,
                all_layer_count=18,
                reference_layers=reference_layers,
                frame_layers=("mk",),
                vertical_lines=lines,
                ready=True,
                already_aligned=True,
                detected_pcs=10,
                spec_text_layers=spec_layers,
                break_text_layers=break_layers,
                current_spec_sample=sample,
                steps=steps,
            )
        if mode == "shrink":
            frame_layers = ("0", "2", "3", "b", "gko", "t")
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=False,
                profile_width=250.0,
                profile_height=280.0,
                profile_ymin=0.0,
                profile_ymax=280.0,
                template_height=350.0,
                template_ymax=350.0,
                delta_y=-70.0,
                board_layer_count=10,
                all_layer_count=31,
                reference_layers=reference_layers,
                frame_layers=frame_layers,
                vertical_lines=lines * len(frame_layers),
                ready=True,
                detected_pcs=8,
                spec_text_layers=spec_layers,
                break_text_layers=break_layers,
                current_spec_sample=sample,
                steps=steps,
            )
        return AlignFrameContext(
            job="2S43484A0",
            step=step or "pnl",
            frame_layer="mk",
            frame_layer_exists=True,
            profile_width=250.0,
            profile_height=645.0,
            profile_ymin=0.0,
            profile_ymax=645.0,
            template_height=350.0,
            template_ymax=350.0,
            delta_y=295.0,
            board_layer_count=10,
            all_layer_count=18,
            reference_layers=reference_layers,
            frame_layers=("mk",),
            vertical_lines=lines,
            ready=True,
            detected_pcs=10,
            spec_text_layers=spec_layers,
            break_text_layers=break_layers,
            current_spec_sample=sample,
            steps=steps,
        )

    def run(self, request: AlignFrameRequest) -> AlignFrameResult:
        return AlignFrameResult(
            ok=True,
            delta_y=295.0,
            stretched_lines=2,
            message=f"预览执行成功：{request.job}/{request.step}",
        )


class _PreviewAddMarkSmtService:
    """无 Genesis 环境下的加 MARK 点与定位孔 预览服务。"""

    def __init__(self, mode: str = "set") -> None:
        self._mode = mode

    def load_context(self, step: Optional[str] = None) -> AddMarkSmtContext:
        steps = ("orig", "edit", "set", "pnl")
        targets = (
            MarkSmtLayerTarget("drill", "f01", True, "r2000", "", False),
            MarkSmtLayerTarget("copper", "t", True, "donut_r3200x2900", "donut_r2000x1000", True),
            MarkSmtLayerTarget("copper", "b", True, "donut_r3200x2900", "donut_r2000x1000", True),
            MarkSmtLayerTarget("solder_mask", "ct", True, "r2500", "r1500", False),
            MarkSmtLayerTarget("solder_mask", "cb", True, "r2500", "r1500", False),
            MarkSmtLayerTarget("emi", "ym-1", True, "r2500", "r2500", False),
            MarkSmtLayerTarget("emi", "ym-2", False, "r2500", "r2500", False),
            MarkSmtLayerTarget("outline", "gko", True, "r2000", "r1000", False),
            MarkSmtLayerTarget("outline", "mk", True, "r2000", "r1000", False),
        )
        mode = "set" if step == "set" else ("non-set" if step and step != "set" else self._mode)
        if mode == "missing":
            return AddMarkSmtContext(
                job="2S43484A0",
                step=step or "set",
                targets=tuple(
                    MarkSmtLayerTarget(t.role, t.layer_name, False, t.smt_symbol, t.mark_symbol, t.add_labels)
                    for t in targets
                ),
                ready=False,
                error_message="当前 Step（set）未定义有效板框（Profile），且未命中任何目标图层。",
                steps=steps,
            )
        if mode == "non-set":
            target_step = step or "pnl"
            return AddMarkSmtContext(
                job="2S43484A0",
                step=target_step,
                profile_xmin=0.0,
                profile_ymin=0.0,
                profile_xmax=240.0,
                profile_ymax=635.0,
                targets=targets,
                ready=True,
                warning_message=f"当前 Step 为 {target_step}（非 set），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。",
                steps=steps,
            )
        return AddMarkSmtContext(
            job="2S43484A0",
            step=step or "set",
            profile_xmin=0.0,
            profile_ymin=0.0,
            profile_xmax=240.0,
            profile_ymax=635.0,
            targets=targets,
            ready=True,
            steps=steps,
        )

    def run(self, request: AddMarkSmtRequest) -> AddMarkSmtResult:
        ctx = self.load_context()
        corners, err = compute_mark_smt_corners(
            ctx.profile_xmin,
            ctx.profile_ymin,
            ctx.profile_xmax,
            ctx.profile_ymax,
            edge_side=request.edge_side,
            edge_x_mm=request.edge_x_mm,
            edge_y_mm=request.edge_y_mm,
            mark_spacing_mm=request.mark_spacing_mm,
            asymmetric_offset_mm=request.asymmetric_offset_mm,
        )
        if err:
            return AddMarkSmtResult(ok=False, message=err)
        return AddMarkSmtResult(
            ok=True,
            written_layers=ctx.matched_layers,
            skipped_layers=ctx.missing_layers,
            corners=corners,
            total_features=64,
            message=f"预览完成：已向 {len(ctx.matched_layers)} 层写入 4 组 MARK 点与 SMT 孔。",
        )


class _PreviewStretchEdgeService:
    """无 Genesis 环境下的批量拉边预览服务。"""

    def __init__(self, scenario: str = "ready") -> None:
        self._scenario = scenario

    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext:
        target_step = step or "edit"
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "bottom"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("mk", "misc", "signal", "none"),
        )
        if self._scenario == "empty" or target_step == "pnl":
            return StretchEdgeContext(
                job="1s43529a0",
                step=target_step,
                work_layer="ct",
                selected_feature_count=0,
                selected_box_count=0,
                layers=layers,
                steps=("orig", "edit", "set", "pnl"),
                profile_available=True,
                profile_source="disk_profile",
                ready=False,
                error_message="当前工作层 ct 未选中任何图元，请先框选闭合线段框。",
            )
        return StretchEdgeContext(
            job="1s43529a0",
            step=target_step,
            work_layer="ct",
            selected_feature_count=40,
            selected_box_count=10,
            layers=layers,
            steps=("orig", "edit", "set", "pnl"),
            profile_available=True,
            profile_source="disk_profile",
            ready=True,
        )

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        return StretchEdgeResult(
            ok=True,
            work_layer=request.work_layer,
            processed_boxes=10,
            modified_boxes=8,
            unchanged_boxes=2,
            moved_edges=16,
            message=(
                f"预览完成：处理 10 个闭合框（改动 8 个，移动 16 条边，已到位 2 个）。\n"
                f"模式={request.mode}，参考={request.ref_type}"
                f"{'/' + request.ref_layer if request.ref_layer else ''}，"
                f"方向={request.direction}，距离={request.offset_mm} mm"
            ),
        )


class _PreviewGoldAreaService:
    """无 Genesis 环境下的计算金面积预览服务。"""

    def load_context(self, step: Optional[str] = None) -> GoldAreaContext:
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "none"),
            LayerMeta("gko", "board", "document", "none"),
        )
        return GoldAreaContext(
            "2S41170A0",
            (step or "pnl").strip() or "pnl",
            ("edit", "set", "pnl"),
            layers,
            True,
            (),
            active_sides=(("gtl", "ct"), ("gbl", "cb")),
        )

    def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
        area = 12845.62
        mm_text, dm_text = format_area_pair(area)
        return GoldAreaResult(
            ok=True,
            step=request.step,
            area_mm2=area,
            area_dm2=round(area / 10000.0, 6),
            unit_hint="mm2",
            raw_text=f"Exposed area = {area:g} mm2",
            message=f"{request.step} 裸露铜面积 {dm_text} dm²（{mm_text} mm²）",
        )


class _PreviewNetlistCompareService:
    """无 Genesis 环境下的网络对比预览服务。"""

    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext:
        return NetlistCompareContext(
            "2P43217A0", step or "edit", ("orig", "edit"), orig_step="orig", edit_step="edit",
        )

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        return NetlistCompareResult(True, request.job, message="已打开 Genesis 网络对比窗口（orig ↔ edit）。")


class _PreviewSlotAddOneService:
    """无 Genesis 环境下的槽刀 +2μm 预览服务。"""

    def __init__(self) -> None:
        self._slot_sizes = {}

    def load_context(self, step: Optional[str] = None) -> SlotAddOneContext:
        target_step = (step or "edit").strip() or "edit"
        layers = (SlotLayerInfo("f01", 3, 1), SlotLayerInfo("1.txt", 1, 0), SlotLayerInfo("pth", 2, 0))
        tables = tuple((info.name, self.load_tools("2P43217A0", target_step, info.name)) for info in layers)
        return SlotAddOneContext(
            "2P43217A0",
            target_step,
            ("edit", "set", "pnl"),
            layers,
            ("f01",),
            tools_by_layer=tables,
        )

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        if layer == "f01":
            tools = (
                SlotTool(1, "hole", 200, 200),
                SlotTool(2, "hole", 0, 2000),
                SlotTool(3, "slot", 500, self._slot_sizes.get(step, 500)),
            )
        elif layer == "1.txt":
            tools = (SlotTool(1, "hole", 0, 200),)
        else:
            tools = (SlotTool(1, "hole", 300, 300), SlotTool(2, "hole", 0, 1000))
        planned, _ = plan_increment(tools)
        return planned

    def apply(self, request: SlotAddOneRequest, *, preview=None) -> SlotAddOneResult:
        if "f01" not in request.layers:
            return SlotAddOneResult(False, request.step, message="所选层没有槽孔刀。")
        slot = self.load_tools(request.job, request.step, "f01")[-1]
        self._slot_sizes[request.step] = slot.new_drill_size_um
        details = (f"f01 刀3：{slot.drill_size_um} → {slot.new_drill_size_um} µm",)
        return SlotAddOneResult(
            ok=True,
            step=request.step,
            layers=("f01",),
            skipped=tuple(layer for layer in request.layers if layer != "f01"),
            changed=len(details),
            details=details,
            message=f"离线预览 {request.step}：{details[0]}",
        )


class _PreviewDeleteDupHoleService:
    """无 Genesis 环境下的删除重孔预览服务。"""

    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext:
        return DeleteDupHoleContext(
            "2P43217A0",
            (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            ("1.txt", "f01"),
        )

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult:
        return DeleteDupHoleResult(
            ok=True,
            step=request.step,
            layers=tuple(request.layers),
            message=f"{request.step}：{'、'.join(request.layers)} 已执行删除重孔（Duplicate）",
        )


class _PreviewLineCheckService:
    """无 Genesis 环境下的单片线宽线距预览服务。"""

    def __init__(self, default_step="edit"):
        self.default_step = default_step

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
        return LineCheckContext(
            "2P43217A0",
            (step or self.default_step).strip() or self.default_step,
            ("orig", "edit", "set", "pnl"),
            ("GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11"),
        )

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        def sample(kind, category, value, x, y, note="", layer="gtl"):
            place = LineCheckPlace(category, layer, x, y, 0, request.job, request.step, value, "0.8")
            return LineFinding(kind, category, place, "自主几何", note)

        states = ("制程异常", "待复核", "网络短路")
        return LineCheckResult(
            states=states, warning_level=line_check_level(states),
            notes=("未建立 Profile，按整层图形检查",),
            findings=(
                sample("spacing", "p2p", "0.085", "7.6482", "3.1000"),
                sample("spacing", "p2c", "0.062", "2.1000", "3.6320"),
                sample("spacing", "c2c", "0.045", "7.5498", "16.3389"),
                sample("spacing", "l2l", "0.045", "6.0010", "1.3250"),
                sample("spacing", "c2l", "0.130", "3.2700", "2.1510"),
                sample("limit", "p2p", "0.032", "7.1182", "5.1040"),
                sample("limit", "p2p", "0.038", "3.1025", "8.6610", layer="gbl"),
                sample("same_limit", "l2l", "0.036", "1.1620", "4.6680"),
                sample("review", "p2c", "0.039999", "5.6215", "3.3700", "临界值需复核"),
                sample("short", "unknown", "0.000", "1.6081", "3.5172", "不同网络接触"),
                sample("neck", "Surface", "0.056", "7.1250", "1.1080"),
            ),
            ok=True,
            step=request.step,
            layers=tuple(request.layers),
            min_spacing="0.045",
            min_spacing_count=2,
            min_width="0.070",
            min_width_count=81,
            message=(
                f"{request.step}：已检查 {'、'.join(request.layers)}\n"
                "正常最小线距 0.045 mm，出现 2 处\n"
                "最小线宽 0.070 mm（D 码 r2.754，gtl），出现 81 处\n"
                "最小线距取自结果窗口分类「Circuit to circuit」\n"
                "最小线宽取自有效走线（gtl）\n"
                "位置查看栏已就绪：点「查看」即可在 Genesis 对应线路层显示该处\n"
                "各分类最小间距（mm）：Pad to pad 0.085、Pad to circuit 0.062、"
                "Circuit to circuit 0.045、Line to Line 0.045、Circuit to Line 0.130"
            ),
            spacing_place=LineCheckPlace(
                "Circuit to circuit",
                "gtl",
                "7.5498",
                "16.3389",
                job="2P43217A0",
                step=request.step,
                size_mm="0.045",
                span_mm="0.045",
            ),
            width_place=LineCheckPlace(
                "r2.754",
                "gtl",
                "6.3129",
                "16.8303",
                job="2P43217A0",
                step=request.step,
                size_mm="0.070",
                span_mm="1.8000",
            ),
        )

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        if not request.place.ready:
            return LineCheckLocateResult(False, "没有可用的位置，请重新跑一次检查。")
        step = request.step or request.place.step or "edit"
        return LineCheckLocateResult(
            True,
            f"预览模式：已在 {step} / {request.place.layer} 高亮定位，请到 Genesis 图形窗口查看",
        )

    def close_results(self, job: str = "", step: str = "", *, clear_markers: bool = True) -> None:
        return None


class _PreviewInstallerService:
    """无载荷环境下的安装向导离线预览服务。"""

    def load_context(self) -> InstallerContext:
        return InstallerContext(
            app_name="鑫盈通达 CAM",
            version=APP_VERSION,
            default_install_dir="D:/XYTD_CAM",
            detected_genesis_dir="C:/genesis",
            detected_genesis_dirs=("C:/genesis",),
            hotkey="F10",
            existing_f10_script="",
            already_installed=False,
        )

    def inspect_genesis_dir(self, genesis_dir: str) -> Tuple[bool, str]:
        if not genesis_dir:
            return False, "请选择包含 sys 子目录的 Genesis 根目录。"
        return True, f"已检测到 Genesis 目录：{genesis_dir}/sys"

    def install(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(35, "预览：正在解压运行套件…")
            on_progress(75, "预览：正在写入 xytd_dock.csh 与 F10 绑定…")
            on_progress(100, "预览：安装完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            csh_path=f"{request.genesis_dir}/sys/scripts/xytd_dock.csh",
            bindings_path=f"{request.genesis_dir}/sys/bindings",
            message="预览安装完成",
        )

    def uninstall(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(50, "预览：正在还原 F10 绑定…")
            on_progress(100, "预览：卸载完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            message="预览卸载完成",
        )


class _PreviewRecorderService:
    """无 Genesis 环境下的需求采集器离线预览服务。"""

    def __init__(self) -> None:
        self._started_at: float = 0.0
        self._notes: List[RecorderNote] = []

    def load_context(self) -> RecorderContext:
        desktop = (Path.home() / "Desktop").as_posix()
        return RecorderContext(
            default_log_dir="C:/tmp",
            default_output_dir=desktop,
            detected_log_count=2,
            log_dir_valid=True,
            status_message="预览模式 · 已检测到 2 份 Genesis 日志",
        )

    def inspect_log_dir(self, log_dir: str) -> Tuple[bool, str]:
        if not log_dir:
            return False, "请指定 Genesis 日志目录（默认 C:/tmp）。"
        return True, f"已就绪：监听 {log_dir}/log-genflex*"

    def start_recording(self, log_dir: str) -> None:
        self._started_at = time.monotonic()
        self._notes = []

    def poll_snapshot(self) -> RecorderSnapshot:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        cmds = (
            "open_entity,job=2s43462a0,type=step,name=edit,iconic=no",
            "affected_layer,name=gtl,mode=single,affected=yes",
            "dfm_teardrop,min_pad=0.3,length=0.5",
        )
        return RecorderSnapshot(
            recording=bool(self._started_at),
            elapsed_seconds=elapsed,
            command_count=elapsed + 5,
            clean_command_count=min(elapsed + 3, 18),
            note_count=len(self._notes),
            active_jobs=("2s43462a0",),
            recent_commands=cmds,
        )

    def add_note(self, text: str) -> RecorderNote:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        note = RecorderNote("15:40:00", elapsed, text)
        self._notes.append(note)
        return note

    def stop_and_export(self, request: RecorderExportRequest) -> RecorderExportResult:
        self._started_at = 0.0
        name = request.feature_name or "未命名需求"
        zip_path = f"{request.output_dir.rstrip('/')}/需求采集_{name}_20261207_154000.zip"
        return RecorderExportResult(
            ok=True,
            zip_path=zip_path,
            output_dir=request.output_dir,
            command_count=12,
            clean_command_count=8,
            note_count=len(self._notes),
            jobs=("2s43462a0",),
            steps=("edit",),
            message="预览导出完成",
        )

    def cancel_recording(self) -> None:
        self._started_at = 0.0
        self._notes = []


class _PreviewOriginService:
    def __init__(self, action):
        self.action = action
        self._step = "orig"

    def load_context(self, step=None, *, resume_keys=()):
        layers = (
            LayerMeta("gko"), LayerMeta("top.art", "board", "signal", "top"),
            LayerMeta("inner", "board", "mixed", "inner"),
            LayerMeta("bottom.art", "board", "signal", "bottom"),
            LayerMeta("gko+++"), LayerMeta("top+++"),
        )
        return OriginContext("2P43217A0", step or self._step, ("orig", "set", "pnl"), layers,
                             "gko", "edit", False, "top.art")

    def preview(self, request):
        self._step = request.step
        points = ((12., 8.), (76., 8.), (76., 28.), (56., 28.), (56., 48.), (12., 48.), (12., 8.))
        shape = tuple((*p, *q) for p, q in zip(points, points[1:]))
        stages = request.stages or (self.action,)
        offset = "zero_point" in stages and "zero_point" not in request.completed
        return OriginResult(True, "离线预览", token="preview", segments=shape,
                            completed=request.completed,
                            dx=-12. if offset else 0., dy=-8. if offset else 0.)

    def run(self, request):
        message = "top.art 已选中 18 个 PAD" if self.action == "select_pad" else "操作完成"
        return OriginResult(True, "预览 · " + message, completed=request.stages)

    def locate(self, request):
        return OriginResult(True, "预览 · 已定位")


class _PreviewDockService:
    """离线预览模式使用的模拟服务，直接复用后端 TOOLS 单一真源目录。"""

    def __init__(self):
        self._dwg = _PreviewMockService()
        self._smt = _PreviewMockService(frame_variant="smt")
        self._origin = _PreviewOriginService("prepare_origin")

    def list_tools(self) -> Tuple[DockToolItem, ...]:
        return TOOLS

    def list_groups(self) -> Tuple[str, ...]:
        return GROUP_ORDER

    def check_connection(self) -> GenesisConnectionStatus:
        return GenesisConnectionStatus(
            connected=True,
            session_id="preview@local",
            message="已连接（预览）",
        )

    def create_tool_service(self, tool_id: str) -> object:
        if tool_id == "prepare_origin":
            return self._origin
        if tool_id == "makedwg":
            return self._dwg
        if tool_id == "makedwg_smt":
            return self._smt
        if tool_id in GEOMETRY_TOOLS or tool_id in OPERATION_TOOLS:
            return _PreviewOriginService(tool_id)
        services = {
            "analyze_width_spacing": lambda: _PreviewLineCheckService("orig"),
            "fengbian_pnl": lambda: _PreviewFengbianService("pnl", simulate_missing=True),
            "fengbian_set": lambda: _PreviewFengbianService("set", simulate_missing=True),
            "output_tgz": _PreviewOutputTgzService,
            "output_dxf": _PreviewOutputDxfService,
            "output_gerber": _PreviewOutputGerberService,
            "output_drl": _PreviewOutputDrlService,
            "stretch_edge": _PreviewStretchEdgeService,
            "char_edit": _PreviewCharEditService,
            "align_frame": _PreviewAlignFrameService,
            "add_mark_smt": _PreviewAddMarkSmtService,
            "endhole": _PreviewEndholeService,
            "gold_area": _PreviewGoldAreaService,
            "slot_add_one": _PreviewSlotAddOneService,
            "delete_dup_hole": _PreviewDeleteDupHoleService,
            "drill_resize": _PreviewDrillResizeService,
            "line_check": _PreviewLineCheckService,
            "netlist_compare": _PreviewNetlistCompareService,
            **{name: (lambda a=name: _PreviewCopperScriptService(a)) for name in COPPER_TOOLS},
        }
        factory = services.get(tool_id)
        if factory is None:
            raise ValueError(f"未找到预览工具：{tool_id}")
        return factory()


_PREVIEW_DRILL_TABLES: Tuple[Tuple[str, Tuple[SlotTool, ...]], ...] = (
    ("1.txt", (SlotTool(1, "hole", 200, 200),)),
    ("f01", (
        SlotTool(1, "hole", 200, 200),
        SlotTool(2, "hole", 0, 2000),
        SlotTool(3, "slot", 500, 500),
    )),
)


class _PreviewDrillBigSmallService:
    """无 Genesis 环境下的检测最大孔和最小孔预览服务。"""

    def load_context(self, step: Optional[str] = None) -> DrillBigSmallContext:
        return DrillBigSmallContext(
            "2P43217A0",
            (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            ("1.txt", "f01"),
        )

    def run(self, request: DrillBigSmallRequest) -> DrillBigSmallResult:
        tables = dict(_PREVIEW_DRILL_TABLES)
        details: List[str] = []
        holes = []
        for layer in request.layers:
            layer_holes = [
                (layer, tool.number, tool.shape, tool.drill_size_um)
                for tool in tables.get(layer, ())
                if tool.drill_size_um > 0
            ]
            if not layer_holes:
                details.append(f"{layer}：无实际钻孔刀具")
                continue
            big = max(layer_holes, key=lambda item: item[3])
            small = min(layer_holes, key=lambda item: item[3])
            details.append(
                f"{layer}：最大 {big[3] / 1000:.3f} mm（刀{big[1]}） / "
                f"最小 {small[3] / 1000:.3f} mm（刀{small[1]}）"
            )
            holes.extend(layer_holes)
        if not holes:
            return DrillBigSmallResult(False, request.step, details=tuple(details), message="预览无实际钻孔刀具")
        biggest = max(holes, key=lambda item: item[3])
        smallest = min(holes, key=lambda item: item[3])
        return DrillBigSmallResult(
            True,
            request.step,
            tuple(request.layers),
            max_um=biggest[3],
            min_um=smallest[3],
            max_layer=biggest[0],
            max_tool=biggest[1],
            min_layer=smallest[0],
            min_tool=smallest[1],
            tool_count=len(holes),
            details=tuple(details),
            message=(
                f"{request.step}：最大孔 {biggest[3] / 1000:.3f} mm（{biggest[0]} 刀{biggest[1]}），"
                f"最小孔 {smallest[3] / 1000:.3f} mm（{smallest[0]} 刀{smallest[1]}），"
                f"共统计 {len(holes)} 把实际钻孔刀"
            ),
        )


_PREVIEW_RESIZE_TABLES: Tuple[Tuple[str, Tuple[SlotTool, ...]], ...] = (
    ("f01", (
        SlotTool(1, "hole", 220, 220),
        SlotTool(2, "hole", 0, 2000),
        SlotTool(3, "slot", 270, 270),
    )),
    ("1.txt", (SlotTool(1, "hole", 0, 125),)),
)


class _PreviewDrillResizeService:
    """无 Genesis 环境下的钻孔补整预览服务（0.05 mm 就近取整，支持写后复核闭环）。"""

    def __init__(self) -> None:
        self._tables = {name: list(tools) for name, tools in _PREVIEW_RESIZE_TABLES}

    def load_context(self, step: Optional[str] = None) -> DrillResizeContext:
        tables = tuple((name, tuple(tools)) for name, tools in self._tables.items())
        infos = tuple(
            DrillResizeLayerInfo(name, len(tools), sum(1 for tool in tools if tool.drill_size_um > 0))
            for name, tools in tables
        )
        return DrillResizeContext(
            "2P43217A0",
            (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            infos,
            tables,
            analysis=_PreviewDrillAnalysisService().run(DrillAnalysisRequest("2P43217A0", step or "edit")),
            snapshot="preview",
            diameters=tuple((name, tuple((t.number, t.drill_size_um) for t in tools if t.drill_size_um > 0))
                            for name, tools in tables),
        )

    def load_tools(self, _job: str, _step: str, layer: str) -> Tuple[SlotTool, ...]:
        return tuple(self._tables.get(layer, ()))

    def apply(self, request: DrillResizeRequest, *, preview=None) -> DrillResizeResult:
        details: List[str] = []
        written: List[str] = []
        for pick in request.picks:
            tools = self._tables.get(pick.layer, [])
            tool = next((item for item in tools if item.number == pick.tool_number), None)
            if tool is None:
                continue
            after = compensate_drill_um(tool.drill_size_um)
            if tool.shape != "hole" or after <= 0 or after == tool.drill_size_um:
                continue
            self._tables[pick.layer] = [
                SlotTool(item.number, item.shape, item.finish_size_um, after)
                if item.number == tool.number else item
                for item in tools
            ]
            details.append(
                f"{pick.layer} 刀{tool.number}：{tool.drill_size_um / 1000:.3f} → "
                f"{after / 1000:.3f} mm（{tool.drill_size_um} → {after} µm）"
            )
            if pick.layer not in written:
                written.append(pick.layer)
        if not details:
            return DrillResizeResult(
                False,
                request.step,
                message="所选刀具均已是 0.05 mm 整数倍或没有可补偿的有效孔径（drill_size>0），未做任何改写。",
            )
        message = (
            f"{request.step}：{len(written)} 层 {len(details)} 把钻孔刀已按 0.05 mm 就近取整"
            f"（补偿后均为 0.05 mm 整数倍）"
        )
        message += "\n" + "\n".join(details)
        return DrillResizeResult(
            True,
            request.step,
            tuple(written),
            len(details),
            tuple(details),
            (),
            message,
        )


class _PreviewDrillAnalysisService:
    """无 Genesis 环境下的钻孔分析检查预览服务。"""

    def load_context(self, step: Optional[str] = None) -> DrillAnalysisContext:
        return DrillAnalysisContext(
            "2P43217A0",
            (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            ("1.txt", "f01"),
        )

    def run(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        findings = (
            DrillSpacingFinding("via2via", "Via to Via", "f01", "12.3456", "7.8900", 254, 1),
            DrillSpacingFinding("pth2pth", "PTH to PTH", "1.txt", "31.2000", "18.4500", 305, 2),
            DrillSpacingFinding("npth2npth", "NPTH to NPTH", "f01", "40.1000", "22.3000", 330, 3),
        )
        return DrillAnalysisResult(
            True,
            request.step,
            254,
            "via2via",
            "Via to Via",
            "f01",
            "12.3456",
            "7.8900",
            len(findings),
            findings,
            "preview",
            (),
            False,
            (
                f"{request.step}：两孔最小距离 0.254 mm（Via to Via，f01，"
                f"x=12.3456 y=7.8900 mm，共 3 处孔间距测量）"
            ),
        )


class _PreviewCopperScriptService:
    """无 Genesis 环境下的单片处理铜皮/DFM 预览服务。"""

    def __init__(self, action: str) -> None:
        self.action = action

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        from xytd_cam.modules.copper_common import candidate_layer_names

        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("l2", "board", "signal", "inner"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("steel", "misc", "document", "none"),
        )
        candidates = candidate_layer_names(self.action, layers)
        work = candidates[0] if candidates else ""
        return CopperContext(
            "2P43217A0", step or "edit", ("orig", "edit", "set", "pnl"),
            layers, work, candidates,
        )

    def run(self, request: CopperRequest) -> CopperResult:
        mode_tag = "（局部）" if request.mode == "partial" else "（整板）"
        layers_text = "、".join(request.layers)
        return CopperResult(
            True,
            f"预览 · {request.job}/{request.step}：{layers_text} 已完成{mode_tag}",
            action=self.action,
            mode=request.mode or "whole",
            work_layer=request.work_layer or (request.layers[0] if request.layers else ""),
            selected_count=len(request.layers) * 16,
        )


class _PreviewCharEditService:
    """无 Genesis 环境下的转圆点字离线预览服务。"""

    def load_context(self, step: Optional[str] = None) -> CharEditContext:
        layers = (
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gbo", "board", "silk_screen", "bottom"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gko", "board", "rout", "none"),
        )
        return CharEditContext(
            job="2P43217A0",
            step=(step or "edit").strip() or "edit",
            layers=layers,
            steps=("orig", "edit", "set", "pnl"),
            work_layer="gto",
            selected_count=12,
        )

    def run(self, request: CharEditRequest) -> CharEditResult:
        from xytd_cam.modules.char_edit import dot_symbol, validate_params

        err = validate_params(request.height, request.dot_diameter, request.spacing, request.direction)
        if err:
            return CharEditResult(False, work_layer=request.work_layer, message=err)
        symbol = dot_symbol(request.dot_diameter)
        work = (request.work_layer or "").strip() or "gto"
        return CharEditResult(
            True,
            work_layer=work,
            processed_chars=4,
            symbol=symbol,
            message=f"预览 · 转圆点字完成（{work}），已处理 4 个字符，圆点符号 {symbol}。",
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
    if factory is None:
        raise SystemExit(f"未知预览目标：{target}")
    return factory(svc.create_tool_service(target)).show_modal()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dock"))
