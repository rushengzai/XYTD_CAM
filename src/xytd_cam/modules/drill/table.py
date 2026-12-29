"""本层刀具表的严格读写与复核。只读汇总使用宽松解析，禁止将汇总行号用于写表。"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.contracts import SlotTool
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, StepService
from xytd_cam.modules.drl.basics import TOOLS_TAB_TYPE_PARAM

SLOT_SHAPE = "slot"


def format_mm(um: float) -> str:
    """整数微米显示三位小数，小数微米保留原始精度，避免取整前后显示相同。"""
    if um > 0 and um != int(um):
        return format(Decimal(str(um)).scaleb(-3), "f")
    return f"{max(0, int(um)) / 1000.0:.3f}"


def effective_drill_size(tool: SlotTool) -> float:
    """落盘应使用的刀径：有计划改动时取新值，否则沿用原值。"""
    return tool.new_drill_size_um if tool.new_drill_size_um > 0 else tool.drill_size_um


def slot_readback_sizes(target: float) -> Tuple[float, ...]:
    """仅为小数槽刀提供一个可解释的回显。计划和写表始终用原目标。"""
    size = Decimal(str(target))
    if size == size.to_integral_value() or size.as_tuple().exponent < -2:
        return (target,)
    mil = (size / Decimal("25.4")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    echoed = (mil * Decimal("25.4")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if abs(echoed - size) == Decimal("0.01") and echoed % 1:
        return target, float(echoed)
    return (target,)


def verify_tool_table(path: str, planned: Sequence[SlotTool], actual: Sequence[SlotTool],
                      phase: str, *, operation: str, logger: logging.Logger) -> None:
    """复核本次计划。刷新得到的 new_drill_size_um 属于下一次预览，不能当成实测值。"""
    if len(actual) != len(planned):
        raise ValueError(f"{path} {phase}刀具数量不一致，期望 {len(planned)}，实际 {len(actual)}。")
    for before, read in zip(planned, actual):
        target = effective_drill_size(before)
        sizes = (target,)
        if (before.changed and before.shape == SLOT_SHAPE
                and Decimal(str(target)) - Decimal(str(before.drill_size_um)) == 2):
            sizes = slot_readback_sizes(target)
        if ((before.number, before.shape, before.finish_size_um) !=
                (read.number, read.shape, read.finish_size_um) or read.drill_size_um not in sizes):
            raise ValueError(
                f"{path} {phase}刀{before.number} 不一致，原 drill_size={before.drill_size_um} µm。"
                f"期望 {before.shape} finish_size={before.finish_size_um} drill_size={target} µm，"
                f"实际刀{read.number} {read.shape} finish_size={read.finish_size_um} "
                f"drill_size={read.drill_size_um} µm。"
            )
        if before.changed:
            logger.info("%s %s %s 刀%d %s finish_size=%s drill_size 原值=%s 期望=%s 实际=%s µm",
                        operation, phase, path, before.number, read.shape, read.finish_size_um,
                        before.drill_size_um, target, read.drill_size_um)


def verify_slot_table(path: str, planned: Sequence[SlotTool], actual: Sequence[SlotTool],
                      phase: str) -> None:
    """保留两个窗口的刷新复核入口及原日志来源。"""
    verify_tool_table(path, planned, actual, phase, operation="槽孔+2",
                      logger=logging.getLogger("xytd_cam.modules.slot_add_one"))


# tools_tab_add 的 type 只认 plate / nplate / via，统一引用协议真相源
_TYPE_PARAM = TOOLS_TAB_TYPE_PARAM
_BAD_VALUE = re.compile(r"[\s,=\x00]")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_ATTRIBUTES = ("type", "type2", "min_tol", "max_tol", "bit", "user_des", "slot_len")
_VALUE_COLUMNS = tuple("gTOOL" + key for key in ("finish_size", "drill_size", *_ATTRIBUTES))
_TOOL_COLUMNS = {"gTOOLnum", "gTOOLcount", "gTOOLshape", *_VALUE_COLUMNS}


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


def _check_dimensions(info: Mapping[str, object], rows: Sequence[ToolRow], *,
                      planned: Optional[Sequence[SlotTool]], fractional: bool) -> Tuple[ToolRow, ...]:
    """核对原始十进制数。启用小数微米时仅保留能无损往返的尺寸。"""
    checked = list(rows)
    for field in ("finish_size", "drill_size"):
        values = _column(info, "gTOOL" + field)
        if len(values) > len(rows):
            raise ValueError(f"{field} 数量不一致，期望 {len(rows)}，实际 {len(values)}。")
        for index, row in enumerate(checked):
            text = (values[index] if index < len(values) else "") or "缺失"
            value = Decimal(text) if _DECIMAL.fullmatch(text) else None
            if value == getattr(row.tool, field + "_um"):
                continue
            if fractional and value is not None and value > 0 and value != value.to_integral_value():
                number = float(value)
                if math.isfinite(number) and Decimal(str(number)) == value:
                    tool = replace(row.tool, **{field + "_um": number})
                    checked[index] = replace(row, tool=tool)
                    continue
            tool = planned[index] if planned is not None and index < len(planned) else row.tool
            expected = tool.finish_size_um if field == "finish_size" else effective_drill_size(tool)
            rule = "可无损回读" if fractional else "整数"
            raise ValueError(f"刀{tool.number} {field} 不一致，期望 {expected} µm（{rule}），实际 {text}。")
    return tuple(checked)


@dataclass(frozen=True)
class ToolRow:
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


def holes_in_layer(layer: str, rows: Sequence[ToolRow]) -> Tuple[Tuple[str, int, str, float], ...]:
    """提取层内实际在用的有效钻孔刀具：(层, 真实刀号, shape, drill_size µm)。

    过滤 `drill_size_um <= 0` 及未钻空刀（`count <= 0`）。
    """
    holes: List[Tuple[str, int, str, float]] = []
    for row in rows:
        size = row.tool.drill_size_um
        if size > 0 and int(row.count) > 0:
            holes.append((layer, int(row.tool.number), row.tool.shape, size))
    return tuple(holes)


def parse_tool_rows(info: Mapping[str, object]) -> Tuple[ToolRow, ...]:
    """只读解析。汇总报告中的行号不能用于 tools_tab_add。"""
    shapes = _column(info, "gTOOLshape")
    if not shapes:
        return ()

    columns = {key: _column(info, key) for key in _VALUE_COLUMNS}

    def at(key: str, index: int, default: str = "") -> str:
        column = columns[key]
        return column[index] if index < len(column) else default

    rows: List[ToolRow] = []
    for index, shape in enumerate(shapes):
        rows.append(ToolRow(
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


def _local_tool_rows(info: Mapping[str, object]) -> Tuple[ToolRow, ...]:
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


def _verify_preserved_fields(rows: Sequence[ToolRow], actual: Sequence[ToolRow]) -> None:
    """verify_tool_table 已核对刀号、行序、刀型和尺寸，再按本层原刀号核对其余字段。"""
    by_number = {row.tool.number: row for row in actual}
    for before in rows:
        number = before.tool.number
        after = by_number[number]
        for field in ("count", *_ATTRIBUTES):
            expected, observed = getattr(before, field), getattr(after, field)
            if expected != observed:
                label = "加工数" if field == "count" else field
                raise ValueError(f"刀{number} {label} 不一致，期望 {expected!r}，实际 {observed!r}。")


def _size_param(size: float):
    """Genesis 尺寸参数用十进制文本，不发送浮点科学计数法。"""
    return size if isinstance(size, int) else format(Decimal(str(size)), "f")


def _add_params(row: ToolRow, tool: SlotTool) -> Dict[str, object]:
    if tool.drill_size_um <= 0:
        raise ValueError(f"刀 {tool.number}：drill_size 缺失或非正。")
    params: Dict[str, object] = {
        "num": tool.number,
        "shape": tool.shape,
        "type": row.type,
        "min_tol": row.min_tol,
        "max_tol": row.max_tol,
        "finish_size": _size_param(tool.finish_size_um),
        "drill_size": _size_param(effective_drill_size(tool)),
    }
    if row.bit:
        params["bit"] = row.bit
    if row.user_des:
        params["user_des"] = row.user_des
    if row.slot_len != "0":
        params["slot_len"] = row.slot_len
    return params


def read_tool_rows(client: GenesisClient, job: str, step: str, layer: str, *,
                   planned: Optional[Sequence[SlotTool]] = None, fractional: bool = False) -> Tuple[ToolRow, ...]:
    """仅查询本层 TOOL。按原始十进制文本核验尺寸，返回值始终来自实际回读。"""
    info = client.do_info(f"-t layer -e {job}/{step}/{layer} -d TOOL", units="mm")
    rows = _local_tool_rows(info)
    return _check_dimensions(info, rows, planned=planned, fractional=fractional)


@dataclass(frozen=True)
class ToolTablePlan:
    """所有层的完整写表参数必须在第一次 tools_tab_reset 之前校验。"""

    layer: str
    rows: Tuple[ToolRow, ...]
    tools: Tuple[SlotTool, ...]

    def __post_init__(self) -> None:
        if len(self.rows) != len(self.tools):
            raise ValueError(f"{self.layer} 刀具表与计划行数不一致。")
        for row, tool in zip(self.rows, self.tools):
            if row.tool.number != tool.number:
                raise ValueError(f"{self.layer} 刀具表与计划刀号不一致。")
            _add_params(row, tool)


class DrillTableService(StepService):
    """两种刀径调整共用写入顺序。各工具自行决定预览、冲突规则和明细格式。"""

    _operation: str
    _logger: logging.Logger
    _fractional_sizes = False

    def _read_rows(self, job: str, step: str, layer: str,
                   planned: Optional[Sequence[SlotTool]] = None) -> Tuple[ToolRow, ...]:
        rows = read_tool_rows(self._client, job, step, layer, planned=planned, fractional=self._fractional_sizes)
        if planned is not None:
            verify_tool_table(f"{job}/{step}/{layer}", planned, tuple(row.tool for row in rows),
                              "写后复核", operation=self._operation, logger=self._logger)
        return rows

    def _change_detail(self, layer: str, tool: SlotTool) -> str:
        raise NotImplementedError

    def _write_table(self, layer: str, rows: Sequence[ToolRow],
                     planned: Sequence[SlotTool]) -> None:
        com = self._client.checked_com
        com("tools_tab_reset")
        for row, tool in zip(rows, planned):
            com("tools_tab_add", **_add_params(row, tool))
        try:
            com("tools_set", layer=layer, thickness=0, slots="yes", user_params="")
        except (GenesisCommunicationError, OSError, EOFError) as exc:
            raise RuntimeError(f"{layer} 的 tools_set 未收到完整回复，写入结果未知：{exc}") from exc

    def _write_plans(
        self, job: str, step: str, plans: Sequence[ToolTablePlan], *, check_positions=None,
    ) -> Tuple[Tuple[str, ...], Tuple[str, ...], str]:
        """分别返回收到写入回执的层、已复核的改动明细及失败信息。未知结果不重试。"""
        written: List[str] = []
        details: List[str] = []
        unit_errors: List[str] = []
        failure = ""
        phase = "单位检查"
        current = plans[0].layer
        self._client.open_step(job, step)
        try:
            with self._client.working_units("mm", unit_errors):
                for plan in plans:
                    current = plan.layer
                    phase = "写前复核"
                    # 打开编辑器或处理前一层后，原表可能已变，绝不能用旧快照覆盖。
                    if self._read_rows(job, step, current) != plan.rows:
                        raise ValueError("本层刀具表已变化，未重建该层。请刷新并核对。")
                    if check_positions:
                        check_positions(current, plan.rows)
                    phase = "重建刀具表"
                    self._write_table(current, plan.rows, plan.tools)
                    written.append(current)
                    phase = "写后复核"
                    actual = self._read_rows(job, step, current, plan.tools)
                    _verify_preserved_fields(plan.rows, actual)
                    if check_positions:
                        check_positions(current, actual)
                    for tool, row in zip(plan.tools, actual):
                        if tool.changed:
                            detail = self._change_detail(current, tool)
                            if row.tool.drill_size_um != tool.new_drill_size_um:
                                detail += f"（实际回读 {row.tool.drill_size_um} µm）"
                            details.append(detail)
                phase = "单位恢复"
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            failure = f"{job}/{step}/{current} {phase}失败：{exc}"
            self._logger.exception("%s %s，已下发层=%s", self._operation, failure, written)

        messages = [text for text in (failure, *unit_errors) if text]
        if messages:
            if written:
                messages.append(f"已下发写入的层：{'、'.join(written)}。")
            messages.append("已停止后续操作。请先核对 Genesis 刀具表，不要重复执行。")
        return tuple(written), tuple(details), "\n".join(messages)
