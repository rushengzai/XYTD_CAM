"""批量拉边（stretch_edge）后端业务逻辑与零 GUI 纯函数。"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.contracts import StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult

from .align_frame_geometry import (
    RefSegment, _arc_segments, _near, _prof_limits_segments, parse_odb_profile, parse_reference_features,
)
from .origin.common import find_profile_path as _find_profile_path, profile_route, require_active

logger = logging.getLogger(__name__)


_TOL = 0.005
_SELECT_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#L\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?")
_NON_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#(?:P|A|S|T|C|R|F|V)\b")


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


@dataclass
class _WriteProgress:
    """仅计有成功回执的命令。中途停止时不把未闭合的框算作已完成。"""

    pending: str = ""
    deleted: int = 0
    written: int = 0
    modified: int = 0
    unchanged: int = 0
    moved_edges: int = 0

    def failure(self, layer, error, cleanup_errors):
        parts = [f"批量拉边失败：{error}"]
        if self.deleted:
            parts.append(f"{layer} 已删除 {self.deleted} 条原线，重绘成功 {self.written}/{self.deleted} 条，"
                         f"完整重绘 {self.modified + self.unchanged} 个框")
        if self.pending:
            parts.append(f"{self.pending}未确认")
        if cleanup_errors:
            parts.append("收尾异常：" + "；".join(cleanup_errors))
        if self.deleted or self.pending:
            parts.append("未自动回滚，请核对现场，勿重复执行。")
        return StretchEdgeResult(False, layer, self.modified + self.unchanged, self.modified,
                                 self.unchanged, self.moved_edges, message="；".join(parts))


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
        # 只在明确未生成临时层时走兜底。未知回执、归属变化、清理失败都必须阻断。
        with profile_route(self._client, job, step, kind="prof", optional=True) as (name, edges):
            if name:
                segments = []
                for edge in edges:
                    if edge.center:
                        segments.extend(_arc_segments((*edge.a, *edge.b, *edge.center), edge.cw))
                    else:
                        segments.append(RefSegment(*edge.a, *edge.b, 0.0))
                if not segments:
                    raise ValueError("实时 Profile 未返回有效轮廓。")
                return tuple(segments), "live_profile", ""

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
            if step is None:
                require_active(client, job, target_step)
            elif client.get_active_context(live=True)[0].casefold() != job.casefold():
                raise RuntimeError("活动料号已变化，请刷新。")
            client.open_step(job, target_step)
            require_active(client, job, target_step)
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
            try:
                ref_segments, source, warning = self._load_profile(job, target_step)
                require_active(client, job, target_step)
            except (OSError, RuntimeError, ValueError, EOFError) as exc:
                logger.exception("批量拉边 Profile 探测失败")
                return StretchEdgeContext(**context, work_layer=work_layer, selected_feature_count=len(lines),
                                          selected_box_count=len(boxes), error_message=str(exc))
            return StretchEdgeContext(job, target_step, work_layer, len(lines), len(boxes), layers, steps,
                                      bool(ref_segments), source, True, warning_message=warning)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("读取批量拉边执行条件失败")
            return StretchEdgeContext("", "", error_message=str(exc))

    def _redraw(self, request, selection, boxes, plan, progress, cleanup_errors):
        client = self._client
        layer = request.work_layer
        total = sum(len(box.edges) for box in boxes)

        def active():
            require_active(client, request.job, request.step)

        def target():
            if client.get_editor_layer_state(strict=True) != (layer, (layer,)):
                raise RuntimeError("当前工作层或影响层与请求不一致。")
            if client.get_units(fresh=True) != "mm":
                raise RuntimeError("无法确认当前工作单位为毫米。")
            active()

        def selected():
            count = client.checked_com("get_select_count").strip()
            if not count.isdecimal() or int(count) != total:
                raise RuntimeError("选中图元数量已变化，已中止操作。")
            active()

        active()
        with client.command_scope(cleanup_errors), client.metric_units(cleanup_errors, guard=active):
            if client.checked_com("get_work_layer").strip() != layer:
                raise RuntimeError("当前工作层已变化，与请求不一致，已中止操作。")
            selected()
            with client.preserve_editor_state(cleanup_errors, guard=active, strict_snapshot=True):
                active()
                with client.isolated_layer_scope(layer, work_layer=layer, clear_selection=False,
                                                 restore_state=False, errors=cleanup_errors):
                    target()
                    selected()
                    if self._selection_text(request.job, request.step, layer) != selection:
                        raise RuntimeError("选中图元内容已变化，请重新框选并刷新。")
                    active()
                    progress.pending = f"删除 {total} 条原线"
                    client.checked_com("sel_delete")
                    if client.checked_com("get_select_count").strip() != "0":
                        raise RuntimeError("删除后未确认选区已清空，已停止重绘。")
                    active()
                    progress.deleted, progress.pending = total, ""
                    client.checked_com("cur_atr_reset")
                    try:
                        for box, edges in zip(boxes, plan.output_boxes):
                            for edge in edges:
                                target()
                                progress.pending = f"重绘第 {progress.written + 1} 条线"
                                client.checked_com(
                                    "add_line", attributes="no",
                                    xs=round(edge.xs, 6), ys=round(edge.ys, 6),
                                    xe=round(edge.xe, 6), ye=round(edge.ye, 6),
                                    symbol=edge.symbol, polarity=edge.polarity,
                                )
                                progress.written += 1
                                progress.pending = ""
                            if box.edges == edges:
                                progress.unchanged += 1
                            else:
                                progress.modified += 1
                        progress.moved_edges = plan.moved_edges
                    finally:
                        try:
                            active()
                            client.checked_com("cur_atr_reset")
                        except (OSError, RuntimeError, ValueError, EOFError) as exc:
                            cleanup_errors.append(f"收尾 cur_atr_reset：{exc}")

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        client = self._client
        cleanup_errors: List[str] = []
        progress = _WriteProgress()
        try:
            _validate_request(request)
            require_active(client, request.job, request.step)
            client.open_step(request.job, request.step)
            require_active(client, request.job, request.step)
            selection = self._selection_text(request.job, request.step, request.work_layer)
            lines = parse_selected_lines(selection)
            boxes = extract_closed_boxes(lines)
            if not boxes:
                return StretchEdgeResult(False, request.work_layer,
                                         message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            if request.ref_type == "profile":
                ref_segments, _source, warning = self._load_profile(request.job, request.step)
                if not ref_segments:
                    raise RuntimeError("Profile 不可用，请检查板外形。")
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

            self._redraw(request, selection, boxes, plan, progress, cleanup_errors)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("批量拉边失败")
            return progress.failure(request.work_layer, exc, cleanup_errors)
        if cleanup_errors:
            logger.warning("批量拉边收尾异常：%s", "；".join(cleanup_errors))
            return progress.failure(request.work_layer, "重绘后未完整恢复现场", cleanup_errors)
        message = f"已完成 {plan.modified_boxes} 个闭合框、{plan.moved_edges} 条边的拉伸。"
        return StretchEdgeResult(True, request.work_layer, len(boxes), plan.modified_boxes,
                                 plan.unchanged_boxes, plan.moved_edges, message=message)
