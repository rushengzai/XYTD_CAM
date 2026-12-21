"""源钻层与成品的离线对照。源 NUM 不等于 NC 刀号，源遍历顺序也不代表优化路径。"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Optional, Tuple

from xytd_cam.core.drl_archive import DrillArchive
from xytd_cam.core.drl_compare import DrlIssue, DrlLocation, duplicate_warnings
from xytd_cam.core.drl_panel import SourceHole, expand_panel
from xytd_cam.core.drl_parser import DrlFile, DrlOperation


@dataclass(frozen=True)
class SourceComparison:
    job: str
    source_count: int
    matched: int
    source_order_equal: bool
    tails: int
    matched_tails: int
    text_count: int
    differences: Tuple[DrlIssue, ...]
    warnings: Tuple[DrlIssue, ...]

    @property
    def geometry_equal(self) -> bool:
        return not self.differences


@dataclass(frozen=True)
class _Cut:
    location: DrlLocation
    diameter_um: int
    op: DrlOperation


def _shape(hole):
    if hole.end is None:
        return (hole.start,)
    return tuple(sorted((hole.start, hole.end)))


def _neighbors(key):
    def points(point):
        x, y = point
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                yield x + dx, y + dy

    diameter, shape = key
    for a in points(shape[0]):
        if len(shape) == 1:
            yield diameter, (a,)
        else:
            for b in points(shape[1]):
                yield diameter, tuple(sorted((a, b)))


def _pair_near(holes, cuts, pairs, used):
    """仅对遗留差异分组。1 μm 仍是差异，不能算作精确匹配或生产公差。"""
    available = defaultdict(deque)
    for c in cuts:
        if c.op.line not in used:
            available[c.diameter_um, _shape(c.op)].append(c)
    if not available:
        return

    # 相邻候选可能重叠。按几何分桶，用增广路径把已占用的候选让给只能匹配它的孔。
    links = {}
    assigned = defaultdict(dict)
    for index, h in enumerate(holes):
        if index in pairs:
            continue
        root = h.diameter_um, _shape(h)
        queue, previous = deque([root]), {root: None}
        while queue:
            key = queue.popleft()
            if key not in links:
                links[key] = [k for k in _neighbors(key) if k in available]
            free = next((k for k in links[key] if available[k]), None)
            if free is not None:
                cut = available[free].popleft()
                used.add(cut.op.line)
                while previous[key] is not None:
                    parent, occupied = previous[key]
                    moved = assigned[occupied][key].pop()
                    assigned[free].setdefault(key, []).append(moved)
                    old_cut = pairs[moved][1]
                    pairs[moved] = "near", cut
                    key, free, cut = parent, occupied, old_cut
                assigned[free].setdefault(root, []).append(index)
                pairs[index] = "near", cut
                break
            for occupied in links[key]:
                for other, indices in assigned[occupied].items():
                    if indices and other not in previous:
                        previous[other] = key, occupied
                        queue.append(other)


def _pair(holes, cuts):
    """优先同刀径同向，再查反向、同位置异径，最后分析微米差异。"""
    used = set()
    pairs = {}
    for mode in ("exact", "reverse", "diameter"):
        if len(pairs) == len(holes) or len(used) == len(cuts):
            break
        buckets = defaultdict(deque)
        for cut in cuts:
            if cut.op.line in used:
                continue
            key = (_shape(cut.op) if mode == "diameter"
                   else (cut.diameter_um, cut.op.start, cut.op.end))
            buckets[key].append(cut)
        for index, h in enumerate(holes):
            if index in pairs:
                continue
            if mode == "reverse":
                if h.end is None:
                    continue
                key = h.diameter_um, h.end, h.start
            elif mode == "exact":
                key = h.diameter_um, h.start, h.end
            else:
                key = _shape(h)
            if buckets.get(key):
                cut = buckets[key].popleft()
                pairs[index] = mode, cut
                used.add(cut.op.line)

    if len(pairs) < len(holes) and len(used) < len(cuts):
        _pair_near(holes, cuts, pairs, used)
    return pairs, used


def _location(layer: str, hole: SourceHole) -> DrlLocation:
    feature = hole.feature
    label = "文字" if feature.text else f"NUM={feature.tool_number}"
    return DrlLocation(f"{hole.step}/{layer}/features", feature.line, label)


def compare_source(drl: DrlFile, path: Path, *, step: str, layer: str,
                   x_scale: Decimal = Decimal(1), y_scale: Decimal = Decimal(1),
                   font: Optional[Path] = None, mirror_x_before_nc: bool = False) -> SourceComparison:
    """以显式指定的导出 Step、源层及涨缩为准，原大和涨缩均从高精度源坐标产生。"""
    with DrillArchive(path) as archive:
        job = archive.job
        holes = expand_panel(archive, step, layer, x_scale, y_scale, font,
                             mirror_x_before_nc=mirror_x_before_nc)
    return compare_holes(drl, job, layer, holes)


def compare_holes(drl: DrlFile, job: str, layer: str, holes: Tuple[SourceHole, ...]) -> SourceComparison:
    """共用同一套精确匹配、方向、尾孔和告警规则，坐标变换须在调用前完成。"""
    if not holes:
        raise ValueError("源钻层展开后没有加工记录")
    cuts = [_Cut(DrlLocation(drl.source, op.line, section.tool.number), section.tool.diameter_um, op)
            for section in drl.sections for op in section.operations]
    source_order_equal = len(holes) == len(cuts) and all(
        (h.diameter_um, h.start, h.end) == (c.diameter_um, c.op.start, c.op.end)
        for h, c in zip(holes, cuts))
    # 末孔独立计重，多个同径刀段不可共用一次末孔命中。
    ends = Counter((s.tool.diameter_um, _shape(s.operations[-1])) for s in drl.sections)
    pairs, used = _pair(holes, cuts)
    differences = []
    warnings = list(duplicate_warnings(drl, actual=True))
    matched = tails = matched_tails = text_count = 0
    text_lines = set()
    for index, h in enumerate(holes):
        mode, cut = pairs.get(index, ("missing", None))
        old = _location(layer, h)
        new = cut.location if cut else None
        if h.feature.issue:
            warnings.append(DrlIssue("source_tool", f"{h.feature.issue}，仅按符号 {h.feature.symbol} 核对几何",
                                     old, new))
        if h.feature.text:
            text_count += 1
            if old not in text_lines:
                text_lines.add(old)
                warnings.append(DrlIssue("text_fit", f"按 canned_57 样本拟合展开，使用临时层 {layer}_", old, None))
        if mode in ("exact", "reverse"):
            matched += 1
            if mode == "reverse":
                warnings.append(DrlIssue("slot_reversed", "G85 方向与源端点顺序相反", old, new))
        elif mode == "diameter":
            detail = f"同位置刀径不同，源 {h.diameter_um} μm，成品 {cut.diameter_um} μm，{drl.lines[cut.op.line - 1].text}"
            differences.append(DrlIssue(mode, detail, old, new))
        elif mode == "near":
            detail = f"逐轴差异在 1 μm 内，源端点 {_shape(h)}，成品 {_shape(cut.op)}，单位 μm"
            differences.append(DrlIssue("rounding_delta", detail, old, new))
        else:
            differences.append(DrlIssue("missing", f"未匹配源图元，刀径 {h.diameter_um}，端点 {_shape(h)}，单位 μm",
                                        old, None))
        if h.feature.last:
            tails += 1
            key = h.diameter_um, _shape(h)
            if ends[key]:
                matched_tails += 1
                ends[key] -= 1
            else:
                warnings.append(DrlIssue("tail", "标记尾孔未精确命中同径刀段末孔", old, new))
    for c in cuts:
        if c.op.line not in used:
            detail = f"未匹配成品记录，刀径 {c.diameter_um} μm，{drl.lines[c.op.line - 1].text}"
            differences.append(DrlIssue("extra", detail, None, c.location))
    return SourceComparison(job, len(holes), matched, source_order_equal, tails, matched_tails,
                            text_count, tuple(differences), tuple(warnings))
