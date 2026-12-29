"""单只处理铜皮/DFM 八入口统一服务分派入口。

所有八个工具共享活体工单防呆、command_scope、metric_units、断管警示与收尾不吞错底座，
具体工艺分别委托给 copper_dfm / copper_separate / copper_mesh / copper_smooth 模块实现。
"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.core.genesis_transport import GenesisCommunicationError
from xytd_cam.modules.copper_common import (
    COPPER_TOOLS,
    MODE_PARTIAL,
    MODE_WHOLE,
    TOOL_DEFS,
    candidate_layer_names,
    normalize_layers,
    pool_empty_message,
    pool_label,
    read_copper_layers,
    require_copper_targets,
    validate_command_tokens,
    verify_active_context,
)
from xytd_cam.modules.copper_dfm import dfm_parameters, run_dfm_action
from xytd_cam.modules.copper_mesh import detect_selected_layers, mesh_parameters, run_mesh_action
from xytd_cam.modules.copper_separate import run_separate_action, separation_suffix
from xytd_cam.modules.copper_smooth import run_smooth_action, smooth_parameters
from xytd_cam.ui.contracts import CopperContext, CopperRequest, CopperResult

logger = logging.getLogger(__name__)

__all__ = ["COPPER_TOOLS", "CopperScriptService"]


class CopperScriptService(StepService):
    """单只处理铜皮/DFM 八入口统一 RPC 服务（仅公开 load_context 与 run）。"""

    def __init__(
        self,
        client: GenesisClient,
        job: Optional[str] = None,
        step: Optional[str] = None,
        *,
        action: str = "",
    ) -> None:
        super().__init__(client, job, step)
        self.action = action if action in TOOL_DEFS else ""

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        job = step_hint = ""
        try:
            if self._job is None and self._step is None:
                job, active_step = self._client.get_active_context(live=True)
            else:
                job, active_step = self._client.resolve_context(
                    self._job,
                    self._step,
                    error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
                )
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested, strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return CopperContext(
                    job, requested, steps,
                    error_message=f"工单 {job} 中不存在 Step {requested}。",
                )
            step_hint = target
            layers = read_copper_layers(self._client, job)
            candidates = candidate_layer_names(self.action, layers)
            work = self._optional_work_layer(candidates)
            error = ""
            if self.action not in TOOL_DEFS:
                error = "未指定有效的铜皮/DFM 工具入口。"
            elif not candidates:
                error = pool_empty_message(self.action)
            return CopperContext(job, target, steps, layers, work, candidates, error)
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            logger.exception("读取铜皮工具上下文失败")
            return CopperContext(job, step_hint, error_message=str(exc).strip() or type(exc).__name__)

    def _optional_work_layer(self, candidates: Sequence[str]) -> str:
        # 工作层仅用于预选，不为读取它切换编辑页。
        binding = getattr(self._client, "_runner_job", None)
        if binding is not None and binding.mode == "readonly_entity":
            return ""
        try:
            status, answer = self._client.com("get_work_layer")
        except GenesisCommunicationError:
            raise
        except RuntimeError:
            return ""
        live_work = (answer or "").strip() if status == "0" else ""
        return next((name for name in candidates if name.casefold() == live_work.casefold()), "")

    def run(self, request: CopperRequest) -> CopperResult:
        definition = TOOL_DEFS.get(self.action)
        if not definition:
            return CopperResult(False, "未指定有效的铜皮/DFM 工具入口。")
        title = str(definition["title"])
        job, step = (request.job or "").strip(), (request.step or "").strip()
        if not job or not step:
            return CopperResult(False, "请提供有效的工单与 Step。", action=self.action)
        if self.action != (request.action or "").strip():
            return CopperResult(False, "工具入口与请求不一致。", action=self.action)

        mode = (request.mode or MODE_WHOLE).strip()
        if mode not in definition["modes"]:
            return CopperResult(False, f"{title}不支持执行模式：{mode}。", action=self.action)

        raw_layers = normalize_layers(request.layers)
        if not raw_layers and request.work_layer and request.work_layer.strip():
            raw_layers = (request.work_layer.strip(),)
        selection_driven = mode == MODE_PARTIAL and not raw_layers and not (request.work_layer or "").strip()
        if not raw_layers and not selection_driven:
            return CopperResult(
                False, f"请至少勾选一个要处理的{pool_label(self.action)}。",
                action=self.action, mode=mode,
            )

        kind = definition["kind"]
        try:
            validate_command_tokens(job, step, *raw_layers)
            # 在打开编辑页前拒绝无效参数；独立工艺入口也使用同一组解析规则。
            if kind == "dfm":
                dfm_parameters(self.action, request)
            elif kind == "separate":
                separation_suffix(request.suffix, raw_layers)
            elif kind == "smooth":
                smooth_parameters(request)
            else:
                mesh_parameters(self.action, request)
        except ValueError as exc:
            return CopperResult(False, str(exc).strip() or type(exc).__name__, action=self.action, mode=mode)

        client = self._client
        notes: List[str] = []
        errors: List[str] = []
        selected = 0
        raw_echo = ""
        attempted = False
        failure = ""
        targets: Tuple[str, ...] = raw_layers

        try:
            if self._job is None and self._step is None:
                verify_active_context(client, job, step, check_step=False)
            steps = client.list_steps(job)
            step_map = {name.lower(): name for name in steps}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return CopperResult(
                    False, f"工单 {job} 中不存在 Step {step}。",
                    action=self.action, mode=mode,
                )
            step = actual_step
            matrix = read_copper_layers(client, job)
            pool = candidate_layer_names(self.action, matrix)
            if not pool:
                return CopperResult(False, pool_empty_message(self.action), action=self.action, mode=mode)
            if not selection_driven:
                targets = self._resolve_targets(raw_layers, pool)

            with client.command_scope(errors):
                client.open_step(job, step)
                if selection_driven or (self._job is None and self._step is None):
                    verify_active_context(client, job, step, check_step=True)
                if selection_driven:
                    status, answer = client.com("get_work_layer")
                    live_work = (answer or "").strip()
                    if status != "0" or not live_work:
                        raise ValueError("请先在 Genesis 激活目标工作层。")
                    if live_work.lower().startswith("xytd_"):
                        raise ValueError(f"当前工作层 {live_work} 为工具临时层，请切换到业务图层后再试。")
                    matched_work = next((n for n in pool if n.casefold() == live_work.casefold()), "")
                    if not matched_work:
                        raise ValueError(f"当前工作层 {live_work} 不在当前料号矩阵中，请刷新后重试。")
                    if matched_work not in detect_selected_layers(client, job, step, (matched_work,)):
                        raise ValueError(f"请先在 Genesis 当前工作层 {matched_work} 点选或框选要转换的图元。")
                    targets = (matched_work,)
                require_copper_targets(client, job, self.action, targets)

                def guard_units() -> None:
                    verify_active_context(client, job, step, check_step=True)

                with client.metric_units(errors, guard=guard_units):
                    if kind == "dfm":
                        raw_echo, attempted, failure = run_dfm_action(
                            client, job, step, self.action, targets, request, notes, errors,
                        )
                    elif kind == "separate":
                        selected, attempted, failure = run_separate_action(
                            client, job, step, self.action, targets, request, notes, errors,
                        )
                    elif kind == "smooth":
                        selected, attempted, failure = run_smooth_action(
                            client, job, step, targets, request, notes, errors,
                        )
                    else:
                        selected, attempted, failure = run_mesh_action(
                            client, job, step, self.action, targets, mode, request, notes, errors,
                        )
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            logger.exception("铜皮工具执行失败")
            if failure:
                errors.append(str(exc).strip() or type(exc).__name__)
            else:
                failure = str(exc).strip() or type(exc).__name__

        if client.communication_failed:
            errors.append(f"通信中断，请核对 {step} 的单位、工作层、显示层、影响层与临时层")

        target_summary = f"{job}/{step}：{'、'.join(targets)}"
        mode_tag = "（局部）" if mode == MODE_PARTIAL else "（整板）"
        if failure:
            message = f"{title}失败：{failure}"
        else:
            message = f"{target_summary} {title}已完成{mode_tag}"
            if selected:
                message += f"，处理图元 {selected} 处"

        if failure and attempted:
            message += f"\n{target_summary} 可能已部分处理，请核对 Genesis 现场，不要重复执行。"
        if errors:
            message += "\n收尾失败：" + "；".join(errors)
            if not failure and attempted:
                message += "\n写入未回滚，请核对现场，不要重复执行。"
        if raw_echo and not failure:
            message += f"\nGenesis 回显：{raw_echo}"
        if notes:
            message += "\n" + "\n".join(notes)

        return CopperResult(
            ok=not failure and not errors,
            message=message,
            action=self.action,
            mode=mode,
            work_layer=(request.work_layer or "").strip() or (targets[0] if targets else ""),
            selected_count=selected,
            cleanup_notes=tuple(notes + errors),
        )

    def _resolve_targets(self, layers: Sequence[str], pool: Sequence[str]) -> Tuple[str, ...]:
        available = set(pool)
        unknown = [name for name in layers if name not in available]
        if unknown:
            raise ValueError(f"目标层不是有效{pool_label(self.action)}：{'、'.join(unknown)}")
        selected_set = set(layers)
        return tuple(name for name in pool if name in selected_set)
