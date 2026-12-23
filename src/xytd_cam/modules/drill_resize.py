"""钻孔检查与补整。检查与逐孔预演绑定同一份本层数据，确认后按原刀号写回。"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.drill_analysis import DrillAnalysisService
from xytd_cam.modules.drill_big_small import holes_in_layer
from xytd_cam.modules.drill_clearance import (
    GRID as COMPENSATION_GRID_UM, clearances, compensated_size, needs_compensation, parse_holes, select_safe,
    DEFAULT_CLEARANCE_MARGIN_UM, find_min_gap_place, write_order,
)
from xytd_cam.modules.origin_common import fingerprint, require_active
from xytd_cam.modules.drill_table import (
    DrillTableService, ToolTablePlan, format_mm,
)
from xytd_cam.ui.contracts import (
    DrillAnalysisRequest, DrillAnalysisResult,
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizeRequest,
    DrillResizeResult,
    SlotTool,
)

logger = logging.getLogger(__name__)


def plan_compensation(
    tools: Sequence[SlotTool],
    selected_numbers: Sequence[int],
    targets: Optional[Mapping[int, int]] = None,
) -> Tuple[Tuple[SlotTool, ...], Tuple[str, ...]]:
    """返回（补偿后刀具列表, 冲突说明）；冲突非空时调用方必须整体中止。"""
    wanted = {int(number) for number in selected_numbers}
    planned: List[SlotTool] = []
    conflicts: List[str] = []
    for tool in tools:
        if tool.number not in wanted:
            planned.append(tool)
            continue
        target = (targets or {}).get(tool.number, compensated_size(tool.drill_size_um))
        if tool.shape != "hole" or target <= 0:
            conflicts.append(f"刀 {tool.number}：仅可补整目标刀径为正的圆孔刀（{tool.drill_size_um}）。")
            planned.append(tool)
            continue
        if target == tool.drill_size_um:
            planned.append(tool)
            continue
        planned.append(replace(tool, new_drill_size_um=target))

    return tuple(planned), tuple(conflicts)


class DrillResizeService(DrillTableService):
    """按勾选刀具补整本层刀具表。"""

    _operation = "钻孔检查与补整"
    _logger = logger
    _fractional_sizes = True

    def _change_detail(self, layer: str, tool: SlotTool) -> str:
        return (
            f"{layer} 刀{tool.number}：{format_mm(tool.drill_size_um)} → "
            f"{format_mm(tool.new_drill_size_um)} mm"
            f"（{tool.drill_size_um} → {tool.new_drill_size_um} µm）"
        )

    def locate(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        return DrillAnalysisService(self._client, holes_only=True).locate(request)

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
        return DrillAnalysisService(self._client, holes_only=True).clear_ruler(job, step, ruler_layer)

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
            return self._inspect(job, target, steps, include_diameters=True)[0]
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("读取钻孔检查上下文失败")
            return DrillResizeContext(job, step_hint, error_message=str(exc))

    def _features(self, job, step, layer, rows):
        text = self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="mm")
        return parse_holes(layer, rows, text)

    def _with_diameters(self, context, rows_by_layer, matrix=None):
        """仅供界面加载。复用板内读数，其他钻孔层不进入写入快照和选刀范围。"""
        job, step = context.job, context.step
        diameters = []
        try:
            if matrix is None:
                # 孔距检查未通过时，只在同一活动工单、Step 下独立读取刀径。
                require_active(self._client, job, step)
                matrix = self._client.list_layers(job, strict_types=True)
            for name in drill_layers(matrix):
                rows = rows_by_layer.get(name)
                if rows is None and name not in context.unread_layers:
                    try:
                        rows = self._read_rows(job, step, name)
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.warning("统计孔径读取 %s/%s/%s 失败：%s", job, step, name, exc)
                values = None if rows is None else tuple(
                    (number, size) for _, number, _, size in holes_in_layer(name, rows)
                )
                diameters.append((name, values))
            if not context.ready or len(diameters) != len(rows_by_layer):
                require_active(self._client, job, step)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("未能确认 %s/%s 的孔径统计", job, step)
            if context.ready:
                # 单层读取失败已单独记录。会话中断或编辑页已切换时，原检查快照失效。
                return replace(context, snapshot="", error_message=f"请核对工单和 Step 后刷新：{exc}")
            return context
        return replace(context, diameters=tuple(diameters))

    def _inspect(self, job, target, steps, *, include_diameters=False,
                 clearance_margin_um=DEFAULT_CLEARANCE_MARGIN_UM):
        analysis = DrillAnalysisService(self._client, holes_only=True).run(DrillAnalysisRequest(job, target))
        context = DrillResizeContext(job, target, steps, analysis=analysis,
                                     clearance_margin_um=clearance_margin_um)
        if not analysis.ok or analysis.incomplete:
            if include_diameters:
                context = self._with_diameters(context, {})
            return replace(context, error_message=analysis.message or "检查不完整，请刷新。"), {}, {}
        require_active(self._client, job, target)
        matrix = self._client.list_layers(job, strict_metadata=True)
        layers = [m.name for m in matrix if m.layer_type == "drill" and m.context == "board"]
        rows_by_layer = {}
        geometry = {}
        try:
            infos: List[DrillResizeLayerInfo] = []
            tables: List[Tuple[str, Tuple[SlotTool, ...]]] = []
            unread: List[str] = []
            read_errors: List[str] = []
            for layer in layers:
                try:
                    rows = self._read_rows(job, target, layer)
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    logger.warning("钻孔补整读取 %s/%s/%s 刀具表失败", job, target, layer, exc_info=True)
                    unread.append(layer)
                    read_errors.append(f"{layer}：{exc}")
                    infos.append(DrillResizeLayerInfo(layer, 0, 0))
                    continue
                rows_by_layer[layer] = rows
                tools = tuple(row.tool for row in rows)
                tables.append((layer, tools))
                infos.append(DrillResizeLayerInfo(
                    layer,
                    len(tools),
                    sum(1 for tool in tools if tool.drill_size_um > 0),
                ))
            context = replace(context, layers=tuple(infos), tools_by_layer=tuple(tables),
                              unread_layers=tuple(unread), warning_message="；".join((*analysis.notes, *read_errors)))
            if not infos:
                raise ValueError("没有板内钻孔层。")
            if unread:
                cause = "刀具表未读全，无法核对跨层间距，请刷新。" if tables else "读取钻孔层刀具表失败："
                raise ValueError(cause + "；".join(read_errors))
            sr = self._client.do_info(f"-t step -e {job}/{target} -d SR", units="mm")
            if sr.get("gSRstep") != []:
                raise ValueError("无法排除子 Step 钻孔，请在独立单片 Step 检查补整。")
            for name, rows in rows_by_layer.items():
                geometry[name] = self._features(job, target, name, rows)
            require_active(self._client, job, target)
            all_holes = [h for group in geometry.values() for h in group]
            edges = clearances(all_holes, margin_um=clearance_margin_um)
            place = find_min_gap_place(all_holes, target_x_mm=analysis.x, target_y_mm=analysis.y,
                                       expected_um=analysis.min_distance_um, layer_hint=analysis.layer)
            counts = tuple((name, row.tool.number, row.count)
                           for name, rows in rows_by_layer.items() for row in rows)
            snapshot = fingerprint(job, target, layers, rows_by_layer, geometry, analysis.findings)
            context = replace(context, clearances=edges, min_gap_place=place, counts=counts, snapshot=snapshot)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            context = replace(context, error_message=str(exc), snapshot="")
        if include_diameters:
            context = self._with_diameters(context, rows_by_layer, matrix)
        return context, rows_by_layer, geometry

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
        targets = {}
        for pick in request.picks:
            layer = (pick.layer or "").strip()
            try:
                number = int(pick.tool_number)
                target_um = int(getattr(pick, "target_um", 0) or 0)
            except (ValueError, TypeError, OverflowError):
                return DrillResizeResult(False, step, message="刀号或目标孔径无效。")
            key = layer, number
            if target_um < 0 or targets.get(key, target_um) != target_um:
                return DrillResizeResult(False, step, message=f"{layer} T{number} 目标孔径无效或冲突。")
            targets[key] = target_um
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
        skipped: List[str] = []
        current = ""
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DrillResizeResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            require_active(client, job, step)
            context, tables, geometry = self._inspect(job, step, tuple(step_map.values()))
            if not context.ready:
                return DrillResizeResult(False, step, message=context.error_message)
            if not request.snapshot or request.snapshot != context.snapshot or preview is None:
                return DrillResizeResult(False, step, message="检查快照缺失或刀具表、孔位、检查结果已变化，请刷新。")
            requested = {(name, n) for name in layers for n in picks[name]}
            max_expand = max((targets.get((name, t.number), 0) - t.drill_size_um
                              for name, tools in context.tools_by_layer for t in tools), default=0)
            if max_expand > context.clearance_margin_um:
                holes = [h for group in geometry.values() for h in group]
                context = replace(context, clearances=clearances(holes, margin_um=max_expand),
                                  clearance_margin_um=max_expand)
            safe, reasons = select_safe(context, requested, targets=targets)
            if requested != safe:
                return DrillResizeResult(False, step, message="所选刀具不可补整，未写入。"
                                         + "；".join(reasons.values()))
            layers = write_order(context, requested, layers, targets=targets)
            plans: List[ToolTablePlan] = []
            conflicts: List[str] = []
            logger.info("钻孔补整写前检查 %s/%s 层=%s", job, step, layers)
            for name in layers:
                current = name
                rows = tables[name]
                actual_tools = tuple(row.tool for row in rows)
                if preview.get(name) != actual_tools:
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
                overrides = {n: targets[name, n] for n in picks[name] if targets[name, n]}
                planned, layer_conflicts = plan_compensation(actual_tools, picks[name], overrides)
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                plans.append(ToolTablePlan(name, rows, planned))

            if conflicts:
                logger.warning("钻孔补整 %s/%s 写前检查未通过 %s", job, step, conflicts)
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="刀具有误，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="所选刀具均已是 0.05 mm 整数倍或没有可补偿的有效孔径（drill_size>0），未做任何改写。",
                )

            def check_positions(name, rows):
                require_active(client, job, step)
                actual = self._features(job, step, name, rows)
                expected = geometry[name]
                if len(actual) != len(expected) or any(
                        replace(a, diameter=b.diameter) != b for a, b in zip(actual, expected)):
                    raise ValueError(f"{name} 孔位、槽方向或刀号归属已改变。")

            written, details, failure = self._write_plans(job, step, plans, check_positions=check_positions)
        except (OSError, RuntimeError, ValueError, OverflowError, EOFError) as exc:
            logger.exception("钻孔补整 %s/%s/%s 刀具表处理失败", job, step, current)
            return DrillResizeResult(
                False, step, skipped=tuple(skipped),
                message=f"钻孔补整 {job}/{step}/{current} 刀具表处理失败：{exc}。",
            )

        changed = len(details)
        if failure:
            return DrillResizeResult(False, step, written, changed, details, tuple(skipped), failure)

        message = (
            f"{step}：{len(written)} 层 {changed} 把钻孔刀已按 0.05 mm 就近取整"
            f"（补偿后均为 0.05 mm 整数倍）"
        )
        if any(targets.values()):
            message = f"{step}：{len(written)} 层 {changed} 把钻孔刀已按设定目标孔径完成补整"
        if skipped:
            message += f"\n跳过（无需补偿）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        return DrillResizeResult(
            True,
            step,
            written,
            changed,
            details,
            tuple(skipped),
            message,
        )
