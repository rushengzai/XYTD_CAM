"""阻抗走线几何与可验证的替换计划。坐标、图元直径均为毫米。"""

from dataclasses import dataclass

Point = tuple[float, float]


def e105_coordinate(value: float) -> float:
    """E105 临时层实测圆头线坐标步进 0.0000025 mm。"""
    return round(value * 400_000) / 400_000


@dataclass(frozen=True)
class Line:
    start: Point
    end: Point
    width: float
    dcode: int = 0

    def key(self):
        return min(self.start, self.end), max(self.start, self.end), self.width, self.dcode


@dataclass(frozen=True)
class Trace:
    ids: tuple[int, ...]
    points: tuple[Point, ...]


Pair = tuple[Trace, Trace]


@dataclass(frozen=True)
class Issue:
    ids: tuple[int, ...]
    point: Point
    reason: str


@dataclass(frozen=True)
class Plan:
    pairs: tuple[Pair, ...]
    issues: tuple[Issue, ...]
    removed: tuple[int, ...]
    added: tuple[Line, ...]
