"""批量拉边（stretch_edge）后端业务逻辑与零 GUI 纯函数。"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.gateway_client import configured_genesis_dir
from xytd_cam.ui.contracts import (
    LayerMeta, StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult, StretchEdgeServiceProtocol,
)

logger = logging.getLogger(__name__)

_TOL = 0.005
_SELECT_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#L\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?")
_NON_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#(?:P|A|S|T|C|R|F|V)\b")
_PROFILE_OB_RE = re.compile(r"^OB\s+(\S+)\s+(\S+)")
_PROFILE_OS_RE = re.compile(r"^OS\s+(\S+)\s+(\S+)")
_PROFILE_OC_RE = re.compile(r"^OC\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)")
_PROFILE_OE_RE = re.compile(r"^OE")
_REF_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#L\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?")
_REF_ARC_RE = re.compile(r"^\s*(?:#\d+\s+)?#A\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?(?:\s+(\S+))?")
_REF_PAD_RE = re.compile(r"^\s*(?:#\d+\s+)?#P\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?(?:\s+(\S+))?(?:\s+(\S+))?")


@dataclass(frozen=True)
class SelectedLine:
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str
    polarity: str


@dataclass(frozen=True)
class BoxEdge:
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str
    polarity: str
    side: str
    nx: float
    ny: float


@dataclass(frozen=True)
class ClosedBox:
    edges: Tuple[BoxEdge, ...]
    vertices: Tuple[Tuple[float, float], ...]
    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True)
class RefSegment:
    xs: float
    ys: float
    xe: float
    ye: float
    radius: float


@dataclass(frozen=True)
class StretchPlan:
    modified_boxes: int
    unchanged_boxes: int
    moved_edges: int
    output_boxes: Tuple[Tuple[BoxEdge, ...], ...]


def parse_selected_lines(text: str) -> Tuple[SelectedLine, ...]:
    result: List[SelectedLine] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("###"):
            continue
        if _NON_LINE_RE.match(raw):
            raise ValueError("选区包含非线段图元，请仅框选闭合线段框。")
        match = _SELECT_LINE_RE.match(raw)
        if not match:
            continue
        try:
            xs, ys, xe, ye = (float(match.group(i)) for i in (1, 2, 3, 4))
        except (TypeError, ValueError):
            continue
        symbol = match.group(5) or ""
        polarity = "positive" if (match.group(6) or "P").upper() == "P" else "negative"
        result.append(SelectedLine(xs, ys, xe, ye, symbol, polarity))
    return tuple(result)


def _snap_point(points: List[Tuple[float, float]], p: Tuple[float, float], tol: float) -> Tuple[float, float]:
    for existing in points:
        if math.hypot(existing[0] - p[0], existing[1] - p[1]) <= tol:
            return existing
    points.append(p)
    return p


def _signed_area(vertices: Sequence[Tuple[float, float]]) -> float:
    area = 0.0
    for i in range(len(vertices)):
        x1, y1 = vertices[i]
        x2, y2 = vertices[(i + 1) % len(vertices)]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _side_of_edge(nx: float, ny: float) -> str:
    if abs(nx) >= abs(ny):
        return "right" if nx > 0 else "left"
    return "top" if ny > 0 else "bottom"


def extract_closed_boxes(lines: Sequence[SelectedLine], tol: float = 0.005) -> Tuple[ClosedBox, ...]:
    for line in lines:
        length = math.hypot(line.xe - line.xs, line.ye - line.ys)
        if length <= 0.001:
            raise ValueError("选区包含零长度退化线段，请重新框选。")

    vertices: List[Tuple[float, float]] = []
    adjacency: Dict[Tuple[float, float], List[Tuple[SelectedLine, Tuple[float, float]]]] = {}
    edge_records: List[Tuple[SelectedLine, Tuple[float, float], Tuple[float, float]]] = []
    for line in lines:
        p1 = _snap_point(vertices, (line.xs, line.ys), tol)
        p2 = _snap_point(vertices, (line.xe, line.ye), tol)
        if p1 == p2:
            raise ValueError("选区包含零长度退化线段，请重新框选。")
        adjacency.setdefault(p1, []).append((line, p2))
        adjacency.setdefault(p2, []).append((line, p1))
        edge_records.append((line, p1, p2))

    visited: set = set()
    boxes: List[ClosedBox] = []
    for start in vertices:
        if start in visited:
            continue
        comp_vertices: List[Tuple[float, float]] = []
        comp_edges: List[Tuple[SelectedLine, Tuple[float, float], Tuple[float, float]]] = []
        stack = [start]
        visited.add(start)
        while stack:
            v = stack.pop()
            comp_vertices.append(v)
            for line, other in adjacency.get(v, ()):
                key = (id(line),)
                if not any(e[0] is line for e in comp_edges):
                    comp_edges.append((line, v, other))
                if other not in visited:
                    visited.add(other)
                    stack.append(other)

        for v in comp_vertices:
            degree = sum(1 for _line, _other in adjacency.get(v, ()) if _other in set(comp_vertices))
            if degree != 2:
                raise ValueError("选区包含未闭合或交叉线段，请仅框选独立闭合线框。")
        if len(comp_edges) < 3:
            raise ValueError("选区包含未闭合或交叉线段，请仅框选独立闭合线框。")

        # 沿环排序顶点
        ordered = _order_cycle(comp_vertices, comp_edges)
        if _signed_area(ordered) < 0:
            ordered = tuple(reversed(ordered))
        ordered = tuple(ordered)

        # 构建边（按环顺序），每条边有外法向
        box_edges: List[BoxEdge] = []
        n = len(ordered)
        for i in range(n):
            x1, y1 = ordered[i]
            x2, y2 = ordered[(i + 1) % n]
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            nx, ny = dy / length, -dx / length
            # 找到原线段
            symbol, polarity = "r1", "positive"
            for line, a, b in comp_edges:
                if _points_match(a, b, (x1, y1), (x2, y2), tol):
                    symbol, polarity = line.symbol, line.polarity
                    break
            box_edges.append(BoxEdge(x1, y1, x2, y2, symbol, polarity, _side_of_edge(nx, ny), nx, ny))

        xmin = min(p[0] for p in ordered)
        ymin = min(p[1] for p in ordered)
        xmax = max(p[0] for p in ordered)
        ymax = max(p[1] for p in ordered)
        boxes.append(ClosedBox(tuple(box_edges), ordered, xmin, ymin, xmax, ymax))
    return tuple(boxes)


def _points_match(a: Tuple[float, float], b: Tuple[float, float], c: Tuple[float, float], d: Tuple[float, float], tol: float) -> bool:
    return (_near(a, c, tol) and _near(b, d, tol)) or (_near(a, d, tol) and _near(b, c, tol))


def _near(a: Tuple[float, float], b: Tuple[float, float], tol: float) -> bool:
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _order_cycle(vertices: Sequence[Tuple[float, float]], edges: Sequence[Tuple[SelectedLine, Tuple[float, float], Tuple[float, float]]]) -> List[Tuple[float, float]]:
    by_vertex: Dict[Tuple[float, float], List[Tuple[float, float]]] = {}
    for _line, a, b in edges:
        by_vertex.setdefault(a, []).append(b)
        by_vertex.setdefault(b, []).append(a)
    start = vertices[0]
    ordered = [start]
    current = start
    prev = None
    while True:
        neighbors = [v for v in by_vertex.get(current, ()) if v != prev]
        if not neighbors:
            break
        nxt = neighbors[0]
        if nxt == start:
            break
        ordered.append(nxt)
        prev, current = current, nxt
    return ordered


def _discretize_arc(xs: float, ys: float, xe: float, ye: float, xc: float, yc: float, clockwise: bool, radius: float = 0.0) -> List[Tuple[float, float]]:
    start = math.atan2(ys - yc, xs - xc)
    end = math.atan2(ye - yc, xe - xc)
    r = radius if radius > 0 else math.hypot(xs - xc, ys - yc)
    if clockwise:
        sweep = start - end
        if sweep < 0:
            sweep += 2 * math.pi
    else:
        sweep = end - start
        if sweep < 0:
            sweep += 2 * math.pi
    steps = max(1, int(math.ceil(sweep / math.radians(5))))
    points = []
    for i in range(steps + 1):
        t = i / steps
        angle = start - t * sweep if clockwise else start + t * sweep
        points.append((xc + r * math.cos(angle), yc + r * math.sin(angle)))
    for quad in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2):
        if _angle_in_sweep(quad, start, end, clockwise):
            points.append((xc + r * math.cos(quad), yc + r * math.sin(quad)))
    points.sort(key=lambda p: _sweep_position(math.atan2(p[1] - yc, p[0] - xc), start, end, clockwise))
    return points


def _angle_in_sweep(angle: float, start: float, end: float, clockwise: bool) -> bool:
    if clockwise:
        sweep = start - end
        if sweep < 0:
            sweep += 2 * math.pi
        delta = start - angle
        while delta < 0:
            delta += 2 * math.pi
        while delta >= 2 * math.pi:
            delta -= 2 * math.pi
        return delta <= sweep + 1e-9
    sweep = end - start
    if sweep < 0:
        sweep += 2 * math.pi
    delta = angle - start
    while delta < 0:
        delta += 2 * math.pi
    while delta >= 2 * math.pi:
        delta -= 2 * math.pi
    return delta <= sweep + 1e-9


def _sweep_position(angle: float, start: float, end: float, clockwise: bool) -> float:
    if clockwise:
        delta = start - angle
    else:
        delta = angle - start
    while delta < 0:
        delta += 2 * math.pi
    return delta


def _symbol_half_width_mm(sym: str) -> float:
    sym = (sym or "").strip().lower()
    if not sym:
        return 0.0
    match = re.fullmatch(r"[rs](\d+(?:\.\d+)?)", sym)
    if match:
        return float(match.group(1)) / 2000.0
    return 0.0


def _pad_size_mm(sym: str) -> Tuple[float, float]:
    sym = (sym or "").strip().lower()
    match = re.fullmatch(r"[rs](\d+(?:\.\d+)?)", sym)
    if match:
        d = float(match.group(1)) / 1000.0
        return d, d
    match = re.fullmatch(r"(?:rect|oval)(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(?:x[rc]\d+(?:\.\d+)?(?:x\d+)?)?", sym)
    if match:
        return float(match.group(1)) / 1000.0, float(match.group(2)) / 1000.0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", sym)
    if match:
        return float(match.group(1)) / 1000.0, float(match.group(2)) / 1000.0
    return 0.0, 0.0


def parse_odb_profile(text: str) -> Tuple[RefSegment, ...]:
    scale = 25.4
    segments: List[RefSegment] = []
    start_point: Optional[Tuple[float, float]] = None
    current: Optional[Tuple[float, float]] = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        if line.upper().startswith("UNITS=MM"):
            scale = 1.0
            continue
        if line.upper().startswith("UNITS=INCH"):
            scale = 25.4
            continue
        m = _PROFILE_OB_RE.match(line)
        if m:
            start_point = (float(m.group(1)) * scale, float(m.group(2)) * scale)
            current = start_point
            continue
        m = _PROFILE_OS_RE.match(line)
        if m:
            nxt = (float(m.group(1)) * scale, float(m.group(2)) * scale)
            if current is not None:
                segments.append(RefSegment(current[0], current[1], nxt[0], nxt[1], 0.0))
            current = nxt
            continue
        m = _PROFILE_OC_RE.match(line)
        if m:
            xe, ye = float(m.group(1)) * scale, float(m.group(2)) * scale
            xc, yc = float(m.group(3)) * scale, float(m.group(4)) * scale
            cw = (m.group(5) or "N").upper() == "Y"
            if current is not None:
                pts = _discretize_arc(current[0], current[1], xe, ye, xc, yc, cw)
                for i in range(len(pts) - 1):
                    segments.append(RefSegment(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 0.0))
                current = (xe, ye)
            continue
        if _PROFILE_OE_RE.match(line):
            if current is not None and start_point is not None and not _near(current, start_point, 1e-6):
                segments.append(RefSegment(current[0], current[1], start_point[0], start_point[1], 0.0))
            current = None
            start_point = None
            continue
    if current is not None and start_point is not None and not _near(current, start_point, 1e-6):
        segments.append(RefSegment(current[0], current[1], start_point[0], start_point[1], 0.0))
    return tuple(segments)


def parse_reference_features(text: str) -> Tuple[RefSegment, ...]:
    segments: List[RefSegment] = []
    in_surface = False
    surface_start: Optional[Tuple[float, float]] = None
    surface_current: Optional[Tuple[float, float]] = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("###"):
            continue
        if line.upper().startswith("#OB"):
            in_surface = True
            parts = line.split()
            if len(parts) >= 3:
                surface_start = (float(parts[1]), float(parts[2]))
                surface_current = surface_start
            continue
        if in_surface:
            if line.upper().startswith("#OS"):
                parts = line.split()
                if len(parts) >= 3 and surface_current is not None:
                    nxt = (float(parts[1]), float(parts[2]))
                    segments.append(RefSegment(surface_current[0], surface_current[1], nxt[0], nxt[1], 0.0))
                    surface_current = nxt
                continue
            if line.upper().startswith("#OC"):
                parts = line.split()
                if len(parts) >= 6 and surface_current is not None:
                    xe, ye = float(parts[1]), float(parts[2])
                    xc, yc = float(parts[3]), float(parts[4])
                    cw = (parts[5] or "N").upper() == "Y"
                    pts = _discretize_arc(surface_current[0], surface_current[1], xe, ye, xc, yc, cw)
                    for i in range(len(pts) - 1):
                        segments.append(RefSegment(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 0.0))
                    surface_current = (xe, ye)
                continue
            if line.upper().startswith("#OE"):
                if surface_current is not None and surface_start is not None and not _near(surface_current, surface_start, 1e-6):
                    segments.append(RefSegment(surface_current[0], surface_current[1], surface_start[0], surface_start[1], 0.0))
                in_surface = False
                surface_start = surface_current = None
                continue
            continue

        m = _REF_LINE_RE.match(raw)
        if m:
            try:
                xs, ys, xe, ye = (float(m.group(i)) for i in (1, 2, 3, 4))
            except (TypeError, ValueError):
                continue
            radius = _symbol_half_width_mm(m.group(5))
            segments.append(RefSegment(xs, ys, xe, ye, radius))
            continue
        m = _REF_ARC_RE.match(raw)
        if m:
            try:
                xs, ys, xe, ye, xc, yc = (float(m.group(i)) for i in (1, 2, 3, 4, 5, 6))
            except (TypeError, ValueError):
                continue
            radius = _symbol_half_width_mm(m.group(7))
            cw = (m.group(10) or "N").upper() == "Y" if m.group(10) else False
            pts = _discretize_arc(xs, ys, xe, ye, xc, yc, cw)
            for i in range(len(pts) - 1):
                segments.append(RefSegment(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], radius))
            continue
        m = _REF_PAD_RE.match(raw)
        if m:
            try:
                x, y = float(m.group(1)), float(m.group(2))
            except (TypeError, ValueError):
                continue
            sym = m.group(3) or ""
            orient = int(m.group(6) or 0) if (m.group(6) or "").isdigit() else 0
            width, height = _pad_size_mm(sym)
            if width <= 0 or height <= 0:
                continue
            if orient in (1, 3, 5, 7):
                width, height = height, width
            hw, hh = width / 2, height / 2
            segments.extend((
                RefSegment(x - hw, y - hh, x + hw, y - hh, 0.0),
                RefSegment(x + hw, y - hh, x + hw, y + hh, 0.0),
                RefSegment(x + hw, y + hh, x - hw, y + hh, 0.0),
                RefSegment(x - hw, y + hh, x - hw, y - hh, 0.0),
            ))
            continue
    return tuple(segments)


def _validate_request(request: StretchEdgeRequest) -> None:
    if request.mode not in ("auto_near", "manual_edges"):
        raise ValueError("mode 必须为 auto_near 或 manual_edges。")
    if request.ref_type not in ("profile", "layer", "none"):
        raise ValueError("ref_type 必须为 profile、layer 或 none。")
    if request.mode == "auto_near" and request.ref_type == "none":
        raise ValueError("自动贴边模式必须有基准，不能选无基准。")
    if request.direction not in ("out", "in"):
        raise ValueError("direction 必须为 out 或 in。")
    if not math.isfinite(request.offset_mm) or request.offset_mm < 0.0:
        raise ValueError("offset_mm 必须为有限非负数。")
    if request.ref_type == "none" and request.offset_mm <= 0.0:
        raise ValueError("无基准模式下 offset_mm 必须大于 0。")
    if request.mode == "auto_near" and request.near_threshold_mm <= 0.0:
        raise ValueError("自动贴边模式 near_threshold_mm 必须大于 0。")
    if request.mode == "manual_edges":
        if not request.edges:
            raise ValueError("手动指定边模式必须至少勾选一条边。")
        for edge in request.edges:
            if edge not in ("top", "bottom", "left", "right"):
                raise ValueError("手动指定边包含非法边：" + edge)


def _clip_range(seg: RefSegment, axis: str, lo: float, hi: float) -> Optional[Tuple[float, float]]:
    """返回段与 [lo, hi] 条带交集的 min/max 坐标（axis='x' 或 'y'）。"""
    if axis == "x":
        y1, y2 = seg.ys, seg.ye
        if max(y1, y2) < lo or min(y1, y2) > hi:
            return None
        if abs(y2 - y1) <= 1e-6 and abs(seg.xe - seg.xs) > 0.005:
            return None
        xs = []
        if lo <= y1 <= hi:
            xs.append(seg.xs)
        if lo <= y2 <= hi:
            xs.append(seg.xe)
        if abs(y2 - y1) > 1e-6:
            for y in (lo, hi):
                t = (y - y1) / (y2 - y1)
                if 0.0 <= t <= 1.0:
                    xs.append(seg.xs + t * (seg.xe - seg.xs))
        if not xs:
            return None
        return min(xs), max(xs)
    x1, x2 = seg.xs, seg.xe
    if max(x1, x2) < lo or min(x1, x2) > hi:
        return None
    if abs(x2 - x1) <= 1e-6 and abs(seg.ye - seg.ys) > 0.005:
        return None
    ys = []
    if lo <= x1 <= hi:
        ys.append(seg.ys)
    if lo <= x2 <= hi:
        ys.append(seg.ye)
    if abs(x2 - x1) > 1e-6:
        for x in (lo, hi):
            t = (x - x1) / (x2 - x1)
            if 0.0 <= t <= 1.0:
                ys.append(seg.ys + t * (seg.ye - seg.ys))
    if not ys:
        return None
    return min(ys), max(ys)


def _edge_pos(box: ClosedBox, side: str) -> float:
    if side == "left":
        return box.xmin
    if side == "right":
        return box.xmax
    if side == "top":
        return box.ymax
    return box.ymin


def _strip(box: ClosedBox, side: str) -> Tuple[float, float]:
    if side in ("left", "right"):
        return box.ymin - 0.001, box.ymax + 0.001
    return box.xmin - 0.001, box.xmax + 0.001


def _ref_val(seg: RefSegment, side: str, lo: float, hi: float) -> Optional[float]:
    axis = "x" if side in ("left", "right") else "y"
    rng = _clip_range(seg, axis, lo, hi)
    if rng is None:
        return None
    lo_v, hi_v = rng
    if side == "left":
        return lo_v - seg.radius
    if side == "right":
        return hi_v + seg.radius
    if side == "top":
        return hi_v + seg.radius
    return lo_v - seg.radius


def _target_value(side: str, ref_edge: float, direction: str, offset_mm: float) -> float:
    if direction == "out":
        if side == "left":
            return ref_edge - offset_mm
        if side == "right":
            return ref_edge + offset_mm
        if side == "top":
            return ref_edge + offset_mm
        return ref_edge - offset_mm
    if side == "left":
        return ref_edge + offset_mm
    if side == "right":
        return ref_edge - offset_mm
    if side == "top":
        return ref_edge - offset_mm
    return ref_edge + offset_mm


def _box_side_edges(box: ClosedBox, side: str) -> List[int]:
    return [i for i, e in enumerate(box.edges) if e.side == side]


def plan_stretch_boxes(boxes: Sequence[ClosedBox], ref_segments: Sequence[RefSegment], request: StretchEdgeRequest) -> StretchPlan:
    _validate_request(request)
    moved_edges = 0
    modified_boxes = 0
    output: List[Tuple[BoxEdge, ...]] = []

    for box in boxes:
        vertices = [list(v) for v in box.vertices]
        n = len(vertices)
        box_moved = False
        for side in ("left", "right", "top", "bottom"):
            if request.mode == "manual_edges" and side not in request.edges:
                continue
            edge_pos = _edge_pos(box, side)
            lo, hi = _strip(box, side)

            if request.ref_type == "none":
                target = _target_value(side, edge_pos, request.direction, request.offset_mm)
            else:
                candidates = []
                for seg in ref_segments:
                    v = _ref_val(seg, side, lo, hi)
                    if v is None:
                        continue
                    if side == "left" and v >= box.xmax - 0.005:
                        continue
                    if side == "right" and v <= box.xmin + 0.005:
                        continue
                    if side == "top" and v <= box.ymin + 0.005:
                        continue
                    if side == "bottom" and v >= box.ymax - 0.005:
                        continue
                    candidates.append(v)
                if not candidates:
                    continue
                d_min = min(abs(v - edge_pos) for v in candidates)
                if request.mode == "auto_near":
                    if d_min > request.near_threshold_mm:
                        continue
                    blocked = False
                    for other in boxes:
                        if other is box:
                            continue
                        if _blocks(box, other, side, d_min):
                            blocked = True
                            break
                    if blocked:
                        continue
                cluster = [v for v in candidates if abs(v - edge_pos) <= d_min + 0.25]
                ref_edge = min(cluster) if side in ("left", "bottom") else max(cluster)
                target = _target_value(side, ref_edge, request.direction, request.offset_mm)

            if abs(target - edge_pos) <= 0.0005:
                continue
            delta = target - edge_pos
            for i in range(n):
                if box.edges[i].side != side:
                    continue
                if side in ("left", "right"):
                    vertices[i][0] += delta
                    vertices[(i + 1) % n][0] += delta
                else:
                    vertices[i][1] += delta
                    vertices[(i + 1) % n][1] += delta
                moved_edges += 1
                box_moved = True

        new_edges = []
        for i in range(n):
            x1, y1 = vertices[i]
            x2, y2 = vertices[(i + 1) % n]
            orig = box.edges[i]
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy)
            nx, ny = (dy / length, -dx / length) if length > 1e-12 else (orig.nx, orig.ny)
            new_edges.append(BoxEdge(x1, y1, x2, y2, orig.symbol, orig.polarity, _side_of_edge(nx, ny), nx, ny))

        if box_moved:
            area = _signed_area([tuple(v) for v in vertices])
            xs = [v[0] for v in vertices]
            ys = [v[1] for v in vertices]
            if area <= 0 or (max(xs) - min(xs)) <= 0.01 or (max(ys) - min(ys)) <= 0.01:
                raise ValueError("内缩距离过大导致闭合框反转或塌缩，已中止操作。")
            modified_boxes += 1
        output.append(tuple(new_edges))

    return StretchPlan(
        modified_boxes=modified_boxes,
        unchanged_boxes=len(boxes) - modified_boxes,
        moved_edges=moved_edges,
        output_boxes=tuple(output),
    )


def _blocks(box: ClosedBox, other: ClosedBox, side: str, min_ref_dist: float) -> bool:
    if side == "left":
        if other.xmax <= box.xmin + 0.005:
            overlap = min(box.ymax, other.ymax) - max(box.ymin, other.ymin)
            if overlap > 0.005 and (box.xmin - other.xmax) < min_ref_dist:
                return True
    elif side == "right":
        if other.xmin >= box.xmax - 0.005:
            overlap = min(box.ymax, other.ymax) - max(box.ymin, other.ymin)
            if overlap > 0.005 and (other.xmin - box.xmax) < min_ref_dist:
                return True
    elif side == "top":
        if other.ymin >= box.ymax - 0.005:
            overlap = min(box.xmax, other.xmax) - max(box.xmin, other.xmin)
            if overlap > 0.005 and (other.ymin - box.ymax) < min_ref_dist:
                return True
    elif side == "bottom":
        if other.ymax <= box.ymin + 0.005:
            overlap = min(box.xmax, other.xmax) - max(box.xmin, other.xmin)
            if overlap > 0.005 and (box.ymin - other.ymax) < min_ref_dist:
                return True
    return False



def _prof_limits_segments(xmin: float, ymin: float, xmax: float, ymax: float) -> Tuple[RefSegment, ...]:
    return (
        RefSegment(xmin, ymin, xmax, ymin, 0.0),
        RefSegment(xmax, ymin, xmax, ymax, 0.0),
        RefSegment(xmax, ymax, xmin, ymax, 0.0),
        RefSegment(xmin, ymax, xmin, ymin, 0.0),
    )


def _find_profile_path(profile_root: Optional[Path], job: str, step: str) -> Optional[Path]:
    relative = Path(job) / "steps" / step / "profile"
    if profile_root is not None:
        candidate = profile_root / relative
        if candidate.is_file():
            return candidate
    env_dir = os.environ.get("XYTD_GENESIS_JOBS_DIR")
    if env_dir:
        for candidate in (Path(env_dir) / relative, Path(env_dir) / "fw" / "jobs" / relative):
            if candidate.is_file():
                return candidate
    for root in (os.environ.get("GENESIS_DIR"), configured_genesis_dir(), "C:/genesis", "D:/genesis", "E:/genesis"):
        if not root:
            continue
        candidate = Path(root) / "fw" / "jobs" / relative
        if candidate.is_file():
            return candidate
    return None


class StretchEdgeService(StretchEdgeServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None, profile_root: Optional[Path] = None) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._profile_root = profile_root

    def _safe_list_steps(self, job: str, step: str) -> Tuple[str, ...]:
        try:
            steps = self._client.list_steps(job)
            return steps if steps else (step,)
        except (OSError, RuntimeError, ValueError):
            return (step,)

    def _load_profile(self, job: str, step: str) -> Tuple[Tuple[RefSegment, ...], str, str]:
        tmp = f"__xytd_prof_{os.getpid()}"
        # 第 1 优先级：实时 profile_to_rout（免保存，支持最新内存异形 Profile）
        try:
            self._client.delete_layers_quietly((tmp,))
            try:
                status, _ = self._client.com("profile_to_rout", layer=tmp, width=1)
                if status == "0":
                    txt = self._client.do_info_text(f"-t layer -e {job}/{step}/{tmp} -d FEATURES", units="mm")
                    segments = tuple(RefSegment(s.xs, s.ys, s.xe, s.ye, 0.0) for s in parse_reference_features(txt))
                    if segments:
                        return segments, "live_profile", ""
            finally:
                self._client.delete_layers_quietly((tmp,))
        except (OSError, RuntimeError, ValueError):
            pass

        # 第 2 优先级：非空磁盘 ODB++ profile 文件
        path = _find_profile_path(self._profile_root, job, step)
        if path is not None:
            try:
                segments = parse_odb_profile(path.read_text(encoding="utf-8"))
                if segments:
                    return segments, "disk_profile", ""
            except (OSError, ValueError):
                pass

        # 第 3 优先级：PROF_LIMITS 外接矩形
        try:
            info = self._client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
            xmin = float(info["gPROF_LIMITSxmin"])
            ymin = float(info["gPROF_LIMITSymin"])
            xmax = float(info["gPROF_LIMITSxmax"])
            ymax = float(info["gPROF_LIMITSymax"])
            return _prof_limits_segments(xmin, ymin, xmax, ymax), "prof_limits", "实时导出与磁盘 profile 均不可用，已回退至 PROF_LIMITS 外接矩形（异形凹凸边可能不精确）。"
        except (KeyError, TypeError, ValueError, RuntimeError):
            return (), "", ""

    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext:
        client = self._client
        try:
            job, target_step = client.resolve_context(
                self._job, step or self._step,
                error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
            )
            steps = self._safe_list_steps(job, target_step)
            layers = client.list_layers(job)
            client.open_step(job, target_step)
            status, work_layer = client.com("get_work_layer")
            work_layer = (work_layer or "").strip()
            if status != "0" or not work_layer:
                return StretchEdgeContext(job, target_step, "", 0, 0, layers, steps, False, "", False,
                                          error_message="未检测到当前工作层，请先在 Genesis 中激活目标工作层。")
            text = client.do_info_text(f"-t layer -e {job}/{target_step}/{work_layer} -d FEATURES -o select", units="mm")
            try:
                lines = parse_selected_lines(text)
                boxes = extract_closed_boxes(lines)
            except ValueError as exc:
                return StretchEdgeContext(job, target_step, work_layer, 0, 0, layers, steps, False, "", False,
                                          error_message=str(exc))
            if not boxes:
                return StretchEdgeContext(job, target_step, work_layer, len(lines), 0, layers, steps, False, "", False,
                                          error_message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            ref_segments, source, warning = self._load_profile(job, target_step)
            return StretchEdgeContext(job, target_step, work_layer, len(lines), len(boxes), layers, steps,
                                      bool(ref_segments), source, True, warning_message=warning)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取批量拉边执行条件失败")
            return StretchEdgeContext("", "", "", 0, 0, (), (), False, "", False, error_message=str(exc))

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        client = self._client
        cleanup_errors: List[str] = []
        try:
            _validate_request(request)
            client.open_step(request.job, request.step)
            text = client.do_info_text(f"-t layer -e {request.job}/{request.step}/{request.work_layer} -d FEATURES -o select", units="mm")
            lines = parse_selected_lines(text)
            boxes = extract_closed_boxes(lines)
            if not boxes:
                return StretchEdgeResult(False, request.work_layer, 0, 0, 0, 0,
                                         message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            if request.ref_type == "profile":
                ref_segments, _source, warning = self._load_profile(request.job, request.step)
            elif request.ref_type == "layer":
                if not request.ref_layer:
                    return StretchEdgeResult(False, request.work_layer, len(boxes), 0, len(boxes), 0,
                                             message="请指定参考层。")
                try:
                    ref_text = client.do_info_text(f"-t layer -e {request.job}/{request.step}/{request.ref_layer} -d FEATURES", units="mm")
                    ref_segments = parse_reference_features(ref_text)
                except (OSError, RuntimeError, ValueError) as exc:
                    return StretchEdgeResult(False, request.work_layer, len(boxes), 0, len(boxes), 0,
                                             message=f"读取参考层失败：{exc}")
            else:
                ref_segments = ()

            plan = plan_stretch_boxes(boxes, ref_segments, request)
            if plan.modified_boxes == 0:
                return StretchEdgeResult(True, request.work_layer, len(boxes), 0, len(boxes), 0,
                                         message=f"全部 {len(boxes)} 个闭合框均已到位，无需调整。")

            with client.metric_units(cleanup_errors):
                status, work_layer = client.com("get_work_layer")
                if status != "0" or (work_layer or "").strip() != request.work_layer:
                    raise RuntimeError("当前工作层已变化，与请求不一致，已中止操作。")
                status, count_text = client.com("get_select_count")
                if status != "0" or int((count_text or "").strip() or 0) != len(lines):
                    raise RuntimeError("选中图元数量已变化，已中止操作，绝不误删。")
                client.checked_com("affected_layer", affected="no", mode="all")
                client.checked_com("display_layer", number=1, name=request.work_layer, display="yes")
                client.checked_com("work_layer", name=request.work_layer)
                client.checked_com("affected_layer", affected="yes", mode="single", name=request.work_layer)
                client.checked_com("sel_delete")
                client.checked_com("cur_atr_reset")
                try:
                    for box_edges in plan.output_boxes:
                        for edge in box_edges:
                            client.checked_com(
                                "add_line", attributes="no",
                                xs=round(edge.xs, 6), ys=round(edge.ys, 6),
                                xe=round(edge.xe, 6), ye=round(edge.ye, 6),
                                symbol=edge.symbol, polarity=edge.polarity,
                            )
                finally:
                    for command, params in (("cur_atr_reset", {}), ("affected_layer", {"affected": "no", "mode": "all"})):
                        try:
                            client.checked_com(command, **params)
                        except (OSError, RuntimeError) as exc:
                            cleanup_errors.append(f"收尾 {command}：{exc}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("批量拉边失败")
            return StretchEdgeResult(False, request.work_layer, 0, 0, 0, 0, message=f"批量拉边失败：{exc}")
        finally:
            if cleanup_errors:
                logger.warning("批量拉边收尾异常：%s", "；".join(cleanup_errors))
        message = f"已完成 {plan.modified_boxes} 个闭合框、{plan.moved_edges} 条边的拉伸。"
        if cleanup_errors:
            message += "（收尾告警：" + "；".join(cleanup_errors) + "）"
        return StretchEdgeResult(True, request.work_layer, len(boxes), plan.modified_boxes,
                                 plan.unchanged_boxes, plan.moved_edges, message=message)
