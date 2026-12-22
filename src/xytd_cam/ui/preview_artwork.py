"""Preview artwork."""

from __future__ import annotations

from typing import Optional
from xytd_cam.modules.gold_area import format_area_pair
from .add_mark_smt_window import compute_mark_smt_corners
from .contracts import (
    AddMarkSmtContext, AddMarkSmtRequest, AddMarkSmtResult, AlignFrameContext, AlignFrameLine,
    AlignFrameRequest, AlignFrameResult, GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta,
    MarkSmtLayerTarget,
    StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult,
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
        if mode == "widen":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=True,
                profile_width=260.0,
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
                profile_xmin=0.0,
                profile_xmax=260.0,
                template_width=250.0,
                template_xmax=250.0,
                delta_x=10.0,
                horizontal_line_count=2,
            )
        if mode == "widen_only":
            return AlignFrameContext(
                job="2S43484A0",
                step=step or "pnl",
                frame_layer="mk",
                frame_layer_exists=True,
                profile_width=260.0,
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
                already_aligned=False,
                detected_pcs=10,
                spec_text_layers=spec_layers,
                break_text_layers=break_layers,
                current_spec_sample=sample,
                steps=steps,
                profile_xmin=0.0,
                profile_xmax=260.0,
                template_width=250.0,
                template_xmax=250.0,
                delta_x=10.0,
                horizontal_line_count=2,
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
                profile_xmin=0.0,
                profile_xmax=250.0,
                template_width=250.0,
                template_xmax=250.0,
                delta_x=0.0,
                horizontal_line_count=2,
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
                profile_xmin=0.0,
                profile_xmax=250.0,
                template_width=250.0,
                template_xmax=250.0,
                delta_x=0.0,
                horizontal_line_count=2 * len(frame_layers),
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
            profile_xmin=0.0,
            profile_xmax=250.0,
            template_width=250.0,
            template_xmax=250.0,
            delta_x=0.0,
            horizontal_line_count=2,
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
