"""在目标 Step 预检、逐阶段执行并复核原稿外形操作。"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
import math
import re

from xytd_cam.ui.contracts import OriginResult
from .origin_common import (
    fingerprint, live_editor, load_origin_context, require_active, temporary_name, validate_origin,
)
from .origin_contours import bounds, distinct, outer_profile, read_edges, segments

_STAGES = ("zero_point", "tidy_outline", "build_profile")
_ERRORS = (ValueError, RuntimeError, OSError, TypeError, KeyError, IndexError, OverflowError)
_FEATURE = re.compile(r"^(?:#\d+\s+)?#([A-Z]+)(?:\s|$)")


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _same(a, b):
    return set(distinct(e.shift(0, 0) for e in a)) == set(distinct(e.shift(0, 0) for e in b))


def _records(text, extras=False):
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        m = _FEATURE.match(line)
        if m and (not extras or m[1] not in ("L", "A", "S", "OB", "OS", "OC", "OE", "SE")):
            rows.append(line[m.start(1):])
    return tuple(rows)


def _digest(records, dx=0., dy=0.):
    """保留图元顺序、属性、极性与符号，只对坐标列施加偏移。"""
    lengths = {"L": 4, "A": 6, "P": 2, "T": 2, "B": 2, "OB": 2, "OS": 2, "OC": 4,
               "S": 0, "OE": 0, "SE": 0}
    normalized = []
    for row in records:
        kind = row.split(None, 1)[0]
        n = lengths.get(kind)
        if n is None:
            raise ValueError(f"未知图元 {kind}，无法安全确认归零结果")
        fields = row.split(None, n+1)
        if len(fields) < n + 1:
            raise ValueError("图元坐标不完整")
        for i in range(1, n+1):
            value = float(fields[i]) + (dx if i%2 else dy)
            if not math.isfinite(value):
                raise ValueError("图元坐标无效")
            fields[i] = round(value, 6) or 0.
        normalized.append(fields)
    return fingerprint(normalized)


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


class OriginGeometryService:
    def __init__(self, client, job=None, step=None, *, action="zero_point"):
        self.client, self.job, self.step, self.action = client, job, step, action
        self.notes = []
        self.keep = set()

    def load_context(self, step=None):
        return load_origin_context(self.client, self.job, self.step, step, self.action)

    def preview(self, request):
        return self._dispatch(request, "preview")

    def run(self, request):
        return self._dispatch(request, "run")

    def locate(self, request):
        return self._dispatch(request, "locate")

    def _dispatch(self, r, mode):
        self.notes.clear()
        done = list(r.completed)
        try:
            if r.action != self.action:
                raise ValueError("操作入口与请求不一致")
            try:
                ctx = validate_origin(self.client, r)
            except ValueError as exc:
                return OriginResult(False, str(exc), stale=mode != "preview")
            if not r.outline or r.outline not in [item.name for item in ctx.layers]:
                raise ValueError("请重新指定有效的外形层")
            self.base = f"{r.job}/{r.step}"
            active_job, active_step = live_editor(self.client)
            if active_job.casefold() != r.job.casefold():
                raise RuntimeError("活动料号已变化，请刷新")
            if active_step.casefold() != r.step.casefold():
                self.client.open_step(r.job, r.step)
            self._active()
            with self.client.metric_units(self.notes):
                plan = self._plan(r, ctx)
                result = plan.result
                if mode == "locate":
                    if r.token != result.token or not 0 <= r.index < len(result.points):
                        raise ValueError("异常位置已变化，请刷新预览")
                    x, y = result.points[r.index]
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
            if mode == "locate":
                self._display(r.outline)
                self.client.checked_com("zoom_area", x1=x-2, y1=y-2, x2=x+2, y2=y+2)
                result = replace(result, ok=True, message=result.issues[r.index])
            elif mode == "run" and done:
                if done[-1] in ("build_profile", "tidy_outline"):
                    self._display(r.outline)
                self.client.checked_com("zoom_home")
        except _ERRORS as exc:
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
        edges = read_edges(raw)
        selection = read_edges(selected)
        if _records(selected) and (not selection or _records(selected, True)):
            raise ValueError("选区包含非外形图元，请重新选择外形线、圆弧或面")
        if not set(distinct(selection)).issubset(set(distinct(edges))):
            raise ValueError("选区已变化，请重新选择外形")
        focus = selection or edges
        x, y, _, _ = bounds(focus)
        done = list(r.completed)
        if "zero_point" in done and (abs(x) > 1e-6 or abs(y) > 1e-6):
            raise RuntimeError("上次归零的基准选区已变化，请重新选择已归零的外框。需要重新归零时请先刷新。")
        if "tidy_outline" in done and not _is_tidy(raw, edges):
            done = done[:done.index("tidy_outline")]
        todo = chosen[len(done):]
        dx, dy = (round(-x, 6), round(-y, 6)) if "zero_point" in todo else (0., 0.)
        target, issues = (), ()
        inspect_tidy = "tidy_outline" in todo or (not todo and "tidy_outline" in done)
        if "build_profile" in todo or inspect_tidy:
            target, issues = outer_profile(focus if "build_profile" in todo else edges)
            if "build_profile" in todo and selection and target and len(target) != len(distinct(selection)):
                raise ValueError("请选择单一闭合外框")
            if "build_profile" in todo and not target and not issues:
                raise ValueError("无法确定有效外框")
        if "build_profile" in todo and selection and target:
            target, all_issues = outer_profile(edges, selection)
            issues = all_issues
        else:
            all_issues = issues
        if inspect_tidy:
            if selection:
                all_issues = tuple(i for i in all_issues if not i[0].startswith("多个独立"))
            issues = tuple(dict.fromkeys(issues + all_issues))
        profile = self._profile(r.job) if ("build_profile" in todo or dx or dy) else ()
        changed = bool(profile and target and "build_profile" in todo and not _same(profile, target))
        layers = tuple(row.name for row in ctx.layers)
        revisions = {r.outline: fingerprint(_records(raw))}
        if dx or dy:
            revisions.update((layer, fingerprint(_records(self._features(layer))))
                             for layer in layers if layer != r.outline)
        key = fingerprint(self.base, r.action, r.outline, chosen, done, ctx.layers, revisions,
                          _records(raw), _records(selected), repr(profile))
        display = target if target and "build_profile" in todo else focus
        ready = not issues or any(s != "build_profile" for s in todo)
        msg = "选中外形" if selection else "全部外形"
        if issues:
            msg += f" · {len(issues)} 处异常，请定位检查"
        elif changed:
            msg += " · 将更新已有 Profile"
        elif profile and target and "build_profile" in todo:
            msg += " · Profile 一致，无需更新"
        result = OriginResult(ready, msg, key, completed=tuple(done), dx=dx, dy=dy,
                              requires_confirmation=changed, issues=tuple(i[0] for i in issues),
                              points=tuple(i[1:] for i in issues), segments=tuple(segments(display)),
                              old_segments=tuple(segments(profile)))
        return _Plan(result, todo, edges, target, profile, revisions, layers)

    def _execute(self, r, plan, done):
        result = plan.result
        done[:] = result.completed
        dx, dy = result.dx, result.dy
        profile, edges = plan.profile, plan.edges
        messages = []
        for stage in plan.stages:
            if stage == "zero_point":
                if dx or dy:
                    self._move(r, plan)
                    edges = tuple(e.shift(dx, dy) for e in edges)
                    profile = tuple(e.shift(dx, dy) for e in profile)
                    messages.append("已归零")
                else:
                    messages.append("已在原点")
            elif stage == "tidy_outline":
                raw = self._features(r.outline)
                if not _same(read_edges(raw), edges):
                    raise RuntimeError("外形数据已变化，已暂停")
                if not _is_tidy(raw, edges):
                    self._tidy(r, raw, distinct(edges))
                messages.append("外形已整理")
            else:
                if result.issues:
                    break
                target = tuple(e.shift(dx, dy) for e in plan.target)
                if not _same(profile, target):
                    self._replace_profile(r.job, profile, target)
                    messages.append("Profile 已建立")
                else:
                    messages.append("Profile 一致，已跳过")
            done.append(stage)
        if result.issues:
            messages.append("存在异常，请修复后重新检查")
            latest = self._plan(replace(r, completed=tuple(done)), validate_origin(self.client, r))
            result = latest.result
            return replace(result, ok=False, message="，".join(messages))
        return replace(result, ok=True, message="，".join(messages) or "所有步骤已完成",
                       completed=tuple(done), requires_confirmation=False)

    def _features(self, layer, selected=False):
        option = " -o select" if selected else ""
        return self.client.do_info_text(f"-t layer -e {self.base}/{layer} -d FEATURES{option}", units="mm")

    @contextmanager
    def _temporary(self, job, kind, create=True):
        self._active()
        layer = temporary_name(self.client, job, kind)
        if create:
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
        with self._temporary(job, "pr", False) as layer:
            self.client.checked_com("profile_to_rout", layer=layer, width=1)
            profile = read_edges(self._features(layer))
            if not profile:
                raise RuntimeError("无法读取现有 Profile，已中止")
            return profile

    def _draw(self, layer, edges):
        self._active()
        with self.client.isolated_layer_scope(layer, work_layer=layer, errors=self.notes):
            for e in edges:
                params = dict(xs=_number(e.a[0]), ys=_number(e.a[1]), xe=_number(e.b[0]),
                              ye=_number(e.b[1]), polarity="negative" if e.negative else "positive",
                              symbol="r1", attributes="no")
                if e.center:
                    self.client.checked_com("add_arc", xc=_number(e.center[0]), yc=_number(e.center[1]),
                                            clockwise="yes" if e.cw else "no", **params)
                else:
                    self.client.checked_com("add_line", **params)

    def _set_profile(self, job, edges):
        with self._temporary(job, "pf") as layer:
            self._draw(layer, edges)
            if not _same(read_edges(self._features(layer)), edges):
                raise RuntimeError("临时轮廓校验失败")
            with self.client.isolated_layer_scope(layer, work_layer=layer, errors=self.notes):
                self.client.checked_com("sel_reverse")
                if int(self.client.checked_com("get_select_count")) != len(edges):
                    raise RuntimeError("Profile 选中数量不一致")
                self._active()
                self.client.checked_com("sel_create_profile")
            if not _same(self._profile(job), edges):
                raise RuntimeError("Profile 写后复核不一致")

    def _replace_profile(self, job, old, new):
        if old:
            with self._temporary(job, "bk", False) as backup:
                self.client.checked_com("profile_to_rout", layer=backup, width=1)
                if not _same(read_edges(self._features(backup)), old):
                    raise RuntimeError("Profile 备份核对失败，未改写")
                self._replace_with_backup(job, old, new, backup)
        else:
            self._replace_with_backup(job, old, new, "")

    def _replace_with_backup(self, job, old, new, backup):
        try:
            self._set_profile(job, new)
        except _ERRORS as exc:
            try:
                if not _same(self._profile(job), old):
                    if not old:
                        raise RuntimeError("新建前无 Profile，请人工检查新建结果")
                    self._set_profile(job, old)
            except _ERRORS as failure:
                recovery = ""
                if backup:
                    self.keep.add(backup)
                    recovery = f"，已保留备份层 {backup}"
                raise RuntimeError(f"{exc}，Profile 未确认恢复：{failure}{recovery}") from failure
            raise RuntimeError(f"{exc}，已确认原 Profile 未改变或已恢复") from exc

    def _move(self, r, plan):
        dx, dy = plan.result.dx, plan.result.dy
        with ExitStack() as stack:
            backups = {}
            for layer in plan.layers:
                args = f"-t layer -e {self.base}/{layer} -d FEAT_HIST"
                count = int(self.client.do_info(args, units="mm")["gFEAT_HISTtotal"])
                records = _records(self._features(layer))
                if fingerprint(records) != plan.revisions[layer]:
                    raise RuntimeError(f"{layer} 图元已变化，请重新预览")
                actual = sum(row.split()[0] in ("L", "A", "P", "T", "B", "S") for row in records)
                if count != actual or (not count and records):
                    raise ValueError(f"{layer} 图元计数不一致，未执行归零")
                if not count:
                    continue
                before, moved = _digest(records), _digest(records, dx, dy)
                backup = stack.enter_context(self._temporary(r.job, "bk"))
                self._copy(layer, backup)
                if _digest(_records(self._features(backup))) != before or self.notes:
                    raise RuntimeError(f"{layer} 备份核实失败，未执行归零")
                backups[layer] = (backup, before, moved)
            if r.outline not in backups:
                raise ValueError("外形层已清空")
            profile_backup = ""
            if plan.profile:
                profile_backup = stack.enter_context(self._temporary(r.job, "bk", False))
                self.client.checked_com("profile_to_rout", layer=profile_backup, width=1)
                if not _same(read_edges(self._features(profile_backup)), plan.profile):
                    raise RuntimeError("Profile 备份不一致，未执行归零")
            self._move_verified(r, plan, backups, dx, dy, profile_backup)

    def _move_verified(self, r, plan, backups, dx, dy, profile_backup):
        attempted = []
        try:
            for layer, (_, before, moved) in backups.items():
                if _digest(_records(self._features(layer))) != before:
                    raise RuntimeError(f"{layer} 图元已变化")
                self._active()
                with self.client.isolated_layer_scope(layer, work_layer=layer, errors=self.notes):
                    self._active()
                    attempted.append(layer)
                    self.client.checked_com("sel_move", dx=_number(dx), dy=_number(dy))
                if _digest(_records(self._features(layer))) != moved or self.notes:
                    raise RuntimeError(f"{layer} 平移后图元复核失败")
            if plan.profile:
                current = self._profile(r.job)
                expected = tuple(e.shift(dx, dy) for e in plan.profile)
                if not _same(current, expected):
                    if not _same(current, plan.profile):
                        raise RuntimeError("Profile 出现非预期变化")
                    self._set_profile(r.job, expected)
        except _ERRORS as exc:
            failed = []
            for layer in reversed(attempted):
                backup, before, _ = backups[layer]
                try:
                    self._active()
                    if _digest(_records(self._features(layer))) != before:
                        if _digest(_records(self._features(backup))) != before:
                            raise RuntimeError("备份校验失败")
                        self._overwrite(backup, layer)
                        if _digest(_records(self._features(layer))) != before:
                            raise RuntimeError("恢复复核失败")
                except _ERRORS:
                    self.keep.add(backup)
                    failed.append(f"{layer} 保留备份 {backup}")
            if plan.profile:
                try:
                    if not _same(self._profile(r.job), plan.profile):
                        self._set_profile(r.job, plan.profile)
                except _ERRORS:
                    self.keep.add(profile_backup)
                    failed.append(f"Profile 保留备份 {profile_backup}")
            state = "已复核恢复" if not failed else "请人工核查：" + "、".join(failed)
            raise RuntimeError(f"归零失败（{exc}），偏移 {dx:g}, {dy:g} mm，{state}") from exc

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

    def _overwrite(self, source, target):
        self._active()
        with self.client.isolated_layer_scope(target, work_layer=target, errors=self.notes):
            self._active()
            self.client.checked_com("sel_delete")
        if _records(self._features(target)):
            raise RuntimeError("目标层未清空")
        self._copy(source, target)
        if _records(self._features(source)) != _records(self._features(target)):
            raise RuntimeError("图元写回复核不一致")

    def _tidy(self, r, raw, edges):
        layer = r.outline
        extras = _records(raw, True)
        if any(e.negative for e in edges) or any(row.partition(";")[2].strip() for row in _records(raw)):
            raise ValueError("外形含负片或附加属性，自动重绘可能丢失信息，请人工检查")
        with self._temporary(r.job, "ol") as temp, self._temporary(r.job, "bk") as backup:
            self._copy(layer, backup)
            if _records(raw) != _records(self._features(backup)):
                raise RuntimeError("外形备份校验失败，未改写")
            if extras:
                self._copy(layer, temp, True)
            self._draw(temp, edges)
            candidate = self._features(temp)
            check = read_edges(candidate)
            if (not _same(check, edges) or not _is_tidy(candidate, check)
                    or _records(candidate, True) != extras or self.notes):
                raise RuntimeError("临时外形校验失败，未改写")
            if _records(raw) != _records(self._features(layer)):
                raise ValueError("外形层已变化，请刷新")
            try:
                self._overwrite(temp, layer)
            except _ERRORS as exc:
                try:
                    if _records(raw) != _records(self._features(layer)):
                        self._overwrite(backup, layer)
                except _ERRORS as failure:
                    self.keep.add(backup)
                    raise RuntimeError(f"恢复失败，已保留备份 {backup}：{failure}") from exc
                raise RuntimeError(f"外形整理失败，已复核原始数据：{exc}") from exc
