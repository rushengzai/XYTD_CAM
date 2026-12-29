"""钻带逐刀核对、拼板展开与单层判定。"""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_HALF_UP
from itertools import islice, zip_longest
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, List, Optional, TYPE_CHECKING, Tuple

from .basics import DrlFile, DrlOperation, DrlTool, _decimal, _um, expand_text
from .delivery import DrillArchive

if TYPE_CHECKING:
    from .selection import DrillFeature


# 离线逐刀核对。几何按刀径和无向端点计重，另查刀号、方向和加工次序。
@dataclass(frozen=True)
class DrlLocation:
    source: str
    line: int
    tool: str


@dataclass(frozen=True)
class DrlIssue:
    code: str
    message: str
    expected: Optional[DrlLocation]
    actual: Optional[DrlLocation]


@dataclass(frozen=True)
class DrlComparison:
    geometry_equal: bool
    differences: Tuple[DrlIssue, ...]
    warnings: Tuple[DrlIssue, ...]

    @property
    def identical(self) -> bool:
        """刀表、刀段和有序加工记录一致。换行风格与重复告警单独查看。"""
        return not self.differences


@dataclass(frozen=True)
class _Hit:
    tool: DrlTool
    occurrence: int
    op: DrlOperation

    @property
    def section(self):
        return self.tool.number, self.occurrence

    @property
    def shape(self):
        start, end = self.op.start, self.op.end
        if end is None:
            return (start,)
        return (start, end) if start <= end else (end, start)

    def location(self, file: DrlFile) -> DrlLocation:
        return DrlLocation(file.source, self.op.line, self.tool.number)

    def text(self, file: DrlFile) -> str:
        return file.lines[self.op.line - 1].text


def _hits(file: DrlFile) -> Iterator[_Hit]:
    counts = Counter()
    for section in file.sections:
        number = section.tool.number
        counts[number] += 1
        for op in section.operations:
            yield _Hit(section.tool, counts[number], op)


def _duplicates(file: DrlFile, hits: Iterable[_Hit], actual: bool) -> Iterator[DrlIssue]:
    first = {}
    for hit in hits:
        # 同位置跨刀加工也值得复核。反向重复的槽不能因端点对调而漏报。
        original = first.setdefault(hit.shape, hit)
        if original is not hit:
            location = hit.location(file)
            message = (f"重复加工 {hit.text(file)}，首次在第 {original.op.line} 行"
                       f" {original.tool.number}")
            yield DrlIssue("duplicate", message, None if actual else location,
                           location if actual else None)


def duplicate_warnings(file: DrlFile, *, actual: bool = False) -> Tuple[DrlIssue, ...]:
    return tuple(_duplicates(file, _hits(file), actual))


def _structure(expected: DrlFile, actual: DrlFile) -> Iterator[DrlIssue]:
    left = {t.number: t for t in expected.tools}
    right = {t.number: t for t in actual.tools}
    for number in dict.fromkeys((*left, *right)):
        a, b = left.get(number), right.get(number)
        old = DrlLocation(expected.source, a.line, number) if a else None
        new = DrlLocation(actual.source, b.line, number) if b else None
        if not a or not b:
            yield DrlIssue("tool_table", "缺少刀具声明" if a else "新增刀具声明", old, new)
        elif a.diameter_um != b.diameter_um:
            yield DrlIssue("diameter", f"刀径不同，{a.diameter_um} → {b.diameter_um} μm", old, new)

    # 增删声明时只在共同刀号中检查相对次序。
    for a, b in zip((t for t in expected.tools if t.number in right),
                    (t for t in actual.tools if t.number in left)):
        if a.number != b.number:
            yield DrlIssue("tool_table", "刀表声明顺序不同",
                           DrlLocation(expected.source, a.line, a.number),
                           DrlLocation(actual.source, b.line, b.number))
            break
    for x, y in zip_longest(expected.sections, actual.sections):
        if x is None or y is None or x.tool.number != y.tool.number:
            yield DrlIssue("section_order", "刀段数量或换刀顺序不同",
                           DrlLocation(expected.source, x.line, x.tool.number) if x else None,
                           DrlLocation(actual.source, y.line, y.tool.number) if y else None)
            break


def _match(left: List[_Hit], right: List[_Hit], key: Callable):
    """每次匹配消耗一条记录，同键按文件顺序配对，保留剩余记录的次序。"""
    buckets = defaultdict(deque)
    for b in right:
        buckets[key(b)].append(b)
    pairs = []
    unmatched = []
    used = set()
    for a in left:
        candidates = buckets.get(key(a))
        if candidates:
            b = candidates.popleft()
            pairs.append((a, b))
            used.add(b.op.line)
        else:
            unmatched.append(a)
    return pairs, unmatched, [b for b in right if b.op.line not in used]


def _exact(left: List[_Hit], right: List[_Hit]):
    """优先保留完整子序列，避免将 A B A → B A 误判为删除末孔并换序。"""
    def key(hit):
        return hit.section, hit.op.start, hit.op.end

    def groups(hits):
        result = defaultdict(list)
        for hit in hits:
            result[hit.section].append(hit)
        return result

    by_section = groups(right)
    pairs, missing, extra = [], [], []
    for section, before in groups(left).items():
        after = by_section.pop(section, [])
        # 只用两边都出现过的坐标对齐，孤立的新增记录不应干扰重复孔的配对。
        shared = set(map(key, before)).intersection(map(key, after))
        missing.extend(h for h in before if key(h) not in shared)
        extra.extend(h for h in after if key(h) not in shared)
        before = [h for h in before if key(h) in shared]
        after = [h for h in after if key(h) in shared]
        shorter, longer = (before, after) if len(before) <= len(after) else (after, before)
        pos = 0
        aligned, rest = [], []
        for hit in longer:
            if pos < len(shorter) and key(hit) == key(shorter[pos]):
                aligned.append(hit)
                pos += 1
            else:
                rest.append(hit)
        if pos < len(shorter):
            common, removed, added = _match(before, after, key)
            pairs.extend(common)
            missing.extend(removed)
            extra.extend(added)
        elif shorter is before:
            pairs.extend(zip(before, aligned))
            extra.extend(rest)
        else:
            pairs.extend(zip(aligned, after))
            missing.extend(rest)
    for after in by_section.values():
        extra.extend(after)
    return pairs, sorted(missing, key=lambda h: h.op.line), sorted(extra, key=lambda h: h.op.line)


def _gaps(hits, anchors):
    """同段且前一条共同记录相同时，才将剩余记录配为位置变化。"""
    previous = {}
    for hit in hits:
        if hit.op.line in anchors:
            previous[hit.section] = anchors[hit.op.line]
        else:
            yield id(hit), (hit.section, previous.get(hit.section), hit.op.end is None)


def _operations(expected: DrlFile, actual: DrlFile, left: List[_Hit],
                right: List[_Hit]) -> Iterator[DrlIssue]:
    # 先消去相同记录，再查反向、换刀和位置差异。单个漏孔不会导致整段错位。
    original = left
    exact, remaining_left, remaining_right = _exact(left, right)
    matched = {a.op.line: b for a, b in exact}
    gaps = {}
    if remaining_left and remaining_right:
        gaps.update(_gaps(left, {a.op.line: a.op.line for a, b in exact}))
        gaps.update(_gaps(right, {b.op.line: a.op.line for a, b in exact}))
    left, right = remaining_left, remaining_right
    for key in (
        lambda h: (h.section, h.shape),
        lambda h: (h.tool.number, h.shape),
        lambda h: h.shape,
        lambda h: gaps[id(h)],
    ):
        if not left or not right:
            break
        pairs, left, right = _match(left, right, key)
        for a, b in pairs:
            old, new = a.location(expected), b.location(actual)
            if a.section != b.section:
                if a.tool.number != b.tool.number:
                    yield DrlIssue("wrong_tool", f"刀号不同，{a.text(expected)}", old, new)
                else:
                    yield DrlIssue("section_order", f"同一刀号的加工段不同，{a.text(expected)}", old, new)
            else:
                matched[a.op.line] = b
            if a.op.start == b.op.start and a.op.end == b.op.end:
                continue
            detail = f"{a.text(expected)} → {b.text(actual)}"
            if a.op.end is None:
                yield DrlIssue("shift", "圆孔位置不同，" + detail, old, new)
            elif a.shape == b.shape:
                yield DrlIssue("slot_reversed", "槽孔方向反转，" + detail, old, new)
            else:
                yield DrlIssue("slot_endpoint", "槽孔端点不同，" + detail, old, new)
    for a in left:
        yield DrlIssue("missing", f"缺少加工记录 {a.text(expected)}", a.location(expected), None)
    for b in right:
        yield DrlIssue("extra", f"新增加工记录 {b.text(actual)}", None, b.location(actual))

    # 行号只用于判断相对次序，插入、删除或换刀导致的行号偏移不算换序。
    last = {}
    for a in original:
        if a.op.line in matched:
            b = matched[a.op.line]
            if b.op.line < last.get(a.section, 0):
                yield DrlIssue("order", f"刀段内加工顺序不同，{a.text(expected)}",
                               a.location(expected), b.location(actual))
            last[a.section] = b.op.line


def compare_drl(expected: DrlFile, actual: DrlFile) -> DrlComparison:
    """比较两份已成功回读的钻带。精确到微米，不推定生产公差或刀具用途。"""
    left, right = list(_hits(expected)), list(_hits(actual))
    geometry_equal = (Counter((h.tool.diameter_um, h.shape) for h in left) ==
                      Counter((h.tool.diameter_um, h.shape) for h in right))
    differences = list(_structure(expected, actual))
    differences.extend(_operations(expected, actual, left, right))
    warnings = list(_duplicates(expected, left, False))
    warnings.extend(_duplicates(actual, right, True))
    return DrlComparison(geometry_equal, tuple(differences), tuple(warnings))


# 按 Genesis 工单的 Step 层级展开钻层。坐标始终用 inch，最后一次性转成微米。
_Point = Tuple[Decimal, Decimal]
_DATUM = {"X_DATUM", "Y_DATUM", "X_ORIGIN", "Y_ORIGIN"}
_REPEAT = {"NAME", "X", "Y", "DX", "DY", "NX", "NY", "ANGLE", "MIRROR"}
_MAX_RECORDS = 1_000_000


@dataclass(frozen=True)
class _Repeat:
    step: str
    x: Decimal
    y: Decimal
    dx: Decimal
    dy: Decimal
    nx: int
    ny: int
    angle: int
    mirror: bool = False

    def place(self, point: _Point, i: int, j: int) -> _Point:
        x, y = point
        # 子 Step 的正角为顺时针，阵列间距在父 Step 坐标系中。
        x, y = ((x, y), (y, -x), (-x, -y), (-y, x))[self.angle // 90]
        if self.mirror:  # 仅试验核查器可启用，局部镜像不改变父级阵列间距。
            x = -x
        return x + self.x + i * self.dx, y + self.y + j * self.dy


def _number(value: str) -> Decimal:
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,2})?", value):
        raise ValueError(f"stephdr 数值不受支持 {value!r}")
    return Decimal(value)


def _parse_repeat(block: Dict[str, str], allow_mirror: bool = False) -> _Repeat:
    if block.keys() != _REPEAT:
        raise ValueError(f"STEP-REPEAT 字段不完整或不支持 {sorted(_REPEAT ^ block.keys())}")
    mirror = block["MIRROR"] == "YES" and allow_mirror and block["ANGLE"] == "0"
    if (block["MIRROR"] != "NO" and not mirror) or block["ANGLE"] not in ("0", "90", "180", "270"):
        raise ValueError("未验证的子 Step 镜像或角度")
    if not all(re.fullmatch(r"[1-9][0-9]{0,6}", block[k]) for k in ("NX", "NY")):
        raise ValueError("阵列 NX、NY 应为有效正整数")
    return _Repeat(block["NAME"].lower(), *(_number(block[k]) for k in ("X", "Y", "DX", "DY")),
                   int(block["NX"]), int(block["NY"]), int(block["ANGLE"]), mirror)


def _parse_header(header: str, *, allow_mirror: bool = False) -> List[_Repeat]:
    repeats = []
    origin = {}
    block = None
    for number, raw in enumerate(header.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "STEP-REPEAT {" and block is None:
            block = {}
            continue
        if line == "}" and block is not None:
            repeats.append(_parse_repeat(block, allow_mirror))
            block = None
            continue
        key, sep, value = line.partition("=")
        if not sep or key != key.strip() or key.startswith("STEP-REPEAT"):
            raise ValueError(f"stephdr 第 {number} 行格式不支持")
        if block is not None:
            if key in block:
                raise ValueError(f"STEP-REPEAT 重复字段 {key}")
            block[key] = value
        elif key in _DATUM:
            if key in origin or _number(value) != 0:
                raise ValueError(f"重复或非零的 Step 原点 {key}")
            origin[key] = value
        elif key in ("UNITS", "UNIT"):
            if value != "INCH":
                raise ValueError("stephdr 坐标单位不是 inch")
        elif not (key in ("TOP_ACTIVE", "BOTTOM_ACTIVE", "LEFT_ACTIVE", "RIGHT_ACTIVE")
                  or key.startswith(("ONLINE_DRC_", "ONLINE_NET_"))):
            raise ValueError(f"stephdr 第 {number} 行不支持的字段 {key}")
    if block is not None or origin.keys() != _DATUM:
        raise ValueError("stephdr 缺少原点信息或 STEP-REPEAT 未结束")
    return repeats


@dataclass(frozen=True)
class _Feature:
    step: str
    feature: DrillFeature
    diameter: Decimal
    start: _Point
    end: Optional[_Point]


@dataclass(frozen=True)
class SourceHole:
    step: str
    feature: DrillFeature
    diameter_um: int
    start: Tuple[int, int]
    end: Optional[Tuple[int, int]]


def _round(value: Decimal) -> int:
    if not value.is_finite() or abs(value) >= Decimal("999999.5"):
        raise ValueError("源坐标或尺寸超出已支持的公制 3.3 格式")
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _panel_features(archive: DrillArchive, step: str, layer: str, font: Optional[Path],
                    *, mirrored_repeat: Optional[_Repeat] = None) -> List[_Feature]:
    """保留展开后的英寸坐标。仅允许核查器显式指定已核实的顶层镜像阵列。"""
    from .selection import parse_layer

    cache: Dict[str, List[_Feature]] = {}

    def visit(name: str, parents: Tuple[str, ...]) -> List[_Feature]:
        if name in parents or len(parents) >= 64:
            raise ValueError("Step 循环或嵌套过深 " + " → ".join((*parents, name)))
        if name in cache:
            return cache[name]
        header, tools, features = archive.read_step(name, layer)
        try:
            check_mirror = not parents and mirrored_repeat is not None
            repeats = _parse_header(header, allow_mirror=check_mirror)
            if check_mirror and repeats != [mirrored_repeat]:
                raise ValueError("子 Step 与预先核实的镜像阵列不符")
            parsed = parse_layer(tools, features)
        except ValueError as exc:
            raise ValueError(f"{name}/{layer} {exc}") from exc
        result = []

        def check_count(added: int) -> None:
            if len(result) + added > _MAX_RECORDS:
                raise ValueError(f"Step {name} 展开超过 {_MAX_RECORDS} 条，停止离线诊断")

        font_text = None
        for f in parsed.features:
            if f.text is not None:
                if font is None or parents:
                    raise ValueError(f"{name}/{layer}/features:{f.line} 文字需提供 --font 且须位于导出 Step")
                try:
                    if font_text is None:
                        font_text = font.read_text(encoding="ascii")
                    dots = expand_text(f.text, archive.job, layer + "_", font_text)
                except (OSError, ValueError) as exc:
                    raise ValueError(f"{name}/{layer}/features:{f.line} {exc}") from exc
                check_count(len(dots))
                result.extend(_Feature(name, f, diameter, (x, y), None) for x, y, diameter in dots)
            else:
                diameter = f.diameter if f.diameter is not None else f.symbol_size
                if diameter is None or diameter <= 0:
                    raise ValueError(f"{name}/{layer}/features:{f.line} 缺少可核对的刀径")
                check_count(1)
                result.append(_Feature(name, f, diameter, f.start, f.end))
        for repeat in repeats:
            child = visit(repeat.step, parents + (name,))
            if not child:
                continue
            check_count(repeat.nx * repeat.ny * len(child))
            for j in range(repeat.ny):
                for i in range(repeat.nx):
                    for record in child:
                        end = repeat.place(record.end, i, j) if record.end else None
                        result.append(replace(record, start=repeat.place(record.start, i, j), end=end))
        cache[name] = result
        return result

    records = visit(step.lower(), ())
    if not records:
        raise ValueError("源钻层展开后没有加工记录")
    return records


def _panel_holes(records: List[_Feature], scaled: Callable[[_Point], Tuple[int, int]]) -> Tuple[SourceHole, ...]:
    return tuple(SourceHole(r.step, r.feature, _round(r.diameter * Decimal("25.4")),
                            scaled(r.start), scaled(r.end) if r.end else None) for r in records)


def expand_panel(archive: DrillArchive, step: str, layer: str, x_scale: Decimal,
                 y_scale: Decimal, font: Optional[Path], *,
                 mirror_x_before_nc: bool = False) -> Tuple[SourceHole, ...]:
    """只用于回查。刀号关联有疑点时保留 issue，以图元符号作独立几何对照。"""
    for scale in (x_scale, y_scale):
        if not scale.is_finite() or scale <= 0:
            raise ValueError("涨缩系数必须为有限正数")
    if mirror_x_before_nc and (x_scale != 1 or y_scale != 1):
        raise ValueError("仅核对过原大钻层展平后、NC 前按原点将 X 取反")

    def scaled(point: _Point):
        x = -point[0] if mirror_x_before_nc else point[0]
        return _round(x * 25400 * x_scale), _round(point[1] * 25400 * y_scale)

    return _panel_holes(_panel_features(archive, step, layer, font), scaled)


# 单图层钻带判定。证据不足与确凿差异都阻止交付，等效记录只在全层通过后生成。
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
