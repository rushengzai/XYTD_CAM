"""离线逐刀核对。几何按刀径和无向端点计重，另查刀号、方向和加工次序。"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import zip_longest
from typing import Callable, Iterable, Iterator, List, Optional, Tuple

from xytd_cam.core.drl_parser import DrlFile, DrlOperation, DrlTool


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
