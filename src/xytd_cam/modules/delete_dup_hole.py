"""确认后删除钻孔层重孔，恢复编辑器并清理本次新增的 +++ 临时层。详见 specs/delete_dup_hole.md。"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    DeleteDupHoleContext, DeleteDupHoleRequest, DeleteDupHoleResult,
    LayerMeta,
)

logger = logging.getLogger(__name__)

DRILL_LAYER_TYPE = "drill"
CHECKLIST = "valor_dfm_nfpr"
# 录制原样：删除重孔（Duplicate）+ 只对特征（Features）+ 全部钻孔类型 + 全部选中图元。
# **必须整体再套一层括号**：`chklist_cupd` 的 params 是一个「参数组」，少这层外层括号
# 会返回 58010（参数串不合法），实机 V1.30/V1.31 两次失败都是这个原因。
DFM_PARAMS = (
    "((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)"
    "(pp_drill=PTH;NPTH;Via;PTH - Pressfit;Via - Laser;Via - Photo)"
    "(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
)
RAW_TEXT_LIMIT = 400


def drill_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    """从矩阵行里筛出钻孔层（只认 `layer_type=drill`，不看层名）。"""
    return tuple(
        layer.name.strip() for layer in layers
        if layer.name.strip() and layer.layer_type.strip().lower() == DRILL_LAYER_TYPE
    )


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


class DeleteDupHoleService:
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None, *, metadata=None) -> None:
        self._client = client
        self._metadata = metadata
        self._job = job
        self._step = step

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext:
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
                return DeleteDupHoleContext(job, requested, steps,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
            step_hint = target
            layers = drill_layers(self._client.list_layers(job))
            context = DeleteDupHoleContext(job, target, steps, layers)
            if not layers:
                return DeleteDupHoleContext(job, target, steps, layers,
                                            error_message="当前料号没有钻孔层（矩阵 layer_type=drill），无法删除重孔。")
            return context
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取删除重孔上下文失败")
            return DeleteDupHoleContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return DeleteDupHoleResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return DeleteDupHoleResult(False, step, message="请至少勾选一个钻孔层。")

        client = self._client
        notes: List[str] = []
        errors: List[str] = []
        raw = ""
        failure = ""
        try:
            steps = self._metadata[0] if self._metadata else client.list_steps(job)
            step_map = {name.lower(): name for name in steps}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DeleteDupHoleResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            # 导出跨多个 Step，批次开始时的矩阵不能证明本次 DFM 临时层归属。
            matrix = client.list_layers(job)
            known = set(drill_layers(matrix))
            unknown = [name for name in layers if name not in known]
            if unknown:
                return DeleteDupHoleResult(
                    False, step, message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )

            expected = tuple(name + "+++" for name in layers)
            keys = {name.casefold() for name in expected}
            occupied = [layer.name for layer in matrix if layer.name.strip().casefold() in keys]
            if occupied:
                return DeleteDupHoleResult(
                    False, step, message=f"删除重孔临时层已存在：{'、'.join(occupied)}。请先核对图层归属。",
                )

            with client.command_scope(errors):
                client.open_step(job, step)
                status, answer = self._run_checklist(job, layers, expected, notes, errors)
                raw = _clip(answer)
                if status != "0":
                    detail = f"：{raw}" if raw else "（回显为空）"
                    failure = f"Genesis chklist_run 返回非零状态码 {status}{detail}"
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("删除重孔失败")
            failure = f"删除重孔失败：{exc}"

        if client.communication_failed:
            errors.append(f"通信中断，请核对 {step} 的单位、工作层、显示层和影响层")
        message = failure or f"{step}：{'、'.join(layers)} 已执行删除重孔（Duplicate）"
        if errors:
            message += "\n收尾失败：" + "；".join(errors)
        if raw and not failure:
            message += f"\nGenesis 回显：{raw}"
        if notes:
            message += "\n" + "\n".join(notes)
        return DeleteDupHoleResult(not failure and not errors, step, layers, raw, tuple(notes + errors), message)

    def _run_checklist(self, job: str, layers: Sequence[str], expected: Sequence[str],
                       notes: List[str], errors: List[str]) -> Tuple[str, str]:
        """按录制顺序驱动 DFM 检查表，返回 (chklist_run 状态码, 回显)。"""
        client = self._client
        com = client.checked_com
        original = com("get_units").strip().lower()
        if original not in ("inch", "mm"):
            raise RuntimeError(f"Genesis get_units 返回的单位无法确认：{original or '空'}。")
        opened = attempted = False
        try:
            if original != "mm":
                com("units", type="mm")
            with client.isolated_layer_scope(
                layers, clear_selection=False, restore_state=True, strict_snapshot=True, errors=errors,
            ):
                com("clear_layers")
                com("chklist_single", show="no", action=CHECKLIST)
                opened = True
                com("chklist_cupd", params=DFM_PARAMS, mode="regular", nact="1", chklist=CHECKLIST)
                attempted = True
                return client.com("chklist_run", area="global", nact="1", chklist=CHECKLIST)
        finally:
            if original != "mm":
                self._cleanup_command(errors, f"恢复单位 {original}", "units", type=original)
            if opened:
                self._cleanup_command(errors, "关闭检查表", "chklist_close", mode="hide", chklist=CHECKLIST)
            if attempted:
                self._cleanup_temps(job, expected, notes, errors)

    def _cleanup_command(self, errors: List[str], label: str, command: str, **params: str) -> bool:
        if self._client.communication_failed:
            errors.append(f"通信中断，未能{label}")
            return False
        try:
            self._client.checked_com(command, **params)
            return True
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{label}失败：{exc}")
            logger.warning("%s", errors[-1])
            return False

    def _present_temps(self, job: str, expected: Sequence[str], errors: List[str]) -> Optional[List[str]]:
        """返回匹配的实际层名，读取失败时不能推断图层已不存在。"""
        try:
            if self._client.communication_failed:
                raise RuntimeError("通信中断")
            matrix = self._client.list_layers(job)
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"未能核实临时层是否残留（{'、'.join(expected)}）：{exc}")
            return None
        keys = {name.casefold() for name in expected}
        return [layer.name.strip() for layer in matrix if layer.name.strip().casefold() in keys]

    def _cleanup_temps(self, job: str, expected: Sequence[str], notes: List[str], errors: List[str]) -> None:
        """只清理由本次所选层派生且执行前不存在的 +++ 层。"""
        acknowledged = []
        for name in self._present_temps(job, expected, errors) or ():
            if self._cleanup_command(errors, f"删除临时层 {name}", "delete_layer", layer=name):
                acknowledged.append(name)
        if not acknowledged:
            return
        remaining = self._present_temps(job, acknowledged, errors)
        if remaining is None:
            return
        if remaining:
            errors.append("删除后仍有临时层残留：" + "、".join(remaining))
        present = {name.casefold() for name in remaining}
        removed = [name for name in acknowledged if name.casefold() not in present]
        if removed:
            notes.append("已清理本次新增临时层：" + "、".join(removed))
