"""槽刀加量与回显冲突预判。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import List, Sequence, Tuple

from xytd_cam.modules.drill_tool_rules import SLOT_SHAPE, slot_readback_sizes
from xytd_cam.ui.contracts import SlotTool


def bump_drill_size(value: float) -> float:
    """按 TOOL 的十进制数值加 2 µm，确保 RPC 和写表参数可以无损往返。"""
    if isinstance(value, int):
        return value + 2
    original = Decimal(str(value))
    target = float(original + 2)
    if Decimal(str(target)) - 2 != original:
        raise ValueError(f"槽刀钻径 {value} µm 加 2 µm 后无法保留原始精度。")
    return target


def plan_increment(tools: Sequence[SlotTool]) -> Tuple[Tuple[SlotTool, ...], Tuple[str, ...]]:
    """返回（改后刀具列表, 冲突说明）；冲突非空时调用方必须整体中止。"""
    existing = {tool.drill_size_um for tool in tools if tool.drill_size_um > 0}
    reserved = {}
    planned: List[SlotTool] = []
    conflicts: List[str] = []
    for tool in tools:
        shape = tool.shape.strip().lower()
        if shape != SLOT_SHAPE:
            planned.append(tool)
            continue
        if tool.drill_size_um <= 0:
            conflicts.append(f"刀 {tool.number}：槽孔刀 drill_size 缺失或非正（{tool.drill_size_um}）。")
            planned.append(tool)
            continue
        target = bump_drill_size(tool.drill_size_um)
        sizes = slot_readback_sizes(target)
        collision = next((size for size in sizes if size in existing
                          or reserved.get(size, target) != target), None)
        if collision is not None:
            conflicts.append(f"刀 {tool.number}：{tool.drill_size_um} → {target} µm，"
                             f"目标或换算回显 {collision} µm 与同层刀径重复。")
            planned.append(tool)
            continue
        for size in sizes:
            reserved[size] = target
        planned.append(replace(tool, new_drill_size_um=target))
    return tuple(planned), tuple(conflicts)
