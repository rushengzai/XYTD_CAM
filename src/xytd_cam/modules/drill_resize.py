"""钻孔补整（钻孔补偿）：将勾选的非 50 µm（0.05 mm）整数倍钻孔刀向上补整，并按主仓安全引擎全字段写回与复核。"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisCommunicationError, StepService
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.slot_add_one import (
    _Row,
    _add_params,
    _check_dimensions,
    _local_tool_rows,
    _verify_preserved_fields,
    effective_drill_size,
    verify_slot_table,
)
from xytd_cam.ui.contracts import (
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizeRequest,
    DrillResizeResult,
    SlotTool,
)

logger = logging.getLogger(__name__)

# 钻孔孔径进制：0.05 mm = 50 µm，补偿后必须落在该整数倍上
COMPENSATION_GRID_UM = 50


def needs_compensation(drill_um: int) -> bool:
    """原孔径不是 0.05 mm 整数倍（且为正）时才需要向上补偿。"""
    um = int(drill_um)
    return um > 0 and um % COMPENSATION_GRID_UM != 0


def compensated_size(drill_um: int) -> int:
    """补偿后刀径 = 不小于原孔径的最小 0.05 mm（50 µm）整数倍；已是整数倍则保持原值。"""
    um = int(drill_um)
    if um <= 0:
        return um
    return ((um + COMPENSATION_GRID_UM - 1) // COMPENSATION_GRID_UM) * COMPENSATION_GRID_UM


def plan_compensation(
    tools: Sequence[SlotTool],
    selected_numbers: Sequence[int],
) -> Tuple[Tuple[SlotTool, ...], Tuple[str, ...]]:
    """返回（补偿后刀具列表, 冲突说明）；冲突非空时调用方必须整体中止。"""
    wanted = {int(number) for number in selected_numbers}
    planned: List[SlotTool] = []
    conflicts: List[str] = []
    for tool in tools:
        if tool.number not in wanted:
            planned.append(tool)
            continue
        if tool.drill_size_um <= 0:
            conflicts.append(f"刀 {tool.number}：drill_size 缺失或非正（{tool.drill_size_um}）。")
            planned.append(tool)
            continue
        target = compensated_size(tool.drill_size_um)
        if target == tool.drill_size_um:
            planned.append(tool)
            continue
        planned.append(replace(tool, new_drill_size_um=target))

    # 以补偿后的最终刀径判定同层撞径（含多把刀同时向上取整到同一档，以及与同层已有未选刀撞径）
    by_final: Dict[int, List[SlotTool]] = {}
    for tool in planned:
        final_size = effective_drill_size(tool)
        if final_size > 0:
            by_final.setdefault(final_size, []).append(tool)
    for size, group in by_final.items():
        if len(group) <= 1:
            continue
        for tool in group:
            if tool.changed:
                conflicts.append(
                    f"刀 {tool.number}：{tool.drill_size_um} → {size} µm 与同层已有/其它刀补偿后刀径重复。"
                )
    return tuple(planned), tuple(conflicts)


def format_mm(um: int) -> str:
    """微米整数换算成三位小数的毫米文本。"""
    return f"{max(0, int(um)) / 1000.0:.3f}"


class DrillResizeService(StepService):
    """读取各钻孔层本层刀具表，按勾选刀具安全重建刀具表并执行全字段写后复核。"""

    # ---------- 读取 ----------

    def _read_rows(
        self,
        job: str,
        step: str,
        layer: str,
        planned: Optional[Sequence[SlotTool]] = None,
    ) -> Tuple[_Row, ...]:
        info = self._client.do_info(f"-t layer -e {job}/{step}/{layer} -d TOOL", units="mm")
        rows = _local_tool_rows(info)
        tools = tuple(row.tool for row in rows)
        _check_dimensions(info, planned if planned is not None else tools)
        if planned is not None:
            verify_slot_table(f"{job}/{step}/{layer}", planned, tools, "写后复核")
        return rows

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        rows = self._read_rows((job or "").strip(), (step or "").strip(), (layer or "").strip())
        return tuple(row.tool for row in rows)

    def load_context(self, step: Optional[str] = None) -> DrillResizeContext:
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job,
                self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job,
                active_step,
                preferred=requested,
                strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return DrillResizeContext(
                    job,
                    requested,
                    steps,
                    error_message=f"工单 {job} 中不存在 Step {requested}。",
                )
            step_hint = target
            infos: List[DrillResizeLayerInfo] = []
            tables: List[Tuple[str, Tuple[SlotTool, ...]]] = []
            unread: List[str] = []
            read_errors: List[str] = []
            for layer in drill_layers(self._client.list_layers(job)):
                try:
                    rows = self._read_rows(job, target, layer)
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("钻孔补整读取 %s/%s/%s 刀具表失败", job, target, layer, exc_info=True)
                    unread.append(layer)
                    read_errors.append(f"{layer}：{exc}")
                    infos.append(DrillResizeLayerInfo(layer, 0, 0))
                    continue
                tools = tuple(row.tool for row in rows)
                tables.append((layer, tools))
                infos.append(DrillResizeLayerInfo(
                    layer,
                    len(tools),
                    sum(1 for tool in tools if tool.drill_size_um > 0),
                ))
            if not infos:
                return DrillResizeContext(
                    job,
                    target,
                    steps,
                    (),
                    error_message="当前料号没有钻孔层（矩阵 layer_type=drill），无法钻孔补整。",
                )
            if unread and not tables:
                return DrillResizeContext(
                    job,
                    target,
                    steps,
                    tuple(infos),
                    (),
                    error_message="读取钻孔层刀具表失败：" + "；".join(read_errors),
                    unread_layers=tuple(unread),
                    warning_message="读取失败的层：" + "；".join(read_errors),
                )
            warning = ("以下钻孔层刀具表读取失败，已跳过加载（请核对后刷新）：" + "；".join(read_errors)) if unread else ""
            return DrillResizeContext(
                job,
                target,
                steps,
                tuple(infos),
                tuple(tables),
                unread_layers=tuple(unread),
                warning_message=warning,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取钻孔补整上下文失败")
            return DrillResizeContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def apply(
        self,
        request: DrillResizeRequest,
        *,
        preview: Optional[Mapping[str, Tuple[SlotTool, ...]]] = None,
    ) -> DrillResizeResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        if not job or not step:
            return DrillResizeResult(False, step, message="请提供有效的工单与 Step。")

        picks: Dict[str, List[int]] = {}
        for pick in request.picks:
            layer = (pick.layer or "").strip()
            number = int(pick.tool_number)
            if not layer:
                return DrillResizeResult(False, step, message="勾选的刀具缺少所属钻孔层。")
            if number <= 0:
                return DrillResizeResult(False, step, message=f"{layer} 的刀号 {number} 无效。")
            numbers = picks.setdefault(layer, [])
            if number not in numbers:
                numbers.append(number)
        if not picks:
            return DrillResizeResult(False, step, message="请至少勾选一把需要补偿的刀具。")
        layers = tuple(picks.keys())

        client = self._client
        written: List[str] = []
        skipped: List[str] = []
        details: List[str] = []
        changed = 0
        current = ""
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DrillResizeResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            known = set(drill_layers(client.list_layers(job)))
            unknown = [name for name in layers if name not in known]
            if unknown:
                return DrillResizeResult(
                    False,
                    step,
                    message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )

            # 1) 全量预读 + 校验：任何冲突、快照漂移或属性不可写都在写入前中止，保证零残留
            plans: List[Tuple[str, Tuple[_Row, ...], Tuple[SlotTool, ...]]] = []
            conflicts: List[str] = []
            logger.info("钻孔补整写前检查 %s/%s 层=%s", job, step, layers)
            for name in layers:
                current = name
                rows = self._read_rows(job, step, name)
                actual_tools = tuple(row.tool for row in rows)
                if preview is not None and preview.get(name) != actual_tools:
                    logger.warning(
                        "钻孔补整 %s/%s/%s 写前刀具表已变化 预览=%s 实际=%s",
                        job,
                        step,
                        name,
                        preview.get(name),
                        actual_tools,
                    )
                    return DrillResizeResult(
                        False,
                        step,
                        message=f"{job}/{step}/{name} 刀具表已变化，未写入任何层。请刷新并核对最新刀径。",
                    )
                known_tools = {row.tool.number for row in rows}
                missing = [number for number in picks[name] if number not in known_tools]
                if missing:
                    conflicts.append(
                        f"{name}：刀具表不存在刀号 {'、'.join(str(n) for n in missing)}。"
                    )
                    continue
                planned, layer_conflicts = plan_compensation(actual_tools, picks[name])
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                for row, tool in zip(rows, planned):
                    _add_params(row, tool)  # 任一属性不可写时，先于首层 tools_tab_reset 中止。
                plans.append((name, rows, planned))

            if conflicts:
                logger.warning("钻孔补整 %s/%s 写前检查未通过 %s", job, step, conflicts)
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="补偿后会与同层已有刀径重复或刀具有误，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="所选刀具均已是 0.05 mm 整数倍或没有可补偿的有效孔径（drill_size>0），未做任何改写。",
                )

            # 2) 在 working_units("mm") 保护块内完成逐层写前复核、写入与写后全字段复核
            client.open_step(job, step)
            unit_errors: List[str] = []
            failure = ""
            phase = "单位检查"
            current = plans[0][0]
            try:
                with client.working_units("mm", unit_errors):
                    for name, rows, planned in plans:
                        current = name
                        phase = "写前复核"
                        if self._read_rows(job, step, name) != rows:
                            raise ValueError("本层刀具表已变化，未重建该层。请刷新并核对。")
                        phase = "重建刀具表"
                        self._write_table(name, rows, planned)
                        written.append(name)
                        phase = "写后复核"
                        actual = self._read_rows(job, step, name, planned)
                        _verify_preserved_fields(rows, actual)
                        for tool in planned:
                            if tool.changed:
                                details.append(
                                    f"{name} 刀{tool.number}：{format_mm(tool.drill_size_um)} → "
                                    f"{format_mm(tool.new_drill_size_um)} mm"
                                    f"（{tool.drill_size_um} → {tool.new_drill_size_um} µm）"
                                )
                                changed += 1
                    phase = "单位恢复"
            except (OSError, RuntimeError, ValueError, EOFError) as exc:
                failure = f"{job}/{step}/{current} {phase}失败：{exc}"
                logger.exception("钻孔补整 %s，已下发层=%s", failure, written)

            messages = [text for text in (failure, *unit_errors) if text]
            if messages:
                if written:
                    messages.append(f"已下发写入的层：{'、'.join(written)}。")
                messages.append("已停止后续操作。请先核对 Genesis 刀具表，不要重复执行。")
                return DrillResizeResult(
                    False,
                    step,
                    tuple(written),
                    changed,
                    tuple(details),
                    tuple(skipped),
                    "\n".join(messages),
                )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("钻孔补整 %s/%s/%s 失败，已下发层=%s", job, step, current, written)
            warning = "请先核对 Genesis 刀具表，不要重复执行。" if written else ""
            return DrillResizeResult(
                False,
                step,
                tuple(written),
                changed,
                tuple(details),
                tuple(skipped),
                f"钻孔补整 {job}/{step}/{current} 刀具表处理失败：{exc}。{warning}",
            )

        message = (
            f"{step}：{len(written)} 层 {changed} 把钻孔刀已按 0.05 mm 进制向上补偿"
            f"（补偿后均为 0.05 mm 整数倍）"
        )
        if skipped:
            message += f"\n跳过（无需补偿）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        return DrillResizeResult(
            True,
            step,
            tuple(written),
            changed,
            tuple(details),
            tuple(skipped),
            message,
        )

    def _write_table(
        self,
        layer: str,
        rows: Sequence[_Row],
        planned: Sequence[SlotTool],
    ) -> None:
        com = self._client.checked_com
        com("tools_tab_reset")
        for row, tool in zip(rows, planned):
            com("tools_tab_add", **_add_params(row, tool))
        try:
            com("tools_set", layer=layer, thickness=0, slots="yes", user_params="")
        except (GenesisCommunicationError, OSError, EOFError) as exc:
            raise RuntimeError(f"{layer} 的 tools_set 未收到完整回复，写入结果未知：{exc}") from exc
