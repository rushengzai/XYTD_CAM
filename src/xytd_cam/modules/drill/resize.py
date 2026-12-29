"""钻孔检查与补整。检查与逐孔预演绑定同一份本层数据，确认后按原刀号写回。"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from xytd_cam.contracts import (
    DrillAnalysisRequest, DrillAnalysisResult, DrillClearance, DrillGapPlace, DrillResizeContext,
    DrillResizeLayerInfo, DrillResizeRequest, DrillResizeResult, SlotTool,
)
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.drill.analysis import DrillAnalysisService
from xytd_cam.modules.drill.table import DrillTableService, ToolTablePlan, format_mm, holes_in_layer
from xytd_cam.modules.origin.common import fingerprint, load_step_context, require_active

GRID = 50
COMPENSATION_GRID_UM = GRID
LIMIT = 100
DEFAULT_CLEARANCE_MARGIN_UM = 1000
Key = Tuple[str, int]


def compensated_size(drill_um: float) -> int:
    """50 µm 就近取整，半档向上。"""
    if drill_um <= 0:
        return drill_um
    steps, remainder = divmod(drill_um, GRID)
    return (int(steps) + int(remainder >= GRID / 2)) * GRID


def needs_compensation(drill_um: float) -> bool:
    return drill_um > 0 and compensated_size(drill_um) > 0 and drill_um % GRID != 0


def plan_compensation(
    tools: Sequence[SlotTool],
    selected_numbers: Sequence[int],
    targets: Optional[Mapping[int, int]] = None,
) -> Tuple[Tuple[SlotTool, ...], Tuple[str, ...]]:
    """返回（补偿后刀具列表, 冲突说明）；冲突非空时调用方必须整体中止。"""
    wanted = {int(number) for number in selected_numbers}
    planned: List[SlotTool] = []
    conflicts: List[str] = []
    for tool in tools:
        if tool.number not in wanted:
            planned.append(tool)
            continue
        target = (targets or {}).get(tool.number, compensated_size(tool.drill_size_um))
        if tool.shape != "hole" or target <= 0:
            conflicts.append(f"刀 {tool.number}：仅可补整目标刀径为正的圆孔刀（{tool.drill_size_um}）。")
            planned.append(tool)
            continue
        if target == tool.drill_size_um:
            planned.append(tool)
            continue
        planned.append(replace(tool, new_drill_size_um=target))

    return tuple(planned), tuple(conflicts)


@dataclass(frozen=True)
class Hole:
    key: Key
    x: float
    y: float
    diameter: float
    # 槽的半轴向量。圆孔没有轴向长度。
    dx: float = 0.
    dy: float = 0.

    @property
    def slot(self):
        return bool(self.dx or self.dy)

    def _axis_point(self, point):
        if not self.slot:
            return self.x, self.y
        x, y = point.x - self.x, point.y - self.y
        t = (x * self.dx + y * self.dy) / (self.dx ** 2 + self.dy ** 2)
        t = min(1., max(-1., t))
        return self.x + t * self.dx, self.y + t * self.dy

    def closest_endpoints(self, other: "Hole") -> Tuple[float, float, float, float, float]:
        x, y = self._axis_point(other)
        u, v = other._axis_point(self)
        length = math.hypot(u - x, v - y)
        gap = length - (self.diameter + other.diameter) / 2
        if gap <= 0 or not length:
            mid = ((x + u) / 2, (y + v) / 2)
            return (*mid, *mid, gap)
        dx, dy = (u - x) / length / 2, (v - y) / length / 2
        return (x + dx * self.diameter, y + dy * self.diameter,
                u - dx * other.diameter, v - dy * other.diameter, gap)

    def distance(self, point):
        x, y = self._axis_point(point)
        return math.hypot(point.x - x, point.y - y) - (self.diameter + point.diameter) / 2


def _number(text, scale=1):
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text):
        raise ValueError(f"无效数字 {text}")
    value = float(Decimal(text) * scale)
    if not math.isfinite(value) or abs(value) > 1e9:
        raise ValueError("数值超出范围")
    return value


def _feature(layer, line, tools):
    parts = re.sub(r"^#\d+\s+", "", line.split(";")[0].strip()).split()
    kind = parts[0].lstrip("#")
    index = 5 if kind == "L" else 3
    if (kind not in ("P", "L") or len(parts) not in ((8,) if kind == "L" else (6, 8))
            or parts[index+1] != "P" or not parts[index+2].isdecimal()):
        raise ValueError("非正圆孔、直槽或刀号字段不完整")
    number = int(parts[index+2])
    tool = tools.get(number)
    if not tool or tool.drill_size_um <= 0:
        raise ValueError(f"T{number} 无对应有效本层钻刀")
    symbol = parts[index].lower()
    x, y = _number(parts[1], 1000), _number(parts[2], 1000)
    dx = dy = 0.
    if symbol.startswith("oval") and kind == "P" and len(parts) == 8:
        w, h = map(_number, symbol[4:].split("x"))
        size = min(w, h)
        angle = math.radians(-_number(parts[6]) + (90 if w < h else 0))
        dx = abs(w - h) * math.cos(angle) / 2
        dy = abs(w - h) * math.sin(angle) / 2
    elif symbol.startswith("r"):
        size = _number(symbol[1:])
        if kind == "L":
            dx, dy = (_number(parts[3], 1000)-x)/2, (_number(parts[4], 1000)-y)/2
            x, y = x+dx, y+dy
    else:
        raise ValueError(f"不支持的孔形 {symbol}")
    if kind == "P" and len(parts) == 8:
        _number(parts[6])
        if parts[7] not in ("N", "Y"):
            raise ValueError("孔镜像字段无效")
    hole = Hole((layer, number), x, y, tool.drill_size_um, dx, dy)
    if (hole.slot != (tool.shape == "slot") or size <= 0 or
            not any(abs(size-v) < 0.5 for v in (tool.drill_size_um, tool.finish_size_um) if v > 0)):
        raise ValueError(f"T{number} 孔型或符号直径与刀表不符")
    return hole


def parse_holes(layer, rows, text):
    tools = {row.tool.number: row.tool for row in rows}
    holes = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.casefold() == f"### layer - {layer} features data ###".casefold():
            continue
        try:
            holes.append(_feature(layer, line, tools))
        except (ValueError, IndexError) as exc:
            raise ValueError(f"{layer} 图元第 {i} 行无法核对：{exc}") from exc
    counts = Counter(h.key[1] for h in holes)
    for row in rows:
        if counts[row.tool.number] != row.count:
            raise ValueError(f"{layer} T{row.tool.number} 孔数与本层刀表不符。")
    return holes


def _nearby_pairs(holes, limit):
    """只索引圆心，长槽按轴包围盒查找。"""
    cells = defaultdict(list)
    radius = max((h.diameter / 2 for h in holes if not h.slot), default=0)
    cell = max(500, radius, limit)
    for h in sorted(holes, key=lambda h: h.slot):
        reach = h.diameter / 2 + radius + limit
        rx, ry = reach + abs(h.dx), reach + abs(h.dy)
        xs = range(math.floor((h.x-rx)/cell), math.floor((h.x+rx)/cell)+1)
        ys = range(math.floor((h.y-ry)/cell), math.floor((h.y+ry)/cell)+1)
        boxes = ((x, y) for x in xs for y in ys) if len(xs)*len(ys) < len(cells) else cells
        for box in boxes:
            for point in cells.get(box, ()):
                if abs(point.x-h.x) > rx or abs(point.y-h.y) > ry:
                    continue
                gap = h.distance(point)
                if gap < limit:
                    yield point, h, gap
        if not h.slot:
            cells[math.floor(h.x/cell), math.floor(h.y/cell)].append(h)


def clearances(holes, findings=(), *, margin_um: float = DEFAULT_CLEARANCE_MARGIN_UM):
    nearest: Dict[Tuple[Key, Key], DrillClearance] = {}
    for point, h, gap in _nearby_pairs(holes, LIMIT + margin_um):
        pair = tuple(sorted((h.key, point.key)))
        if pair not in nearest or gap < nearest[pair].gap_um:
            pos = " / ".join(f"{p.key[0]} T{p.key[1]} ({p.x/1000:.5f}, {p.y/1000:.5f})"
                             for p in (h, point))
            nearest[pair] = DrillClearance(*pair, gap, pos + " mm")
    return tuple(nearest.values())


def find_min_gap_place(holes, *, target_x_mm=None, target_y_mm=None, expected_um=None,
                       layer_hint="") -> Optional[DrillGapPlace]:
    if len(holes) < 2 or all(h.slot for h in holes):
        return None
    try:
        tx, ty = float(target_x_mm) * 1000, float(target_y_mm) * 1000
    except (ValueError, TypeError):
        tx = ty = math.nan
    hints = {s.strip().casefold() for s in re.split(r"[,;/]", layer_hint or "")}
    # 扩大网格直到包含最近对。检查表有读数时同时覆盖其微米取整误差。
    limit = max(500, (expected_um or 0) + 5)
    best = None
    place = None
    while best is None and limit <= 1e10:
        for a, b, gap in _nearby_pairs(holes, limit):
            # 检查表以整数微米给出。无匹配读数时退回全板最小净距。
            matched = bool(expected_um and abs(gap - expected_um) <= 2.0)
            rank = (0, 0.) if matched else (1, gap)
            if best is not None and rank > best[0]:
                continue
            if b.key[0].casefold() in hints and a.key[0].casefold() not in hints:
                a, b = b, a
            x1, y1, x2, y2, gap = a.closest_endpoints(b)
            offset = math.hypot((x1+x2)/2 - tx, (y1+y2)/2 - ty) if math.isfinite(tx+ty) else 0
            score = (rank, a.key[0].casefold() not in hints, offset, gap)
            if best is None or score < best:
                best = score
                place = DrillGapPlace(a.key[0], b.key[0] if b.key[0] != a.key[0] else "",
                                      *(f"{v/1000:.6f}" for v in (x1, y1, x2, y2)), gap)
        limit *= 2
    return place


def _delta(tool, target):
    if target > 0:
        return target - tool.drill_size_um
    if needs_compensation(tool.drill_size_um):
        return compensated_size(tool.drill_size_um) - tool.drill_size_um
    return 0


def select_safe(context: DrillResizeContext, wanted, targets=None):
    """先同时缩径，反复撤销仍违规的整刀，再按增量、加工数、层序和刀号贪心扩径。"""
    counts = {(layer, n): count for layer, n, count in context.counts}
    order = {info.name: i for i, info in enumerate(context.layers)}
    changes = {}
    for layer, tools in context.tools_by_layer:
        for tool in tools:
            key = (layer, tool.number)
            if tool.shape == "hole" and counts.get(key, 1) > 0:
                delta = _delta(tool, (targets or {}).get(key, 0))
                if delta:
                    changes[key] = delta
    links = defaultdict(list)
    for edge in context.clearances:
        for key in {edge.first, edge.second}:
            links[key].append(edge)
    active = {k: d for k, d in changes.items() if k in wanted and d < 0}
    reasons = {}

    def conflict(key):
        worst = None
        for edge in links[key]:
            gap = edge.gap_um - (active.get(edge.first, 0) + active.get(edge.second, 0)) / 2
            if gap < LIMIT and (worst is None or gap < worst[0]):
                worst = gap, edge
        if worst:
            gap, edge = worst
            source = "原稿异常" if edge.gap_um < LIMIT else "孔距不足"
            return f"{source} · 预计 {gap:.4f} µm < 100 µm\n{edge.location}，原距 {edge.gap_um:.4f} µm"
        return ""

    while True:
        failed = {k: reason for k in active if (reason := conflict(k))}
        if not failed:
            break
        reasons.update(failed)
        for key in failed:
            del active[key]

    def priority(key):
        return changes[key], -counts.get(key, 0), order[key[0]], key[1]

    for key in sorted((k for k in changes if k in wanted and changes[k] > 0), key=priority):
        active[key] = changes[key]
        reason = conflict(key)
        if reason:
            reasons[key] = reason
            del active[key]
    return set(active), reasons


def write_order(context, selected, layers, targets=None):
    """若某层先扩径会导致孔距不足，必须先写提供余量的缩径层。"""
    dependencies = {layer: set() for layer in layers}
    changes = {(name, t.number): _delta(t, (targets or {}).get((name, t.number), 0))
               for name, tools in context.tools_by_layer for t in tools if (name, t.number) in selected}
    for edge in context.clearances:
        a, b = edge.first, edge.second
        if a[0] == b[0]:
            continue
        for key, other in ((a, b), (b, a)):
            delta = changes.get(key, 0)
            if delta > 0 and edge.gap_um - delta / 2 < LIMIT:
                dependencies[key[0]].add(other[0])
    ordered = []
    while dependencies:
        name = next((k for k, deps in dependencies.items() if not deps), None)
        if name is None:
            raise ValueError("跨层扩径与缩径相互依赖，无法安全逐层写入。请减少勾选后重试。")
        ordered.append(name)
        del dependencies[name]
        for deps in dependencies.values():
            deps.discard(name)
    return tuple(ordered)


logger = logging.getLogger(__name__)


class DrillResizeService(DrillTableService):
    """按勾选刀具补整本层刀具表。"""

    _operation = "钻孔检查与补整"
    _logger = logger
    _fractional_sizes = True

    def _change_detail(self, layer: str, tool: SlotTool) -> str:
        return (
            f"{layer} 刀{tool.number}：{format_mm(tool.drill_size_um)} → "
            f"{format_mm(tool.new_drill_size_um)} mm"
            f"（{tool.drill_size_um} → {tool.new_drill_size_um} µm）"
        )

    def locate(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        return DrillAnalysisService(self._client, holes_only=True).locate(request)

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
        return DrillAnalysisService(self._client, holes_only=True).clear_ruler(job, step, ruler_layer)

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        rows = self._read_rows((job or "").strip(), (step or "").strip(), (layer or "").strip())
        return tuple(row.tool for row in rows)

    def load_context(self, step: Optional[str] = None) -> DrillResizeContext:
        def read(job, target, steps):
            return self._inspect(job, target, steps, include_diameters=True)[0]

        return load_step_context(
            self, step, DrillResizeContext, read, logger, "钻孔检查",
            catch_eof=True,
        )

    def _features(self, job, step, layer, rows):
        text = self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="mm")
        return parse_holes(layer, rows, text)

    def _with_diameters(self, context, rows_by_layer, matrix=None):
        """仅供界面加载。复用板内读数，其他钻孔层不进入写入快照和选刀范围。"""
        job, step = context.job, context.step
        diameters = []
        try:
            if matrix is None:
                # 孔距检查未通过时，只在同一活动工单、Step 下独立读取刀径。
                require_active(self._client, job, step)
                matrix = self._client.list_layers(job, strict_types=True)
            for name in drill_layers(matrix):
                rows = rows_by_layer.get(name)
                if rows is None and name not in context.unread_layers:
                    try:
                        rows = self._read_rows(job, step, name)
                    except (OSError, RuntimeError, ValueError) as exc:
                        logger.warning("统计孔径读取 %s/%s/%s 失败：%s", job, step, name, exc)
                values = None if rows is None else tuple(
                    (number, size) for _, number, _, size in holes_in_layer(name, rows)
                )
                diameters.append((name, values))
            if not context.ready or len(diameters) != len(rows_by_layer):
                require_active(self._client, job, step)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("未能确认 %s/%s 的孔径统计", job, step)
            if context.ready:
                # 单层读取失败已单独记录。会话中断或编辑页已切换时，原检查快照失效。
                return replace(context, snapshot="", error_message=f"请核对工单和 Step 后刷新：{exc}")
            return context
        return replace(context, diameters=tuple(diameters))

    def _inspect(self, job, target, steps, *, include_diameters=False,
                 clearance_margin_um=DEFAULT_CLEARANCE_MARGIN_UM):
        analysis = DrillAnalysisService(self._client, holes_only=True).run(DrillAnalysisRequest(job, target))
        context = DrillResizeContext(job, target, steps, analysis=analysis,
                                     clearance_margin_um=clearance_margin_um)
        if not analysis.ok or analysis.incomplete:
            if include_diameters:
                context = self._with_diameters(context, {})
            return replace(context, error_message=analysis.message or "检查不完整，请刷新。"), {}, {}
        require_active(self._client, job, target)
        matrix = self._client.list_layers(job, strict_metadata=True)
        layers = [m.name for m in matrix if m.layer_type == "drill" and m.context == "board"]
        rows_by_layer = {}
        geometry = {}
        try:
            infos: List[DrillResizeLayerInfo] = []
            tables: List[Tuple[str, Tuple[SlotTool, ...]]] = []
            unread: List[str] = []
            read_errors: List[str] = []
            for layer in layers:
                try:
                    rows = self._read_rows(job, target, layer)
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    logger.warning("钻孔补整读取 %s/%s/%s 刀具表失败", job, target, layer, exc_info=True)
                    unread.append(layer)
                    read_errors.append(f"{layer}：{exc}")
                    infos.append(DrillResizeLayerInfo(layer, 0, 0))
                    continue
                rows_by_layer[layer] = rows
                tools = tuple(row.tool for row in rows)
                tables.append((layer, tools))
                infos.append(DrillResizeLayerInfo(
                    layer,
                    len(tools),
                    sum(1 for tool in tools if tool.drill_size_um > 0),
                ))
            context = replace(context, layers=tuple(infos), tools_by_layer=tuple(tables),
                              unread_layers=tuple(unread), warning_message="；".join((*analysis.notes, *read_errors)))
            if not infos:
                raise ValueError("没有板内钻孔层。")
            if unread:
                cause = "刀具表未读全，无法核对跨层间距，请刷新。" if tables else "读取钻孔层刀具表失败："
                raise ValueError(cause + "；".join(read_errors))
            sr = self._client.do_info(f"-t step -e {job}/{target} -d SR", units="mm")
            if sr.get("gSRstep") != []:
                raise ValueError("无法排除子 Step 钻孔，请在独立单片 Step 检查补整。")
            for name, rows in rows_by_layer.items():
                geometry[name] = self._features(job, target, name, rows)
            require_active(self._client, job, target)
            all_holes = [h for group in geometry.values() for h in group]
            edges = clearances(all_holes, margin_um=clearance_margin_um)
            place = find_min_gap_place(all_holes, target_x_mm=analysis.x, target_y_mm=analysis.y,
                                       expected_um=analysis.min_distance_um, layer_hint=analysis.layer)
            counts = tuple((name, row.tool.number, row.count)
                           for name, rows in rows_by_layer.items() for row in rows)
            snapshot = fingerprint(job, target, layers, rows_by_layer, geometry, analysis.findings)
            context = replace(context, clearances=edges, min_gap_place=place, counts=counts, snapshot=snapshot)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            context = replace(context, error_message=str(exc), snapshot="")
        if include_diameters:
            context = self._with_diameters(context, rows_by_layer, matrix)
        return context, rows_by_layer, geometry

    # ---------- 写入 ----------

    def apply(
        self,
        request: DrillResizeRequest,
        *,
        preview: Optional[Mapping[str, Tuple[SlotTool, ...]]] = None,
    ) -> DrillResizeResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        if not job or not step:
            return DrillResizeResult(False, step, message="请提供有效的工单与 Step。")

        picks: Dict[str, List[int]] = {}
        targets = {}
        for pick in request.picks:
            layer = (pick.layer or "").strip()
            try:
                number = int(pick.tool_number)
                target_um = int(getattr(pick, "target_um", 0) or 0)
            except (ValueError, TypeError, OverflowError):
                return DrillResizeResult(False, step, message="刀号或目标孔径无效。")
            key = layer, number
            if target_um < 0 or targets.get(key, target_um) != target_um:
                return DrillResizeResult(False, step, message=f"{layer} T{number} 目标孔径无效或冲突。")
            targets[key] = target_um
            if not layer:
                return DrillResizeResult(False, step, message="勾选的刀具缺少所属钻孔层。")
            if number <= 0:
                return DrillResizeResult(False, step, message=f"{layer} 的刀号 {number} 无效。")
            numbers = picks.setdefault(layer, [])
            if number not in numbers:
                numbers.append(number)
        if not picks:
            return DrillResizeResult(False, step, message="请至少勾选一把需要补偿的刀具。")
        layers = tuple(picks.keys())

        client = self._client
        skipped: List[str] = []
        current = ""
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DrillResizeResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            require_active(client, job, step)
            context, tables, geometry = self._inspect(job, step, tuple(step_map.values()))
            if not context.ready:
                return DrillResizeResult(False, step, message=context.error_message)
            if not request.snapshot or request.snapshot != context.snapshot or preview is None:
                return DrillResizeResult(False, step, message="检查快照缺失或刀具表、孔位、检查结果已变化，请刷新。")
            requested = {(name, n) for name in layers for n in picks[name]}
            max_expand = max((targets.get((name, t.number), 0) - t.drill_size_um
                              for name, tools in context.tools_by_layer for t in tools), default=0)
            if max_expand > context.clearance_margin_um:
                holes = [h for group in geometry.values() for h in group]
                context = replace(context, clearances=clearances(holes, margin_um=max_expand),
                                  clearance_margin_um=max_expand)
            safe, reasons = select_safe(context, requested, targets=targets)
            if requested != safe:
                return DrillResizeResult(False, step, message="所选刀具不可补整，未写入。"
                                         + "；".join(reasons.values()))
            layers = write_order(context, requested, layers, targets=targets)
            plans: List[ToolTablePlan] = []
            conflicts: List[str] = []
            logger.info("钻孔补整写前检查 %s/%s 层=%s", job, step, layers)
            for name in layers:
                current = name
                rows = tables[name]
                actual_tools = tuple(row.tool for row in rows)
                if preview.get(name) != actual_tools:
                    logger.warning(
                        "钻孔补整 %s/%s/%s 写前刀具表已变化 预览=%s 实际=%s",
                        job,
                        step,
                        name,
                        preview.get(name),
                        actual_tools,
                    )
                    return DrillResizeResult(
                        False,
                        step,
                        message=f"{job}/{step}/{name} 刀具表已变化，未写入任何层。请刷新并核对最新刀径。",
                    )
                known_tools = {row.tool.number for row in rows}
                missing = [number for number in picks[name] if number not in known_tools]
                if missing:
                    conflicts.append(
                        f"{name}：刀具表不存在刀号 {'、'.join(str(n) for n in missing)}。"
                    )
                    continue
                overrides = {n: targets[name, n] for n in picks[name] if targets[name, n]}
                planned, layer_conflicts = plan_compensation(actual_tools, picks[name], overrides)
                if layer_conflicts:
                    conflicts.extend(f"{name} {text}" for text in layer_conflicts)
                    continue
                if not any(tool.changed for tool in planned):
                    skipped.append(name)
                    continue
                plans.append(ToolTablePlan(name, rows, planned))

            if conflicts:
                logger.warning("钻孔补整 %s/%s 写前检查未通过 %s", job, step, conflicts)
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="刀具有误，已中止且未写入任何层：\n"
                            + "\n".join(conflicts),
                )
            if not plans:
                return DrillResizeResult(
                    False,
                    step,
                    skipped=tuple(skipped),
                    message="所选刀具均已是 0.05 mm 整数倍或没有可补偿的有效孔径（drill_size>0），未做任何改写。",
                )

            def check_positions(name, rows):
                require_active(client, job, step)
                actual = self._features(job, step, name, rows)
                expected = geometry[name]
                if len(actual) != len(expected) or any(
                        replace(a, diameter=b.diameter) != b for a, b in zip(actual, expected)):
                    raise ValueError(f"{name} 孔位、槽方向或刀号归属已改变。")

            written, details, failure = self._write_plans(job, step, plans, check_positions=check_positions)
        except (OSError, RuntimeError, ValueError, OverflowError, EOFError) as exc:
            logger.exception("钻孔补整 %s/%s/%s 刀具表处理失败", job, step, current)
            return DrillResizeResult(
                False, step, skipped=tuple(skipped),
                message=f"钻孔补整 {job}/{step}/{current} 刀具表处理失败：{exc}。",
            )

        changed = len(details)
        if failure:
            return DrillResizeResult(False, step, written, changed, details, tuple(skipped), failure)

        message = (
            f"{step}：{len(written)} 层 {changed} 把钻孔刀已按 0.05 mm 就近取整"
            f"（补偿后均为 0.05 mm 整数倍）"
        )
        if any(targets.values()):
            message = f"{step}：{len(written)} 层 {changed} 把钻孔刀已按设定目标孔径完成补整"
        if skipped:
            message += f"\n跳过（无需补偿）：{'、'.join(skipped)}"
        if details:
            message += "\n" + "\n".join(details)
        return DrillResizeResult(
            True,
            step,
            written,
            changed,
            details,
            tuple(skipped),
            message,
        )
