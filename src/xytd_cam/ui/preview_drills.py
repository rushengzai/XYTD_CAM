"""Preview drills."""

from __future__ import annotations

from typing import List, Optional, Tuple
from xytd_cam.modules.drill_resize import compensated_size as compensate_drill_um
from .contracts import (
    DrillAnalysisContext, DrillAnalysisRequest, DrillAnalysisResult, DrillBigSmallContext,
    DrillBigSmallRequest, DrillBigSmallResult, DrillResizeContext, DrillResizeLayerInfo,
    DrillResizeRequest, DrillResizeResult, DrillSpacingFinding, SlotTool,
)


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
