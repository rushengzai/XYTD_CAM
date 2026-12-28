"""钻刀尺寸显示、计划刀径和读回复核，不读取或写入宿主刀表。"""

from __future__ import annotations

import logging
from decimal import Decimal, ROUND_HALF_UP
from typing import Sequence, Tuple

from xytd_cam.ui.contracts import SlotTool

SLOT_SHAPE = "slot"


def format_mm(um: float) -> str:
    """整数微米显示三位小数，小数微米保留原始精度，避免取整前后显示相同。"""
    if um > 0 and um != int(um):
        return format(Decimal(str(um)).scaleb(-3), "f")
    return f"{max(0, int(um)) / 1000.0:.3f}"


def effective_drill_size(tool: SlotTool) -> float:
    """落盘应使用的刀径：有计划改动时取新值，否则沿用原值。"""
    return tool.new_drill_size_um if tool.new_drill_size_um > 0 else tool.drill_size_um


def slot_readback_sizes(target: float) -> Tuple[float, ...]:
    """仅为小数槽刀提供一个可解释的回显。计划和写表始终用原目标。"""
    size = Decimal(str(target))
    if size == size.to_integral_value() or size.as_tuple().exponent < -2:
        return (target,)
    mil = (size / Decimal("25.4")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    echoed = (mil * Decimal("25.4")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(echoed - size) == Decimal("0.01") and echoed % 1:
        return target, float(echoed)
    return (target,)


def verify_tool_table(path: str, planned: Sequence[SlotTool], actual: Sequence[SlotTool],
                      phase: str, *, operation: str, logger: logging.Logger) -> None:
    """复核本次计划。刷新得到的 new_drill_size_um 属于下一次预览，不能当成实测值。"""
    if len(actual) != len(planned):
        raise ValueError(f"{path} {phase}刀具数量不一致，期望 {len(planned)}，实际 {len(actual)}。")
    for before, read in zip(planned, actual):
        target = effective_drill_size(before)
        sizes = (target,)
        if (before.changed and before.shape == SLOT_SHAPE
                and Decimal(str(target)) - Decimal(str(before.drill_size_um)) == 2):
            sizes = slot_readback_sizes(target)
        if ((before.number, before.shape, before.finish_size_um) !=
                (read.number, read.shape, read.finish_size_um) or read.drill_size_um not in sizes):
            raise ValueError(
                f"{path} {phase}刀{before.number} 不一致，原 drill_size={before.drill_size_um} µm。"
                f"期望 {before.shape} finish_size={before.finish_size_um} drill_size={target} µm，"
                f"实际刀{read.number} {read.shape} finish_size={read.finish_size_um} "
                f"drill_size={read.drill_size_um} µm。"
            )
        if before.changed:
            logger.info("%s %s %s 刀%d %s finish_size=%s drill_size 原值=%s 期望=%s 实际=%s µm",
                        operation, phase, path, before.number, read.shape, read.finish_size_um,
                        before.drill_size_um, target, read.drill_size_um)


def verify_slot_table(path: str, planned: Sequence[SlotTool], actual: Sequence[SlotTool],
                      phase: str) -> None:
    """保留两个窗口的刷新复核入口及原日志来源。"""
    verify_tool_table(path, planned, actual, phase, operation="槽孔+2",
                      logger=logging.getLogger("xytd_cam.modules.slot_add_one"))
