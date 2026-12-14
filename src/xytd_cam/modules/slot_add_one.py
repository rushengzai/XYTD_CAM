"""槽孔刀径尾数 +1（钻孔处理 · 自研重写，对标旧脚本 `SlotAddOne.LT.exe`）。

口径（`specs/slot_add_one.md`）：已勾选钻孔层内 `shape=slot` 的槽孔刀，
`drill_size` 末位 +1 µm（实机录制 500 → 501），`finish_size` 与其余刀具属性原样保留，
层本身按录制同步置 `slots=yes`；普通圆孔刀（`shape=hole`）一律不动。

Genesis 没有「改单把刀尺寸」的独立命令，官方口径是由
`tools_tab_reset` + `tools_tab_add` 重建刀具表、再由 `tools_set` 落盘
（旧 LT 脚本的录制顺序完全相同）。因此写入前必须先把所有勾选层的刀具表
读全并做冲突校验：任一层出现刀径撞车即整体中止，不写入任何一层（零残留）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, SlotAddOneServiceProtocol,
    SlotLayerInfo, SlotTool,
)

logger = logging.getLogger(__name__)

SLOT_SHAPE = "slot"
# tools_tab_add 的 type 只认 plate / nplate / via，刀具表 info 回显的是 plated 一类
_TYPE_PARAM = {
    "plated": "plate", "plate": "plate",
    "non-plated": "nplate", "nonplated": "nplate", "nplated": "nplate", "nplate": "nplate",
    "via": "via",
}
_BAD_VALUE = re.compile(r"[\s,]")


def _to_um(value: object) -> int:
    """把刀具表回显的尺寸文本换算为整数 µm（无法解析时返回 0）。"""
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return int(round(number)) if number > 0 else 0


def _column(info: Mapping[str, object], key: str) -> List[str]:
    value = info.get(key)
    if isinstance(value, str):
        return [value.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value]
    return []


def bump_drill_size(value: int) -> int:
    """槽孔刀径尾数 +1（µm）。"""
    return int(value) + 1


def effective_drill_size(tool: SlotTool) -> int:
    """落盘应使用的刀径：有计划改动时取新值，否则沿用原值。"""
    return tool.new_drill_size_um if tool.new_drill_size_um > 0 else tool.drill_size_um


def plan_increment(tools: Sequence[SlotTool]) -> Tuple[Tuple[SlotTool, ...], Tuple[str, ...]]:
    """返回（改后刀具列表, 冲突说明）；冲突非空时调用方必须整体中止。"""
    existing = {tool.drill_size_um for tool in tools if tool.drill_size_um > 0}
    planned: List[SlotTool] = []
    conflicts: List[str] = []
    for tool in tools:
        shape = tool.shape.strip().lower()
        if shape != SLOT_SHAPE:
            planned.append(tool)
            continue
        if tool.drill_size_um <= 0:
            conflicts.append(f"刀 {tool.number}：槽孔刀 drill_size 缺失或非正（{tool.drill_size_um}）。")
            planned.append(tool)
            continue
        target = bump_drill_size(tool.drill_size_um)
        if target in existing:
            conflicts.append(f"刀 {tool.number}：{tool.drill_size_um} → {target} µm 与同层已有刀径重复。")
            planned.append(tool)
            continue
        planned.append(replace(tool, new_drill_size_um=target))
    return tuple(planned), tuple(conflicts)


@dataclass(frozen=True)
class _Row:
    """刀具表的完整行：公开尺寸 + 写回所需的原始属性。"""

    tool: SlotTool
    type: str = ""
    type2: str = ""
    min_tol: str = "0"
    max_tol: str = "0"
    bit: str = ""
    user_des: str = ""
    slot_len: str = "0"


def parse_tool_rows(info: Mapping[str, object]) -> Tuple[_Row, ...]:
    """把 `info -t layer -d TOOL -o break_sr` 的回显解析为刀具行。"""
    shapes = _column(info, "gTOOLshape")
    if not shapes:
        return ()

    def at(key: str, index: int, default: str = "") -> str:
        column = _column(info, key)
        return column[index] if index < len(column) else default

    rows: List[_Row] = []
    for index, shape in enumerate(shapes):
        rows.append(_Row(
            tool=SlotTool(
                number=index + 1,
                shape=shape.strip().lower(),
                finish_size_um=_to_um(at("gTOOLfinish_size", index)),
                drill_size_um=_to_um(at("gTOOLdrill_size", index)),
            ),
            type=at("gTOOLtype", index),
            type2=at("gTOOLtype2", index),
            min_tol=at("gTOOLmin_tol", index, "0") or "0",
            max_tol=at("gTOOLmax_tol", index, "0") or "0",
            bit=at("gTOOLbit", index),
            user_des=at("gTOOLuser_des", index),
            slot_len=at("gTOOLslot_len", index, "0") or "0",
        ))
    return tuple(rows)


def _safe(value: str, field_name: str) -> str:
    text = str(value).strip()
    if _BAD_VALUE.search(text):
        raise ValueError(f"刀具属性 {field_name}={text!r} 含空白或逗号，无法安全写回刀具表。")
    return text


def _add_params(row: _Row, tool: SlotTool) -> Dict[str, object]:
    type_key = (row.type or "").strip().lower()
    type_param = _TYPE_PARAM.get(type_key)
    if type_param is None:
        raise ValueError(f"刀 {row.tool.number}：刀具类型 {row.type!r} 无对应 tools_tab_add 取值。")
    params: Dict[str, object] = {
        "num": tool.number,
        "shape": tool.shape,
        "type": type_param,
        "min_tol": _safe(row.min_tol, "min_tol"),
        "max_tol": _safe(row.max_tol, "max_tol"),
        "finish_size": tool.finish_size_um,
        "drill_size": effective_drill_size(tool),
    }
    if row.bit.strip():
        params["bit"] = _safe(row.bit, "bit")
    if row.user_des.strip():
        params["user_des"] = _safe(row.user_des, "user_des")
    if _to_um(row.slot_len):
        params["slot_len"] = _safe(row.slot_len, "slot_len")
    type2 = row.type2.strip().lower()
    if type2 and type2 != "standard":
        params["type2"] = type2
    return params


class SlotAddOneService(SlotAddOneServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
        self._job = job
        self._step = step

    # ---------- 读取 ----------

    def _read_rows(self, job: str, step: str, layer: str) -> Tuple[_Row, ...]:
        info = self._client.do_info(
            f"-t layer -e {job}/{step}/{layer} -d TOOL -o break_sr", units="mm"
        )
        return parse_tool_rows(info)

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        rows = self._read_rows((job or "").strip(), (step or "").strip(), (layer or "").strip())
        tools, _ = plan_increment([row.tool for row in rows])
        return tools

    def load_context(self, step: Optional[str] = None) -> SlotAddOneContext:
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
                return SlotAddOneContext(job, requested, steps,
                                         error_message=f"工单 {job} 中不存在 Step {requested}。")
            target = step_map.get((requested or active_step).lower(), active_step)
            step_hint = target
            tables = []
            infos: List[SlotLayerInfo] = []
            for layer in self._client.list_layers(job):
                if layer.layer_type.strip().lower() != "drill":
                    continue
                try:
                    rows = self._read_rows(job, target, layer.name)
                    tables.append((layer.name, plan_increment([row.tool for row in rows])[0]))
                except (OSError, RuntimeError, ValueError):
                    logger.warning("读取 %s/%s/%s 刀具表失败，按空表处理", job, target, layer.name,
                                   exc_info=True)
                    rows = ()
                infos.append(SlotLayerInfo(
                    layer.name, len(rows), sum(1 for row in rows if row.tool.shape == SLOT_SHAPE),
                ))
            return SlotAddOneContext(job, target, steps, tuple(infos),
                                     tuple(info.name for info in infos if info.slot_count), tools_by_layer=tuple(tables))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取槽孔尾数+1 上下文失败")
            return SlotAddOneContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def apply(self, request: SlotAddOneRequest) -> SlotAddOneResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return SlotAddOneResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return SlotAddOneResult(False, step, message="请至少勾选一个钻孔层。")

        client = self._client
        skipped: List[str] = []
        written: List[str] = []
        details: List[str] = []
        changed = 0
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return SlotAddOneResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            drill_layers = {layer.name for layer in client.list_layers(job)
                            if layer.layer_type.strip().lower() == "drill"}
            unknown = [name for name in layers if name not in drill_layers]
            if unknown:
                return SlotAddOneResult(
                    False, step, message=f"Step {step} 中不存在钻孔层：{'、'.join(unknown)}。",
                )

            # 1) 全量预读 + 校验：任何冲突都在写入前中止，保证零残留
            plans: List[Tuple[str, Tuple[_Row, ...], Tuple[SlotTool, ...]]] = []
            conflicts: List[str] = []
            for name in layers:
                rows = self._read_rows(job, step, name)
                planned, layer_conflicts = plan_increment([row.tool for row in rows])
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                plans.append((name, rows, planned))
            if conflicts:
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="刀径改写后会与同层已有刀径重复，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="所选钻孔层内没有 shape=slot 的槽孔刀，未做任何改写。",
                )

            # 2) 逐层重建刀具表
            client.open_step(job, step)
            unit_errors: List[str] = []
            failure = ""
            with client.metric_units(unit_errors):
                for name, rows, planned in plans:
                    try:
                        self._write_table(name, rows, planned)
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.exception("重建 %s 刀具表失败", name)
                        failure = f"重建 {name} 刀具表失败：{exc}"
                        break
                    written.append(name)
                    for row, tool in zip(rows, planned):
                        if tool.changed:
                            details.append(
                                f"{name} 刀{tool.number}：{tool.drill_size_um} → "
                                f"{tool.new_drill_size_um} µm"
                            )
                            changed += 1

            notes = self._verify(job, step, plans, written)
            messages = [text for text in (failure, *unit_errors, *notes) if text]
            if failure or notes or unit_errors:
                if written:
                    messages.append(f"已完成的层：{'、'.join(written)}，其余层未改动。")
                return SlotAddOneResult(False, step, tuple(written), changed, tuple(details),
                                        tuple(skipped), "\n".join(messages))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("槽孔尾数+1 失败")
            return SlotAddOneResult(False, step, tuple(written), changed, tuple(details),
                                    tuple(skipped), f"槽孔尾数+1 失败：{exc}")

        message = f"{step}：{len(written)} 层 {changed} 把槽孔刀尾数已 +1 µm"
        if skipped:
            message += f"\n跳过（无槽孔刀）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        if unit_errors:
            message += "\n" + "\n".join(unit_errors)
        return SlotAddOneResult(True, step, tuple(written), changed, tuple(details),
                                tuple(skipped), message)

    def _write_table(self, layer: str, rows: Sequence[_Row],
                     planned: Sequence[SlotTool]) -> None:
        com = self._client.checked_com
        com("tools_tab_reset")
        for row, tool in zip(rows, planned):
            com("tools_tab_add", **_add_params(row, tool))
        com("tools_set", layer=layer, thickness=0, slots="yes", user_params="")

    def _verify(self, job: str, step: str,
                plans: Sequence[Tuple[str, Tuple[_Row, ...], Tuple[SlotTool, ...]]],
                written: Sequence[str]) -> List[str]:
        """复读刀具表确认落盘结果，返回异常说明（成功时为空）。"""
        notes: List[str] = []
        for name, _, planned in plans:
            if name not in written:
                continue
            try:
                actual = [row.tool.drill_size_um for row in self._read_rows(job, step, name)]
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning("复核 %s 刀具表失败", name, exc_info=True)
                notes.append(f"{name} 刀具表复核失败：{exc}")
                continue
            expected = [effective_drill_size(tool) for tool in planned]
            if actual != expected:
                notes.append(f"{name} 刀具表与预期不一致：期望 {expected}，实际 {actual}。")
        return notes
