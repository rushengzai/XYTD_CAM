"""按平行重叠段构造两条目标轴线，求交重接。所有距离均为 mm。"""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from math import dist, hypot

from .model import Point, e105_coordinate

Path = tuple[Point, ...]
EPS = 1e-6


def sub(a, b):
    return a[0] - b[0], a[1] - b[1]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def move(p, u, d):
    return p[0] + u[0] * d, p[1] + u[1] * d


def unit(a, b):
    x, y = sub(b, a)
    length = hypot(x, y)
    if length < EPS:
        raise ValueError("线段退化")
    return x / length, y / length


def normal(u):
    return -u[1], u[0]


def intersection(p, u, q, v):
    divisor = cross(u, v)
    if abs(divisor) < 1e-8:
        return None
    return move(p, u, cross(sub(q, p), v) / divisor)


def clean_step(path: Path) -> Path:
    """仅试消除两段内部同向长线之间的小台阶，原外侧过渡方向与锚点保持不变。"""
    pts = list(path)
    i = 2
    while i + 3 < len(pts):
        prev, a, b, c, d, end = pts[i-2:i+4]
        u = unit(a, b)
        if (dist(b, c) <= 0.005 and min(dist(a, b), dist(c, d)) > 10 * dist(b, c)
                and dot(u, unit(c, d)) > 1 - 1e-10 and dot(sub(c, b), u) >= 0):
            center = move(b, normal(u), cross(u, sub(c, b)) / 2)
            start = intersection(center, u, prev, unit(prev, a))
            stop = intersection(center, u, end, unit(end, d))
            if (start and stop and max(dist(start, a), dist(stop, d)) <= 0.005
                    and dot(sub(start, prev), sub(a, prev)) > 0 and dot(sub(end, stop), sub(end, d)) > 0):
                pts[i-1:i+3] = [start, stop]
                continue
        i += 1
    return tuple(pts)


@dataclass(frozen=True)
class Run:
    a: int
    b: int
    offset: float
    length: float
    point: Point
    spacing: float


def _candidate(left, right, i, j, pitch):
    a, b = left[i:i+2]
    c, d = right[j:j+2]
    u = unit(a, b)
    if dot(u, unit(c, d)) < 1 - 1e-9:
        return None
    lo = max(0., dot(sub(c, a), u))
    hi = min(dist(a, b), dot(sub(d, a), u))
    delta = cross(u, sub(c, a))
    if hi - lo <= EPS or abs(delta) <= EPS:
        return None
    # 对量化产生的微小偏角，限制整段间距漂移，不能把收敛的散开段当作并行段。
    if abs(cross(u, sub(d, c))) > 2 * EPS:
        return None
    delta = (delta + cross(u, sub(d, a))) / 2
    offset = (delta - (pitch if delta > 0 else -pitch)) / 2
    center = move(move(a, u, (lo + hi) / 2), normal(u), delta / 2)
    return Run(i, j, offset, hi - lo, center, abs(delta))


def _detours(path):
    """从同向共线的进入段到返回段，中间离开原轴线的部分为绕行。"""
    previous_exit = 0
    for i in range(len(path) - 4):
        if i < previous_exit:
            continue
        p = path[i+1]
        u = unit(path[i], p)
        for j in range(i+3, len(path)-1):
            q, end = path[j:j+2]
            if dot(sub(q, p), u) <= EPS or dot(u, unit(q, end)) < 1 - 1e-9:
                continue
            if max(abs(cross(u, sub(v, p))) for v in (q, end)) > 2 * EPS:
                continue
            # 两端较短的散开引线也可能同轴，中间长干线应参与调距。
            if i == 0 and j == len(path)-2 and dist(p, q) > dist(path[i], p) + dist(q, end):
                continue
            if any(abs(cross(u, sub(v, p))) > 2 * EPS for v in path[i+2:j]):
                previous_exit = j
                yield i, j
            break


def _split_opposite(path, partner):
    """只有本段同时跨过对侧进、出两端时才分割，投影间保留原轴线。"""
    cuts = defaultdict(set)
    for first, last in _detours(partner):
        for i, (a, b) in enumerate(pairwise(path)):
            if not (_candidate(path, partner, i, first, 0) and _candidate(path, partner, i, last, 0)):
                continue
            u = unit(a, b)
            for p in (partner[first+1], partner[last]):
                t = dot(sub(p, a), u)
                if EPS < t < dist(a, b) - EPS:
                    cuts[i].add(t)
    result = [path[0]]
    for i, (a, b) in enumerate(pairwise(path)):
        for t in sorted(cuts.get(i, ())):
            p = move(a, unit(a, b), t)
            if dist(result[-1], p) > EPS:
                result.append(p)
        result.append(b)
    return tuple(result)


def prepare_paths(left: Path, right: Path) -> tuple[Path, Path]:
    """先消除手工残余台阶，再为单边绕障建立两个独立的可调区。"""
    left, right = clean_step(left), clean_step(right)
    return _split_opposite(left, right), _split_opposite(right, left)


def _protected(path):
    return {k for first, last in _detours(path) for k in range(first+1, last)}


def _terminal_fanout(run, left, right):
    """从两端向内遇到一对相对收拢的斜接时，外侧引线不跟随主段移动。"""
    if min(len(left), len(right)) < 4:
        return False
    if run.a == run.b == 0:
        a, b = left[:3], right[:3]
    elif run.a == len(left)-2 and run.b == len(right)-2:
        a, b = left[:-4:-1], right[:-4:-1]
    else:
        return False
    u = unit(a[0], a[1])
    side = 1 if cross(u, sub(b[1], a[1])) > 0 else -1
    return (side * cross(u, sub(a[2], a[1])) > EPS
            and side * cross(u, sub(b[2], b[1])) < -EPS)


def runs(left: Path, right: Path, pitch: float) -> list[Run]:
    """一一对应的直段才允许移动。两端较宽的引线及中间绕行保持原路径。"""
    candidates = []
    fixed_a, fixed_b = _protected(left), _protected(right)
    for i in range(len(left) - 1):
        if i in fixed_a:
            continue
        for j in range(len(right) - 1):
            if j in fixed_b:
                continue
            item = _candidate(left, right, i, j, pitch)
            if item and not _terminal_fanout(item, left, right):
                candidates.append(item)
    if not candidates:
        return []
    main = max(candidates, key=lambda x: x.length)
    result: list[Run] = []
    for run in sorted(candidates, key=lambda x: -x.length):
        if run.spacing > main.spacing * 1.25 + EPS:
            continue
        if any((run.a - r.a) * (run.b - r.b) <= 0 for r in result):
            continue
        # 连接两段长线的短桥优先用于过渡。
        if run is not main and run.length <= max(run.spacing, 2 * abs(run.offset), pitch):
            continue
        result.append(run)
    return result


def _joint(path, dirs, shifts, i, fixed):
    """点 i 左右移动轴求交。固定端或需要保留的绕行段由主段内侧 45° 接回。"""
    p = path[i]
    prev, nxt = shifts.get(i-1), shifts.get(i)
    if prev is None and nxt is None:
        return [p]
    if prev is not None and nxt is not None:
        q = intersection(move(p, normal(dirs[i-1]), prev), dirs[i-1],
                         move(p, normal(dirs[i]), nxt), dirs[i])
        if q is None or dist(q, p) > 4 * max(abs(prev), abs(nxt)) + EPS:
            raise ValueError("拐点交点超出局部区域")
        return [q]
    after = nxt is not None
    idx = i if after else i-1
    off = shifts[idx]
    if abs(off) < EPS / 2:
        return [p]
    u = dirs[idx]
    axis = move(p, normal(u), off)
    other = i-1 if after else i
    if 0 <= other < len(dirs) and other not in fixed:
        v = dirs[other]
        q = intersection(axis, u, p, v)
        # 只伸缩已有斜接，直角绕行或长斜段保持原拐点。
        if q and 0.15 < abs(dot(u, v)) < 0.97 and dist(q, p) <= 4 * abs(off) + EPS:
            anchor = path[other] if after else path[other+1]
            if dot(sub(q, anchor), sub(p, anchor)) > EPS**2:
                return [q]
    knee = move(axis, u, abs(off) if after else -abs(off))
    return [p, knee] if after else [knee, p]


def route(path: Path, shifts: dict[int, float], *, e105: bool = False) -> Path:
    dirs = [unit(a, b) for a, b in zip(path, path[1:])]
    fixed = _protected(path)
    joints = [_joint(path, dirs, shifts, i, fixed) for i in range(len(path))]
    for i, u in enumerate(dirs):
        if dot(sub(joints[i+1][0], joints[i][-1]), u) <= EPS:
            raise ValueError("过渡空间不足或线段反转")
    # 在仿真写入的坐标精度下复核，避免四舍五入后断开或相碰。
    points = []
    original = set(path)
    for joint in joints:
        for x, y in joint:
            if e105:
                p = (x, y) if (x, y) in original else (e105_coordinate(x), e105_coordinate(y))
            else:
                p = round(x, 6), round(y, 6)
            if points and points[-1] == p:
                raise ValueError("写入网格上出现重合端点")
            if len(points) >= 2:
                u, v = sub(points[-1], points[-2]), sub(p, points[-1])
                if dot(u, v) > 0 and abs(cross(u, v)) <= 1e-10 * hypot(*u):
                    points.pop()
            points.append(p)
    if points[0] != path[0] or points[-1] != path[-1]:
        raise ValueError("原端点精度无法保持")
    return tuple(points)
