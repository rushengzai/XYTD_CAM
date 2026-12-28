"""确认后删除钻孔层重孔，恢复编辑器并清理本次新增的 +++ 临时层。详见 specs/delete_dup_hole.md。"""

from __future__ import annotations

import logging
from typing import Callable, List, Optional, Sequence, Tuple

from xytd_cam.core.drl_types import DFM_DRILL_PARAM
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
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
    f"(pp_drill={DFM_DRILL_PARAM})"
    "(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
)
RAW_TEXT_LIMIT = 400


def drill_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    """从矩阵行里筛出钻孔层（只认 `layer_type=drill`，不看层名）。"""
    return tuple(
        layer.name.strip() for layer in layers
        if layer.name.strip() and layer.layer_type.strip().lower() == DRILL_LAYER_TYPE
    )


def require_drill_page(client: GenesisClient, job: str, step: str = "") -> str:
    """清孔和导出均须核实当前编辑组，不能以矩阵中存在目标 Step 代替。"""
    message = f"未确认当前编辑页，期望 {job}" + (f"/{step}" if step else "")
    if client.communication_failed:
        raise GenesisCommunicationError(f"{message}，通信已中断。")
    try:
        actual_job, actual_step = client.get_active_context(live=True)
        actual = actual_job.strip(), actual_step.strip()
    except (GenesisCommunicationError, EOFError) as exc:
        raise GenesisCommunicationError(f"{message}，通信失败：{exc}") from exc
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
        raise RuntimeError(f"{message}，实际页面读取失败：{exc}") from exc
    if not all(actual) or actual[0].casefold() != job.casefold() or (step and actual[1].casefold() != step.casefold()):
        raise RuntimeError(f"{message}，实际 {actual[0] or '未知'}/{actual[1] or '未知'}。")
    return actual[1]


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


class DeleteDupHoleService:
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None, *, metadata=None,
                 read_matrix: Optional[Callable[[str, str], Sequence[LayerMeta]]] = None,
                 verify_batch: bool = False) -> None:
        self._client = client
        self._metadata = metadata
        self._read_matrix = read_matrix
        self._verify_batch = verify_batch
        self._job = job
        self._step = step
        self.checklist_attempted = False

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext:
        job = step_hint = ""
        try:
            if self._job is None and self._step is None:
                job, active_step = self._client.get_active_context(live=True)
            else:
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
            layers = drill_layers(self._client.list_layers(job, strict_types=True))
            context = DeleteDupHoleContext(job, target, steps, layers)
            if not layers:
                return DeleteDupHoleContext(job, target, steps, layers,
                                            error_message="当前料号没有钻孔层（矩阵 layer_type=drill），无法删除重孔。")
            return context
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            logger.exception("读取删除重孔上下文失败")
            return DeleteDupHoleContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def _check_matrix(self, job: str, step: str, layers: Sequence[str], expected: Sequence[str]) -> None:
        matrix = (self._read_matrix(job, step) if self._read_matrix
                  else self._client.list_layers(job, strict_types=True))
        known = set(drill_layers(matrix))
        unknown = [name for name in layers if name not in known]
        if unknown:
            raise ValueError(f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。")
        keys = {name.casefold() for name in expected}
        occupied = [layer.name for layer in matrix if layer.name.strip().casefold() in keys]
        if occupied:
            raise ValueError(f"删除重孔临时层已存在：{'、'.join(occupied)}。请先核对图层归属。")

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult:
        # 钻带批次需要区分本次只读检查失败与清孔指令已经发出。
        self.checklist_attempted = False
        job, step = (request.job or "").strip(), (request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return DeleteDupHoleResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return DeleteDupHoleResult(False, step, message="请至少勾选一个钻孔层。")
        if any(char in part for part in (job, step, *layers) for char in ",=/\r\n\0"):
            return DeleteDupHoleResult(False, step, message="工单、Step 或钻孔层名含无效的命令分隔符。")

        client = self._client
        notes: List[str] = []
        errors: List[str] = []
        raw = ""
        failure = ""
        try:
            if self._verify_batch and client.communication_failed:
                raise GenesisCommunicationError(f"未确认当前编辑页为 {job}/{step}，通信已中断。")
            # 交互入口不能凭旧窗口的请求重新打开旧工单。钻带批次另有自己的跨 Step 目标。
            if self._metadata is None:
                active_job, _ = client.get_active_context(live=True)
                if active_job.casefold() != job.casefold():
                    return DeleteDupHoleResult(False, step, message=f"当前料号为 {active_job}，未处理 {job}。请刷新后重新选层。")
            steps = self._metadata[0] if self._metadata else client.list_steps(job)
            step_map = {name.lower(): name for name in steps}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DeleteDupHoleResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            expected = tuple(name + "+++" for name in layers)
            try:
                self._check_matrix(job, step, layers, expected)
            except ValueError as exc:
                return DeleteDupHoleResult(False, step, message=str(exc))

            with client.command_scope(errors):
                if self._verify_batch:
                    client.open_step(job, step, require_group=True)
                    require_drill_page(client, job, step)
                else:
                    client.open_step(job, step)
                if self._metadata is None and not self._verify_batch:
                    active_job, active_step = client.get_active_context(live=True)
                    if (active_job.casefold(), active_step.casefold()) != (job.casefold(), step.casefold()):
                        raise RuntimeError(f"未确认当前编辑页为 {job}/{step}，未执行删除重孔。")
                status, answer = self._run_checklist(job, step, layers, expected, notes, errors)
                raw = _clip(answer)
                if status != "0":
                    detail = f"：{raw}" if raw else "（回显为空）"
                    failure = f"Genesis chklist_run 返回非零状态码 {status}{detail}"
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            logger.exception("删除重孔失败")
            failure = f"删除重孔失败：{exc}"

        if client.communication_failed:
            errors.append(f"通信中断，请核对 {step} 的单位、工作层、显示层和影响层")
        target = f"{job}/{step}：{'、'.join(layers)}"
        message = failure or f"{target} 已执行删除重孔（Duplicate）"
        if self._verify_batch and (failure or errors):
            message += f"\n{target} " + ("已尝试清孔。" if self.checklist_attempted else "未尝试清孔。")
        if failure and self.checklist_attempted:
            message += f"\n{target} 可能已部分处理，无法确认各层结果。请核对现场，不要重复执行。"
        if errors:
            message += "\n收尾失败：" + "；".join(errors)
            if not failure and self.checklist_attempted:
                message += "\n删除操作未回滚，请核对现场，不要重复执行。"
        if raw and not failure:
            message += f"\nGenesis 回显：{raw}"
        if notes:
            message += "\n" + "\n".join(notes)
        return DeleteDupHoleResult(not failure and not errors, step, layers, raw, tuple(notes + errors), message)

    def _run_checklist(self, job: str, step: str, layers: Sequence[str], expected: Sequence[str],
                       notes: List[str], errors: List[str]) -> Tuple[str, str]:
        """按录制顺序驱动 DFM 检查表，返回 (chklist_run 状态码, 回显)。"""
        client = self._client
        com = client.checked_com
        page_lost = False

        def guard() -> None:
            # 一次核页失败即作废本次恢复权限，即使之后又切回同名页。
            nonlocal page_lost
            if not self._verify_batch:
                return
            if page_lost:
                raise RuntimeError(f"未确认当前编辑页为 {job}/{step}，已停止操作。")
            page_lost = True
            require_drill_page(client, job, step)
            page_lost = False

        original = com("get_units").strip().lower()
        if original not in ("inch", "mm"):
            raise RuntimeError(f"Genesis get_units 返回的单位无法确认：{original or '空'}。")
        opened = False
        try:
            if original != "mm":
                guard()
                com("units", type="mm")
                actual = com("get_units").strip().lower()
                if actual != "mm":
                    raise RuntimeError(f"切换到 mm 后回读为 {actual or '空'}，未执行删除重孔。")
            with client.isolated_layer_scope(
                layers, clear_selection=False, restore_state=True, strict_snapshot=True, errors=errors,
                guard=guard if self._verify_batch else None,
            ):
                guard()
                com("clear_layers")
                guard()
                com("chklist_single", show="no", action=CHECKLIST)
                opened = True
                guard()
                com("chklist_cupd", params=DFM_PARAMS, mode="regular", nact="1", chklist=CHECKLIST)
                # 打开 Step 和配置检查表期间出现的同名层不能归本次 DFM 清理。
                self._check_matrix(job, step, layers, expected)
                guard()
                self.checklist_attempted = True
                try:
                    return client.com("chklist_run", area="global", nact="1", chklist=CHECKLIST)
                except (OSError, RuntimeError, EOFError, ValueError) as exc:
                    raise RuntimeError(f"{step}：{'、'.join(layers)} 删除重孔结果未知，chklist_run 未确认：{exc}") from exc
        finally:
            try:
                guard()
                self._restore_units(original, errors)
                if opened:
                    guard()
                    self._cleanup_command(errors, "关闭检查表", "chklist_close", mode="hide", chklist=CHECKLIST)
                if self.checklist_attempted:
                    guard()
                    self._cleanup_temps(job, expected, notes, errors, guard)
            except (OSError, RuntimeError, EOFError, ValueError) as exc:
                residue = f"，请核对临时层 {'、'.join(expected)}" if self.checklist_attempted else ""
                errors.append(f"清孔收尾未完成：{exc}{residue}")

    def _restore_units(self, original: str, errors: List[str]) -> None:
        if self._client.communication_failed:
            errors.append(f"通信中断，未确认恢复单位 {original}")
            return
        try:
            if original != "mm":
                self._client.checked_com("units", type=original)
            actual = self._client.checked_com("get_units").strip().lower()
            if actual != original:
                errors.append(f"恢复单位 {original} 后回读为 {actual or '空'}")
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            errors.append(f"恢复单位 {original} 失败：{exc}")

    def _cleanup_command(self, errors: List[str], label: str, command: str, **params: str) -> bool:
        if self._client.communication_failed:
            errors.append(f"通信中断，未能{label}")
            return False
        try:
            self._client.checked_com(command, **params)
            return True
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            errors.append(f"{label}失败：{exc}")
            logger.warning("%s", errors[-1])
            return False

    def _present_temps(self, job: str, expected: Sequence[str], errors: List[str]) -> Optional[List[str]]:
        """返回匹配的实际层名，读取失败时不能推断图层已不存在。"""
        try:
            if self._client.communication_failed:
                raise RuntimeError("通信中断")
            matrix = self._client.list_layers(job)
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            errors.append(f"未能核实临时层是否残留（{'、'.join(expected)}）：{exc}")
            return None
        keys = {name.casefold() for name in expected}
        return [layer.name.strip() for layer in matrix if layer.name.strip().casefold() in keys]

    def _cleanup_temps(self, job: str, expected: Sequence[str], notes: List[str], errors: List[str],
                       guard: Callable[[], None]) -> None:
        """只清理由本次所选层派生且执行前不存在的 +++ 层。"""
        acknowledged = []
        for name in self._present_temps(job, expected, errors) or ():
            guard()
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
