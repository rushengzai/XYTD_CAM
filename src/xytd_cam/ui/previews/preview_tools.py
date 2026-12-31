"""钻孔、字符与铜皮工具的离线预览服务。"""

from __future__ import annotations

from typing import List, Optional, Tuple
from xytd_cam.contracts import (
    CharEditContext, CharEditRequest, CharEditResult, CharSelectionInfo, CopperContext, CopperRequest, CopperResult,
    LayerMeta,
    DrillAnalysisContext, DrillAnalysisRequest, DrillAnalysisResult, DrillGapPlace,
    DrillResizeContext, DrillResizeLayerInfo, DrillResizeRequest, DrillResizeResult,
    DrillSpacingFinding, SlotTool,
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
            min_gap_place=DrillGapPlace("f01", "", "12.218600", "7.890000", "12.472600", "7.890000", 254.0),
        )

    def load_tools(self, _job: str, _step: str, layer: str) -> Tuple[SlotTool, ...]:
        return tuple(self._tables.get(layer, ()))

    def locate(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        return _PreviewDrillAnalysisService().locate(request)

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
        return _PreviewDrillAnalysisService().clear_ruler(job, step, ruler_layer)

    def apply(self, request: DrillResizeRequest, *, preview=None) -> DrillResizeResult:
        from xytd_cam.modules.drill.resize import compensated_size as compensate_drill_um

        details: List[str] = []
        written: List[str] = []
        has_custom = False
        for pick in request.picks:
            tools = self._tables.get(pick.layer, [])
            tool = next((item for item in tools if item.number == pick.tool_number), None)
            if tool is None:
                continue
            target_um = int(getattr(pick, "target_um", 0) or 0)
            after = target_um or compensate_drill_um(tool.drill_size_um)
            if target_um:
                has_custom = True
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
        if has_custom:
            message = f"{request.step}：{len(written)} 层 {len(details)} 把钻孔刀已按设定目标孔径完成补整"
        else:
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

    def locate(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        has_ruler = bool(request.layer and request.x1 and request.y1 and request.x2 and request.y2)
        ruler = request.ruler_layer or ("xytd_lr_a1b2c3d4" if has_ruler else "")
        try:
            if has_ruler:
                x1, y1, x2, y2 = map(float, (request.x1, request.y1, request.x2, request.y2))
                cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            else:
                cx, cy = float(request.x), float(request.y)
        except (TypeError, ValueError):
            return DrillAnalysisResult(False, request.step, message="定位坐标无效，请重新检测。")
        layer_text = f" {request.layer}" if request.layer else ""
        suffix = f"并绘制虚拟标尺（{ruler}）" if ruler else ""
        return DrillAnalysisResult(
            True, request.step, layer=request.layer, x=f"{cx:.4f}", y=f"{cy:.4f}",
            message=f"已定位{layer_text} 最小孔距位置（x={cx:.4f}, y={cy:.4f} mm）{suffix}",
            ruler_layer=ruler,
        )

    def clear_ruler(self, _job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
        if not ruler_layer:
            return DrillAnalysisResult(True, step, message="当前没有待清除的虚拟标尺。")
        return DrillAnalysisResult(True, step, message=f"已清除虚拟标尺层 {ruler_layer}", ruler_layer="")


class _PreviewCopperScriptService:
    """无 Genesis 环境下的单片处理铜皮/DFM 预览服务。"""

    def __init__(self, action: str) -> None:
        self.action = action

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        from xytd_cam.modules.copper.common import candidate_layer_names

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

    def inspect_selection(self, job: str = "", step: str = "", last_token: str = "") -> CharSelectionInfo:
        token = "gto:12:0123abcd"
        return CharSelectionInfo(
            work_layer="gto", selected_count=12, selection_token=token, changed=last_token != token,
            status="ok", source_kind="strokes", char_count=4, group_count=1,
            height=0.8, dot_diameter=0.12, spacing=0.1, orientation_label="横排 0°",
        )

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
            selection=self.inspect_selection(),
        )

    def run(self, request: CharEditRequest) -> CharEditResult:
        from xytd_cam.modules.char_geometry import dot_symbol, validate_params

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
