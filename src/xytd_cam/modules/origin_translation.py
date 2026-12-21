"""原稿图层快照、轮廓和位移复核。只允许连续同极性图元在段内换序。"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import groupby
import logging
import math
import re

from .origin_common import fingerprint
from .origin_contours import Edge, bounds, outer_profile, read_edges

logger = logging.getLogger(__name__)
_TOL = 0.0001  # mm
_PROFILE_JOINT_LIMIT = 0.0005  # mm，仅限最终 Profile 圆弧接点沿轮廓的微调
_FEATURE = re.compile(r"^(?:#\d+\s+)?(?:#([A-Z]+)|(L|A|P|T|B|S|OB|OS|OC|OE|SE))(?=\s|;|$)")
_LENGTHS = {"L": 4, "A": 6, "P": 2, "T": 2, "B": 2, "OB": 2, "OS": 2, "OC": 4,
            "S": 0, "OE": 0, "SE": 0}
_BOUNDARY = {"OB", "OS", "OC", "OE", "SE"}


def _records(text, extras=False):
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        m = _FEATURE.match(line)
        if not m:
            continue
        kind = m[1] or m[2]
        if extras and kind in _BOUNDARY | {"L", "A", "S"}:
            continue
        tail = line[m.end():].strip()
        rows.append((kind + " " + tail).rstrip())
    return tuple(rows)


def layer_snapshot(text, layer):
    try:
        rows = _records(text)
        # 兼容无标题的图元流。存在标题时核对图层，不能把错页回显或未知行当成空层。
        header = f"### Layer - {layer.rsplit('/', 1)[-1]} features data ###"
        raw = (line.strip() for line in text.splitlines() if line.strip())
        first = next(raw, "")
        count = sum(1 for _ in raw) + int(bool(first) and first.casefold() != header.casefold())
        if count != len(rows):
            raise ValueError("图元回读层名不符或含未知记录")
        return LayerSnapshot.complete(rows)
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


def _groups(records):
    """OE 结束一条边界。面可含多个边界，SE、下一图元或文件末尾结束整个面。"""
    surface = []
    opened = False
    for number, row in enumerate(records, 1):
        kind = row.split(None, 1)[0]
        if kind not in _LENGTHS:
            raise ValueError(f"第 {number} 条为未知图元 {kind}")
        if kind not in _BOUNDARY:
            if opened:
                raise ValueError(f"第 {number} 条前的面边界缺少 OE")
            if surface:
                yield tuple(surface)
                surface = []
            if kind == "S":
                surface.append(row)
            else:
                yield (row,)
            continue
        if not surface:
            raise ValueError(f"第 {number} 条 {kind} 缺少面起点 S")
        if kind == "SE":
            if opened:
                raise ValueError(f"第 {number} 条 SE 前缺少 OE")
            yield tuple(surface)
            surface = []
            continue
        if kind == "OB":
            if opened:
                raise ValueError(f"第 {number} 条面边界重复开始")
            opened = True
        elif not opened:
            raise ValueError(f"第 {number} 条 {kind} 缺少 OB")
        elif kind == "OE":
            if surface[-1].split()[0] == "OB":
                raise ValueError(f"第 {number} 条为空面边界")
            opened = False
        surface.append(row)
    if opened:
        raise ValueError("最后一条面边界缺少 OE")
    if surface:
        yield tuple(surface)


def _polarity(kind, tail):
    # 面的极性紧随 S，线弧、PAD 和文字的极性在符号或字体之后。
    tokens = tail.partition(";")[0].split()
    index = 0 if kind == "S" else 1
    if len(tokens) > index and tokens[index] in ("P", "N"):
        return tokens[index]
    if kind == "P" and len(tokens) == 1:
        return "P"  # 兼容仅给出符号的普通焊盘
    return None


def _raw_polarity(group):
    kind = group[0].split(None, 1)[0]
    size = _LENGTHS[kind] + 1
    fields = group[0].split(None, size)
    return _polarity(kind, fields[size] if len(fields) > size else "")


def _geometry_polarity(item):
    first = item[0][0]
    return _polarity(first[0], first[1] if len(first) > 1 else "")


def _ordered(items, polarity):
    return [row for sign, run in groupby(items, polarity) for row in (sorted(run) if sign else run)]


def revision(records):
    """原稿版本不放宽坐标，不跨正负片边界重排。"""
    try:
        return fingerprint(_ordered(_groups(records), _raw_polarity))
    except ValueError:
        # 预览保留原始版本，写入前由完整解析报告具体图层及错误。
        return fingerprint(records)


def profile_edges(text):
    rows = _records(text)
    if not rows or any(row.split()[0] not in ("L", "A") for row in rows):
        raise ValueError("Profile 临时层缺少轮廓或含无法核对的图元")
    return read_edges("\n".join("#" + row for row in rows))


def _geometry(group):
    signature, coords = [], []
    for row in group:
        kind = row.split(None, 1)[0]
        n = _LENGTHS[kind]
        fields = row.split(None, n+1)
        if len(fields) < n + 1:
            raise ValueError(f"{kind} 图元坐标不完整")
        signature.append((kind, *fields[n+1:]))
        coords.extend(map(float, fields[1:n+1]))
    if not coords or not all(map(math.isfinite, coords)):
        raise ValueError("图元坐标无效")
    return tuple(signature), tuple(coords)


@dataclass(frozen=True)
class LayerSnapshot:
    count: int
    geometry: tuple
    headers: tuple = ()

    @classmethod
    def parse(cls, records):
        features, headers = [], []
        for group in _groups(records):
            if len(group) == 1 and group[0].split()[0] == "S":
                headers.append(group[0])
            else:
                features.append(_geometry(group))
        return cls(len(features) + len(headers), tuple(features), tuple(sorted(headers)))

    def expanded(self, outline):
        if self.count != 1 or len(self.headers) != 1 or self.geometry:
            raise ValueError("面摘要与其他图元共存，无法逐面核对边界")
        if outline.headers or not outline.geometry:
            raise ValueError("临时展开缺少面轮廓")
        endpoints = Counter()
        seen = set()
        for key, points in outline.geometry:
            if key[0][0] not in ("L", "A"):
                raise ValueError("临时展开包含非轮廓图元")
            if key[0][0] == "A":
                edge, = _arcs(key, points)
                bounds((edge,))  # 拒绝半径异常的临时轮廓。
            else:
                edge = Edge(points[:2], points[2:4])
                if edge.a == edge.b:
                    raise ValueError("临时展开存在零长边")
            normal = edge.normalized()
            if normal in seen:
                raise ValueError("临时展开存在重叠边")
            seen.add(normal)
            endpoints.update((points[:2], points[2:4]))
        if any(count != 2 for count in endpoints.values()):
            raise ValueError("临时展开轮廓未闭合或存在分支")
        return LayerSnapshot(self.count, outline.geometry, self.headers)

    def digest(self):
        return fingerprint(self.count, self.headers, _ordered(self.geometry, _geometry_polarity))

    @classmethod
    def complete(cls, records):
        snapshot = cls.parse(records)
        if snapshot.headers:
            raise ValueError("面图元缺少完整边界，无法安全复核")
        return snapshot

    def matches(self, other, stage=""):
        try:
            if self.headers != other.headers or self.count != other.count:
                raise ValueError(f"图元数量或面属性变化，预期 {self.count}，实际 {other.count}")
            if self.headers and (self.count != 1 or not self.geometry or not other.geometry):
                raise ValueError("面摘要缺少可复核的轮廓")
            try:
                _match_layer(self.geometry, other.geometry)
            except ValueError:
                _match_layer(_direction_independent(self.geometry), _direction_independent(other.geometry))
        except ValueError as exc:
            if stage:
                logger.error("%s：%s", stage, exc)
            return False
        return True


def _direction_independent(geometry):
    """独立线弧允许反向，保留符号和属性。面边界按原有顺序复核。"""
    records = []
    for key, coords in geometry:
        kind = key[0][0]
        if kind == "L":
            records.append((key, coords[2:] + coords[:2]))
        elif kind == "A" and len(key[0]) == 2:
            fields, sep, attrs = key[0][1].partition(";")
            prefix, space, direction = fields.rstrip().rpartition(" ")
            if direction == "N":
                key = (("A", prefix + space + "Y" + sep + attrs),)
                coords = coords[2:4] + coords[:2] + coords[4:]
            elif direction == "Y":
                key = (("A", fields.rstrip() + sep + attrs),)
        records.append((key, coords))
    return records


def _error(a, b):
    return max(abs(x-y) for x, y in zip(a, b))


def _arcs(key, coords):
    """面内 OC 以上一个边界点为起点，独立弧自带起点。"""
    offset = 0
    previous = ()
    for row in key:
        kind = row[0]
        n = _LENGTHS[kind]
        points = coords[offset:offset+n]
        if kind in ("A", "OC"):
            fields = row[1].partition(";")[0].split() if len(row) > 1 else ()
            direction = fields[-1] if fields else ""
            if direction not in ("Y", "N"):
                raise ValueError("弧方向不明确")
            start = points[:2] if kind == "A" else previous
            yield Edge(start, points[-4:-2], points[-2:], direction == "Y")
        if kind in ("OB", "OS", "OC"):
            previous = points[:2]
        offset += n


def _sweep(edge):
    cx, cy = edge.center
    start, end = (math.atan2(y - cy, x - cx) for x, y in (edge.a, edge.b))
    return ((start - end) if edge.cw else (end - start)) % math.tau


def _same_arcs(key, source, result):
    for a, b in zip(_arcs(key, source), _arcs(key, result)):
        if ((a.a == a.b) != (b.a == b.b) or abs(_sweep(a) - _sweep(b)) >= math.pi
                or _error(bounds((a,)), bounds((b,))) > _TOL + 1e-12):
            return False
    return True


def _match_layer(expected, actual, *, before=None):
    """逐段分配，禁止跨极性边界寻找同形候选，保留全层下标。"""
    if len(expected) != len(actual):
        raise ValueError(f"图元数量变化，预期 {len(expected)}，实际 {len(actual)}")
    match = {}
    start = 0
    for sign, rows in groupby(expected, _geometry_polarity):
        run = list(rows)
        end = start + len(run)
        found = actual[start:end]
        if any(_geometry_polarity(item) != sign for item in found):
            raise ValueError("图元极性或正负片绘制顺序发生变化")
        partial = _match(run, found, before=None if before is None else before[start:end],
                         layer=True, ordered=sign is None)
        match.update((start+i, start+j) for i, j in partial.items())
        start = end
    return match


def _match(expected, actual, *, before=None, layer=False, ordered=False):
    """同属性图元按首点分区，候选重叠时用增广路径重新分配，避免贪心误判。"""
    if len(expected) != len(actual):
        raise ValueError(f"图元数量变化，预期 {len(expected)}，实际 {len(actual)}")
    def eligible(i, j):
        key, coords = expected[i]
        return ((before is None or before[i] != actual[j])
                and _error(coords, actual[j][1]) <= _TOL + 1e-12
                and (not layer or key[0][0] not in ("A", "S") or _same_arcs(key, coords, actual[j][1])))

    if all(k == m and eligible(i, i)
           for i, ((k, _), (m, _)) in enumerate(zip(expected, actual))):
        return dict(enumerate(range(len(actual))))
    if ordered:
        raise ValueError("极性不明确的图元顺序或内容变化")
    wanted, found = Counter(k for k, _ in expected), Counter(k for k, _ in actual)
    if wanted != found:
        missing = next(iter(wanted - found))
        raise ValueError(f"图元 {missing[0][0]} 类型、符号、极性、属性或面边界结构变化，"
                         f"同属性预期 {wanted[missing]}，实际 {found[missing]}")

    def cell(point):
        return math.floor(point[0]/(2*_TOL)), math.floor(point[1]/(2*_TOL))

    bins = defaultdict(list)
    for j, (key, point) in enumerate(actual):
        bins[(key, *cell(point))].append(j)
    def candidates(key, p):
        x, y = cell(p)
        for u in range(x-1, x+2):
            for v in range(y-1, y+2):
                yield from bins.get((key, u, v), ())

    owner, match = {}, {}
    for start, (key, point) in enumerate(expected):
        queue, parent = deque([start]), {}
        while queue:
            i = queue.popleft()
            p = expected[i][1]
            for j in candidates(key, p):
                if j in parent or not eligible(i, j):
                    continue
                parent[j] = i
                if j in owner:
                    queue.append(owner[j])
                    continue
                while j is not None:
                    i = parent[j]
                    previous = match.get(i)
                    owner[j], match[i] = i, j
                    j = previous
                break
            else:
                continue
            break
        else:
            if before is not None and before[start] in actual:
                raise ValueError(f"图元 {start+1} 未移动或无法一一匹配")
            closest = min((q for k, q in actual if k == key), key=lambda q: _error(point, q))
            axis = max(range(len(point)), key=lambda a: abs(point[a]-closest[a]))
            raise ValueError(f"图元 {start+1} ({key[0][0]}) 无法一一匹配，坐标项 {axis+1} "
                             f"预期 {point[axis]:.9f}，最近候选 {closest[axis]:.9f}，"
                             f"最大偏差 {_error(point, closest):.9f} mm，容差 {_TOL} mm")
    return match


def verify_translation(layer, source, result, dx, dy):
    before, actual = source.geometry, result.geometry
    expected = [(k, tuple(v + (dx if i % 2 == 0 else dy) for i, v in enumerate(p)))
                for k, p in before]
    try:
        if source.count != result.count:
            raise ValueError(f"图元数量变化，预期 {source.count}，实际 {result.count}")
        if source.headers != result.headers:
            raise ValueError("面数量或面属性发生变化")
        if source.headers and (source.count != 1 or not before or not actual):
            raise ValueError("面摘要缺少可复核的轮廓")
        if max(abs(dx), abs(dy)) <= _TOL and Counter(before) == Counter(actual):
            raise ValueError("图元未移动")
        match = _match_layer(expected, actual, before=before)
        maximum = 0.
        for i, j in match.items():
            maximum = max(maximum, _error(expected[i][1], actual[j][1]))
    except ValueError as exc:
        logger.error("归零复核失败 图层=%s 移动前=%d 移动后=%d dx=%.9f dy=%.9f %s",
                     layer, source.count, result.count, dx, dy, exc)
        raise RuntimeError(f"{layer} {exc}") from exc
    logger.info("归零复核通过 图层=%s 移动前=%d 移动后=%d 最大偏差=%.9f mm",
                layer, source.count, result.count, maximum)


def _merge_lines(edges):
    """只消除两条同极性直线之间的共线分点，保留分叉、折返及重复边。"""
    links = defaultdict(set)
    live = dict(enumerate(edges))
    for i, edge in live.items():
        links[edge.a].add(i)
        links[edge.b].add(i)
    for point, ids in links.items():
        if len(ids) != 2:
            continue
        i, j = ids
        a, b = live[i], live[j]
        if a.center or b.center or a.negative != b.negative:
            continue
        start = a.b if point == a.a else a.a
        end = b.b if point == b.a else b.a
        x, y = point[0]-start[0], point[1]-start[1]
        u, v = end[0]-point[0], end[1]-point[1]
        if x*u + y*v <= 0 or abs(x*v-y*u) > 1e-9 * math.dist(start, end):
            continue
        links[end].remove(j)
        links[end].add(i)
        live[i] = Edge(start, end, negative=a.negative)
        del live[j]
    return tuple(live.values())


def _edge_geometry(edge):
    return ((("A" if edge.center else "L", edge.cw, edge.negative),),
            edge.a + edge.b + (edge.center or ()))


def _profile_records(edges):
    records = []
    for edge in edges:
        if edge.center and edge.a == edge.b:
            records.append(((("circle", edge.negative),), edge.center + (math.dist(edge.a, edge.center),)))
        elif edge.center:
            key, points = _edge_geometry(edge if edge.cw else edge.reverse())
            records.append((key, points + bounds((edge,))))
        else:
            # 近垂直线的端点按 x 排序时会因舍入反转，双向匹配避免误判。
            records.extend((_edge_geometry(edge), _edge_geometry(edge.reverse())))
    return records


def _ordered_frame(edges):
    """单一闭环按首尾连接定向。拒绝被 outer_profile 去重或排除的额外图元。"""
    ring, issues = outer_profile(edges)
    if issues or not ring or len(ring) != len(edges):
        return ()
    ordered = [ring[0]]
    for edge in ring[1:]:
        ordered.append(edge if edge.a == ordered[-1].b else edge.reverse())
    return tuple(ordered)


def _same_support(a, b):
    """核对两条有向边的支撑直线或圆，限制垂直于轮廓的偏差。"""
    if a.negative != b.negative or bool(a.center) != bool(b.center) or a.cw != b.cw:
        return False
    dx, dy = a.b[0] - a.a[0], a.b[1] - a.a[1]
    ux, uy = b.b[0] - b.a[0], b.b[1] - b.a[1]
    if dx * ux + dy * uy <= 0:
        return False
    if not a.center:
        for p, q in ((a.a, b.a), (a.b, b.b)):
            x, y = q[0] - p[0], q[1] - p[1]
            if (abs(x * dy - y * dx) > (_TOL + 1e-12) * math.hypot(dx, dy)
                    or abs(x * uy - y * ux) > (_TOL + 1e-12) * math.hypot(ux, uy)):
                return False
        return True

    # 圆心距离与半径差之和是同角度下两条弧的距离上界。排除短弧变成长弧。
    radius_error = max(abs(math.dist(p, a.center) - math.dist(q, b.center))
                       for p, q in ((a.a, b.a), (a.b, b.b)))
    return (math.dist(a.center, b.center) + radius_error <= _TOL + 1e-12
            and abs(_sweep(a) - _sweep(b)) < math.pi)


def _along_joint(incoming, outgoing, other_point):
    """超出普通坐标容差时，两边必须顺接，接点只能沿两边的切向微调。"""
    if not (incoming.center or outgoing.center):
        return False
    x, y = incoming.b
    dx, dy = other_point[0] - x, other_point[1] - y
    if math.hypot(dx, dy) > _PROFILE_JOINT_LIMIT + 1e-12:
        return False

    def tangent(edge):
        if not edge.center:
            return edge.b[0] - edge.a[0], edge.b[1] - edge.a[1]
        u, v = x - edge.center[0], y - edge.center[1]
        return (v, -u) if edge.cw else (-v, u)

    a, b = tangent(incoming), tangent(outgoing)
    return (a[0] * b[0] + a[1] * b[1] > 0
            and all(abs(dx * v - dy * u) <= (_TOL + 1e-12) * math.hypot(u, v)
                    for u, v in (a, b)))


def _adjusted_joints_match(actual, expected):
    """Genesis 建框可能重算近相切的交点。只允许同一闭环上对应的圆弧接点微调。"""
    if not actual or len(actual) != len(expected) or not any(e.center for e in expected):
        return False

    def limits(edges):
        x, y, u, v = bounds(edges)
        return x, y, u, v, u - x, v - y

    try:
        if _error(limits(actual), limits(expected)) > _TOL + 1e-12:
            return False
        source, result = _ordered_frame(expected), _ordered_frame(actual)
    except ValueError:
        # 半径异常等无效图元仍由严格匹配路径报告。
        return False
    if not source or not result:
        return False

    # 从最长弦的圆弧对齐，允许换起点与整圈反向，禁止局部重排或逐点吸附。
    anchor = max((e for e in source if e.center), key=lambda e: math.dist(e.a, e.b))
    start = source.index(anchor)
    source = source[start:] + source[:start]
    for ring in (result, tuple(e.reverse() for e in reversed(result))):
        for offset, edge in enumerate(ring):
            if not edge.center or math.dist(anchor.a, edge.a) > _PROFILE_JOINT_LIMIT + 1e-12:
                continue
            adjusted = False
            for i, a in enumerate(source):
                j = (offset + i) % len(ring)
                b = ring[j]
                if not _same_support(a, b):
                    break
                if _error(a.a, b.a) > _TOL + 1e-12:
                    if not (_along_joint(source[i - 1], a, b.a) and _along_joint(ring[j - 1], b, a.a)):
                        break
                    adjusted = True
            else:
                if adjusted:
                    return True
    return False


def _profile_matches(actual, expected, stage="", log=logger, *, final_frame=False):
    try:
        _match(_profile_records(expected), _profile_records(actual))
        return True
    except ValueError:
        pass
    source, result = _merge_lines(expected), _merge_lines(actual)
    try:
        _match(_profile_records(source), _profile_records(result))
    except ValueError as exc:
        if final_frame and _adjusted_joints_match(result, source):
            if stage:
                log.info("%s：圆弧接点微调，闭合轮廓、位置与尺寸复核通过", stage)
            return True
        if stage:
            log.error("%s：预期 %d 条边，实际 %d 条边，%s", stage, len(expected), len(actual), exc)
        return False
    return True
