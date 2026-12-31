"""Genesis 当前页的差分线调整。预选指纹跨 RPC 复核，开窗不更改编辑状态。"""

from __future__ import annotations

import math
import re

from xytd_cam.contracts import ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult
from xytd_cam.modules.origin.common import LayerSnapshot, remaining_snapshot, require_active

from .model import Issue, Line
from .writeback import read_snapshot, round_line, writeback


def _selection(snapshot):
    items, lines, ignored = [], [], []
    for item in snapshot.geometry:
        line = round_line(item)
        if line is not None:
            items.append(item)
            lines.append(line)
        else:
            signature, coords = item
            kind = signature[0][0]
            if kind not in ("S", "P") and len(coords) >= 2:
                ignored.append(Issue((), coords[:2], "非普通正片圆头直线或含属性，已保留"))
    return tuple(items), tuple(lines), tuple(ignored)


def _fixed_geometry(item):
    """将保留铜的公制坐标、微米光圈转换为已有建铜器的 inch / mil 输入。"""
    from xytd_cam.modules.line_check.geometry import build_layer

    signature, coords = item
    rows = []
    point = iter(coords)
    sizes = {"L": 4, "A": 6, "P": 2, "S": 0, "OB": 2, "OS": 2, "OC": 4, "OE": 0, "SE": 0}
    for kind, *rest in signature:
        if kind not in sizes:
            raise ValueError(f"无法确认 {kind} 图元的铜面范围，请使用独立阻抗线层。")
        fields = " ".join(rest).partition(";")[0].split()
        if kind in ("A", "P", "L"):
            if len(fields) < 2 or fields[1] != "P":
                raise ValueError("工作层含负片或极性不明的图元，无法安全调整。")
            if not re.fullmatch(r"(?:r|s|rect|oval)\d+(?:\.\d+)?(?:x\d+(?:\.\d+)?)?(?:xr\d+(?:\.\d+)?)?",
                                fields[0].lower()):
                raise ValueError(f"无法确认符号 {fields[0]} 的铜面，请使用独立阻抗线层。")
            fields[0] = re.sub(r"\d+(?:\.\d+)?", lambda m: f"{float(m[0])/25.4:.12f}", fields[0])
        if kind == "S" and fields[:1] != ["P"]:
            raise ValueError("无法在含负片或极性不明的铜面上调整。")
        xy = [str(next(point) / 25.4) for _ in range(sizes[kind])]
        rows.append(" ".join(["#" + kind, *xy, *fields]))
    layer = build_layer("retained", "\n".join(rows), tol=1e-6)
    if layer.copper.is_empty:
        raise ValueError("其他图元的铜面无法确认，已中止调整。")
    return layer.copper.buffer(layer.arc_tol)


def _obstacles(snapshot: LayerSnapshot):
    lines: list[Line] = []
    copper = []
    for item in snapshot.geometry:
        line = round_line(item)
        if line is not None:
            lines.append(line)
        else:
            copper.append(_fixed_geometry(item))
    return tuple(lines), tuple(copper)


def _summary(request, result, ignored):
    labels = {idx: number for number, pair in enumerate(result.pairs, 1)
              for trace in pair for idx in trace.ids}
    places = []
    for issue in (*result.issues, *ignored):
        n = labels.get(issue.ids[0]) if issue.ids else None
        title = f"第 {n} 对 · " if n else ""
        places.append(ImpedancePlace(request.job, request.step, request.work_layer, *issue.point, title + issue.reason))
    changed = len({labels[i] for i in result.removed})
    message = f"识别 {len(result.pairs)} 对，改动 {changed} 对"
    if not changed:
        message += "，工作层未写入"
    if places:
        message += f"，{len(places)} 处需复核"
    return ImpedanceResult(True, message, tuple(places))


class ImpedanceService:
    def __init__(self, client, job=None, step=None):
        self.client = client
        self.job = job
        self.step = step

    def _target(self, job, step, layer=None):
        require_active(self.client, job, step)
        work = self.client.checked_com("get_work_layer").strip()
        if not work or work.lower().startswith("xytd_"):
            raise RuntimeError("请先在 Genesis 激活独立的阻抗线工作层。")
        if layer is not None and work != layer:
            raise RuntimeError("工作层已变化，请刷新后重新确认。")
        return work

    def load_context(self, step=None) -> ImpedanceContext:
        from .pairing import pair_lines

        client = self.client
        job, target = client.get_active_context(live=True)
        if not job or not target:
            raise RuntimeError("请先打开待调整的 Genesis 编辑页。")
        work = self._target(self.job or job, step or self.step or target)
        selection = read_snapshot(client, job, target, work, selected=True)
        _, lines, _ = _selection(selection)
        pairs, _ = pair_lines(lines)
        self._target(job, target, work)
        return ImpedanceContext(job, target, work, selection.digest(), selection.count, len(pairs),
                                "" if lines else "请先在当前工作层选中完整的差分走线，再刷新。")

    def run(self, request: ImpedanceRequest) -> ImpedanceResult:
        from .planner import plan

        client = self.client
        job, step, work = request.job, request.step, request.work_layer
        self._target(job, step, work)
        selected = read_snapshot(client, job, step, work, selected=True)
        if not selected.count or request.selection != selected.digest():
            raise RuntimeError("预选图元已变化，请刷新后重新确认。")
        items, lines, ignored = _selection(selected)
        if not lines:
            raise ValueError("未选中可调整的普通正片圆头线。")
        original = read_snapshot(client, job, step, work)
        remaining_snapshot(original, selected)
        retained = remaining_snapshot(original, LayerSnapshot(len(items), items))
        obstacles, copper = _obstacles(retained)
        result = plan(lines, request.width_um, request.gap_um, obstacles, copper=copper, e105=True)
        self._target(job, step, work)
        if result.removed:
            removed = LayerSnapshot(len(result.removed), tuple(items[i] for i in result.removed))
            self._publish(request, original, selected, removed, result.added)
        return _summary(request, result, ignored)

    def _publish(self, request, original, selected, removed, added):
        client = self.client
        job, step, work = request.job, request.step, request.work_layer
        errors = []

        def active():
            require_active(client, job, step)

        with client.command_scope(errors), client.metric_units(errors, guard=active):
            self._target(job, step, work)
            if client.get_units(fresh=True) != "mm":
                raise RuntimeError("无法确认工作单位为毫米，已停止写回。")
            with client.preserve_editor_state(errors, guard=active, strict_snapshot=True, guard_each=True):
                writeback(client, job, step, work, original, selected, removed, added, errors)
        if errors:
            raise RuntimeError("写回后编辑现场未完整恢复，请先复核，勿重复执行。" + "；".join(errors))

    def locate(self, place: ImpedancePlace) -> str:
        if not all(math.isfinite(v) for v in (place.x, place.y)):
            raise ValueError("定位坐标无效。")
        self._target(place.job, place.step, place.work_layer)
        errors = []
        with self.client.metric_units(errors, guard=lambda: require_active(self.client, place.job, place.step)):
            self._target(place.job, place.step, place.work_layer)
            self.client.checked_com("zoom_area", x1=place.x-1, x2=place.x+1, y1=place.y-1, y2=place.y+1)
        if errors:
            raise RuntimeError("；".join(errors))
        return f"已定位至 {place.work_layer}（{place.x:.5f}, {place.y:.5f} mm）"
