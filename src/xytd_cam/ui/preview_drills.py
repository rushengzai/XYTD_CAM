"""Preview drills."""

from __future__ import annotations

from typing import List, Optional, Tuple
from xytd_cam.contracts import (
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
