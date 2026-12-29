"""铜皮八入口服务分派、DFM 检查表及加泪滴、填充网络间隙与倒角工艺。"""

from __future__ import annotations

import logging
from contextlib import ExitStack
from typing import Callable, List, Optional, Sequence, Tuple

from xytd_cam.contracts import CopperContext, CopperRequest, CopperResult, LayerMeta
from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.core.genesis_transport import GenesisCommunicationError
from xytd_cam.modules.copper.common import (
    CHAMFER_RADIUS_MAX, COPPER_TOOLS, DEFAULT_CHAMFER_RADIUS, DEFAULT_GAP_SIZE, DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE, FILL_GAP_SIZE_MAX, MODE_PARTIAL, MODE_WHOLE, TEARDROP_HOLE_SPACING_MAX,
    TEARDROP_SPACING_MAX, TOOL_DEFS, candidate_layer_names, cleanup_command, cleanup_layers, clip_text,
    copper_layer_names, ensure_layers_absent, normalize_layers, parse_positive_number,
    pool_empty_message, pool_label, read_copper_layers, require_copper_targets, separation_suffix,
    validate_command_tokens, verify_active_context, verify_write_scope,
)
from xytd_cam.modules.copper.mesh_smooth import (
    detect_selected_layers, mesh_parameters, run_mesh_action, run_smooth_action, smooth_parameters,
)

__all__ = [
    "CHAMFER_CHECKLIST",
    "CHAMFER_RADIUS_MAX",
    "COPPER_TOOLS",
    "CopperScriptService",
    "FILL_GAP_CHECKLIST",
    "FILL_GAP_SIZE_MAX",
    "TEARDROP_CHECKLIST",
    "TEARDROP_HOLE_SPACING_MAX",
    "TEARDROP_SPACING_MAX",
    "build_chamfer_params",
    "build_fill_gap_params",
    "build_teardrop_params",
    "dfm_parameters",
    "format_dfm_params",
    "linear_output_names",
    "require_fresh_matrix",
    "run_dfm_action",
    "run_profile_checklist",
]


logger = logging.getLogger(__name__)

TEARDROP_CHECKLIST = "frontline_dfm_tear_drop"
FILL_GAP_CHECKLIST = "valor_dfm_clean_holes"
CHAMFER_CHECKLIST = "smooth_joints"


def format_dfm_params(items: Sequence[Tuple[str, str]]) -> str:
    """按 Genesis chklist_cupd 参数组规范拼装外层双括号参数串（少外层括号会触发 58010）。"""
    return "(" + "".join(f"({key}={value})" for key, value in items) + ")"


def build_teardrop_params(tear_copper: str, tear_hole: str) -> str:
    """构造加泪滴（frontline_dfm_tear_drop）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_type", "Filleted"),
        ("pp_target", "Drilled Pads;Undrilled Pads"),
        ("pp_ar", "200"),
        ("pp_min_hole", "0"),
        ("pp_max_hole", "3175"),
        ("pp_spacing", tear_copper),
        ("pp_hole_spacing", tear_hole),
        ("pp_del_old", "No"),
        ("pp_selected", "All"),
        ("pp_work_mode", "Repair"),
    ))


def build_fill_gap_params(gap_size: str) -> str:
    """构造快速填充网络间隙（valor_dfm_clean_holes）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_size", gap_size),
        ("pp_overlap", "20"),
        ("pp_mode", "Width"),
        ("pp_hi", "Cover holes"),
        ("pp_cover_f", "Lines"),
    ))


def build_chamfer_params(chamfer_radius: str) -> str:
    """构造倒角（smooth_joints）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_selected", "All"),
        ("pp_fix", "Fix angles ; Fix bottlenecks"),
        ("pp_max_angle", "179"),
        ("pp_min_spacing", "70"),
        ("pp_drill_spacing", "70"),
        ("pp_rout_spacing", "70"),
        ("pp_optimal_radius", chamfer_radius),
    ))


def dfm_parameters(action: str, request: CopperRequest) -> Tuple[str, str]:
    if action == "teardrop":
        copper, _ = parse_positive_number(
            request.teardrop_copper, DEFAULT_TEARDROP_COPPER, "泪滴到铜间距", max_value=TEARDROP_SPACING_MAX,
        )
        hole, _ = parse_positive_number(
            request.teardrop_hole, DEFAULT_TEARDROP_HOLE, "泪滴到孔间距", max_value=TEARDROP_HOLE_SPACING_MAX,
        )
        return TEARDROP_CHECKLIST, build_teardrop_params(copper, hole)
    if action == "fill_gap":
        gap, _ = parse_positive_number(
            request.gap_size, DEFAULT_GAP_SIZE, "间隙阈值", max_value=FILL_GAP_SIZE_MAX,
        )
        return FILL_GAP_CHECKLIST, build_fill_gap_params(gap)
    if action == "chamfer":
        radius, _ = parse_positive_number(
            request.chamfer_radius, DEFAULT_CHAMFER_RADIUS, "倒角半径", max_value=CHAMFER_RADIUS_MAX,
        )
        return CHAMFER_CHECKLIST, build_chamfer_params(radius)
    raise ValueError(f"不支持的 DFM 操作：{action}")


def run_dfm_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[str, bool, str]:
    """执行铜皮 DFM 检查表（teardrop / fill_gap / chamfer），返回 (raw_echo, attempted, failure)。"""
    try:
        checklist, params = dfm_parameters(action, request)
    except ValueError as exc:
        return "", False, f"参数设置错误：{exc}"

    target_layers = normalize_layers(layers)
    if not target_layers:
        return "", False, "请至少指定一个目标信号层。"

    return run_profile_checklist(client, job, step, action, target_layers, checklist, params, notes, errors)


def linear_output_names(layer: str, suffix: str) -> Tuple[str, str]:
    """E105 可能在 pp_suffix 前另加下划线，第二个名称仅作占用保护。"""
    return layer + suffix, layer + "_" + suffix


def _require_same_matrix(current: Sequence[LayerMeta], expected: Sequence[LayerMeta]) -> None:
    if tuple(current) != tuple(expected):
        changes = [row.name for row in current if row not in expected]
        changes.extend(row.name for row in expected if row not in current and row.name not in changes)
        detail = "、".join(changes) or "图层顺序改变"
        raise RuntimeError(f"矩阵出现非预期变化：{detail}。已停止处理，请核对图层归属。")


def require_fresh_matrix(
    client: GenesisClient, job: str, expected: Sequence[LayerMeta],
) -> Tuple[LayerMeta, ...]:
    """复核整份快照，不接受迟到、消失、重排或改类的图层。"""
    current = client.list_layers(job, strict_metadata=True, fresh=True)
    _require_same_matrix(current, expected)
    return current


def run_profile_checklist(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    target_layers: Sequence[str],
    checklist: str,
    params: str,
    notes: List[str],
    errors: List[str],
    *,
    output_layer: str = "",
    linear_matrix: List[LayerMeta] | None = None,
    capture_output: Callable[[], None] | None = None,
    before_backup_delete: Callable[[str], None] | None = None,
) -> Tuple[str, bool, str]:
    """保留三项返回。线性分离成功后将本层实测矩阵回填到批次快照副本。"""
    if action == "linear_separate" and (not output_layer or len(target_layers) != 1):
        return "", False, "线性铜皮分离须逐层执行并指定输出层。"
    plus_layers = tuple(name + "+++" for name in target_layers)
    label = "DFM 备份层" if output_layer else "DFM 临时层"
    reserved = (output_layer, *plus_layers) if output_layer else plus_layers
    if action == "linear_separate":
        layer = target_layers[0]
        if not output_layer.startswith(layer) or output_layer == layer:
            return "", False, f"线性铜皮输出层 {output_layer} 与原层 {layer} 不匹配。"
        expected_output, output_alias = linear_output_names(layer, output_layer.removeprefix(layer))
        reserved = (expected_output, output_alias, *plus_layers)
    opened = False
    attempted = False
    raw_echo = ""
    failure = ""
    after_run = None
    cleaned = ""
    capture_failed = False

    def finish() -> None:
        nonlocal cleaned, failure
        if opened:
            cleanup_command(client, errors, "关闭检查表", "chklist_close", mode="hide", chklist=checklist)
        if not attempted or capture_failed:
            return
        if after_run is None or client.communication_failed:
            errors.append(f"无法核对{label}归属，未清理：{'、'.join(plus_layers)}")
            return
        # 先判定整批再清理。占用检查忽略大小写，写后认领必须精确匹配。
        backup_keys = {name.casefold() for name in plus_layers}
        aliases = [row.name for row in after_run
                   if row.name.casefold() in backup_keys and row.name not in plus_layers]
        if aliases:
            reason = f"{label}名称大小写不符：{'、'.join(aliases)}"
        elif (output_layer and any(row.name == output_layer for row in after_run)
              and output_layer not in copper_layer_names(after_run)):
            added = "、".join(row.name for row in after_run if row not in matrix)
            reason = f"输出层 {output_layer} 不是板内信号或混合层，矩阵新增或变更：{added}"
        else:
            reason = ""
        if reason:
            failure = "；".join(filter(None, (failure, f"{reason}。已保留现场并停止处理。")))
            return
        owned = tuple(row.name for row in after_run if row.name in plus_layers)
        try:
            # 先排除异常产出或原矩阵变化，再决定能否清理本次生成的备份。
            baseline = tuple(row for row in after_run if row.name not in owned and row.name != output_layer)
            _require_same_matrix(baseline, matrix)
            require_fresh_matrix(client, job, after_run)
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            detail = str(exc).strip() or type(exc).__name__
            failure = "；".join(filter(None, (failure, f"无法核对{label}归属 {'、'.join(plus_layers)}：{detail}")))
            return
        cleanup_layers(client, job, owned, notes, errors, label=label, step=step, snapshot=after_run,
                       before_delete=before_backup_delete)
        if action == "linear_separate" and owned and not errors:
            cleaned, = owned

    try:
        with ExitStack() as stack:
            # 逆序收尾。加泪滴/填缝先恢复编辑器，再关表清理；线性分离在单层隔离内关表清理。
            if not output_layer:
                matrix = require_copper_targets(client, job, action, target_layers)
                ensure_layers_absent(client, job, plus_layers, label, matrix=matrix)
                stack.callback(finish)
            stack.enter_context(client.isolated_layer_scope(
                target_layers, work_layer=target_layers[0] if output_layer else None,
                clear_selection=bool(output_layer), restore_state=True, strict_snapshot=True, errors=errors,
            ))
            if output_layer:
                stack.callback(finish)
            client.checked_com("clear_layers")
            client.checked_com("chklist_single", show="no", action=checklist)
            opened = True
            client.checked_com("chklist_cupd", params=params, mode="regular", nact="1", chklist=checklist)
            # 配置检查表期间若并发出现同名临时层，必须立即拦截，避免误删非本次生成的图层。
            matrix = require_copper_targets(client, job, action, target_layers)
            ensure_layers_absent(client, job, reserved, "输出层或备份层" if output_layer else label, matrix=matrix)
            if action == "linear_separate" and linear_matrix is not None:
                _require_same_matrix(matrix, linear_matrix)
            verify_write_scope(client, job, step, target_layers)
            require_fresh_matrix(client, job, matrix)
            attempted = True
            try:
                status, answer = client.com("chklist_run", area="profile", nact="1", chklist=checklist)
            finally:
                # 关表或恢复隔离期间才出现的同名层不属于本次检查表。
                if not client.communication_failed:
                    after_run = client.list_layers(job, strict_metadata=True, fresh=True)
            raw_echo = clip_text(answer)
            if status == "0" and action == "linear_separate" and after_run is not None:
                # 后缀前额外插入下划线的层仅作占用保护，不能按名称推断检查表的转换结果。
                if any(row.name.casefold() == output_alias.casefold() for row in after_run):
                    capture_failed = True
                    prior = {row.name.casefold() for row in matrix}
                    added = "、".join(f"{row.name}（{row.context}/{row.layer_type}）" for row in after_run
                                     if row.name.casefold() not in prior)
                    raise RuntimeError(
                        f"线性分离预期输出层 {output_layer}（board/signal 或 board/mixed），实际新增 {added}。"
                        "已保留现场并停止处理，请核对图层归属、DFM 报告、线宽及孔洞。"
                    )
            if (status == "0" and capture_output is not None and after_run is not None
                    and output_layer in copper_layer_names(after_run)):
                # 关表前锁定输出内容。无法复核时仅关表，保留备份及异常现场。
                capture_failed = True
                _require_same_matrix(tuple(row for row in after_run
                                           if row.name not in (*plus_layers, output_layer)), matrix)
                capture_output()
                capture_failed = False
            if status != "0":
                if output_layer:
                    detail = raw_echo or "检查表执行未返回成功状态。"
                    failure = f"线性铜皮分离失败（{target_layers[0]}，状态码 {status}）：{detail}"
                else:
                    failure = f"DFM 检查表 {checklist} 执行失败（状态码 {status}）：{raw_echo or '回显为空'}"
        if action == "linear_separate" and not failure and not errors:
            # 只认 chklist_run 返回时已出现的产物。关表和恢复隔离后仅允许已清理的备份消失。
            if after_run is None:
                raise RuntimeError("未取得线性分离产出快照，已停止处理。")
            snapshot = tuple(row for row in after_run if row.name != cleaned)
            _require_same_matrix(tuple(row for row in snapshot if row.name != output_layer), matrix)
            require_fresh_matrix(client, job, snapshot)
            if linear_matrix is not None:
                linear_matrix[:] = snapshot
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        logger.warning("DFM 检查表 %s (%s/%s) 执行异常：%s", checklist, job, step, exc)
        failure = str(exc).strip() or f"DFM 检查表 {checklist} 执行异常：{type(exc).__name__}"

    return raw_echo, attempted, failure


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
        # 分离工艺复用本模块的检查表实现，延迟导入以避免初始化循环。
        from xytd_cam.modules.copper.separate import run_separate_action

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
