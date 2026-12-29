"""Origin snapshots."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import hashlib
from itertools import chain, groupby
import logging
import math
import re
from .origin_common import fingerprint
from .origin_contours import bounds, Edge, read_edges


logger = logging.getLogger("xytd_cam.modules.origin_translation")
_TOL = 0.0001  # mm
_PROFILE_JOINT_LIMIT = 0.0005  # mm，仅限最终 Profile 圆弧接点沿轮廓的微调
_FEATURE = re.compile(r"^(?:#\d+\s+)?(?:#([A-Z]+)|(L|A|P|T|B|S|OB|OS|OC|OE|SE))(?=\s|;|$)")
_LENGTHS = {"L": 4, "A": 6, "P": 2, "T": 2, "B": 2, "OB": 2, "OS": 2, "OC": 4,
            "S": 0, "OE": 0, "SE": 0}
_BOUNDARY = {"OB", "OS", "OC", "OE", "SE"}
_MASK256 = (1 << 256) - 1


@dataclass(frozen=True)
class LayerDigest:
    """整层图元的 O(1) 流式摘要：同连续极性段内允许换序，跨极性或极性不明严守顺序。"""

    count: int
    sha256: str


def _iter_records(lines, extras=False):
    for raw in lines:
        line = raw.strip()
        m = _FEATURE.match(line)
        if not m:
            continue
        kind = m[1] or m[2]
        if extras and kind in _BOUNDARY | {"L", "A", "S"}:
            continue
        tail = line[m.end():].strip()
        yield (kind + " " + tail).rstrip()


def _records(text, extras=False):
    return tuple(_iter_records(text.splitlines(), extras=extras))


def _iter_layer_records(lines, layer):
    """单遍流式校验可选图层标题与每行记录合法性，不留存整层文本。"""
    header = f"### Layer - {layer.rsplit('/', 1)[-1]} features data ###".casefold()
    first_seen = False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not first_seen:
            first_seen = True
            if line.casefold() == header:
                continue
        m = _FEATURE.match(line)
        if not m:
            raise ValueError("图元回读层名不符或含未知记录")
        kind = m[1] or m[2]
        tail = line[m.end():].strip()
        yield (kind + " " + tail).rstrip()


def _digest_items(items, headers=()):
    """按连续同极性段增量哈希：有极性段内多重集等价（O(1) 内存），无极性严守顺序。"""
    outer = hashlib.sha256()
    if headers:
        outer.update(b"H" + repr(tuple(headers)).encode("utf-8") + b"\0")
    total = 0
    active_sign = None
    run_count = run_sum = run_xor = 0

    def flush_run():
        nonlocal active_sign, run_count, run_sum, run_xor
        if run_count:
            outer.update(f"R:{active_sign}:{run_count}:".encode("ascii"))
            outer.update(run_sum.to_bytes(32, "big"))
            outer.update(run_xor.to_bytes(32, "big"))
            run_count = run_sum = run_xor = 0
        active_sign = None

    for item in items:
        total += 1
        sign = _geometry_polarity(item)
        h1 = hashlib.sha256(repr(item).encode("utf-8")).digest()
        if sign is None:
            flush_run()
            outer.update(b"O" + h1)
            continue
        if sign != active_sign:
            flush_run()
            active_sign = sign
        h2 = hashlib.sha256(b"2" + h1).digest()
        run_count += 1
        run_sum = (run_sum + int.from_bytes(h1, "big")) & _MASK256
        run_xor ^= int.from_bytes(h2, "big")
    flush_run()
    outer.update(f"C:{total}".encode("ascii"))
    return LayerDigest(total, outer.hexdigest())


def snapshot_digest(snapshot: "LayerSnapshot") -> LayerDigest:
    return _digest_items(snapshot.geometry, snapshot.headers)


def snapshot_digest_chain(*snapshots: "LayerSnapshot") -> LayerDigest:
    headers = tuple(sorted(h for snap in snapshots for h in snap.headers))
    return _digest_items(chain.from_iterable(snap.geometry for snap in snapshots), headers)


def layer_snapshot_from_lines(lines, layer):
    try:
        return LayerSnapshot.complete(_iter_layer_records(lines, layer))
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


def layer_digest_from_lines(lines, layer) -> LayerDigest:
    """单遍流式扫描并校验整层图元，返回 O(1) 轻量摘要（不构建整层 geometry 列表）。"""
    def _complete_geometries():
        for group in _groups(_iter_layer_records(lines, layer)):
            if len(group) == 1 and group[0].split()[0] == "S":
                raise ValueError("面图元缺少完整边界，无法安全复核")
            yield _geometry(group)

    try:
        return _digest_items(_complete_geometries())
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


def layer_snapshot(text, layer):
    return layer_snapshot_from_lines(text.splitlines(), layer)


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
        reason = self.difference(other)
        if reason and stage:
            logger.error("%s：%s", stage, reason)
        return not reason

    def difference(self, other, *, for_copy=False):
        """返回首处无法核对的原因。单片复制允许固定字段间的分隔空白变化。"""
        if self.count != other.count:
            return f"图元数量变化，预期 {self.count}，实际 {other.count}"
        if self.headers != other.headers:
            return "面数量或面属性发生变化"
        if self.headers and (self.count != 1 or not self.geometry or not other.geometry):
            return "面摘要缺少可复核的轮廓"
        try:
            _match_layer(self.geometry, other.geometry)
        except ValueError:
            try:
                _match_layer(_direction_independent(self.geometry, for_copy),
                             _direction_independent(other.geometry, for_copy), reverse_lines=True)
            except ValueError as exc:
                return str(exc)
        return ""


def remaining_snapshot(
    original: LayerSnapshot, selected: LayerSnapshot, *,
    error_message: str = "选区与原层不一致或包含无法区分的重叠图元，已停止写回。",
) -> LayerSnapshot:
    """同形图元须全部选中或全部保留，保留其余图元的极性顺序和重数。"""
    remove, available = Counter(selected.geometry), Counter(original.geometry)
    if any(available[item] != count for item, count in remove.items()):
        raise RuntimeError(error_message)
    kept = tuple(item for item in original.geometry if item not in remove)
    return LayerSnapshot(len(kept), kept)


def _direction_independent(geometry, for_copy=False):
    """独立弧统一方向。直线在匹配时尝试两个方向，每条仍只占一个名额。"""
    records = []
    for key, coords in geometry:
        kind = key[0][0]
        if for_copy and kind in ("L", "A", "P") and len(key[0]) == 2:
            fields, sep, attrs = key[0][1].partition(";")
            key = ((kind, " ".join(fields.split()) + sep + attrs),)
        if kind == "A" and len(key[0]) == 2:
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


def _match_layer(expected, actual, *, before=None, reverse_lines=False):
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
                         layer=True, ordered=sign is None, reverse_lines=reverse_lines and sign is not None,
                         offset=start)
        match.update((start+i, start+j) for i, j in partial.items())
        start = end
    return match


def _match(expected, actual, *, before=None, layer=False, ordered=False, reverse_lines=False, offset=0):
    """同属性图元按首点分区，候选重叠时用增广路径重新分配，避免贪心误判。"""
    if len(expected) != len(actual):
        raise ValueError(f"图元数量变化，预期 {len(expected)}，实际 {len(actual)}")

    def oriented(key, p, q):
        if reverse_lines and key[0][0] == "L":
            rev = q[2:] + q[:2]
            if _error(p, rev) < _error(p, q):
                return rev
        return q

    def eligible(i, j):
        key, coords = expected[i]
        candidate = oriented(key, coords, actual[j][1])
        return ((before is None or before[i] != actual[j])
                and _error(coords, candidate) <= _TOL + 1e-12
                and (not layer or key[0][0] not in ("A", "S") or _same_arcs(key, coords, actual[j][1])))

    if all(k == m and eligible(i, i)
           for i, ((k, _), (m, _)) in enumerate(zip(expected, actual))):
        return dict(enumerate(range(len(actual))))
    if ordered:
        raise ValueError("极性不明确的图元顺序或内容变化")
    wanted, found = Counter(k for k, _ in expected), Counter(k for k, _ in actual)
    if wanted != found:
        missing = next(iter(wanted - found))
        added = next(iter(found - wanted))
        kind = missing[0][0]
        counts = f"同属性预期 {wanted[missing]}，实际 {found[missing]}"
        if kind != added[0][0]:
            raise ValueError(f"图元类型或数量变化，{kind} {counts}，另有多出的 {added[0][0]} 图元")
        if kind in ("L", "A", "P") and len(missing[0]) == len(added[0]) == 2:
            left, right = (row[0][1].partition(";")[0].split() for row in (missing, added))
            if left and right and left[0] != right[0]:
                raise ValueError(f"图元 {kind} 符号 {left[0]} {counts}，另有多出的 {right[0]} 图元")
        reason = {"S": "面属性或边界结构", "T": "文字内容或属性", "B": "条码内容或属性"}.get(kind, "属性或参数")
        raise ValueError(f"图元 {kind} {reason}变化，{counts}")

    def cell(point):
        return math.floor(point[0]/(2*_TOL)), math.floor(point[1]/(2*_TOL))

    bins = defaultdict(list)
    for j, (key, point) in enumerate(actual):
        bins[(key, *cell(point))].append(j)
        if reverse_lines and key[0][0] == "L" and cell(point) != cell(point[2:]):
            bins[(key, *cell(point[2:]))].append(j)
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
                raise ValueError(f"图元 {offset+start+1} 未移动或无法一一匹配")
            closest = min((oriented(key, point, q) for k, q in actual if k == key), key=lambda q: _error(point, q))
            label = f"图元 {offset+start+1} ({key[0][0]})"
            if _error(point, closest) <= _TOL + 1e-12:
                if layer and key[0][0] in ("A", "S") and not _same_arcs(key, point, closest):
                    raise ValueError(f"{label} 圆弧路径或边界变化")
                raise ValueError(f"{label} 无法一一匹配，请核对重叠图元数量")
            axis = max(range(len(point)), key=lambda a: abs(point[a]-closest[a]))
            raise ValueError(f"{label} 无法一一匹配，坐标项 {axis+1} "
                             f"预期 {point[axis]:.9f}，最近候选 {closest[axis]:.9f}，"
                             f"最大偏差 {_error(point, closest):.9f} mm，容差 {_TOL} mm")
    return match
