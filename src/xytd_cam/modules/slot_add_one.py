"""槽孔刀径增加 2 µm，保留 finish_size 和圆孔刀。重建刀具表前须完成全部层的冲突检查。"""

from __future__ import annotations

import logging
from dataclasses import replace
from decimal import Decimal
from typing import List, Mapping, Optional, Sequence, Tuple

from xytd_cam.modules.drill.table import (
    DrillTableService, ToolTablePlan, parse_tool_rows, SLOT_SHAPE,
    effective_drill_size, slot_readback_sizes, verify_slot_table,
)
from xytd_cam.contracts import (
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult,
    SlotLayerInfo, SlotTool,
)

__all__ = [
    "SlotAddOneService", "bump_drill_size", "plan_increment", "parse_tool_rows", "effective_drill_size",
    "slot_readback_sizes", "verify_slot_table",
]

logger = logging.getLogger(__name__)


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


class SlotAddOneService(DrillTableService):
    _operation = "槽孔+2"
    _logger = logger
    _fractional_sizes = True

    def _change_detail(self, layer: str, tool: SlotTool) -> str:
        return f"{layer} 刀{tool.number}：{tool.drill_size_um} → {tool.new_drill_size_um} µm"

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        rows = self._read_rows((job or "").strip(), (step or "").strip(), (layer or "").strip())
        tools, _ = plan_increment([row.tool for row in rows])
        return tools

    def load_context(self, step: Optional[str] = None) -> SlotAddOneContext:
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job, self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested, strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return SlotAddOneContext(job, requested, steps,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
            step_hint = target
            tables = []
            infos: List[SlotLayerInfo] = []
            for layer in self._client.list_layers(job):
                if layer.layer_type.strip().lower() != "drill":
                    continue
                try:
                    rows = self._read_rows(job, target, layer.name)
                    tables.append((layer.name, plan_increment([row.tool for row in rows])[0]))
                except (OSError, RuntimeError, ValueError):
                    # 不向 tools_by_layer 填入空表，窗口据此区分读取失败和确实没有刀具。
                    logger.warning("槽孔+2 读取 %s/%s/%s 刀具表失败", job, target, layer.name, exc_info=True)
                    rows = ()
                infos.append(SlotLayerInfo(
                    layer.name, len(rows), sum(1 for row in rows if row.tool.shape == SLOT_SHAPE),
                ))
            return SlotAddOneContext(job, target, steps, tuple(infos),
                                     tuple(info.name for info in infos if info.slot_count), tools_by_layer=tuple(tables))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取槽孔+2 上下文失败")
            return SlotAddOneContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def apply(self, request: SlotAddOneRequest, *,
              preview: Optional[Mapping[str, Tuple[SlotTool, ...]]] = None) -> SlotAddOneResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return SlotAddOneResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return SlotAddOneResult(False, step, message="请至少勾选一个钻孔层。")

        client = self._client
        skipped: List[str] = []
        current = ""
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return SlotAddOneResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            drill_layers = {layer.name for layer in client.list_layers(job)
                            if layer.layer_type.strip().lower() == "drill"}
            unknown = [name for name in layers if name not in drill_layers]
            if unknown:
                return SlotAddOneResult(
                    False, step, message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )

            # 1) 全量预读 + 校验：任何冲突都在写入前中止，保证零残留
            plans: List[ToolTablePlan] = []
            conflicts: List[str] = []
            logger.info("槽孔+2 写前检查 %s/%s 层=%s", job, step, layers)
            for name in layers:
                current = name
                rows = self._read_rows(job, step, name)
                planned, layer_conflicts = plan_increment([row.tool for row in rows])
                if preview is not None and preview.get(name) != planned:
                    logger.warning("槽孔+2 %s/%s/%s 写前刀具表已变化 预览=%s 实际=%s",
                                   job, step, name, preview.get(name), planned)
                    return SlotAddOneResult(False, step, message=(
                        f"{job}/{step}/{name} 刀具表已变化，未写入任何层。请刷新并核对最新刀径。"))
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                plans.append(ToolTablePlan(name, rows, planned))

            if conflicts:
                logger.warning("槽孔+2 %s/%s 写前检查未通过 %s", job, step, conflicts)
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="刀径改写后会与同层已有刀径重复，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                logger.warning("槽孔+2 %s/%s 未找到槽孔刀，跳过层=%s", job, step, skipped)
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="所选钻孔层内没有 shape=slot 的槽孔刀，未做任何改写。",
                )

            written, details, failure = self._write_plans(job, step, plans)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("槽孔+2 %s/%s/%s 刀具表处理失败", job, step, current)
            return SlotAddOneResult(False, step, skipped=tuple(skipped),
                                    message=f"槽孔+2 {job}/{step}/{current} 刀具表处理失败：{exc}。")

        changed = len(details)
        if failure:
            return SlotAddOneResult(False, step, written, changed, details, tuple(skipped), failure)

        message = f"{job}/{step}：{len(written)} 层 {changed} 把槽孔刀的刀径已 +2 µm"
        if skipped:
            message += f"\n跳过（无槽孔刀）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        return SlotAddOneResult(True, step, written, changed, details,
                                tuple(skipped), message)
