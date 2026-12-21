"""检测最大孔和最小孔：按所选钻孔层本层刀具表统计实际在用刀具（drill_size>0 且 count>0）的最大/最小孔径。"""

from __future__ import annotations

import logging
from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.slot_add_one import _Row, _check_dimensions, _local_tool_rows
from xytd_cam.ui.contracts import (
    DrillBigSmallContext,
    DrillBigSmallRequest,
    DrillBigSmallResult,
)

logger = logging.getLogger(__name__)


def format_mm(um: int) -> str:
    """微米整数换算成三位小数的毫米文本（孔径/距离统一显示口径）。"""
    return f"{max(0, int(um)) / 1000.0:.3f}"


def read_tool_rows(client: GenesisClient, job: str, step: str, layer: str) -> Tuple[_Row, ...]:
    """读取本层刀具表（不带 `-o break_sr`），绑定真实 `gTOOLnum` 刀号与 `gTOOLcount` 加工数。"""
    info = client.do_info(f"-t layer -e {job}/{step}/{layer} -d TOOL", units="mm")
    rows = _local_tool_rows(info)
    _check_dimensions(info, tuple(row.tool for row in rows))
    return rows


def holes_in_layer(layer: str, rows: Sequence[_Row]) -> Tuple[Tuple[str, int, str, int], ...]:
    """提取层内实际在用的有效钻孔刀具：(层, 真实刀号, shape, drill_size µm)。

    过滤 `drill_size_um <= 0` 及未钻空刀（`count <= 0`）。
    """
    holes: List[Tuple[str, int, str, int]] = []
    for row in rows:
        size = int(row.tool.drill_size_um)
        if size > 0 and int(row.count) > 0:
            holes.append((layer, int(row.tool.number), row.tool.shape, size))
    return tuple(holes)


def summarize_holes(
    holes: Sequence[Tuple[str, int, str, int]],
) -> Tuple[Tuple[str, int, str, int], Tuple[str, int, str, int]]:
    """返回 (最大孔, 最小孔)；孔元组格式 (层, 刀号, shape, 孔径 µm)。"""
    ordered = tuple(holes)
    biggest = max(ordered, key=lambda item: item[3])
    smallest = min(ordered, key=lambda item: item[3])
    return biggest, smallest


class DrillBigSmallService(StepService):
    """只读工具：读取钻孔层本层刀具表并报出实际在用刀具的最大/最小孔径（mm）。"""

    # ---------- 读取 ----------

    def load_context(self, step=None) -> DrillBigSmallContext:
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
                return DrillBigSmallContext(
                    job,
                    requested,
                    steps,
                    error_message=f"工单 {job} 中不存在 Step {requested}。",
                )
            step_hint = target
            layers = drill_layers(self._client.list_layers(job))
            if not layers:
                return DrillBigSmallContext(
                    job,
                    target,
                    steps,
                    (),
                    "当前料号没有钻孔层（矩阵 layer_type=drill），无法检测孔径。",
                )
            return DrillBigSmallContext(job, target, steps, layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取检测最大孔最小孔上下文失败")
            return DrillBigSmallContext(job, step_hint, error_message=str(exc))

    # ---------- 检测 ----------

    def run(self, request: DrillBigSmallRequest) -> DrillBigSmallResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return DrillBigSmallResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return DrillBigSmallResult(False, step, message="请至少勾选一个钻孔层。")

        client = self._client
        details: List[str] = []
        read_layers: List[str] = []
        failed_layers: List[str] = []
        holes: List[Tuple[str, int, str, int]] = []
        unit_errors: List[str] = []
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DrillBigSmallResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            known = set(drill_layers(client.list_layers(job)))
            unknown = [name for name in layers if name not in known]
            if unknown:
                return DrillBigSmallResult(
                    False,
                    step,
                    message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )
            client.open_step(job, step)
            with client.working_units("mm", unit_errors):
                for name in layers:
                    try:
                        rows = read_tool_rows(client, job, step, name)
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.warning("读取 %s/%s/%s 刀具表失败", job, step, name, exc_info=True)
                        failed_layers.append(name)
                        details.append(f"{name}：读取刀具表失败（{exc}）")
                        continue
                    read_layers.append(name)
                    layer_holes = holes_in_layer(name, rows)
                    if not layer_holes:
                        if any(row.tool.drill_size_um > 0 for row in rows):
                            details.append(f"{name}：无实际钻孔刀具（所有刀具加工数为 0）")
                        else:
                            details.append(f"{name}：无实际钻孔刀具（无 drill_size>0 且加工数>0 的刀具）")
                        continue
                    biggest, smallest = summarize_holes(layer_holes)
                    details.append(
                        f"{name}：最大 {format_mm(biggest[3])} mm（刀{biggest[1]}） / "
                        f"最小 {format_mm(smallest[3])} mm（刀{smallest[1]}）"
                    )
                    holes.extend(layer_holes)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("检测最大孔最小孔失败")
            return DrillBigSmallResult(
                False,
                step,
                tuple(read_layers),
                details=tuple(details),
                failed_layers=tuple(failed_layers),
                message=f"检测最大孔和最小孔失败：{exc}",
            )

        if failed_layers:
            header = (
                f"{step}：部分钻孔层读取失败（{'、'.join(failed_layers)}），"
                "未能确认全局最大/最小孔，请核对失败层后重试。"
            )
            if holes:
                biggest, smallest = summarize_holes(holes)
                header += (
                    f"\n已读层局部参考：最大 {format_mm(biggest[3])} mm（{biggest[0]} 刀{biggest[1]}），"
                    f"最小 {format_mm(smallest[3])} mm（{smallest[0]} 刀{smallest[1]}）"
                )
                max_um, min_um = int(biggest[3]), int(smallest[3])
                max_layer, max_tool = biggest[0], int(biggest[1])
                min_layer, min_tool = smallest[0], int(smallest[1])
            else:
                max_um = min_um = max_tool = min_tool = 0
                max_layer = min_layer = ""
            lines = [header, *details, *unit_errors]
            return DrillBigSmallResult(
                ok=False,
                step=step,
                layers=tuple(read_layers),
                max_um=max_um,
                min_um=min_um,
                max_layer=max_layer,
                max_tool=max_tool,
                min_layer=min_layer,
                min_tool=min_tool,
                tool_count=len(holes),
                details=tuple(details),
                failed_layers=tuple(failed_layers),
                message="\n".join(lines),
            )

        if not holes:
            message = "所选钻孔层无实际钻孔刀具（drill_size>0 且加工数>0），未取得最大/最小孔。"
            if details:
                message += "\n" + "\n".join(details)
            if unit_errors:
                message += "\n" + "\n".join(unit_errors)
            return DrillBigSmallResult(
                False,
                step,
                tuple(read_layers),
                details=tuple(details),
                message=message,
            )

        biggest, smallest = summarize_holes(holes)
        message = (
            f"{step}：最大孔 {format_mm(biggest[3])} mm（{biggest[0]} 刀{biggest[1]}），"
            f"最小孔 {format_mm(smallest[3])} mm（{smallest[0]} 刀{smallest[1]}），"
            f"共统计 {len(holes)} 把实际钻孔刀"
        )
        if unit_errors:
            message += "\n" + "\n".join(unit_errors)
        return DrillBigSmallResult(
            ok=not unit_errors,
            step=step,
            layers=tuple(read_layers),
            max_um=int(biggest[3]),
            min_um=int(smallest[3]),
            max_layer=biggest[0],
            max_tool=int(biggest[1]),
            min_layer=smallest[0],
            min_tool=int(smallest[1]),
            tool_count=len(holes),
            details=tuple(details),
            failed_layers=(),
            message=message,
        )
