"""阻抗线纯几何计划。失败降级以并行段为单位，放弃改宽以整对为单位。"""

from collections import Counter
from dataclasses import dataclass
from math import dist

from shapely import LineString, Point as XY, STRtree
from shapely.ops import nearest_points

from .model import Issue, Line, Pair, Plan, Point
from .pairing import pair_lines
from .routing import Path, Run, prepare_paths, route, runs


def _segments(path: Path, width: float, dcode: int = 0):
    return tuple(Line(p, q, width, dcode) for p, q in zip(path, path[1:]))


def _axis(line):
    return LineString((line.start, line.end))


@dataclass(frozen=True)
class _Conflict:
    point: Point
    reason: str


class _Obstacles:
    """圆头线按解析半径检查，其他铜面由调用方提供实际几何。"""

    def __init__(self, lines, copper):
        self.axes = [_axis(line) for line in lines]
        self.radii = [line.width / 2 for line in lines]
        self.axes.extend(copper)
        self.radii.extend([0.] * len(copper))
        self.radius = max(self.radii, default=0.)
        self.index = STRtree(self.axes)

    def check(self, lines):
        for line in lines:
            axis = _axis(line)
            r = line.width / 2
            for k in self.index.query(axis, predicate="dwithin", distance=r + self.radius + 1e-9):
                if axis.distance(self.axes[k]) <= r + self.radii[k] + 1e-9:
                    point = nearest_points(axis, self.axes[k])[0]
                    return _Conflict((point.x, point.y), "与其他铜相碰")
        return None


def _validate(paths, width):
    a, b = (LineString(path) for path in paths)
    if a.distance(b) <= width + 1e-9:
        p = nearest_points(a, b)[0]
        return _Conflict((p.x, p.y), "两线相碰")
    for path, curve in zip(paths, (a, b)):
        if not curve.is_simple:
            return _Conflict(path[len(path)//2], "走线自交")
        # 排除正常拐点的圆头重叠，拦截两段相距很远的线路折回碰铜。
        parts = _segments(path, width)
        for i, first in enumerate(parts):
            along = 0.
            for j in range(i+2, len(parts)):
                along += dist(parts[j-1].start, parts[j-1].end)
                if along > 2 * width and _axis(first).distance(_axis(parts[j])) <= width:
                    return _Conflict(first.end, "走线回折相碰")
    return None


@dataclass
class _Trial:
    pair: Pair
    original: tuple[Line, ...]
    paths: tuple[Path, Path]
    active: list[Run]
    output: tuple[Line, ...]
    issues: list[Issue]
    e105: bool
    dcodes: tuple[int, int]
    skipped: bool = False

    @property
    def ids(self):
        return self.pair[0].ids + self.pair[1].ids

    def skip(self, conflict):
        self.output = self.original
        self.skipped = True
        self.issues = [Issue(self.ids, conflict.point, conflict.reason + "，整对未改")]

    def downgrade(self, conflict):
        if not self.active:
            self.skip(conflict)
            return
        def distance(r):
            path = self.paths[0]
            return LineString(path[r.a:r.a+2]).distance(XY(conflict.point))

        run = min(self.active, key=distance)
        self.active.remove(run)
        self.issues.append(Issue(self.ids, run.point, conflict.reason + "，此段仅改宽"))

    def rebuild(self, width, fixed):
        while not self.skipped:
            try:
                if self.active:
                    a, b = self.paths
                    paths = (route(a, {r.a: r.offset for r in self.active}, e105=self.e105),
                             route(b, {r.b: -r.offset for r in self.active}, e105=self.e105))
                else:
                    paths = tuple(t.points for t in self.pair)
                self.output = tuple(line for path, code in zip(paths, self.dcodes, strict=True)
                                    for line in _segments(path, width, code))
                conflict = _validate(paths, width) or fixed.check(self.output)
            except ValueError as exc:
                conflict = _Conflict(self.active[-1].point if self.active else self.paths[0][0], str(exc))
            if not conflict:
                return
            self.downgrade(conflict)


def _batch_check(trials, width, fixed):
    # 每次至少撤去一个调整段或冻结一对。冻结后重新检查相邻对与原始路径的关系。
    while True:
        for trial in trials:
            if trial.skipped:
                continue
            others = tuple(line for t in trials if t is not trial for line in t.output)
            conflict = _Obstacles(others, ()).check(trial.output)
            if conflict:
                trial.downgrade(conflict)
                trial.rebuild(width, fixed)
                break
        else:
            return


def plan(lines: tuple[Line, ...], width_um: int, gap_um: int,
         obstacles: tuple[Line, ...] = (), *, copper: tuple = (), e105: bool = False) -> Plan:
    """入参尺寸为正整数微米。只返回确需替换的选区下标和新线段。"""
    if any(type(v) is not int or v <= 0 for v in (width_um, gap_um)):
        raise ValueError("线宽和线距必须为正整数（μm）")
    width = width_um / 1000
    pitch = (width_um + gap_um) / 1000
    pairs, unmatched = pair_lines(lines)
    paired = {i for pair in pairs for trace in pair for i in trace.ids}
    fixed = _Obstacles(obstacles + tuple(line for i, line in enumerate(lines) if i not in paired), copper)
    trials = []
    for pair in pairs:
        paths = prepare_paths(pair[0].points, pair[1].points)
        original = tuple(lines[i] for t in pair for i in t.ids)
        active = runs(*paths, pitch)
        # 调距可能合并旧段或新增过渡段，只在同一根线的 D 码唯一时继承。
        codes = lines[pair[0].ids[0]].dcode, lines[pair[1].ids[0]].dcode
        trial = _Trial(pair, original, paths, active, original, [], e105, codes)
        contact = fixed.check(original)
        if any(lines[i].dcode != code for trace, code in zip(pair, codes) for i in trace.ids):
            trial.skip(_Conflict(paths[0][0], "同一根走线含多个 D 码，无法确定新线段的 D 码"))
        elif contact:
            trial.skip(_Conflict(contact.point, "原走线连接其他铜，无法确认完整预选"))
        elif not active:
            trial.skip(_Conflict(paths[0][0], "没有可靠的并行段"))
        else:
            trial.rebuild(width, fixed)
        trials.append(trial)
    _batch_check(trials, width, fixed)
    removed, added, issues = [], [], list(unmatched)
    for trial in trials:
        issues.extend(trial.issues)
        if Counter(map(Line.key, trial.original)) != Counter(map(Line.key, trial.output)):
            removed.extend(trial.ids)
            added.extend(trial.output)
    return Plan(pairs, tuple(issues), tuple(sorted(removed)), tuple(added))
