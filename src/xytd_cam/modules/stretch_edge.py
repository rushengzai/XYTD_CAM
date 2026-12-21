"""批量拉边（stretch_edge）后端业务逻辑与零 GUI 纯函数。"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.gateway_client import configured_genesis_dir
from xytd_cam.ui.contracts import (
    LayerMeta, StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult,
)

logger = logging.getLogger(__name__)

_TOL = 0.005
_SELECT_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#L\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?")
_NON_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#(?:P|A|S|T|C|R|F|V)\b")
_INDEX = re.compile(r"^#\d+\s+")


@dataclass(frozen=True)
class SelectedLine:
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str
    polarity: str


@dataclass(frozen=True)
class BoxEdge(SelectedLine):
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


def _near(a, b, tol):
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _snap(grid, point, tol, order):
    # 邻格候选可能有多个，沿用原先最早录入的顶点。
    if tol <= 0:
        return point
    x, y = (math.floor(v / tol) for v in point)
    nearby = (item for i in range(x - 1, x + 2) for j in range(y - 1, y + 2)
              for item in grid.get((i, j), ()) if _near(item[1], point, tol))
    match = min(nearby, default=None)
    if match:
        return match[1]
    bucket = grid.setdefault((x, y), [])
    bucket.append((order, point))
    return point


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


def _edge(a, b, source):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    nx, ny = (dy / length, -dx / length) if length > 1e-12 else (source.nx, source.ny)
    return BoxEdge(*a, *b, source.symbol, source.polarity, _side_of_edge(nx, ny), nx, ny)


def extract_closed_boxes(lines: Sequence[SelectedLine], tol: float = _TOL) -> Tuple[ClosedBox, ...]:
    grid, neighbors = {}, {}
    invalid = "选区包含未闭合或交叉线段，请仅框选独立闭合线框。"
    for i, line in enumerate(lines):
        start, end = (line.xs, line.ys), (line.xe, line.ye)
        if not all(map(math.isfinite, (*start, *end))):
            raise ValueError(invalid)
        a = _snap(grid, start, tol, i * 2)
        b = _snap(grid, end, tol, i * 2 + 1)
        if a == b or _near(start, end, 0.001):
            raise ValueError("选区包含零长度退化线段，请重新框选。")
        neighbors.setdefault(a, {})[b] = line
        neighbors.setdefault(b, {})[a] = line
    if any(len(adj) != 2 for adj in neighbors.values()) or len(neighbors) != len(lines):
        raise ValueError(invalid)

    boxes, visited = [], set()
    for start in neighbors:
        if start in visited:
            continue
        ring = []
        prev, current = None, start
        while current not in visited:
            visited.add(current)
            ring.append(current)
            prev, current = current, next(p for p in neighbors[current] if p != prev)
        if _signed_area(ring) < 0:
            ring.reverse()
        edges = tuple(_edge(a, b, neighbors[a][b]) for a, b in zip(ring, ring[1:] + ring[:1]))
        xs, ys = zip(*ring)
        boxes.append(ClosedBox(edges, tuple(ring), min(xs), min(ys), max(xs), max(ys)))
    return tuple(boxes)


def _discretize_arc(xs, ys, xe, ye, xc, yc, clockwise, radius=0.0):
    start = math.atan2(ys - yc, xs - xc)
    sign = -1 if clockwise else 1
    r = radius if radius > 0 else math.hypot(xs - xc, ys - yc)

    def position(angle):
        delta = sign * (angle - start)
        return delta + math.tau if delta < 0 else delta

    sweep = position(math.atan2(ye - yc, xe - xc))
    steps = max(1, math.ceil(sweep / math.radians(5)))
    angles = [start + sign * (i / steps) * sweep for i in range(steps + 1)]
    # 保留跨象限时的极值点，避免参考边缩水。
    angles.extend(q for q in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2)
                  if position(q) % math.tau <= sweep + 1e-9)
    points = [(xc + r * math.cos(a), yc + r * math.sin(a)) for a in angles]
    return sorted(points, key=lambda p: position(math.atan2(p[1] - yc, p[0] - xc)))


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


def _arc_segments(coords, clockwise, radius=0.0):
    points = _discretize_arc(*coords, clockwise)
    return (RefSegment(*a, *b, radius) for a, b in zip(points, points[1:]))


def _reference_shape(line):
    fields = _INDEX.sub("", line).split()
    kind = fields[0]
    count = {"#L": 4, "#A": 6, "#P": 2}.get(kind)
    if not count or len(fields) < count + 2:
        return ()
    try:
        coords = tuple(map(float, fields[1:count + 1]))
    except ValueError:
        return ()
    symbol = fields[count + 1]
    if kind == "#P":
        x, y = coords
        width, height = _pad_size_mm(symbol)
        if width <= 0 or height <= 0:
            return ()
        if len(fields) > 6 and fields[6].isdigit() and int(fields[6]) in (1, 3, 5, 7):
            width, height = height, width
        return _prof_limits_segments(x - width / 2, y - height / 2, x + width / 2, y + height / 2)
    radius = _symbol_half_width_mm(symbol)
    if kind == "#L":
        return (RefSegment(*coords, radius),)
    return _arc_segments(coords, len(fields) > 10 and fields[10].upper() == "Y", radius)


def _segments(text, *, profile):
    """ODB 轮廓默认英寸并在文件末尾闭合，实时图元使用毫米及显式 #OE。"""
    scale = 25.4 if profile else 1.0
    start = current = None
    in_surface = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("###", "//")):
            continue
        if profile:
            if line.upper().startswith(("UNITS=MM", "UNITS=INCH")):
                scale = 1.0 if line.upper().startswith("UNITS=MM") else 25.4
                continue
            kind = line.split(None, 1)[0]
            if kind.startswith("OE"):
                kind = "OE"
        else:
            kind = line[1:3].upper() if line.startswith("#") else ""
            if kind == "OB":
                in_surface = True
            elif not in_surface:
                yield from _reference_shape(line)
                continue
        parts = line.split()
        if kind == "OE":
            if start is not None and current is not None and not _near(current, start, 1e-6):
                yield RefSegment(*current, *start, 0.0)
            start = current = None
            in_surface = False
        elif kind == "OB" and len(parts) >= 3:
            start = current = (float(parts[1]) * scale, float(parts[2]) * scale)
        elif kind == "OS" and len(parts) >= 3 and (profile or current is not None):
            end = (float(parts[1]) * scale, float(parts[2]) * scale)
            if current is not None:
                yield RefSegment(*current, *end, 0.0)
            current = end
        elif kind == "OC" and len(parts) >= 6 and (profile or current is not None):
            arc = tuple(float(v) * scale for v in parts[1:5])
            if current is not None:
                yield from _arc_segments((*current, *arc), parts[5].upper() == "Y")
                current = arc[:2]
    if profile and start is not None and not _near(current, start, 1e-6):
        yield RefSegment(*current, *start, 0.0)


def parse_odb_profile(text: str) -> Tuple[RefSegment, ...]:
    return tuple(_segments(text, profile=True))


def parse_reference_features(text: str) -> Tuple[RefSegment, ...]:
    return tuple(_segments(text, profile=False))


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
        a, b, start, end = seg.ys, seg.ye, seg.xs, seg.xe
    else:
        a, b, start, end = seg.xs, seg.xe, seg.ys, seg.ye
    if max(a, b) < lo or min(a, b) > hi:
        return None
    values = [value for u, value in ((a, start), (b, end)) if lo <= u <= hi]
    if abs(b - a) > 1e-6:
        for bound in (lo, hi):
            t = (bound - a) / (b - a)
            if 0 <= t <= 1:
                values.append(start + t * (end - start))
    elif abs(end - start) > 0.005:
        return None
    return (min(values), max(values)) if values else None


_SIDES = {"left": ("x", -1), "right": ("x", 1), "bottom": ("y", -1), "top": ("y", 1)}


def _edge_pos(box: ClosedBox, side: str) -> float:
    axis, sign = _SIDES[side]
    return getattr(box, axis + ("max" if sign > 0 else "min"))


def _reference_ranges(box, segments, axis):
    # 一次裁剪同时提供同轴两侧的参考边。
    lo, hi = (box.ymin, box.ymax) if axis == "x" else (box.xmin, box.xmax)
    return [(bounds[0] - seg.radius, bounds[1] + seg.radius) for seg in segments
            if (bounds := _clip_range(seg, axis, lo - 0.001, hi + 0.001)) is not None]


def plan_stretch_boxes(boxes: Sequence[ClosedBox], ref_segments: Sequence[RefSegment], request: StretchEdgeRequest) -> StretchPlan:
    _validate_request(request)
    moved_edges = 0
    modified_boxes = 0
    output: List[Tuple[BoxEdge, ...]] = []

    offset = request.offset_mm if request.direction == "out" else -request.offset_mm
    for box in boxes:
        ranges = {}
        vertices = [list(v) for v in box.vertices]
        n = len(vertices)
        box_moved = False
        for side in ("left", "right", "top", "bottom"):
            if request.mode == "manual_edges" and side not in request.edges:
                continue
            axis, sign = _SIDES[side]
            opposite = getattr(box, axis + ("min" if sign > 0 else "max"))
            edge_pos = _edge_pos(box, side)
            ref_edge = edge_pos
            if request.ref_type != "none":
                if axis not in ranges:
                    ranges[axis] = _reference_ranges(box, ref_segments, axis)
                column = int(sign > 0)
                candidates = [pair[column] for pair in ranges[axis]
                              if sign * pair[column] > sign * opposite + _TOL]
                if not candidates:
                    continue
                d_min = min(abs(v - edge_pos) for v in candidates)
                if request.mode == "auto_near":
                    if d_min > request.near_threshold_mm:
                        continue
                    if any(_blocks(box, other, side, d_min) for other in boxes if other is not box):
                        continue
                cluster = [v for v in candidates if abs(v - edge_pos) <= d_min + 0.25]
                ref_edge = min(cluster) if side in ("left", "bottom") else max(cluster)
            delta = ref_edge + sign * offset - edge_pos
            if abs(delta) <= 0.0005:
                continue
            coord = 0 if axis == "x" else 1
            for i, edge in enumerate(box.edges):
                if edge.side != side:
                    continue
                # 同侧的相邻分段共享顶点，按原始坐标平移，避免把同一位移累加两次。
                for index in (i, (i + 1) % n):
                    vertices[index][coord] = box.vertices[index][coord] + delta
                moved_edges += 1
                box_moved = True

        new_edges = tuple(_edge(vertices[i], vertices[(i + 1) % n], edge)
                          for i, edge in enumerate(box.edges))
        if box_moved:
            xs, ys = zip(*vertices)
            if _signed_area(vertices) <= 0 or max(xs) - min(xs) <= 0.01 or max(ys) - min(ys) <= 0.01:
                raise ValueError("内缩距离过大导致闭合框反转或塌缩，已中止操作。")
            modified_boxes += 1
        output.append(new_edges)

    return StretchPlan(modified_boxes, len(boxes) - modified_boxes, moved_edges, tuple(output))


def _blocks(box: ClosedBox, other: ClosedBox, side: str, min_ref_dist: float) -> bool:
    axis, sign = _SIDES[side]
    facing = getattr(other, axis + ("min" if sign > 0 else "max"))
    edge = _edge_pos(box, side)
    if axis == "x":
        overlap = min(box.ymax, other.ymax) - max(box.ymin, other.ymin)
    else:
        overlap = min(box.xmax, other.xmax) - max(box.xmin, other.xmin)
    return overlap > 0.005 and sign * facing >= sign * edge - 0.005 and sign * (facing - edge) < min_ref_dist


def _prof_limits_segments(xmin: float, ymin: float, xmax: float, ymax: float) -> Tuple[RefSegment, ...]:
    return (
        RefSegment(xmin, ymin, xmax, ymin, 0.0),
        RefSegment(xmax, ymin, xmax, ymax, 0.0),
        RefSegment(xmax, ymax, xmin, ymax, 0.0),
        RefSegment(xmin, ymax, xmin, ymin, 0.0),
    )


def _find_profile_path(profile_root: Optional[Path], job: str, step: str) -> Optional[Path]:
    relative = Path(job) / "steps" / step / "profile"
    roots = [profile_root]
    if jobs := os.environ.get("XYTD_GENESIS_JOBS_DIR"):
        roots.extend((Path(jobs), Path(jobs) / "fw" / "jobs"))
    for root in roots:
        if root and (root / relative).is_file():
            return root / relative
    for root in (os.environ.get("GENESIS_DIR"), configured_genesis_dir(), "C:/genesis", "D:/genesis", "E:/genesis"):
        if root and (candidate := Path(root) / "fw" / "jobs" / relative).is_file():
            return candidate
    return None


class StretchEdgeService:
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None, profile_root: Optional[Path] = None) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._profile_root = profile_root


    def _selection_text(self, job, step, layer):
        return self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES -o select", units="mm")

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
            bounds = (float(info["gPROF_LIMITS" + k]) for k in ("xmin", "ymin", "xmax", "ymax"))
            warning = "实时导出与磁盘 profile 均不可用，已回退至 PROF_LIMITS 外接矩形（异形凹凸边可能不精确）。"
            return _prof_limits_segments(*bounds), "prof_limits", warning
        except (KeyError, TypeError, ValueError, RuntimeError):
            return (), "", ""

    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext:
        client = self._client
        try:
            job, target_step = client.resolve_context(
                self._job, step or self._step,
                error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
            )
            _, steps = GenesisClient.resolve_step_context(self._client, job, target_step)
            layers = client.list_layers(job)
            client.open_step(job, target_step)
            status, work_layer = client.com("get_work_layer")
            work_layer = (work_layer or "").strip()
            context = dict(job=job, step=target_step, layers=layers, steps=steps)
            if status != "0" or not work_layer:
                return StretchEdgeContext(**context, error_message="未检测到当前工作层，请先在 Genesis 中激活目标工作层。")
            text = self._selection_text(job, target_step, work_layer)
            try:
                lines = parse_selected_lines(text)
                boxes = extract_closed_boxes(lines)
            except ValueError as exc:
                return StretchEdgeContext(**context, work_layer=work_layer, error_message=str(exc))
            if not boxes:
                return StretchEdgeContext(**context, work_layer=work_layer, selected_feature_count=len(lines),
                                          error_message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            ref_segments, source, warning = self._load_profile(job, target_step)
            return StretchEdgeContext(job, target_step, work_layer, len(lines), len(boxes), layers, steps,
                                      bool(ref_segments), source, True, warning_message=warning)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取批量拉边执行条件失败")
            return StretchEdgeContext("", "", error_message=str(exc))

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        client = self._client
        cleanup_errors: List[str] = []
        try:
            _validate_request(request)
            client.open_step(request.job, request.step)
            lines = parse_selected_lines(self._selection_text(request.job, request.step, request.work_layer))
            boxes = extract_closed_boxes(lines)
            if not boxes:
                return StretchEdgeResult(False, request.work_layer,
                                         message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            if request.ref_type == "profile":
                ref_segments, _source, warning = self._load_profile(request.job, request.step)
            elif request.ref_type == "layer":
                if not request.ref_layer:
                    return StretchEdgeResult(False, request.work_layer, len(boxes), 0, len(boxes), 0,
                                             message="请指定参考层。")
                try:
                    entity = f"{request.job}/{request.step}/{request.ref_layer}"
                    ref_text = client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm")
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
                with client.isolated_layer_scope(
                    request.work_layer, work_layer=request.work_layer,
                    clear_selection=False, restore_state=True, errors=cleanup_errors,
                ):
                    client.checked_com("display_layer", number=1, name=request.work_layer, display="yes")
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
                        try:
                            client.checked_com("cur_atr_reset")
                        except (OSError, RuntimeError) as exc:
                            cleanup_errors.append(f"收尾 cur_atr_reset：{exc}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("批量拉边失败")
            return StretchEdgeResult(False, request.work_layer, message=f"批量拉边失败：{exc}")
        finally:
            if cleanup_errors:
                logger.warning("批量拉边收尾异常：%s", "；".join(cleanup_errors))
        message = f"已完成 {plan.modified_boxes} 个闭合框、{plan.moved_edges} 条边的拉伸。"
        if cleanup_errors:
            message += "（收尾告警：" + "；".join(cleanup_errors) + "）"
        return StretchEdgeResult(True, request.work_layer, len(boxes), plan.modified_boxes,
                                 plan.unchanged_boxes, plan.moved_edges, message=message)
