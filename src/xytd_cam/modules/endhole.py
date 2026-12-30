"""按钻孔刀径计算并写入尾孔。"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, StepService
from xytd_cam.contracts import (
    EndholeContext, EndholePlacement, EndholeRequest, EndholeResult,
)

logger = logging.getLogger(__name__)
_FEATURE_INDEX = re.compile(r"^#\d+\s+")
_TAIL_ATTRIBUTE = re.compile(r"(?:^|[;,\s])\.drill_first_last(?:=([^;,\s]*))?(?=$|[;,\s])")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def format_endhole_coordinate(value: float) -> str:
    """排孔按毫米保留六位小数，预览与 Genesis 共用同一份定点文本。"""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _valid_sizes(values: Iterable[float]) -> Tuple[float, ...]:
    return tuple(sorted({value for value in values if math.isfinite(value) and value > 0}))


def calculate_placements(tool_sizes_um: Iterable[float], start_x: float = 20.0,
                         start_y: float = -10.0, gap_mm: float = 1.0,
                         direction: str = "horizontal") -> Tuple[EndholePlacement, ...]:
    if direction not in ("horizontal", "vertical"):
        raise ValueError("尾孔方向必须为 horizontal 或 vertical。")
    sizes = _valid_sizes(tool_sizes_um)
    x, y = round(start_x, 6), round(start_y, 6)
    placements = []
    for index, size in enumerate(sizes):
        if index:
            distance = (sizes[index - 1] + size) / 2000.0 + gap_mm
            if direction == "horizontal":
                x = round(x + distance, 6)
            else:
                y = round(y + distance, 6)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("尾孔坐标超出有限范围。")
        # 刀径是微米值，不受毫米坐标的六位小数限制。
        diameter = format(Decimal(str(size)), "f")
        if "." in diameter:
            diameter = diameter.rstrip("0").rstrip(".")
        placements.append(EndholePlacement(f"r{diameter}", size, x, y))
    return tuple(placements)


def _target_key(job: str, step: str, layer: str) -> Tuple[str, str, str]:
    return job.strip().casefold(), step.strip().casefold(), layer.strip().casefold()


def _layer_features(client: GenesisClient, job: str, step: str, layer: str) -> Counter:
    """按本层图元重数做增量核对，不展开子板，也不把图元索引当作身份。"""
    text = client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="mm")
    lines = iter(text.splitlines())
    header = next(lines, "").strip()
    if header.casefold() != f"### Layer - {layer} features data ###".casefold():
        raise ValueError(f"{layer} 的 FEATURES 层名缺失或不符。")
    return Counter(_FEATURE_INDEX.sub("", line.strip()) for line in lines if line.strip())


def _tail_geometry(x: str, y: str, symbol: str, attrs: str) -> Tuple[Decimal, Decimal, Decimal]:
    if (not _NUMBER.fullmatch(x) or not _NUMBER.fullmatch(y)
            or not re.fullmatch(r"r[0-9.]+", symbol) or not _NUMBER.fullmatch(symbol[1:])
            or Decimal(symbol[1:]) <= 0):
        raise ValueError("尾孔坐标或正圆刀径无效。")
    if '"' in attrs or "'" in attrs or _TAIL_ATTRIBUTE.findall(attrs) != ["last"]:
        raise ValueError(f"{symbol} 孔 ({x}, {y}) 未确认 .drill_first_last=last。")
    return Decimal(x), Decimal(y), Decimal(symbol[1:])


def _attribute_tokens(attrs: str) -> Tuple[str, ...]:
    return tuple(sorted(token for token in re.split(r"[,;\s]+", attrs) if token))


def _tail_lines(before: Counter) -> Tuple[Counter, Counter]:
    lines, expected = Counter(), Counter()
    for row, count in before.items():
        body, _, attrs = row.partition(";")
        fields = body.split()
        if not fields or fields[0] not in ("#L", "L") or ".drill_first_last" not in attrs.casefold():
            continue
        if (len(fields) != 8 or fields[6] != "P" or not fields[7].isdecimal()
                or ".canned_text" in attrs.casefold() or attrs.casefold().count(".drill_first_last") != 1
                or not _NUMBER.fullmatch(fields[3]) or not _NUMBER.fullmatch(fields[4])):
            raise ValueError("带 .drill_first_last 的线格式或属性异常，未转换。")
        geometry = _tail_geometry(fields[1], fields[2], fields[5], attrs)
        if geometry[:2] != (Decimal(fields[3]), Decimal(fields[4])):
            raise ValueError("带 .drill_first_last 的线不是零长度尾孔线，未转换。")
        lines[row] = count
        expected[(*geometry, _attribute_tokens(attrs))] += count
    return lines, expected


def _pad_counts(rows: Counter, *, include_attrs: bool) -> Counter:
    pads = Counter()
    for row, count in rows.items():
        body, _, attrs = row.partition(";")
        fields = body.split()
        if (len(fields) not in (6, 8) or fields[0] not in ("#P", "P") or fields[4] != "P"
                or not fields[5].isdecimal()
                or (len(fields) == 8 and (not _NUMBER.fullmatch(fields[6]) or fields[7] not in ("N", "Y")))):
            raise ValueError("新增图元不是预期的正极性圆孔。")
        geometry = _tail_geometry(fields[1], fields[2], fields[3], attrs)
        key = (*geometry, _attribute_tokens(attrs)) if include_attrs else geometry
        pads[key] += count
    return pads


@contextmanager
def _selected_tail_lines(client: GenesisClient, layer: str, count: int, errors: List[str]) -> Iterator[None]:
    com = client.checked_com
    if com("get_affect_layer").strip().split() != [layer]:
        raise RuntimeError(f"未确认唯一影响层为 {layer}，未转换零长度尾孔线。")
    try:
        com("sel_clear_feat")
        com("filter_reset", filter_name="popup")
        com("filter_set", filter_name="popup", include_syms="", exclude_syms="", polarity="positive",
            feat_types="line")
        com("filter_atr_set", filter_name="popup", condition="yes", attribute=".drill_first_last", option="last")
        com("filter_area_strt")
        com("filter_area_end", layer="", filter_name="popup", operation="select", area_type="none",
            inside_area="no", intersect_area="no", lines_only="no", ovals_only="no",
            min_len=0, max_len=0, min_angle=0, max_angle=0)
        selected = com("get_select_count").strip()
        if not selected.isdecimal() or int(selected) != count:
            raise RuntimeError(f"零长度尾孔线选中数量异常，预期 {count}，实际 {selected!r}。")
        yield
    finally:
        for command, params in (("sel_clear_feat", {}), ("filter_reset", {"filter_name": "popup"})):
            if client.communication_failed:
                break
            try:
                com(command, **params)
            except (RuntimeError, OSError, EOFError) as exc:
                logger.exception("尾孔转换清理失败")
                errors.append(f"尾孔转换清理失败（{command}）：{exc}")
        if client.communication_failed:
            errors.append("通信中断，未复位过滤器，请核对选区和 popup 过滤器。")


def _verify_conversion(before: Counter, after: Counter, lines: Counter, expected: Counter) -> None:
    if before - after != lines:
        raise ValueError("零长度尾孔线转换复核失败，原图元变化与预期不符。")
    if _pad_counts(after - before, include_attrs=True) != expected:
        raise ValueError("零长度尾孔线转换复核失败，孔位、刀径或属性不符。")


def _verify_additions(before: Counter, after: Counter, placements: Tuple[EndholePlacement, ...]) -> None:
    """只接受正圆、中心、微米刀径及 last 属性都与计划吻合的新增孔。"""
    if before - after:
        raise ValueError("原有图元减少或发生变化。")
    expected = Counter((Decimal(str(p.x)), Decimal(str(p.y)), Decimal(str(p.diameter_um))) for p in placements)
    added = _pad_counts(after - before, include_attrs=False)
    if added != expected:
        raise ValueError(f"新增尾孔与预览不符，缺少 {sum((expected - added).values())} 颗，"
                         f"多出 {sum((added - expected).values())} 颗。请核对坐标和刀径。")


@contextmanager
def _tail_attributes(client: GenesisClient, errors: List[str]) -> Iterator[None]:
    try:
        client.checked_com("cur_atr_reset")
        client.checked_com("cur_atr_set", attribute=".drill_first_last", option="last")
        yield
    finally:
        if client.communication_failed:
            errors.append("通信中断，未复位尾孔属性，请核对编辑器图层及单位。")
        else:
            try:
                client.checked_com("cur_atr_reset")
            except (RuntimeError, OSError, EOFError) as exc:
                logger.exception("尾孔属性复位失败")
                errors.append(f"尾孔属性复位失败：{exc}")


class EndholeService(StepService):
    def __init__(self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None):
        super().__init__(client, job, step)
        self._previews: Dict[Tuple[str, str, str], Tuple[float, ...]] = {}

    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        sizes = self._read_tools(job, step, drill_layer)
        self._previews[_target_key(job, step, drill_layer)] = sizes
        return sizes

    def _read_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        info = self._client.do_info(f"-t layer -e {job}/{step}/{drill_layer} -d TOOL -o break_sr", units="mm")
        values = info.get("gTOOLdrill_size")
        raw = values if isinstance(values, list) else [values] if isinstance(values, str) else []
        numbers = []
        for value in raw:
            try:
                numbers.append(float(value))
            except (TypeError, ValueError):
                continue
        return _valid_sizes(numbers)

    def load_context(self) -> EndholeContext:
        client = self._client
        if self._job is None and self._step is None:
            job, step = client.get_active_context(live=True)
        else:
            job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的加尾孔工单和 Step。")
        steps, layers = client.list_steps(job), client.list_layers(job, strict_types=True)
        self._previews.clear()
        tables = []
        for layer in layers:
            if layer.layer_type == "drill":
                try:
                    tables.append((layer.name, self.load_tools(job, step, layer.name)))
                except (OSError, RuntimeError, ValueError):
                    logger.warning("预读 %s 刀具失败，选层时重试", layer.name, exc_info=True)
        return EndholeContext(job, step, steps, layers, tools_by_layer=tuple(tables))

    def _check_target(self, job: str, step: str, layer: str,
                      expected: Optional[Tuple[float, ...]]) -> Tuple[float, ...]:
        matrix = self._client.list_layers(job, strict_types=True)
        if not any(item.name == layer and item.layer_type == "drill" for item in matrix):
            raise ValueError(f"Step {step} 中不存在钻孔层 {layer}。")
        tools = self._read_tools(job, step, layer)
        if expected is not None and tools != expected:
            raise ValueError(f"{job}/{step}/{layer} 刀径已变化，未写入尾孔。请刷新并重新确认预览。")
        if not tools:
            raise ValueError(f"图层 {layer} 未检测到有效钻孔刀径。")
        return tools

    def apply(self, request: EndholeRequest, *,
              expected_tool_sizes_um: Optional[Tuple[float, ...]] = None) -> EndholeResult:
        job, step, layer = request.job.strip(), request.step.strip(), request.drill_layer.strip()
        if not job or not step or not layer:
            return EndholeResult(False, layer, message="请提供工单、Step 和目标钻孔层。")
        if any(char in part for part in (job, step, layer) for char in ",=/\r\n\0"):
            return EndholeResult(False, layer, message="工单、Step 或钻孔层名包含无效的命令分隔符。")
        if (not all(math.isfinite(value) for value in (request.start_x, request.start_y, request.gap_mm))
                or request.gap_mm <= 0 or request.direction not in ("horizontal", "vertical")):
            return EndholeResult(False, layer, message="请提供有限坐标、正间距和有效的排布方向。")

        client = self._client
        written = converted = 0
        conversion_sent = False
        pending = None
        verified = False
        cleanup_errors = []
        failure = ""
        try:
            active_job, _ = client.get_active_context(live=True)
            if active_job.casefold() != job.casefold():
                return EndholeResult(False, layer, message=f"当前料号为 {active_job}，未写入 {job}。请刷新并重新选层。")
            if step not in client.list_steps(job):
                return EndholeResult(False, layer, message=f"工单 {job} 中不存在 Step {step}。")
            # Runner 每次调用独立创建服务。直接调用同一实例时也保护上次预览。
            if expected_tool_sizes_um is None:
                expected_tool_sizes_um = self._previews.get(_target_key(job, step, layer))
            tools = self._check_target(job, step, layer, expected_tool_sizes_um)
            placements = calculate_placements(tools, request.start_x, request.start_y, request.gap_mm, request.direction)

            com = client.checked_com
            with client.command_scope(cleanup_errors):
                client.open_step(job, step)
                with client.working_units("mm", cleanup_errors):
                    before = _layer_features(client, job, step, layer)
                    lines, expected = _tail_lines(before)
                    self._check_target(job, step, layer, tools)
                    active_job, active_step = client.get_active_context(live=True)
                    if (active_job.casefold(), active_step.casefold()) != (job.casefold(), step.casefold()):
                        raise RuntimeError("活动料号或 Step 已切换，未写入尾孔。请刷新并重新确认。")
                    with client.preserve_editor_state(cleanup_errors, strict_snapshot=True):
                        com("clear_layers")
                        with client.isolated_layer_scope(
                            layer, work_layer=layer, clear_selection=False, restore_state=False, errors=cleanup_errors,
                        ):
                            if lines:
                                with _selected_tail_lines(client, layer, lines.total(), cleanup_errors):
                                    conversion_sent = True
                                    com("sel_line2pad")
                                if client.communication_failed or cleanup_errors:
                                    raise RuntimeError("尾孔转换后未确认选区和过滤器已复位。")
                                after_convert = _layer_features(client, job, step, layer)
                                _verify_conversion(before, after_convert, lines, expected)
                                before = after_convert
                                converted = lines.total()
                            with _tail_attributes(client, cleanup_errors):
                                for p in placements:
                                    pending = p
                                    com("add_pad", xscale=1, symbol=p.symbol, nx=1, yscale=1, mirror="no", dx=0,
                                        angle=0, x=format_endhole_coordinate(p.x), y=format_endhole_coordinate(p.y),
                                        ny=1, dy=0, polarity="positive", attributes="yes")
                                    written += 1
                                    pending = None
                    if not client.communication_failed:
                        _verify_additions(before, _layer_features(client, job, step, layer), placements)
                        verified = True
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("写入尾孔失败")
            if pending is not None:
                unknown = isinstance(exc, (GenesisCommunicationError, OSError, EOFError))
                status = "写入结果未知" if unknown else "写入失败"
                failure = f"第 {written + 1} 颗尾孔（{pending.symbol}）{status}：{exc}"
            elif written and not verified:
                failure = f"尾孔写后复核失败：{exc}"
            else:
                failure = f"写入尾孔失败：{exc}"

        if failure or cleanup_errors or not verified:
            messages = [message for message in (failure, *cleanup_errors) if message]
            target = f"{job}/{step}/{layer}"
            if conversion_sent:
                messages.append(f"{target} 现场可能已转换零长度尾孔线。")
            if written and not verified and pending is None:
                messages.append(f"{target} 有 {written} 次 add_pad 返回成功，图元未通过复核。")
            elif written or pending is not None:
                messages.append(f"{target} 按命令回复已确认写入 {written} 颗尾孔。")
            if conversion_sent or written or pending is not None:
                messages.append("请核对现场，不要重复写入。")
            return EndholeResult(False, layer, message="\n".join(messages))
        message = f"已向 {layer} 写入 {written} 颗尾孔"
        if converted:
            message = f"已将 {layer} 的 {converted} 颗零长度尾孔线转为圆孔焊盘，并写入 {written} 颗尾孔"
        return EndholeResult(True, layer, placements, message)
