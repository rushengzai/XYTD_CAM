"""集中离线预览服务与预览启动入口（零 Genesis 连接，供 --preview 与前端测试复用）。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

from xytd_cam.core.makedwg_layout import smt_output_layers
from xytd_cam.modules.add_mark_smt_plan import compute_mark_smt_corners
from xytd_cam.modules.dock import GROUP_ORDER, TOOLS
from xytd_cam.modules.drill_clearance import compensated_size as compensate_drill_um
from xytd_cam.modules.endhole_plan import calculate_placements as compute_endhole_placements
from xytd_cam.modules.export_format import build_dxf_output_suffix, build_gerber_output_suffix, is_scale_active
from xytd_cam.modules.gold_area_format import format_area_pair
from xytd_cam.modules.output_drl_format import build_drill_filename as format_drill_filename
from xytd_cam.modules.slot_add_one_plan import plan_increment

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
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizeRequest,
    DrillResizeResult,
    DrillSpacingFinding,
    DockToolItem, GEOMETRY_TOOLS, OPERATION_TOOLS, OriginContext, OriginResult,
    EndholeContext,
    EndholeRequest,
    EndholeResult,
    FENGBIAN_TITLES,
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
    NetlistCompareReport,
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
from .tokens import APP_VERSION

from .preview_exports import (
    _PreviewEndholeService, _PreviewFengbianService, _PreviewOutputDrlService, _PreviewOutputDxfService,
    _PreviewOutputGerberService, _PreviewOutputTgzService,
)
from .preview_artwork import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewGoldAreaService,
    _PreviewStretchEdgeService,
)
from .preview_checks import (
    _PreviewDeleteDupHoleService, _PreviewInstallerService, _PreviewLineCheckService,
    _PreviewOriginService, _PreviewRecorderService, _PreviewSlotAddOneService,
)
from .preview_drills import (
    _PREVIEW_RESIZE_TABLES, _PreviewDrillAnalysisService, _PreviewDrillResizeService,
)
from .preview_edits import _PreviewCharEditService, _PreviewCopperScriptService


__all__ = [
    "_PreviewAddMarkSmtService",
    "_PreviewAlignFrameService",
    "_PreviewCharEditService",
    "_PreviewCopperScriptService",
    "_PreviewDeleteDupHoleService",
    "_PreviewDockService",
    "_PreviewDrillAnalysisService",
    "_PreviewDrillResizeService",
    "_PreviewEndholeService",
    "_PreviewFengbianService",
    "_PreviewGoldAreaService",
    "_PreviewInstallerService",
    "_PreviewLineCheckService",
    "_PreviewMockService",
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
        from xytd_cam.core.makedwg_layout import build_layout_preview, clip_smt_outside, resolve_outline_source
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
        clip = clip_smt_outside(request)
        for name in names:
            # 模拟部分层略超出外形边界，便于核对不等尺寸单元的排布
            extra_w = float((sum(map(ord, name)) % 3) * 6)
            extra_h = float((sum(map(ord, name)) % 2) * 5)
            width, height = ((outline_w, outline_h) if clip else
                             (outline_w + extra_w, outline_h + extra_h))
            sizes[name] = (height, width) if rotated else (width, height)
        outline = (outline_h, outline_w) if rotated else (outline_w, outline_h)
        frame_enabled = bool(request.add_frame) and (
            request.frame_config is None or request.frame_config.enabled
        )
        try:
            outline_source = resolve_outline_source(request)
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
            ), message=f"离线模拟尺寸（{outline_source.upper()}）", mirror_mode=request.mirror_mode,
                outline_segments=((0.0, 0.0, 0.8, 0.0), (0.8, 0.0, 0.8, 0.25),
                                  (0.8, 0.25, 1.0, 0.25), (1.0, 0.25, 1.0, 1.0),
                                  (1.0, 1.0, 0.0, 1.0), (0.0, 1.0, 0.0, 0.0)))
        except ValueError as exc:
            return MakeDwgLayoutPreview(False, message=f"排版预览失败：{exc}")

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        variant = getattr(request, "frame_variant", self._frame_variant)
        layers = smt_output_layers(request.step) if variant == "smt" else (f"{request.step}-dwg",)
        self._step = request.step
        frame = f"{request.step}-smt-frame" if variant == "smt" else f"{request.step}-dwg-frame"
        targets = (*layers, frame) if request.add_frame else layers
        created = tuple(name for name in targets if name not in self._outputs)
        self._outputs.update(targets)
        return MakeDwgResult(
            ok=True,
            output_layer=layers[0],
            output_layers=layers,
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

    def list_open_targets(self):
        return (("DEMO_JOB", ("SET", "PNL")),), ("DEMO_JOB", "SET")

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
            **{f"fengbian_{mode}": (lambda m=mode: _PreviewFengbianService(m, simulate_missing=True))
               for mode in FENGBIAN_TITLES},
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
            **{name: (lambda a=name: _PreviewCopperScriptService(a)) for name in COPPER_TOOLS},
        }
        factory = services.get(tool_id)
        if factory is None:
            raise ValueError(f"未找到预览工具：{tool_id}")
        return factory()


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
