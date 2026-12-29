"""单图层钻带判定。证据不足与确凿差异都阻止交付，等效记录只在全层通过后生成。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import islice

from .drl_numbers import _decimal, _um


@dataclass(frozen=True)
class DrillFinding:
    level: str
    message: str
    occurrences: int = 1
    locations: str = ""
    shared: bool = False
    omitted: bool = False
    example: str = ""


# 记录的上限不影响核验范围。分别计数，避免先出现的大量待复核项遮住确定差异。
_DETAIL_LIMIT = 500


class ReviewFindings(list[DrillFinding]):
    """在线回执和离线复核按组展示。普通列表调用方仍可逐项取定位。"""


@dataclass
class _Group:
    index: int
    count: int = 0
    example: str = ""
    rows: list[int] = field(default_factory=list)

    def record(self, example: str, line: int) -> None:
        self.count += 1
        if self.count == 2:
            self.example = example
        if line:
            self.rows.append(line)

    def render(self, finding: DrillFinding) -> DrillFinding:
        text = f"{finding.message}同组共 {self.count} 处。"
        ranges = []
        for line in self.rows:
            if ranges and line == ranges[-1][1] + 1:
                ranges[-1][1] = line
            else:
                ranges.append([line, line])
        positions = "、".join(str(a) if a == b else f"{a}–{b}" for a, b in ranges)
        if positions and len(self.rows) < self.count:
            positions += f"。同级另有 {self.count - len(self.rows)} 项未展开。"
        return DrillFinding(finding.level, text, self.count, positions, example=self.example)


def feature_group(reason: str, parts: list[str]) -> tuple:
    """位置和行号仅用于举例；没有可辨刀号的图元也不跨符号、孔型合并。"""
    kind = parts[0].lstrip("#") if parts else ""
    index = {"P": 3, "L": 5, "A": 7}.get(kind)
    if index is None:
        return "feature", reason, kind
    return "feature", reason, kind, tuple(parts[index:index + 3])


class DrillReport:
    """保持 ValueError 首错契约。请求明细时继续检查有独立判据的记录。"""

    def __init__(self, findings: list[DrillFinding] | None):
        self.findings = findings
        self.first = ""
        self.counts = Counter()
        self.grouped = isinstance(findings, ReviewFindings)
        self._groups: dict[tuple, _Group] = {}
        self._stored = Counter()
        self._omitted = Counter()

    def reject(self, reason: str, detail: str = "", *, confirmed: bool = False,
               group: tuple | None = None, example: str = "", line: int = 0) -> None:
        if self.findings is None:
            raise ValueError(reason)
        if not self.first:
            self.first = reason
        self.add("error" if confirmed else "review", detail or reason, group=group, example=example, line=line)

    def add(self, level: str, message: str, *, group: tuple | None = None, example: str = "", line: int = 0) -> None:
        # 核验分支仍读原始次数。有明确分组时，先把同因明细归组，再限制不同组数。
        self.counts[level] += 1
        if self.findings is None:
            return
        key = (level, group) if self.grouped and group is not None else None
        if key is not None and key in self._groups:
            self._groups[key].record(example, line if self.counts[level] <= _DETAIL_LIMIT else 0)
            return
        if self._stored[level] >= _DETAIL_LIMIT:
            self._omitted[level] += 1
            return
        if key is not None:
            self._groups[key] = _Group(len(self.findings))
            self._groups[key].record(example, line)
        self._stored[level] += 1
        self.findings.append(DrillFinding(level, message))

    def finish(self) -> None:
        if self.findings is not None:
            for group in self._groups.values():
                if group.count > 1:
                    self.findings[group.index] = group.render(self.findings[group.index])
            for level, count in self.counts.items():
                rest = self._omitted[level] if self.grouped else count - _DETAIL_LIMIT
                if rest > 0:
                    self.findings.append(DrillFinding(level, f"同级另有 {rest} 项未展开。", rest, omitted=True))
        if self.first:
            raise ValueError(self.first)


def feature_context(parts: list[str]) -> str:
    """只回显已解析的数字，不取原始属性或注释。源刀号不能用来推断 NC 刀号。"""
    if not parts or parts[0] not in ("#P", "P", "#L", "L", "#T", "T", "#A", "A"):
        return ""
    index = {"L": 5, "A": 7}.get(parts[0].lstrip("#"), 3)
    values = []
    for label, value in zip(("X", "Y", "终点 X", "终点 Y"), parts[1:index]):
        try:
            values.append(f"{label}={_decimal(value, label)} mm")
        except ValueError:
            continue
    if len(parts) > index + 2 and parts[0] not in ("T", "#T"):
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
            if not report.grouped and report.counts["error"] >= _DETAIL_LIMIT:
                report.counts["error"] += 1
                continue
            number, line = self.examples[start]
            if start in self.mixed:
                source = f"同中心有多个来源（如 FEATURES 第 {number} 行），不能确定缺少哪把源刀的加工。"
                group = ("mixed",)
            else:
                parts = line.partition(";")[0].split()
                if len(parts) in (7, 9):
                    parts = parts[1:]  # 已校验的带编号圆孔。
                source = f"FEATURES 第 {number} 行，" + feature_context(parts)
                group = feature_group("缺圆孔中心", parts)
            report.reject(f"成品中心 {_position(start, None)}，合计所有刀仍至少缺圆孔 {count} 次。"
                          f"{source}请核对展开孔位、加工数和配刀。", confirmed=True,
                          group=group, example=f"{_position(start, None)}，至少缺 {count} 次。", line=number)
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


def _extra_examples(extra, limit):
    """只为行号清单和每把刀、每种孔型的前两例保留成品行号。"""
    examples = {}
    counts = Counter()
    for index, key in enumerate(islice(extra, limit)):
        kind = key[0], key[2] is not None
        if index >= _DETAIL_LIMIT and (counts[kind] >= 2 or (kind not in counts and len(counts) >= _DETAIL_LIMIT)):
            continue
        counts[kind] += 1
        examples[key] = None
    return examples


def operation_findings(report, reason, drl, missing, extra, source_lines, diameters):
    """差集按各自坐标和重数列示。不得把缺项与位置最接近的多项认作同一加工。"""
    if report.findings is None:
        raise ValueError(reason)
    # 成品行号仅为定位示例，坐标相同的重复操作不能证明具体哪一行多余。
    # 两组都很大时各展示一部分，不能把多项完全挤掉。
    remaining = (len(missing) + len(extra) if report.grouped
                 else max(0, _DETAIL_LIMIT - report.counts["error"]))
    missing_limit = min(len(missing), max(remaining // 2, remaining - len(extra)))
    extra_limit = remaining - missing_limit
    declared = {t.number: t.diameter_um for t in drl.tools}
    extra_lines = _extra_examples(extra, extra_limit)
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
            group = "geometry", label, shape, tool, sizes[tool]
            if lines is extra_lines and key not in lines:
                # 超出定位预算的同组明细仍须准确累计。
                report.add("error", reason, group=group)
                continue
            tip = "核对槽端点、线段走刀方向与次数" if end is not None else "核对孔位、配刀和次数"
            detail = (f"{tool} 钻径 {sizes[tool]} µm，{label}{shape} {count} 次，{_position(start, end)}，"
                      f"{origin} 第 {lines[key]} 行。请{tip}。")
            report.reject(reason, detail, confirmed=True, group=group,
                          example=f"{_position(start, end)}，{origin} 第 {lines[key]} 行。", line=lines[key])
    report.counts["error"] += max(0, len(missing) + len(extra) - remaining)


def wrong_tails(drl, tails, *, ordered: bool) -> Counter:
    """普通机台沿用每段末孔判据，独立机台逐刀核对整段连续尾孔。"""
    if not ordered:
        ends = Counter((s.tool.number, s.operations[-1].start, s.operations[-1].end) for s in drl.sections)
        return tails - ends

    # Counter 首次插入顺序即展平源序。重复标记的位置已无法重建次序，必须拒绝。
    groups = {}
    positions = Counter()
    for key, count in tails.items():
        tool, start, _ = key
        groups.setdefault(tool, []).append(key)
        positions[start] += count
    sections = {}
    hits = Counter()
    for section in drl.sections:
        sections.setdefault(section.tool.number, []).append(section.operations)
        for op in section.operations:
            if op.end is None and op.start in positions:
                hits[op.start] += 1

    wrong = Counter()
    for tool, keys in groups.items():
        parts = sections.get(tool, ())
        ops = parts[0] if len(parts) == 1 else ()
        for offset, key in enumerate(keys, -len(keys)):
            _, start, end = key
            if (tails[key] != 1 or end is not None or positions[start] != 1 or hits[start] != 1
                    or len(ops) < -offset or ops[offset].start != start or ops[offset].end is not None):
                wrong[key] = max(tails[key], 1)
    return wrong


def tail_findings(report, reason, drl, missing, tail_lines, diameters):
    last = {section.tool.number: section.operations[-1] for section in drl.sections}
    for key, count in missing.items():
        tool, start, _ = key
        op = last.get(tool)
        actual = f"末刀段结束于 {_position(op.start, op.end)}（DRL 第 {op.line} 行）" if op else "未找到该刀段"
        detail = (f"{tool} 钻径 {diameters[tool]} µm，尾孔 {_position(start, None)} 缺 {count} 次"
                  f"（FEATURES 第 {tail_lines[key]} 行），{actual}。请核对尾孔属性及加工顺序。")
        report.reject(reason, detail, confirmed=True, group=("tail", tool, diameters[tool]),
                      example=f"{_position(start, None)}，FEATURES 第 {tail_lines[key]} 行。", line=tail_lines[key])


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
