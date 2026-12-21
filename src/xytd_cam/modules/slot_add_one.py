"""槽孔刀径增加 2 µm，保留 finish_size 和圆孔刀。重建刀具表前须完成全部层的冲突检查。"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisCommunicationError, StepService
from xytd_cam.ui.contracts import (
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult,
    SlotLayerInfo, SlotTool,
)

logger = logging.getLogger(__name__)

SLOT_SHAPE = "slot"
# tools_tab_add 的 type 只认 plate / nplate / via，刀具表 info 回显的是 plated 一类
_TYPE_PARAM = {
    "plated": "plate", "plate": "plate",
    "non_plated": "nplate", "non-plated": "nplate", "nonplated": "nplate",
    "nplated": "nplate", "nplate": "nplate",
    "via": "via",
}
_BAD_VALUE = re.compile(r"[\s,=\x00]")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_ATTRIBUTES = ("type", "type2", "min_tol", "max_tol", "bit", "user_des", "slot_len")
_TOOL_COLUMNS = {"gTOOL" + key for key in ("num", "count", "shape", "finish_size", "drill_size", *_ATTRIBUTES)}


def _to_um(value: object) -> int:
    """把刀具表回显的尺寸文本换算为整数 µm（无法解析时返回 0）。"""
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return int(round(number)) if math.isfinite(number) and number > 0 else 0


def _column(info: Mapping[str, object], key: str) -> List[str]:
    value = info.get(key)
    if isinstance(value, str):
        return [value.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value]
    return []


def bump_drill_size(value: int) -> int:
    """槽孔刀径增加 2 µm。"""
    return int(value) + 2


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


def verify_slot_table(path: str, planned: Sequence[SlotTool], actual: Sequence[SlotTool],
                      phase: str) -> None:
    """复核本次计划。刷新得到的 new_drill_size_um 属于下一次预览，不能当成实测值。"""
    if len(actual) != len(planned):
        raise ValueError(f"{path} {phase}刀具数量不一致，期望 {len(planned)}，实际 {len(actual)}。")
    for before, read in zip(planned, actual):
        target = effective_drill_size(before)
        if (before.number, before.shape, before.finish_size_um, target) != (
                read.number, read.shape, read.finish_size_um, read.drill_size_um):
            raise ValueError(
                f"{path} {phase}刀{before.number} 不一致，原 drill_size={before.drill_size_um} µm。"
                f"期望 {before.shape} finish_size={before.finish_size_um} drill_size={target} µm，"
                f"实际刀{read.number} {read.shape} finish_size={read.finish_size_um} "
                f"drill_size={read.drill_size_um} µm。"
            )
        if before.changed:
            logger.info("槽孔+2 %s %s 刀%d %s finish_size=%d drill_size 原值=%d 期望=%d 实际=%d µm",
                        phase, path, before.number, read.shape, read.finish_size_um,
                        before.drill_size_um, target, read.drill_size_um)


def _check_dimensions(info: Mapping[str, object], tools: Sequence[SlotTool]) -> None:
    """刀具表写入只支持整数 µm，不能让通用解析器的缺省值或取整掩盖回读异常。"""
    for field in ("finish_size", "drill_size"):
        values = _column(info, "gTOOL" + field)
        if len(values) > len(tools):
            raise ValueError(f"{field} 数量不一致，期望 {len(tools)}，实际 {len(values)}。")
        for index, tool in enumerate(tools):
            text = (values[index] if index < len(values) else "") or "缺失"
            # 只读汇总用 float 解析，再次核对原始十进制数，拒绝丢位或补零。
            if not _DECIMAL.fullmatch(text) or Decimal(text) != _to_um(text):
                expected = tool.finish_size_um if field == "finish_size" else effective_drill_size(tool)
                raise ValueError(f"刀{tool.number} {field} 不一致，期望 {expected} µm（整数），实际 {text}。")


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
    count: int = 0


def parse_tool_rows(info: Mapping[str, object]) -> Tuple[_Row, ...]:
    """只读解析。汇总报告中的行号不能用于 tools_tab_add。"""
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


def _attribute_number(number: int, field: str, text: str) -> str:
    """保留完整的十进制精度，不把非零槽长按整数微米取整后省略。"""
    value = Decimal(text) if _DECIMAL.fullmatch(text) else None
    if value is None or (field == "slot_len" and value < 0):
        raise ValueError(f"刀{number} {field}={text!r} 无法安全写回刀具表。")
    if not value:
        return "0"
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def _local_tool_rows(info: Mapping[str, object]) -> Tuple[_Row, ...]:
    """本层 TOOL 保留图元实际使用的刀号。break_sr 会合并同径刀和子 Step。"""
    for key, raw in info.items():
        if key.startswith("gTOOL") and key not in _TOOL_COLUMNS:
            values = raw if isinstance(raw, list) else [raw]
            if any(value != "" for value in values):
                raise ValueError(f"本层刀具表含未知非空属性 {key}，无法确认能原样保留。")
    rows = parse_tool_rows(info)
    numbers = _column(info, "gTOOLnum")
    counts = _column(info, "gTOOLcount")
    if (not all(key in info for key in ("gTOOLshape", "gTOOLnum", "gTOOLcount"))
            or len(numbers) != len(rows) or len(counts) != len(rows)):
        raise ValueError("本层刀号、加工数或刀型缺失或行数不一致，无法确认图元归属。")
    # 即使 bit 和 user_des 全为空，正常的本层 TOOL 也逐刀返回空字符串。
    # 缺列或错行时不能用通用解析器的默认值覆盖原属性。
    for field in _ATTRIBUTES:
        raw = info.get("gTOOL" + field)
        values = raw if isinstance(raw, list) else [raw] if isinstance(raw, str) else []
        if len(values) != len(rows):
            raise ValueError(f"本层刀具属性 {field} 缺失或行数不一致。")
        # 只读汇总会去掉首尾空白，实际重建刀表不能静默改变文本或将空白转成零。
        for number, text in zip(numbers, values):
            if not isinstance(text, str) or _BAD_VALUE.search(text):
                raise ValueError(f"刀{number} {field}={text!r} 无法安全写回刀具表。")
    bound = []
    seen = set()
    for row, number, count in zip(rows, numbers, counts):
        if not re.fullmatch(r"[1-9][0-9]*", number) or number in seen:
            raise ValueError(f"本层刀号缺失、无效或重复（{number!r}），无法确认图元归属。")
        if not re.fullmatch(r"[0-9]+", count):
            raise ValueError(f"刀{number} 加工数缺失或无效（{count!r}）。")
        if row.tool.shape not in ("hole", SLOT_SHAPE):
            raise ValueError(f"刀{number} 刀型 shape={row.tool.shape!r} 无法确认。")
        type_param = _TYPE_PARAM.get(row.type.lower())
        if type_param is None:
            raise ValueError(f"刀{number} 镀别 type={row.type!r} 无对应 tools_tab_add 取值。")
        if row.type2.lower() not in ("", "standard"):
            raise ValueError(f"刀{number} type2={row.type2!r} 无法确认，未采用默认属性。")
        seen.add(number)
        tool = replace(row.tool, number=int(number))
        bound.append(replace(row, tool=tool, count=int(count), type=type_param, type2="standard",
                             min_tol=_attribute_number(tool.number, "min_tol", row.min_tol),
                             max_tol=_attribute_number(tool.number, "max_tol", row.max_tol),
                             slot_len=_attribute_number(tool.number, "slot_len", row.slot_len)))
    return tuple(bound)


def _verify_preserved_fields(rows: Sequence[_Row], actual: Sequence[_Row]) -> None:
    """verify_slot_table 已核对刀号、行序、刀型和尺寸，再按本层原刀号核对其余字段。"""
    by_number = {row.tool.number: row for row in actual}
    for before in rows:
        number = before.tool.number
        after = by_number[number]
        for field in ("count", *_ATTRIBUTES):
            expected, observed = getattr(before, field), getattr(after, field)
            if expected != observed:
                label = "加工数" if field == "count" else field
                raise ValueError(f"刀{number} {label} 不一致，期望 {expected!r}，实际 {observed!r}。")


def _add_params(row: _Row, tool: SlotTool) -> Dict[str, object]:
    if tool.drill_size_um <= 0:
        raise ValueError(f"刀 {tool.number}：drill_size 缺失或非正。")
    params: Dict[str, object] = {
        "num": tool.number,
        "shape": tool.shape,
        "type": row.type,
        "min_tol": row.min_tol,
        "max_tol": row.max_tol,
        "finish_size": tool.finish_size_um,
        "drill_size": effective_drill_size(tool),
    }
    if row.bit:
        params["bit"] = row.bit
    if row.user_des:
        params["user_des"] = row.user_des
    if row.slot_len != "0":
        params["slot_len"] = row.slot_len
    return params


class SlotAddOneService(StepService):
    # ---------- 读取 ----------

    def _read_rows(self, job: str, step: str, layer: str,
                   planned: Optional[Sequence[SlotTool]] = None) -> Tuple[_Row, ...]:
        info = self._client.do_info(f"-t layer -e {job}/{step}/{layer} -d TOOL", units="mm")
        rows = _local_tool_rows(info)
        tools = tuple(row.tool for row in rows)
        _check_dimensions(info, planned if planned is not None else tools)
        if planned is not None:
            verify_slot_table(f"{job}/{step}/{layer}", planned, tools, "写后复核")
        return rows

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
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested, strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return SlotAddOneContext(job, requested, steps,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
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
                    # 不向 tools_by_layer 填入空表，窗口据此区分读取失败和确实没有刀具。
                    logger.warning("槽孔+2 读取 %s/%s/%s 刀具表失败", job, target, layer.name, exc_info=True)
                    rows = ()
                infos.append(SlotLayerInfo(
                    layer.name, len(rows), sum(1 for row in rows if row.tool.shape == SLOT_SHAPE),
                ))
            return SlotAddOneContext(job, target, steps, tuple(infos),
                                     tuple(info.name for info in infos if info.slot_count), tools_by_layer=tuple(tables))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取槽孔+2 上下文失败")
            return SlotAddOneContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def apply(self, request: SlotAddOneRequest, *,
              preview: Optional[Mapping[str, Tuple[SlotTool, ...]]] = None) -> SlotAddOneResult:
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
        current = ""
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
            logger.info("槽孔+2 写前检查 %s/%s 层=%s", job, step, layers)
            for name in layers:
                current = name
                rows = self._read_rows(job, step, name)
                planned, layer_conflicts = plan_increment([row.tool for row in rows])
                if preview is not None and preview.get(name) != planned:
                    logger.warning("槽孔+2 %s/%s/%s 写前刀具表已变化 预览=%s 实际=%s",
                                   job, step, name, preview.get(name), planned)
                    return SlotAddOneResult(False, step, message=(
                        f"{job}/{step}/{name} 刀具表已变化，未写入任何层。请刷新并核对最新刀径。"))
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                for row, tool in zip(rows, planned):
                    _add_params(row, tool)  # 任一层属性不可写时，先于首层 tools_tab_reset 中止。
                plans.append((name, rows, planned))
            if conflicts:
                logger.warning("槽孔+2 %s/%s 写前检查未通过 %s", job, step, conflicts)
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="刀径改写后会与同层已有刀径重复，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                logger.warning("槽孔+2 %s/%s 未找到槽孔刀，跳过层=%s", job, step, skipped)
                return SlotAddOneResult(
                    False, step, skipped=tuple(skipped),
                    message="所选钻孔层内没有 shape=slot 的槽孔刀，未做任何改写。",
                )

            # 2) 在写下一层前确认上一层，异常时不重试非幂等的 +2 操作。
            client.open_step(job, step)
            unit_errors: List[str] = []
            failure = ""
            phase = "单位检查"
            current = plans[0][0]
            try:
                with client.working_units("mm", unit_errors):
                    for name, rows, planned in plans:
                        current = name
                        phase = "写前复核"
                        # 打开编辑器或处理前一层后，原表可能已变，绝不能用旧快照覆盖。
                        if self._read_rows(job, step, name) != rows:
                            raise ValueError("本层刀具表已变化，未重建该层。请刷新并核对。")
                        phase = "重建刀具表"
                        self._write_table(name, rows, planned)
                        written.append(name)
                        phase = "写后复核"
                        actual = self._read_rows(job, step, name, planned)
                        _verify_preserved_fields(rows, actual)
                        for tool in planned:
                            if tool.changed:
                                details.append(
                                    f"{name} 刀{tool.number}：{tool.drill_size_um} → "
                                    f"{tool.new_drill_size_um} µm"
                                )
                                changed += 1
                    phase = "单位恢复"
            except (OSError, RuntimeError, ValueError, EOFError) as exc:
                failure = f"{job}/{step}/{current} {phase}失败：{exc}"
                logger.exception("槽孔+2 %s，已下发层=%s", failure, written)

            messages = [text for text in (failure, *unit_errors) if text]
            if messages:
                if written:
                    messages.append(f"已下发写入的层：{'、'.join(written)}。")
                messages.append("已停止后续操作。请先核对 Genesis 刀具表，不要重复执行。")
                return SlotAddOneResult(False, step, tuple(written), changed, tuple(details),
                                        tuple(skipped), "\n".join(messages))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("槽孔+2 %s/%s/%s 失败，已下发层=%s", job, step, current, written)
            warning = "请先核对 Genesis 刀具表，不要重复执行。" if written else ""
            return SlotAddOneResult(False, step, tuple(written), changed, tuple(details),
                                    tuple(skipped), f"槽孔+2 {job}/{step}/{current} 刀具表处理失败：{exc}。{warning}")

        message = f"{job}/{step}：{len(written)} 层 {changed} 把槽孔刀的刀径已 +2 µm"
        if skipped:
            message += f"\n跳过（无槽孔刀）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        return SlotAddOneResult(True, step, tuple(written), changed, tuple(details),
                                tuple(skipped), message)

    def _write_table(self, layer: str, rows: Sequence[_Row],
                     planned: Sequence[SlotTool]) -> None:
        com = self._client.checked_com
        com("tools_tab_reset")
        for row, tool in zip(rows, planned):
            com("tools_tab_add", **_add_params(row, tool))
        try:
            com("tools_set", layer=layer, thickness=0, slots="yes", user_params="")
        except (GenesisCommunicationError, OSError, EOFError) as exc:
            raise RuntimeError(f"{layer} 的 tools_set 未收到完整回复，写入结果未知：{exc}") from exc
