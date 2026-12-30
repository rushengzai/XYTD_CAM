"""原稿图层位移与复核。只允许连续同极性图元在段内换序。"""
from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from contextlib import ExitStack

from .common import (
    _error, layer_snapshot, LayerSnapshot, logger as _translation_logger, _match, _match_layer,
    profile_route, _PROFILE_JOINT_LIMIT, _records, revision, _sweep, _TOL,
)


__all__ = [
    "LayerSnapshot", "layer_snapshot", "revision", "verify_translation",
]


def verify_translation(layer, source, result, dx, dy):
    before, actual = source.geometry, result.geometry
    expected = [(k, tuple(v + (dx if i % 2 == 0 else dy) for i, v in enumerate(p)))
                for k, p in before]
    try:
        if source.count != result.count:
            raise ValueError(f"图元数量变化，预期 {source.count}，实际 {result.count}")
        if source.headers != result.headers:
            raise ValueError("面数量或面属性发生变化")
        if source.headers and (source.count != 1 or not before or not actual):
            raise ValueError("面摘要缺少可复核的轮廓")
        if max(abs(dx), abs(dy)) <= _TOL and Counter(before) == Counter(actual):
            raise ValueError("图元未移动")
        match = _match_layer(expected, actual, before=before)
        maximum = 0.
        for i, j in match.items():
            maximum = max(maximum, _error(expected[i][1], actual[j][1]))
    except ValueError as exc:
        _translation_logger.error("归零复核失败 图层=%s 移动前=%d 移动后=%d dx=%.9f dy=%.9f %s",
                     layer, source.count, result.count, dx, dy, exc)
        raise RuntimeError(f"{layer} {exc}") from exc
    _translation_logger.info("归零复核通过 图层=%s 移动前=%d 移动后=%d 最大偏差=%.9f mm",
                layer, source.count, result.count, maximum)


def _merge_lines(edges):
    """只消除两条同极性直线之间的共线分点，保留分叉、折返及重复边。"""
    from .geometry import Edge

    links = defaultdict(set)
    live = dict(enumerate(edges))
    for i, edge in live.items():
        links[edge.a].add(i)
        links[edge.b].add(i)
    for point, ids in links.items():
        if len(ids) != 2:
            continue
        i, j = ids
        a, b = live[i], live[j]
        if a.center or b.center or a.negative != b.negative:
            continue
        start = a.b if point == a.a else a.a
        end = b.b if point == b.a else b.a
        x, y = point[0]-start[0], point[1]-start[1]
        u, v = end[0]-point[0], end[1]-point[1]
        if x*u + y*v <= 0 or abs(x*v-y*u) > 1e-9 * math.dist(start, end):
            continue
        links[end].remove(j)
        links[end].add(i)
        live[i] = Edge(start, end, negative=a.negative)
        del live[j]
    return tuple(live.values())


def _edge_geometry(edge):
    return ((("A" if edge.center else "L", edge.cw, edge.negative),),
            edge.a + edge.b + (edge.center or ()))


def _profile_records(edges):
    from .geometry import bounds

    records = []
    for edge in edges:
        if edge.center and edge.a == edge.b:
            records.append(((("circle", edge.negative),), edge.center + (math.dist(edge.a, edge.center),)))
        elif edge.center:
            key, points = _edge_geometry(edge if edge.cw else edge.reverse())
            records.append((key, points + bounds((edge,))))
        else:
            # 近垂直线的端点按 x 排序时会因舍入反转，双向匹配避免误判。
            records.extend((_edge_geometry(edge), _edge_geometry(edge.reverse())))
    return records


def _ordered_frame(edges):
    """单一闭环按首尾连接定向。拒绝被 outer_profile 去重或排除的额外图元。"""
    from .geometry import outer_profile

    ring, issues = outer_profile(edges)
    if issues or not ring or len(ring) != len(edges):
        return ()
    ordered = [ring[0]]
    for edge in ring[1:]:
        ordered.append(edge if edge.a == ordered[-1].b else edge.reverse())
    return tuple(ordered)


def _same_support(a, b):
    """核对两条有向边的支撑直线或圆，限制垂直于轮廓的偏差。"""
    if a.negative != b.negative or bool(a.center) != bool(b.center) or a.cw != b.cw:
        return False
    dx, dy = a.b[0] - a.a[0], a.b[1] - a.a[1]
    ux, uy = b.b[0] - b.a[0], b.b[1] - b.a[1]
    if dx * ux + dy * uy <= 0:
        return False
    if not a.center:
        for p, q in ((a.a, b.a), (a.b, b.b)):
            x, y = q[0] - p[0], q[1] - p[1]
            if (abs(x * dy - y * dx) > (_TOL + 1e-12) * math.hypot(dx, dy)
                    or abs(x * uy - y * ux) > (_TOL + 1e-12) * math.hypot(ux, uy)):
                return False
        return True

    # 圆心距离与半径差之和是同角度下两条弧的距离上界。排除短弧变成长弧。
    radius_error = max(abs(math.dist(p, a.center) - math.dist(q, b.center))
                       for p, q in ((a.a, b.a), (a.b, b.b)))
    return (math.dist(a.center, b.center) + radius_error <= _TOL + 1e-12
            and abs(_sweep(a) - _sweep(b)) < math.pi)


def _along_joint(incoming, outgoing, other_point):
    """超出普通坐标容差时，两边必须顺接，接点只能沿两边的切向微调。"""
    if not (incoming.center or outgoing.center):
        return False
    x, y = incoming.b
    dx, dy = other_point[0] - x, other_point[1] - y
    if math.hypot(dx, dy) > _PROFILE_JOINT_LIMIT + 1e-12:
        return False

    def tangent(edge):
        if not edge.center:
            return edge.b[0] - edge.a[0], edge.b[1] - edge.a[1]
        u, v = x - edge.center[0], y - edge.center[1]
        return (v, -u) if edge.cw else (-v, u)

    a, b = tangent(incoming), tangent(outgoing)
    return (a[0] * b[0] + a[1] * b[1] > 0
            and all(abs(dx * v - dy * u) <= (_TOL + 1e-12) * math.hypot(u, v)
                    for u, v in (a, b)))


def _adjusted_joints_match(actual, expected):
    """Genesis 建框可能重算近相切的交点。只允许同一闭环上对应的圆弧接点微调。"""
    from .geometry import bounds

    if not actual or len(actual) != len(expected) or not any(e.center for e in expected):
        return False

    def limits(edges):
        x, y, u, v = bounds(edges)
        return x, y, u, v, u - x, v - y

    try:
        if _error(limits(actual), limits(expected)) > _TOL + 1e-12:
            return False
        source, result = _ordered_frame(expected), _ordered_frame(actual)
    except ValueError:
        # 半径异常等无效图元仍由严格匹配路径报告。
        return False
    if not source or not result:
        return False

    # 从最长弦的圆弧对齐，允许换起点与整圈反向，禁止局部重排或逐点吸附。
    anchor = max((e for e in source if e.center), key=lambda e: math.dist(e.a, e.b))
    start = source.index(anchor)
    source = source[start:] + source[:start]
    for ring in (result, tuple(e.reverse() for e in reversed(result))):
        for offset, edge in enumerate(ring):
            if not edge.center or math.dist(anchor.a, edge.a) > _PROFILE_JOINT_LIMIT + 1e-12:
                continue
            adjusted = False
            for i, a in enumerate(source):
                j = (offset + i) % len(ring)
                b = ring[j]
                if not _same_support(a, b):
                    break
                if _error(a.a, b.a) > _TOL + 1e-12:
                    if not (_along_joint(source[i - 1], a, b.a) and _along_joint(ring[j - 1], b, a.a)):
                        break
                    adjusted = True
            else:
                if adjusted:
                    return True
    return False


def _profile_matches(actual, expected, stage="", log=_translation_logger, *, final_frame=False):
    try:
        _match(_profile_records(expected), _profile_records(actual))
        return True
    except ValueError:
        pass
    source, result = _merge_lines(expected), _merge_lines(actual)
    try:
        _match(_profile_records(source), _profile_records(result))
    except ValueError as exc:
        if final_frame and _adjusted_joints_match(result, source):
            if stage:
                log.info("%s：圆弧接点微调，闭合轮廓、位置与尺寸复核通过", stage)
            return True
        if stage:
            log.error("%s：预期 %d 条边，实际 %d 条边，%s", stage, len(expected), len(actual), exc)
        return False
    return True


logger = logging.getLogger("xytd_cam.modules.origin.geometry")
_STAGES = ("tidy_outline", "zero_point", "build_profile")
_ERRORS = (ValueError, RuntimeError, OSError, EOFError, TypeError, KeyError, IndexError, OverflowError)


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _same(a, b):
    from .geometry import distinct

    return set(distinct(e.shift(0, 0) for e in a)) == set(distinct(e.shift(0, 0) for e in b))


def _offset(target):
    from .geometry import bottom_left

    x, y = bottom_left(target)
    # 六位毫米平移后，端点、圆心和半径的舍入可能叠加，避免再次发出微移。
    if max(abs(x), abs(y)) <= 0.0000025:
        return 0., 0.
    return round(-x * 1_000_000) / 1_000_000, round(-y * 1_000_000) / 1_000_000


def _at_origin(target):
    from .geometry import bottom_left

    x, y = bottom_left(target)
    return max(abs(x), abs(y)) <= _TOL + 1e-12


def _closed_frame(profile, stage):
    """小于坐标容差的缺口也不能当作闭合。"""
    from .geometry import outer_profile

    frame, issues = outer_profile(profile)
    if issues and stage:
        logger.error("%s：%s，位置 %s", stage, issues[0][0], issues[0][1:])
    return bool(frame and not issues and len(frame) == len(profile))


def _matches_frame(profile, target, stage=""):
    """只有 Genesis 生成的最终 Profile 允许接点微调。"""
    return (_profile_matches(profile, target, stage, logger, final_frame=True)
            and _closed_frame(profile, stage))


class _OriginMove:
    def _move_revision(self, layer, records, selected):
        # 面摘要没有边界。只在需要展开时使用临时副本，不能让复制清除用户的选区。
        if any(row.split()[0] == "S" and (i+1 == len(records) or records[i+1].split()[0] != "OB")
               for i, row in enumerate(records)):
            if _records(selected) or int(self.client.checked_com("get_select_count")) != 0:
                raise ValueError(f"{layer} 需在临时层展开面摘要，请先核对选区并清除选择后重检")
            return self._snapshot(layer, "预览边界", records).digest()
        return revision(records)

    def _snapshot(self, layer, stage, records=None):
        if records is None:
            records = _records(self._features(layer))
        try:
            snapshot = LayerSnapshot.parse(records)
            if snapshot.headers:
                if snapshot.count != 1:
                    raise ValueError("面摘要与其他图元共存，无法逐面核对边界")
                # 原图和恢复备份不参与面转线，临时层仅用于读取坐标。
                with self._temporary(self.base.split("/", 1)[0], "chk") as temp:
                    self._copy(layer, temp)
                    with self.client.isolated_layer_scope(temp, work_layer=temp, errors=self.notes):
                        self._active()
                        self.client.checked_com("sel_surf2outline", width=0)
                    expanded = LayerSnapshot.parse(_records(self._features(temp)))
                    snapshot = snapshot.expanded(expanded)
                logger.info("归零 %s %s %s 面摘要=%d 展开后图元=%d",
                            self.base, stage, layer, len(snapshot.headers), len(snapshot.geometry))
            return snapshot
        except _ERRORS as exc:
            kinds = [row.split(None, 1)[0] for row in records]
            logger.error("归零 %s %s 图层=%s S=%d OB=%d OE=%d SE=%d 末尾=%s 错误=%s",
                         self.base, stage, layer, kinds.count("S"), kinds.count("OB"),
                         kinds.count("OE"), kinds.count("SE"), kinds[-8:], exc)
            raise ValueError(f"{layer} {stage}失败（{exc}）") from exc

    def _preflight_move(self, plan):
        revisions = {}
        total = 0
        for layer in plan.layers:
            self._active()
            args = f"-t layer -e {self.base}/{layer} -d FEAT_HIST"
            count = int(self.client.do_info(args, units="mm")["gFEAT_HISTtotal"])
            records = _records(self._features(layer))
            snapshot = self._snapshot(layer, "移动前检查", records)
            current = snapshot.digest() if snapshot.headers else revision(records)
            if current != plan.revisions[layer]:
                raise RuntimeError(f"{layer} 图元已变化，请重新预览")
            if count != snapshot.count:
                raise ValueError(f"{layer} 图元数量不一致，Genesis {count}，读取 {snapshot.count}")
            if count:
                revisions[layer] = snapshot
                total += count
        if self.notes:
            raise RuntimeError("临时轮廓清理失败，未执行归零")
        return revisions, total

    def _move(self, r, plan):
        dx, dy = plan.result.dx, plan.result.dy
        if tuple(layer.name for layer in self.client.list_layers(r.job)) != plan.layers:
            raise RuntimeError("图层列表已变化，请重新预览")
        revisions, total = self._preflight_move(plan)
        with ExitStack() as stack:
            backups = {}
            for layer, before in revisions.items():
                backup = stack.enter_context(self._temporary(r.job, "bk"))
                self._copy(layer, backup)
                if not before.matches(self._snapshot(backup, "备份检查"), f"{layer} 备份") or self.notes:
                    raise RuntimeError(f"{layer} 备份核实失败，未执行归零")
                backups[layer] = (backup, before)
            if r.outline not in backups:
                raise ValueError("外形层已清空")
            profile_backup = ""
            if plan.profile:
                profile_backup, edges = stack.enter_context(
                    profile_route(self.client, r.job, r.step, kind="bk", keep=self.keep))
                if not _profile_matches(edges, plan.profile):
                    raise RuntimeError("Profile 备份不一致，未执行归零")
            return self._move_verified(r, plan, backups, dx, dy, profile_backup, total)

    def _translate(self, r, targets, total, dx, dy, attempted):
        # 原层白名单，禁止移动临时副本和恢复备份。
        self._active()
        with self.client.isolated_layer_scope(targets, work_layer=r.outline, errors=self.notes):
            self._active()
            self.client.checked_com("sel_reverse")
            selected = int(self.client.checked_com("get_select_count"))
            if selected != total:
                raise RuntimeError(f"应选 {total} 个图元，实际选中 {selected} 个，未执行平移")
            self._active()
            attempted.extend(targets)
            self.client.checked_com("sel_move", dx=_number(dx), dy=_number(dy))

    def _move_verified(self, r, plan, backups, dx, dy, profile_backup, total):
        from .geometry import outer_profile, read_edges

        attempted = []
        building = "build_profile" in plan.stages
        created = False
        try:
            for layer, (_, before) in backups.items():
                if self._snapshot(layer, "写入前检查").digest() != before.digest() or self.notes:
                    raise RuntimeError(f"{layer} 图元已变化或临时层清理失败")
            self._translate(r, tuple(backups), total, dx, dy, attempted)
            self._active()
            if self.notes:
                raise RuntimeError("平移后编辑器状态清理失败")
            for layer, (backup, before) in backups.items():
                source = self._snapshot(backup, "备份复核")
                if not before.matches(source, f"{layer} 备份复核"):
                    raise RuntimeError(f"{layer} 备份已变化")
                text = self._features(layer)
                actual = self._snapshot(layer, "移动后检查", _records(text))
                verify_translation(layer, before, actual, dx, dy)
                if layer == r.outline:
                    outline = read_edges(text)
            expected_frame = tuple(e.shift(dx, dy) for e in plan.target)
            target, issues = outer_profile(outline, expected_frame, matches=_profile_matches)
            if issues or not target or not _at_origin(target):
                raise RuntimeError("平移后未找到完整闭合外框，或其最低处左端点未归零")
            current = self._profile(r.job)
            if not plan.profile and current:
                raise RuntimeError("平移期间新增了未确认的 Profile")
            if plan.profile or building:
                expected = tuple(e.shift(dx, dy) for e in plan.profile)
                unchanged = _same(current, plan.profile)
                if not unchanged and not _profile_matches(current, expected, "归零 Profile 复核", final_frame=True):
                    raise RuntimeError("Profile 出现非预期变化")
                if building:
                    # 一键处理直接写入归零后的真实外框；不先重建平移后的旧 Profile。
                    if not _matches_frame(current, target):
                        self._set_profile(r.job, target, source=r.outline)
                        created = True
                elif unchanged:
                    self._set_profile(r.job, expected)
            return target, created
        except _ERRORS as exc:
            logger.error("归零异常 %s %s", self.base, exc)
            if not attempted:
                raise RuntimeError(f"归零中止（{exc}），未移动图层") from exc
            failed = []
            for layer in reversed(attempted):
                backup, before = backups[layer]
                try:
                    self._active()
                    records = _records(self._features(layer))
                    try:
                        unchanged = self._snapshot(layer, "恢复前检查", records).digest() == before.digest()
                    except ValueError:
                        unchanged = False
                    if not unchanged:
                        if not before.matches(self._snapshot(backup, "恢复备份检查"), f"{layer} 恢复备份"):
                            raise RuntimeError("备份校验失败")
                        self._overwrite(backup, layer, restoring_move=True)
                        if not before.matches(self._snapshot(layer, "恢复后检查"), f"{layer} 恢复"):
                            raise RuntimeError("恢复复核失败")
                except _ERRORS:
                    self.keep.add(backup)
                    failed.append(f"{layer} 保留备份 {backup}")
            current = None
            try:
                self._active()
                current = self._profile(r.job)
                if not _same(current, plan.profile):
                    if not plan.profile:
                        raise RuntimeError("原先无 Profile，当前存在轮廓，可能与已回退图层错位")
                    if self.profile_write == "pending":
                        raise RuntimeError("建框回执未确认，Profile 已变化，不自动再次写入")
                    shifted = tuple(e.shift(dx, dy) for e in plan.profile)
                    if not self.profile_write and not _profile_matches(current, shifted, final_frame=True):
                        raise RuntimeError("原 Profile 出现非预期变化，不覆盖")
                    self._apply_profile_layer(r.job, profile_backup, plan.profile)
            except _ERRORS as err:
                failed.append(f"Profile 未确认恢复：{str(err) or type(err).__name__}")
                if profile_backup:
                    self.keep.add(profile_backup)
                    failed.append(f"Profile 保留备份 {profile_backup}")
                # 初次建框回执丢失时没有可还原的旧框。即使图层回退成功，也要留下移前参照。
                if self.profile_write != "accepted" or current is None:
                    for layer, (backup, _) in backups.items():
                        if backup not in self.keep:
                            self.keep.add(backup)
                            failed.append(f"{layer} 保留备份 {backup}")
            state = "已复核恢复" if not failed else "请人工核查：" + "、".join(failed)
            raise RuntimeError(f"归零失败（{exc}），偏移 {dx:g}, {dy:g} mm，{state}") from exc
