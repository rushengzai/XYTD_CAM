"""删除重孔（钻孔处理 · 自研重写，对标旧脚本 `deletedup.LT.exe`）。

口径与实机录制逐条对齐（`specs/delete_dup_hole.md`）：
`affected_layer -all` → `clear_layers` → 按矩阵 `layer_type=drill` 圈定钻孔层 →
`chklist_single` → `chklist_cupd(pp_delete=Duplicate, pp_work=Features, pp_in_selected=All)` →
`chklist_run(area=global)` → `chklist_close` → 撤销 affected 标记 → 删除 DFM 留下的 `+++` 临时层。

旧 LT 只是把同一套 DFM 检查表包了一层壳，所以按录制顺序直接驱动 Genesis 的
`chklist_*` 协议即可，不再依赖 `C:/genesis/AutoCAM.LT`。

**不可撤销**：重孔图元被删除后没有回退通道，因此只在用户确认后执行；
执行过程零残留——DFM 生成的所有新图层（如 `f01+++`）在本方法内统一清理。
"""

from __future__ import annotations

import logging
from typing import List, Optional, Sequence, Set, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    DeleteDupHoleContext, DeleteDupHoleRequest, DeleteDupHoleResult,
    DeleteDupHoleServiceProtocol, LayerMeta,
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


class DeleteDupHoleService(DeleteDupHoleServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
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
            steps = self._client.list_steps(job) or (active_step,)
            step_map = {name.lower(): name for name in steps}
            requested = (step or "").strip()
            if requested and requested.lower() not in step_map:
                return DeleteDupHoleContext(job, requested, steps,
                                            error_message=f"工单 {job} 中不存在 Step {requested}。")
            target = step_map.get((requested or active_step).lower(), active_step)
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
        unit_errors: List[str] = []
        raw = ""
        before: Set[str] = set()
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DeleteDupHoleResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            known = set(drill_layers(client.list_layers(job)))
            unknown = [name for name in layers if name not in known]
            if unknown:
                return DeleteDupHoleResult(
                    False, step, message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )

            before = {layer.name.lower() for layer in client.list_layers(job)}
            client.open_step(job, step)
            status, answer = self._run_checklist(layers, unit_errors)
            raw = (answer or "").strip()
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("删除重孔失败")
            # 中途失败（如检查表未就绪、通信中断）同样要收尾，否则 affected 标记与检查表窗口会残留在现场
            if before:
                notes.extend(self._cleanup(job, layers, before))
            notes.extend(unit_errors)
            return DeleteDupHoleResult(
                False, step, layers=layers, raw_text=_clip(raw),
                cleanup_notes=tuple(notes),
                message=f"删除重孔失败：{exc}",
            )

        notes.extend(self._cleanup(job, layers, before))
        notes.extend(unit_errors)
        if status != "0":
            detail = f"：{_clip(raw)}" if raw else "（回显为空）"
            return DeleteDupHoleResult(
                False, step, layers=layers, raw_text=_clip(raw), cleanup_notes=tuple(notes),
                message=f"Genesis chklist_run 返回非零状态码 {status}{detail}",
            )

        message = f"{step}：{'、'.join(layers)} 已执行删除重孔（Duplicate）"
        if raw:
            message += f"\nGenesis 回显：{_clip(raw)}"
        if notes:
            message += "\n" + "\n".join(notes)
        return DeleteDupHoleResult(True, step, layers, _clip(raw), tuple(notes), message)

    def _run_checklist(self, layers: Sequence[str], unit_errors: List[str]) -> Tuple[str, str]:
        """按录制顺序驱动 DFM 检查表，返回 (chklist_run 状态码, 回显)。"""
        com = self._client.checked_com
        with self._client.metric_units(unit_errors):
            com("affected_layer", affected="no", mode="all")
            com("clear_layers")
            for name in layers:
                com("affected_layer", affected="yes", mode="single", name=name)
            com("chklist_single", show="no", action=CHECKLIST)
            com("chklist_cupd", params=DFM_PARAMS, mode="regular", nact="1", chklist=CHECKLIST)
            status, answer = self._client.com("chklist_run", area="global", nact="1", chklist=CHECKLIST)
        return status, answer

    def _cleanup(self, job: str, layers: Sequence[str], before: Set[str]) -> List[str]:
        """关闭检查表、撤销 affected 标记，并删除 DFM 新增的临时层（零残留）。"""
        client = self._client
        notes: List[str] = []
        cleanup_commands: List[Tuple[str, dict]] = [("chklist_close", {"mode": "hide", "chklist": CHECKLIST})]
        cleanup_commands.extend(
            ("affected_layer", {"affected": "no", "mode": "single", "name": name}) for name in layers
        )
        for command, params in cleanup_commands:
            try:
                client.com(command, **params)
            except (OSError, RuntimeError, ValueError):
                logger.warning("清理命令 %s %s 失败", command, params, exc_info=True)
        try:
            after = [layer.name.strip() for layer in client.list_layers(job)]
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法复核矩阵图层，跳过临时层清理", exc_info=True)
            return notes
        new_layers = [name for name in after if name and name.lower() not in before and name.lower() != "matrix"]
        if not new_layers:
            return notes
        errors = client.delete_layers_quietly(new_layers, known_existing=after)
        note = f"已清理本次新增临时层：{'、'.join(new_layers)}"
        if errors:
            note += "（部分失败：" + "；".join(errors) + "）"
        logger.info("%s", note)
        notes.append(note)
        return notes
