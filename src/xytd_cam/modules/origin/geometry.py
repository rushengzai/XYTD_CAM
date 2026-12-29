"""原稿外形中心线、预检、分阶段执行与复核。原弧用于写回与极值计算，离散线段仅用于显示和拓扑检查。"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Optional, Tuple

from xytd_cam.contracts import OriginResult
from .common import (
    fingerprint, LayerSnapshot, live_editor, load_origin_context, profile_edges, profile_route,
    _records, require_active, revision, temporary_name, validate_origin,
)
from .translation import (
    _at_origin, _closed_frame, _ERRORS, logger, _matches_frame, _number, _offset, _OriginMove,
    _profile_matches, _same, _STAGES,
)


Point = Tuple[float, float]
_TAU = 2 * math.pi
_INDEX = re.compile(r"^#\d+\s+")


def point(x, y):
    p = float(x), float(y)
    if not all(math.isfinite(v) for v in p):
        raise ValueError("外形坐标无效")
    return p


@dataclass(frozen=True)
class Edge:
    a: Point
    b: Point
    center: Optional[Point] = None
    cw: bool = False
    negative: bool = False

    def reverse(self):
        return Edge(self.b, self.a, self.center, not self.cw if self.center else False, self.negative)

    def normalized(self):
        if self.a > self.b or (self.a == self.b and self.cw):
            return self.reverse()
        return self

    def shift(self, dx, dy):
        def offset(p):
            return round(p[0] + dx, 6), round(p[1] + dy, 6)
        return Edge(offset(self.a), offset(self.b), offset(self.center) if self.center else None,
                    self.cw, self.negative)

    def points(self, extremes=False):
        yield self.a
        if self.center:
            cx, cy = self.center
            r = math.dist(self.a, self.center)
            if not r or abs(math.dist(self.b, self.center) - r) > 0.0001:
                raise ValueError("圆弧半径异常，请检查外形")
            sign = -1 if self.cw else 1
            start, end = (math.atan2(y - cy, x - cx) for x, y in (self.a, self.b))
            sweep = ((end - start) * sign) % _TAU or _TAU
            phases = {((i * math.pi / 2 - start) * sign) % _TAU for i in range(4)}
            if not extremes:
                count = max(4, math.ceil(sweep * max(16, math.sqrt(r / 0.008))))
                if count > 50000:
                    raise ValueError("圆弧异常过大")
                phases.update(i * sweep / count for i in range(1, count))
            for t in sorted(phases):
                if 1e-12 < t < sweep - 1e-12:
                    angle = start + sign * t
                    yield cx + r * math.cos(angle), cy + r * math.sin(angle)
        yield self.b


def read_edges(text):
    """保留线、弧、面边界；标注、焊盘等其它图元不参与轮廓建立。"""
    edges = []
    start = current = None
    surface_negative = False
    for raw in text.splitlines():
        fields = _INDEX.sub("", raw.split(";", 1)[0].strip()).split()
        if not fields:
            continue
        kind = fields[0]
        if kind in ("#L", "#A"):
            arc = kind == "#A"
            if len(fields) < (11 if arc else 7) or (arc and fields[-1] not in ("Y", "N")):
                raise ValueError("外形线或圆弧记录不完整")
            edges.append(Edge(point(*fields[1:3]), point(*fields[3:5]),
                              point(*fields[5:7]) if arc else None, arc and fields[-1] == "Y",
                              fields[8 if arc else 6] == "N"))
        elif kind == "#S":
            surface_negative = fields[1] == "N"
        elif kind == "#OB":
            if start is not None:
                raise ValueError("外形面记录未闭合")
            start = current = point(*fields[1:3])
        elif kind in ("#OS", "#OC", "#OE"):
            if current is None:
                raise ValueError("外形面缺少起点")
            end = start if kind == "#OE" else point(*fields[1:3])
            if kind == "#OC":
                if fields[5] not in ("Y", "N"):
                    raise ValueError("圆弧方向无效")
                edges.append(Edge(current, end, point(*fields[3:5]), fields[5] == "Y", surface_negative))
            elif current != end:
                edges.append(Edge(current, end, negative=surface_negative))
            current = end
            if kind == "#OE":
                start = current = None
    if start is not None:
        raise ValueError("外形面轮廓记录不完整")
    return tuple(edges)


def distinct(edges):
    return tuple(dict.fromkeys(e.normalized() for e in edges))


def bounds(edges):
    pts = [p for e in edges for p in e.points(True)]
    if not pts:
        raise ValueError("未检测到外形线、圆弧或面边界")
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)


def bottom_left(edges):
    """闭合外框的实际最低点。同高取最左，圆弧包含弧内极值。"""
    points = [p for edge in edges for p in edge.points(extremes=True)]
    lowest = min(y for _, y in points)
    # 只消除三角函数的浮点误差，不能用平移复核容差合并不同高度的板边。
    return min(p for p in points if p[1] <= lowest + 1e-9)


def segments(edges):
    for edge in edges:
        points = list(edge.points())
        for a, b in zip(points, points[1:]):
            yield (*a, *b)


def _inside(p, shape):
    x, y = p
    inside = False
    for x1, y1, x2, y2 in shape:
        if (y1 > y) != (y2 > y) and x < x1 + (x2-x1)*(y-y1)/(y2-y1):
            inside = not inside
    return inside


def _crossings(edges):
    lines = []
    for seg in segments(edges):
        x, y, u, v = seg
        lines.append((min(x, u), max(x, u), min(y, v), max(y, v), seg))
    active = []
    for item in sorted(lines):
        left, _, low, high, (x, y, u, v) = item
        active = [row for row in active if row[1] >= left]
        dx, dy = u-x, v-y
        for _, _, bottom, top, (a, b, c, d) in active:
            if high < bottom or top < low:
                continue
            ex, ey = c-a, d-b
            det = dx*ey - dy*ex
            if not det:
                if dx*(b-y) == dy*(a-x) and (
                    (max(a,c) > left and min(a,c) < max(x,u)) if dx else (top > low and bottom < high)
                ):
                    yield ("重叠线段", x, y)
                continue
            t = ((a-x)*ey - (b-y)*ex) / det
            s = ((a-x)*dy - (b-y)*dx) / det
            if 0 <= t <= 1 and 0 <= s <= 1 and (
                    1e-9 < t < 1-1e-9 or 1e-9 < s < 1-1e-9):
                yield ("轮廓交叉", x + dx*t, y + dy*t)
        active.append(item)


def outer_profile(edges, selection=(), *, matches=None):
    """端点必须严格闭合，不吸附缺口。返回唯一外框或待定位的问题点。"""
    edges = distinct(edges)
    links = defaultdict(list)
    for edge in edges:
        links[edge.a].append(edge)
        links[edge.b].append(edge)
    issues = []
    for p, adjacent in links.items():
        if len(adjacent) != 2:
            label = "分叉" if len(adjacent) > 2 else "未闭合"
            e = adjacent[0]
            if len(adjacent) == 1 and len(links[e.b if e.a == p else e.a]) == 1:
                label = "孤立线段"
            issues.append((label, *p))
    issues.extend(_crossings(edges))
    if issues:
        return (), tuple(issues)
    contours = []
    seen = set()
    for edge in edges:
        if edge in seen:
            continue
        contour = []
        p = edge.a
        while edge not in seen:
            seen.add(edge)
            contour.append(edge)
            p = edge.b if edge.a == p else edge.a
            edge = next((e for e in links[p] if e not in seen), edge)
        shape = tuple(segments(contour))
        if not shape or all((x,y)==(u,v) for x,y,u,v in shape):
            return (), (("退化轮廓", *p),)
        contours.append((tuple(contour), shape))
    outer = [ring for ring, _ in contours if not any(
        _inside(ring[0].a, shape) for other, shape in contours if other is not ring)]
    if selection:
        requested = distinct(selection)
        if matches is None:
            wanted = set(requested)
            candidates = [ring for ring in outer if wanted == set(ring)]
        else:
            # 写回后 Genesis 可能反向、重排或舍入坐标，仍须唯一对应预检的完整外框。
            candidates = [ring for ring in outer if matches(ring, requested)]
        if len(candidates) == 1:
            return candidates[0], ()
        return (), (("选中图形不是独立外框，请重选", *selection[0].a),)
    if len(outer) != 1:
        return (), tuple(("多个独立外框，请选中目标外框", *r[0].a) for r in outer)
    return outer[0], ()


def _is_tidy(text, edges):
    records = _records(text)
    if any(row.startswith("S ") for row in records):
        return False
    if any(row.split()[5 if row.startswith("L ") else 7].lower() != "r1"
           for row in records if row.startswith(("L ", "A "))):
        return False
    return len(edges) == len(distinct(edges))


@dataclass
class _Plan:
    result: OriginResult
    stages: tuple
    edges: tuple
    target: tuple
    profile: tuple
    revisions: dict
    layers: tuple


class OriginGeometryService(_OriginMove):
    def __init__(self, client, job=None, step=None, *, action="zero_point"):
        self.client, self.job, self.step, self.action = client, job, step, action
        self.notes = []
        self.keep = set()

    def load_context(self, step=None, *, resume_keys=()):
        return load_origin_context(self.client, self.job, self.step, step, self.action,
                                   resume_keys=resume_keys)

    def preview(self, request):
        return self._dispatch(request, "preview")

    def run(self, request):
        return self._dispatch(request, "run")

    def locate(self, request):
        return self._dispatch(request, "locate")

    def _dispatch(self, r, mode):
        self.notes.clear()
        self.profile_write = ""
        if r.action != "prepare_origin" and r.completed:
            # 单步完成状态只供展示，再次检查必须以当前图形和 Profile 为准。
            r = replace(r, completed=())
        done = list(r.completed)
        try:
            with self.client.command_scope(self.notes):
                if r.action != self.action:
                    raise ValueError("操作入口与请求不一致")
                try:
                    ctx = validate_origin(self.client, r)
                except ValueError as exc:
                    return OriginResult(False, str(exc), completed=tuple(done), stale=mode != "preview")
                if not r.outline or r.outline not in [item.name for item in ctx.layers]:
                    raise ValueError("请重新指定有效的外形层")
                self.base = f"{r.job}/{r.step}"
                active_job, active_step = live_editor(self.client)
                if active_job.casefold() != r.job.casefold():
                    raise RuntimeError("活动料号已变化，请刷新")
                if active_step.casefold() != r.step.casefold():
                    self.client.open_step(r.job, r.step)
                self._active()
                with self.client.working_units("mm", self.notes, guard=self._active):
                    plan = self._plan(r, ctx)
                    result = plan.result
                    if mode == "locate":
                        if r.token != result.token or not 0 <= r.index < len(result.points):
                            raise ValueError("异常位置已变化，请刷新预览")
                        x, y = result.points[r.index]
                        self._display(r.outline)
                        self.client.checked_com("zoom_area", x1=x-2, y1=y-2, x2=x+2, y2=y+2)
                        result = replace(result, ok=True, message=result.issues[r.index])
                    elif mode == "run":
                        if not r.token or r.token != result.token:
                            return replace(result, ok=False, stale=True, message="外形、选区或 Profile 已变化，请重新预览")
                        if result.requires_confirmation and not r.confirmed:
                            return replace(result, ok=False, message="新旧 Profile 不一致，请确认更新")
                        if self.notes:
                            raise RuntimeError("临时轮廓清理失败，未执行写入")
                        if result.ok:
                            with self.client.preserve_editor_state(self.notes, guard=self._active):
                                result = self._execute(r, plan, done)
                if mode == "run" and done:
                    if done[-1] in ("build_profile", "tidy_outline"):
                        self._display(r.outline)
                    self.client.checked_com("zoom_home")
        except _ERRORS as exc:
            logger.error("原稿处理 %s/%s %s %s %s", r.job, r.step, r.action, mode, exc)
            result = OriginResult(False, str(exc), completed=tuple(done), stale=False)
        if self.notes:
            result = replace(result, ok=False, message="\n".join([result.message, *self.notes]))
        return result

    def _active(self):
        require_active(self.client, *self.base.split("/", 1))

    def _display(self, layer):
        self._active()
        com = self.client.checked_com
        com("clear_layers")
        com("display_layer", name=layer, display="yes", number=1)
        com("work_layer", name=layer)

    def _plan(self, r, ctx):
        chosen = (r.stages or _STAGES) if r.action == "prepare_origin" else (r.action,)
        if (not chosen or tuple(x for x in _STAGES if x in chosen) != chosen
                or chosen[:len(r.completed)] != r.completed):
            raise ValueError("外形处理步骤顺序无效")
        raw = self._features(r.outline)
        selected = self._features(r.outline, True)
        LayerSnapshot.complete(_records(raw))
        LayerSnapshot.complete(_records(selected))
        edges = read_edges(raw)
        selection = read_edges(selected)
        if _records(selected) and (not selection or _records(selected, True)):
            raise ValueError("选区包含非外形图元，请重新选择外形线、圆弧或面")
        if not set(distinct(selection)).issubset(set(distinct(edges))):
            raise ValueError("选区已变化，请重新选择外形")
        if not edges:
            raise ValueError("未检测到外形线、圆弧或面边界")
        use_frame = "zero_point" in chosen or "build_profile" in chosen
        target, issues = outer_profile(edges, selection if use_frame else ())
        done = list(r.completed)
        if "zero_point" in done and (not target or not _at_origin(target)):
            retry = "点击「重新开始」" if r.action == "prepare_origin" else "先刷新"
            raise RuntimeError(f"上次归零的基准选区已变化，请重新选择已归零的外框。需要重新归零时请{retry}。")
        tidy = _is_tidy(raw, edges)
        if "tidy_outline" in done and not tidy:
            done = done[:done.index("tidy_outline")]
        todo = chosen[len(done):]
        zero = bool(target and "zero_point" in todo)
        dx, dy = _offset(target) if zero else (0., 0.)
        # 整理时的坐标舍入也可能让原先为零的偏移变为非零。提前锁定其余原层的版本。
        may_move = zero and (bool(dx or dy) or ("tidy_outline" in todo and not tidy))
        profile = self._profile(r.job) if target and ("build_profile" in todo or may_move) else ()
        build = "build_profile" in todo
        final = tuple(e.shift(dx, dy) for e in target) if build and (dx or dy) else target
        already_matches = bool(build and profile and _matches_frame(profile, final))
        changed = bool(build and profile and not already_matches and not _matches_frame(profile, target))
        layers = tuple(row.name for row in ctx.layers)
        revisions = {r.outline: revision(_records(raw))}
        if may_move:
            revisions.update((layer, self._move_revision(layer, _records(self._features(layer)), selected))
                             for layer in layers if layer != r.outline)
        key = fingerprint(self.base, r.action, r.outline, chosen, done, ctx.layers, revisions,
                          revision(_records(selected)), sorted(repr(e.normalized()) for e in profile))
        display = target if target and use_frame else edges
        ready = not issues or "tidy_outline" in todo
        msg = "选中外形" if selection else "全部外形"
        if issues:
            msg += f" · {len(issues)} 处异常，请定位检查"
            if "zero_point" in todo:
                msg += "，暂停归零"
            elif build:
                msg += "，暂停建立 Profile"
        elif changed:
            msg += " · 将更新已有 Profile"
        elif already_matches:
            msg += " · Profile 一致，无需更新"
        elif build and profile:
            msg += " · 归零后同步 Profile"
        result = OriginResult(ready, msg, key, completed=tuple(done), dx=dx, dy=dy,
                              requires_confirmation=changed, issues=tuple(i[0] for i in issues),
                              points=tuple(i[1:] for i in issues), segments=tuple(segments(display)),
                              old_segments=tuple(segments(profile)))
        return _Plan(result, todo, edges, target, profile, revisions, layers)

    def _tidied_plan(self, r, plan):
        raw = self._features(r.outline)
        if revision(_records(raw)) != plan.revisions[r.outline]:
            raise RuntimeError("外形数据已变化，已暂停")
        if not _is_tidy(raw, plan.edges):
            self._tidy(r, raw, distinct(plan.edges))
            raw = self._features(r.outline)
        records = _records(raw)
        LayerSnapshot.complete(records)
        edges = read_edges(raw)
        if self.notes or not _is_tidy(raw, edges) or not _profile_matches(edges, distinct(plan.edges)):
            raise RuntimeError("整理后的外形复核失败，已暂停")
        # 整理会清空 Genesis 选区。只接受先前确认的外框，按回读坐标重新计算偏移。
        target, issues = outer_profile(edges, plan.target, matches=_profile_matches)
        if issues or plan.result.issues:
            return None
        dx, dy = _offset(target) if "zero_point" in plan.stages else (0., 0.)
        return replace(plan, edges=edges, target=target, result=replace(plan.result, dx=dx, dy=dy),
                       revisions={**plan.revisions, r.outline: revision(records)})

    def _execute(self, r, plan, done):
        done[:] = plan.result.completed
        messages = []
        if "tidy_outline" in plan.stages:
            updated = self._tidied_plan(r, plan)
            done.append("tidy_outline")
            messages.append("外形已整理")
            if updated is None:
                # 定位及继续使用整理后的数据版本，异常时绝不进入平移阶段。
                latest = self._plan(replace(r, completed=tuple(done)), validate_origin(self.client, r))
                reason = latest.result.issues or plan.result.issues or ("外框已变化",)
                return replace(latest.result, ok=False, requires_confirmation=False,
                               message=f"外形已整理，{reason[0]}，请修复或重新选择后再检查")
            plan = updated

        result, target = plan.result, plan.target
        build = "build_profile" in plan.stages
        moved = bool(result.dx or result.dy)
        if "tidy_outline" in plan.stages and (build or moved):
            # 整理可能耗时。预览时还没有 Profile 的情况也必须复核，禁止覆盖新建的轮廓。
            if not _same(self._profile(r.job), plan.profile) or self.notes:
                raise RuntimeError("整理期间 Profile 已变化或临时层清理失败，请重新检查")
        created = False
        if "zero_point" in plan.stages:
            if moved:
                # 平移和最终建框共用同一组备份，全部复核通过后才记为已完成。
                target, created = self._move(r, plan)
                messages.append("已归零")
            else:
                messages.append("已在原点")
            done.append("zero_point")
        if build:
            if not moved and not _matches_frame(plan.profile, target):
                self._replace_profile(r.job, plan.profile, target, r.outline)
                created = True
            messages.append("Profile 已建立" if created else "Profile 一致，已跳过")
            done.append("build_profile")
        display = target if build or "zero_point" in plan.stages else plan.edges
        return replace(result, ok=True, message="，".join(messages) or "所有步骤已完成",
                       completed=tuple(done), requires_confirmation=False,
                       segments=tuple(segments(display)), old_segments=())

    def _features(self, layer, selected=False):
        option = " -o select" if selected else ""
        return self.client.do_info_text(f"-t layer -e {self.base}/{layer} -d FEATURES{option}", units="mm")

    @contextmanager
    def _temporary(self, job, kind):
        self._active()
        layer = temporary_name(self.client, job, kind)
        self.client.checked_com("create_layer", ins_layer="", layer=layer, context="misc",
                                polarity="positive", type="signal")
        try:
            yield layer
        finally:
            if layer not in self.keep:
                try:
                    self._active()
                    self.notes.extend(self.client.delete_layers_quietly((layer,)))
                except _ERRORS as exc:
                    self.notes.append(f"临时层 {layer} 未确认清理：{exc}")

    def _profile(self, job):
        info = self.client.do_info(f"-t step -e {self.base} -d PROF_LENGTH", units="mm")
        length = float(info["gPROF_LENGTH"])
        if length == 0:
            return ()
        if not math.isfinite(length) or length < 0:
            raise ValueError("无法确认已有 Profile")
        with profile_route(self.client, job, self.base.split("/", 1)[1]) as (_, edges):
            return edges

    def _draw(self, layer, edges):
        self._active()
        with self.client.isolated_layer_scope(layer, work_layer=layer, errors=self.notes):
            for e in edges:
                xs, ys = map(_number, e.a)
                xe, ye = map(_number, e.b)
                polarity = "negative" if e.negative else "positive"
                if e.center:
                    self.client.checked_com("add_arc", xs=xs, ys=ys, xe=xe, ye=ye,
                                            xc=_number(e.center[0]), yc=_number(e.center[1]),
                                            direction="cw" if e.cw else "ccw", polarity=polarity,
                                            symbol="r1", attributes="no")
                else:
                    self.client.checked_com("add_line", xs=xs, ys=ys, xe=xe, ye=ye,
                                            polarity=polarity, symbol="r1", attributes="no")

    def _apply_profile_layer(self, job, layer, edges, *, building=False, moving=False):
        self._active()
        layer_edges = profile_edges(self._features(layer))
        # 新建板框须完整闭合，移动或恢复旧 Profile 则原样校验其全部轮廓。
        stage = f"Profile 层 {layer}"
        if (not _profile_matches(layer_edges, edges, stage, logger)
                or (building and not _closed_frame(layer_edges, stage))):
            raise RuntimeError("临时轮廓校验失败")
        with self.client.isolated_layer_scope(layer, work_layer=layer, errors=self.notes):
            self.client.checked_com("sel_reverse")
            if int(self.client.checked_com("get_select_count")) != len(layer_edges):
                raise RuntimeError("Profile 选中数量不一致")
            self._active()
            self.profile_write = "pending"
            self.client.checked_com("sel_create_profile")
            self.profile_write = "accepted"
        actual = self._profile(job)
        stage = f"{self.base} Profile 写后复核"
        if not (_profile_matches(actual, edges, stage, logger, final_frame=building or moving)
                and (not building or _closed_frame(actual, stage))):
            raise RuntimeError("Profile 写后复核不一致")

    def _set_profile(self, job, edges, *, source=None):
        with self._temporary(job, "pf") as layer:
            raw = self._features(source) if source else ""
            original = read_edges(raw)
            if (source and len(original) == len(edges) and _same(original, edges)
                    and all(row.split()[0] in ("L", "A") for row in _records(raw))):
                self._copy(source, layer)
            else:
                self._draw(layer, edges)
            self._apply_profile_layer(job, layer, edges, building=bool(source), moving=not source)

    def _replace_profile(self, job, old, new, source):
        if old:
            step = self.base.split("/", 1)[1]
            with profile_route(self.client, job, step, kind="bk", keep=self.keep) as (backup, edges):
                if not _profile_matches(edges, old):
                    raise RuntimeError("Profile 备份核对失败，未改写")
                self._replace_with_backup(job, old, new, backup, source)
        else:
            self._replace_with_backup(job, old, new, "", source)

    def _replace_with_backup(self, job, old, new, backup, source):
        try:
            self._set_profile(job, new, source=source)
        except _ERRORS as exc:
            try:
                if not _profile_matches(self._profile(job), old):
                    if not old:
                        raise RuntimeError("新建前无 Profile，请人工检查新建结果")
                    if self.profile_write == "pending":
                        raise RuntimeError("建框回执未确认，Profile 已变化，不自动再次写入")
                    self._apply_profile_layer(job, backup, old)
            except _ERRORS as failure:
                recovery = ""
                if backup:
                    self.keep.add(backup)
                    recovery = f"，已保留备份层 {backup}"
                raise RuntimeError(f"{exc}，Profile 未确认恢复：{failure}{recovery}") from failure
            raise RuntimeError(f"{exc}，已确认原 Profile 未改变或已恢复") from exc

    def _copy(self, source, target, extras=False):
        com = self.client.checked_com
        self._active()
        with self.client.isolated_layer_scope(source, work_layer=source, errors=self.notes):
            if extras:
                try:
                    com("filter_reset", filter_name="popup")
                    com("filter_set", filter_name="popup", update_popup="no", feat_types="pad;text")
                    com("filter_area_strt")
                    com("filter_area_end", filter_name="popup", layer="", operation="select",
                        inside_area="no", intersect_area="no", area_type="none")
                    if int(com("get_select_count")) == 0:
                        raise RuntimeError("标注和焊盘选取失败，停止整理")
                finally:
                    com("filter_reset", filter_name="popup")
            self._active()
            com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)

    def _overwrite(self, source, target, *, restoring_move=False):
        self._active()
        with self.client.isolated_layer_scope(target, work_layer=target, errors=self.notes):
            self._active()
            self.client.checked_com("sel_delete")
        if _records(self._features(target)):
            raise RuntimeError("目标层未清空")
        self._copy(source, target)
        if not restoring_move and not LayerSnapshot.complete(_records(self._features(source))).matches(
                LayerSnapshot.complete(_records(self._features(target))), f"{source} → {target}"):
            raise RuntimeError("图元写回复核不一致")

    def _tidy(self, r, raw, edges):
        layer = r.outline
        original = LayerSnapshot.complete(_records(raw))
        extras = _records(raw, True)
        if any(e.negative for e in edges) or any(row.partition(";")[2].strip() for row in _records(raw)):
            raise ValueError("外形含负片或附加属性，自动重绘可能丢失信息，请人工检查")
        with self._temporary(r.job, "ol") as temp, self._temporary(r.job, "bk") as backup:
            self._copy(layer, backup)
            if not original.matches(LayerSnapshot.complete(_records(self._features(backup))), "外形备份"):
                raise RuntimeError("外形备份校验失败，未改写")
            if not extras and len(read_edges(raw)) == len(edges):
                self._copy(layer, temp)
                with self.client.isolated_layer_scope(temp, work_layer=temp, errors=self.notes):
                    self._active()
                    if any(row.split()[0] == "S" for row in _records(raw)):
                        self.client.checked_com("sel_surf2outline", width=1)
                        self.client.checked_com("sel_clear_feat")
                    self.client.checked_com("sel_reverse")
                    if int(self.client.checked_com("get_select_count")) != len(edges):
                        raise RuntimeError("临时外形选中数量不一致，未改写")
                    self._active()
                    self.client.checked_com("sel_change_sym", symbol="r1", reset_angle="no")
            else:
                if extras:
                    self._copy(layer, temp, True)
                self._draw(temp, edges)
            candidate = self._features(temp)
            LayerSnapshot.complete(_records(candidate))
            check = read_edges(candidate)
            if (not _profile_matches(check, edges, "临时外形") or not _is_tidy(candidate, check)
                    or not LayerSnapshot.complete(extras).matches(
                        LayerSnapshot.complete(_records(candidate, True)), "外形附加图元") or self.notes):
                raise RuntimeError("临时外形校验失败，未改写")
            if revision(_records(raw)) != revision(_records(self._features(layer))):
                raise ValueError("外形层已变化，请刷新")
            try:
                self._overwrite(temp, layer)
            except _ERRORS as exc:
                try:
                    if not original.matches(LayerSnapshot.complete(_records(self._features(layer)))):
                        if not original.matches(LayerSnapshot.complete(_records(self._features(backup))), "恢复备份"):
                            raise RuntimeError("备份已变化")
                        self._overwrite(backup, layer)
                        if not original.matches(LayerSnapshot.complete(_records(self._features(layer))), "外形恢复"):
                            raise RuntimeError("恢复后图元不一致")
                except _ERRORS as failure:
                    self.keep.add(backup)
                    raise RuntimeError(f"恢复失败，已保留备份 {backup}：{failure}") from exc
                raise RuntimeError(f"外形整理失败，已复核原始数据：{exc}") from exc
