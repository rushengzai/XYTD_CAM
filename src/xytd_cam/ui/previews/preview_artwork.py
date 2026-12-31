"""Preview artwork."""

from __future__ import annotations

from dataclasses import replace
from typing import Optional
from xytd_cam.contracts import (
    AddMarkSmtContext, AddMarkSmtRequest, AddMarkSmtResult, AlignFrameContext, AlignFrameLine,
    AlignFrameRequest, AlignFrameResult, GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta,
    ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult, MarkSmtLayerTarget,
    StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult,
)


class _PreviewAlignFrameService:
    """无 Genesis 环境下的对齐模板框预览服务。"""

    def __init__(self, mode: str = "grow") -> None:
        self._mode = mode

    def load_context(self, step: Optional[str] = None) -> AlignFrameContext:
        steps = ("orig", "edit", "set", "pnl")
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
        return self._ready_context(mode, step, steps)

    @staticmethod
    def _ready_context(mode: str, step: Optional[str], steps: tuple[str, ...]) -> AlignFrameContext:
        lines = (
            AlignFrameLine(5, 0.0, 0.0, 350.0, False),
            AlignFrameLine(7, 250.0, 0.0, 350.0, True),
        )
        spec_layers = ("t", "b", "gto", "gbo", "gts", "gbs", "ly1", "ly2")
        break_layers = ("ct", "cb", "ym-1", "ym-2")
        sample = "250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW"
        reference_layers = ("f01", "gko", *spec_layers, *break_layers)

        shrink = mode == "shrink"
        frame_layers = ("0", "2", "3", "b", "gko", "t") if shrink else ("mk",)
        width, delta_x = (260.0, 10.0) if mode in ("widen", "widen_only") else (250.0, 0.0)
        if shrink:
            height, delta_y = 280.0, -70.0
        elif mode in ("widen_only", "aligned"):
            height, delta_y = 350.0, 0.0
        else:
            height, delta_y = 645.0, 295.0

        return AlignFrameContext(
            job="2S43484A0",
            step=step or "pnl",
            frame_layer="mk",
            frame_layer_exists=not shrink,
            profile_width=width,
            profile_height=height,
            profile_ymin=0.0,
            profile_ymax=height,
            template_height=350.0,
            template_ymax=350.0,
            delta_y=delta_y,
            board_layer_count=10,
            all_layer_count=31 if shrink else 18,
            reference_layers=reference_layers,
            frame_layers=frame_layers,
            vertical_lines=lines * len(frame_layers),
            ready=True,
            already_aligned=mode == "aligned",
            detected_pcs=8 if shrink else 10,
            spec_text_layers=spec_layers,
            break_text_layers=break_layers,
            current_spec_sample=sample,
            steps=steps,
            profile_xmin=0.0,
            profile_xmax=width,
            template_width=250.0,
            template_xmax=250.0,
            delta_x=delta_x,
            horizontal_line_count=2 * len(frame_layers),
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
            MarkSmtLayerTarget("outline", "gko", True, "r2000", "r1000", False, add_frame=True),
            MarkSmtLayerTarget("outline", "mk", True, "r2000", "r1000", False),
        )
        mode = "set" if step == "set" else ("non-set" if step and step != "set" else self._mode)
        if mode == "missing":
            return AddMarkSmtContext(
                job="2S43484A0",
                step=step or "set",
                targets=tuple(replace(t, exists=False) for t in targets),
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
        from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners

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
        matched = [target for target in ctx.targets if target.exists]
        total = sum(
            len(corners) * (1 + bool(target.mark_symbol) + 2 * (request.include_labels and target.add_labels))
            for target in matched
        )
        has_frame = request.add_gko_frame and any(target.add_frame for target in matched)
        if has_frame:
            total += 4
        frame_note = "（含 gko 外形框 4 条 r1 线）" if has_frame else ""
        return AddMarkSmtResult(
            ok=True,
            written_layers=ctx.matched_layers,
            skipped_layers=ctx.missing_layers,
            corners=corners,
            total_features=total,
            message=f"预览完成：已向 {len(matched)} 层写入 MARK/SMT，共 {total} 个图元{frame_note}。",
        )


class _PreviewImpedanceService:
    """展示当前选区与一处仅改线宽的定位结果。"""

    def load_context(self, step: Optional[str] = None) -> ImpedanceContext:
        return ImpedanceContext("DEMO_JOB", step or "edit", "diff", "preview", 46, 4)

    def run(self, request: ImpedanceRequest) -> ImpedanceResult:
        place = ImpedancePlace(request.job, request.step, request.work_layer, 20., 15., "过渡空间不足，此段仅改宽")
        return ImpedanceResult(True, "预览完成，3 对已调整，1 对部分调整", (place,))

    def locate(self, place: ImpedancePlace) -> str:
        return f"预览定位 X {place.x:.3f}  Y {place.y:.3f} mm"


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
        from xytd_cam.modules.gold_area import format_area_pair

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
