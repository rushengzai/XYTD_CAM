"""铜皮工具共用 DFM 检查表，以及加泪滴、快速填充网络间隙与倒角的工艺参数。"""

from __future__ import annotations

import logging
from contextlib import ExitStack
from typing import Callable, List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    DEFAULT_CHAMFER_RADIUS,
    DEFAULT_GAP_SIZE,
    DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE,
    cleanup_command,
    cleanup_layers,
    clip_text,
    copper_layer_names,
    ensure_layers_absent,
    normalize_layers,
    parse_positive_number,
    require_copper_targets,
    verify_write_scope,
)
from xytd_cam.modules.copper_rules import (
    CHAMFER_RADIUS_MAX, FILL_GAP_SIZE_MAX, TEARDROP_HOLE_SPACING_MAX, TEARDROP_SPACING_MAX,
)
from xytd_cam.ui.contracts import CopperRequest, LayerMeta

logger = logging.getLogger(__name__)

TEARDROP_CHECKLIST = "frontline_dfm_tear_drop"
FILL_GAP_CHECKLIST = "valor_dfm_clean_holes"
CHAMFER_CHECKLIST = "smooth_joints"

__all__ = [
    "CHAMFER_CHECKLIST",
    "CHAMFER_RADIUS_MAX",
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
