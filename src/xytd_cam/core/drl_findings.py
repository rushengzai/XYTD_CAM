"""单图层钻带判定。证据不足与确凿差异都阻止交付，等效记录只在全层通过后生成。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import islice

from .drl_numbers import _decimal, _um


@dataclass(frozen=True)
class DrillFinding:
    level: str
    message: str
    occurrences: int = 1


# 记录的上限不影响核验范围。分别计数，避免先出现的大量待复核项遮住确定差异。
_DETAIL_LIMIT = 500


class DrillReport:
    """保持 ValueError 首错契约。请求明细时继续检查有独立判据的记录。"""

    def __init__(self, findings: list[DrillFinding] | None):
        self.findings = findings
        self.first = ""
        self.counts = Counter()

    def reject(self, reason: str, detail: str = "", *, confirmed: bool = False) -> None:
        if self.findings is None:
            raise ValueError(reason)
        if not self.first:
            self.first = reason
        self.add("error" if confirmed else "review", detail or reason)

    def add(self, level: str, message: str) -> None:
        self.counts[level] += 1
        if self.findings is not None and self.counts[level] <= _DETAIL_LIMIT:
            self.findings.append(DrillFinding(level, message))

    def finish(self) -> None:
        if self.findings is not None:
            for level, count in self.counts.items():
                if count > _DETAIL_LIMIT:
                    rest = count - _DETAIL_LIMIT
                    self.findings.append(DrillFinding(level, f"同级另有 {rest} 项未展开。", rest))
        if self.first:
            raise ValueError(self.first)


def feature_context(parts: list[str]) -> str:
    """只回显已解析的数字，不取原始属性或注释。源刀号不能用来推断 NC 刀号。"""
    if not parts or parts[0] not in ("#P", "P", "#L", "L", "#T", "T"):
        return ""
    index = 5 if parts[0] in ("#L", "L") else 3
    values = []
    for label, value in zip(("X", "Y", "终点 X", "终点 Y"), parts[1:index]):
        try:
            values.append(f"{label}={_decimal(value, label)} mm")
        except ValueError:
            continue
    if len(parts) > index + 2 and parts[0] in ("#L", "L", "#P", "P"):
        try:
            symbol = parts[index]
            if symbol.startswith("r"):
                values.append(f"钻径 {_decimal(symbol[1:], '刀径')} µm")
            elif symbol.startswith("oval"):
                width, height = (_decimal(v, "长圆槽尺寸") for v in symbol[4:].split("x"))
                if min(width, height) > 0 and width != height:
                    values.append(f"钻径 {min(width, height)} µm")
        except ValueError:
            pass
        source = parts[index + 2]
        if source.isascii() and source.isdecimal() and len(source) <= 9 and int(source):
            values.append(f"源刀号 {int(source)}")
    return "，".join(values) + "。" if values else ""


def _position(start, end):
    x, y = start
    pos = f"X={x} Y={y}"
    if end is not None:
        pos += f" → X={end[0]} Y={end[1]}"
    return pos + " µm"


class RequiredCenters:
    """仅用于已拦截批次。把每一把刀都算作可能命中，仍缺的圆孔才能定位。"""

    def __init__(self):
        self.counts = Counter()
        self.examples = {}
        self.mixed = set()

    def add(self, start, number, line):
        self.counts[start] += 1
        # 同中心有不同来源时不把缺项归给首行。只保存原行引用，避免为整板逐孔复制字段。
        if self.examples.setdefault(start, (number, line))[1] != line:
            self.mixed.add(start)

    def report_missing(self, report, drl):
        if not self.counts:
            return 0
        # 现有记录逐次抵扣。不能把槽的起点或文字原点算作成品圆孔。
        for section in drl.sections:
            for op in section.operations:
                if op.end is None and self.counts.get(op.start, 0) > 0:
                    self.counts[op.start] -= 1
        missing = 0
        for start, count in self.counts.items():
            if count <= 0:
                continue
            missing += count
            if report.counts["error"] >= _DETAIL_LIMIT:
                report.counts["error"] += 1
                continue
            number, line = self.examples[start]
            if start in self.mixed:
                source = f"同中心有多个来源（如 FEATURES 第 {number} 行），不能确定缺少哪把源刀的加工。"
            else:
                parts = line.partition(";")[0].split()
                if len(parts) in (7, 9):
                    parts = parts[1:]  # 已校验的带编号圆孔。
                source = f"FEATURES 第 {number} 行，" + feature_context(parts)
            report.reject(f"成品中心 {_position(start, None)}，合计所有刀仍至少缺圆孔 {count} 次。"
                          f"{source}请核对展开孔位、加工数和配刀。", confirmed=True)
        return missing


def _operation_differences(expected, ovals, actual):
    """先逐条扣除有向直槽和普通孔。只有剩余的 G85 可以匹配未指定起钻端的 oval。"""
    missing, extra = expected - actual, actual - expected
    if ovals:
        remaining = ovals.copy()
        for key in list(extra):
            tool, start, end = key
            if end is None:
                continue
            pair = (tool, min(start, end), max(start, end))
            used = min(extra[key], remaining[pair])
            if used:
                remaining[pair] -= used
                extra[key] -= used
                if not extra[key]:
                    del extra[key]
        missing += remaining
    return missing, extra


def operation_findings(report, reason, drl, missing, extra, source_lines, diameters):
    """差集按各自坐标和重数列示。不得把缺项与位置最接近的多项认作同一加工。"""
    if report.findings is None:
        raise ValueError(reason)
    # 成品行号仅为定位示例，坐标相同的重复操作不能证明具体哪一行多余。
    # 两组都很大时各展示一部分，不能把多项完全挤掉。
    remaining = max(0, _DETAIL_LIMIT - report.counts["error"])
    missing_limit = min(len(missing), max(remaining // 2, remaining - len(extra)))
    extra_limit = remaining - missing_limit
    declared = {t.number: t.diameter_um for t in drl.tools}
    extra_lines = dict.fromkeys(islice(extra, extra_limit))
    for section in drl.sections:
        for op in section.operations:
            key = section.tool.number, op.start, op.end
            if key in extra_lines and extra_lines[key] is None:
                extra_lines[key] = op.line
    for diff, label, origin, lines, sizes, limit in (
        (missing, "缺", "FEATURES", source_lines, diameters, missing_limit),
        (extra, "多", "DRL", extra_lines, declared, extra_limit),
    ):
        for key, count in islice(diff.items(), limit):
            tool, start, end = key
            shape = "槽孔" if end is not None else "圆孔"
            tip = "核对槽端点、线段走刀方向与次数" if end is not None else "核对孔位、配刀和次数"
            detail = (f"{tool} 钻径 {sizes[tool]} µm，{label}{shape} {count} 次，{_position(start, end)}，"
                      f"{origin} 第 {lines[key]} 行。请{tip}。")
            report.reject(reason, detail, confirmed=True)
    report.counts["error"] += max(0, len(missing) + len(extra) - remaining)


def tail_findings(report, reason, drl, missing, tail_lines, diameters):
    last = {section.tool.number: section.operations[-1] for section in drl.sections}
    for key, count in missing.items():
        tool, start, _ = key
        op = last.get(tool)
        actual = f"末刀段结束于 {_position(op.start, op.end)}（DRL 第 {op.line} 行）" if op else "未找到该刀段"
        detail = (f"{tool} 钻径 {diameters[tool]} µm，尾孔 {_position(start, None)} 缺 {count} 次"
                  f"（FEATURES 第 {tail_lines[key]} 行），{actual}。请核对尾孔属性及加工顺序。")
        report.reject(reason, detail, confirmed=True)


def record_equivalences(report, diameters, holes, ovals, converted, slot_tool, resolved):
    for tool, raw in diameters.items():
        if raw != _um(raw):
            report.add("equivalent", f"{tool} 原钻径 {raw} µm，DRL 声明按规则取整为 {_um(raw)} µm。")
    holes.record(report, diameters)
    if converted:
        report.add("equivalent", f"{slot_tool} LT 直槽 1299.97 µm 依同批 TOOL 和 NC 表核为 1300 µm，共 {converted} 次。")
    if ovals:
        totals = Counter()
        for (tool, _, _), count in ovals.items():
            totals[tool] += count
        for tool, count in totals.items():
            report.add("equivalent", f"{tool} 钻径 {diameters[tool]} µm，长圆焊盘槽 {count} 次，允许端点对调。")
    if resolved:
        report.add("equivalent", "依据双单位 S&R、子板和本层图元，确认了存在歧义的加工位置。")
