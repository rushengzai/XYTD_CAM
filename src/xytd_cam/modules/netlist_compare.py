"""使用原生 Genesis 命令对比原稿与单片，由 Genesis 窗口显示结果。"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import StepService
from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, load_step_naming_config, primary_step_name, resolve_step_by_role,
)
from xytd_cam.ui.contracts import (
    NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult,
)

logger = logging.getLogger(__name__)

STEP_ORIG = "orig"
STEP_EDIT = "edit"
MATRIX_CONTEXT_LAYER = "gko"

# netlist_compare 全部参数逐字照录制固定（display=yes：由 Genesis 弹窗显示结果）
NETLIST_COMPARE_PARAMS: Tuple[Tuple[str, object], ...] = (
    ("filter_attr_diff", "no"), ("type1", "ref"), ("step1", STEP_ORIG),
    ("filter_ignore_net_names", "no"), ("type2", "ref"),
    ("filter_extra_on_pad", "no"), ("display", "yes"),
    ("filter_nfp", "no"), ("filter_cad_problem", "no"),
    ("step2", STEP_EDIT), ("job1", ""),
    ("job2", ""),
)


def compare_params(
    job: str, step1: str = STEP_ORIG, step2: str = STEP_EDIT,
) -> Tuple[Tuple[str, object], ...]:
    """按录制参数顺序填入当前料号与实际 Step 名称。"""
    params = dict(NETLIST_COMPARE_PARAMS)
    params.update(job1=job, job2=job, step1=step1, step2=step2)
    return tuple(params.items())


def _compare_steps(steps: Sequence[str]) -> Tuple[str, str, Tuple[str, ...]]:
    config = load_step_naming_config()
    orig = resolve_step_by_role(steps, ROLE_ORIG, config) or ""
    edit = resolve_step_by_role(steps, ROLE_EDIT, config) or ""
    if orig and orig.strip().casefold() == edit.strip().casefold():
        raise ValueError(f"原稿和单片指向同一 Step（{orig}），请检查 Step 命名配置。")
    missing = tuple(primary_step_name(role, config) for role, name in ((ROLE_ORIG, orig), (ROLE_EDIT, edit))
                    if not name)
    return orig, edit, missing


class NetlistCompareService(StepService):
    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext:
        job = target = ""
        try:
            job, target = self._client.resolve_context(
                self._job, self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            steps = self._client.list_steps(job) or (target,)
            step_map = {name.lower(): name for name in steps}
            target = step_map.get((step or "").strip().lower(), step_map.get(target.lower(), target))
            orig, edit, missing = _compare_steps(steps)
            return NetlistCompareContext(job, target, steps, missing, orig_step=orig, edit_step=edit)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取网络对比上下文失败")
            return NetlistCompareContext(job, target, error_message=str(exc))

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        job = (request.job or "").strip()
        if not job:
            return NetlistCompareResult(False, "", message="请提供有效的工单。")

        client = self._client
        notes: List[str] = []
        try:
            orig_step, edit_step, missing = _compare_steps(client.list_steps(job))
            if missing:
                return NetlistCompareResult(
                    False, job,
                    message=f"工单 {job} 缺少对比所需 Step。期望名称：{'、'.join(missing)}。",
                )
            gko_layer = next(
                (layer.name for layer in client.list_layers(job) if layer.name.lower() == MATRIX_CONTEXT_LAYER),
                None,
            )
            self._send_chain(job, orig_step, edit_step, gko_layer, notes)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("网络对比执行失败")
            return NetlistCompareResult(
                False, job, cleanup_notes=tuple(notes),
                message=f"网络对比执行失败：{exc}",
            )

        message = f"已打开 Genesis 网络对比窗口（{orig_step} ↔ {edit_step}）。"
        if notes:
            message += "\n" + "\n".join(notes)
        return NetlistCompareResult(True, job, tuple(notes), message)

    def _send_chain(self, job: str, orig_step: str, edit_step: str,
                    gko_layer: Optional[str], notes: List[str]) -> None:
        """执行 Genesis 原生对比命令链，任一命令失败即中止。"""
        com = self._client.checked_com

        if gko_layer:
            com("open_entity", name="matrix", type="matrix", iconic="no", job=job)
            com("matrix_layer_context", layer=gko_layer, context="misc", matrix="matrix", job=job)
            com("matrix_page_close", matrix="matrix", job=job)
        else:
            notes.append("料号无 gko 层，跳过调整 gko 矩阵属性")

        com("netlist_page_open", job1=job, job2=job, set="yes")

        com("netlist_recalc", step=orig_step, layer_list="", type="cur", display="top", job=job)
        com("netlist_ref_update", source="cur", step=orig_step, radius=0, reduce="yes", job=job)
        com("netlist_recalc", step=edit_step, layer_list="", type="cur", display="bottom", job=job)
        com("netlist_ref_update", source="cur", step=edit_step, radius=0, reduce="yes", job=job)
        com("netlist_recalc", step=orig_step, layer_list="", type="ref", display="top", job=job)
        com("netlist_recalc", step=edit_step, layer_list="", type="ref", display="bottom", job=job)
        com("netlist_compare", **dict(compare_params(job, orig_step, edit_step)))
