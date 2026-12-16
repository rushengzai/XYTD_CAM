"""原稿处理中的选盘、线路焊盘转换、矩阵清理与单片复制。"""
from __future__ import annotations

import math
import re
from dataclasses import replace

from xytd_cam.core.genesis_client import StepService
from xytd_cam.core.step_naming import ROLE_EDIT, resolve_step_by_role
from xytd_cam.modules.origin_common import (
    copper_layers, fingerprint, load_origin_context, plus_layers, require_active, temporary_name, validate_origin,
)
from xytd_cam.ui.contracts import OriginRequest, OriginResult

_CHECKLIST = "valor_cleanup_ref_subst"
_ERRORS = (RuntimeError, ValueError, OSError)
_FEATURE = re.compile(r"^(?:#\d+\s+)?#?(?:L|A|P|S|T|B|OB|OS|OC|OE|SE)\b")


def _records(text):
    return tuple(s for s in map(str.strip, text.splitlines()) if _FEATURE.match(s))


def _positions(records):
    points = []
    for record in records:
        fields = re.sub(r"^#\d+\s+", "", record).lstrip("#").split()
        if len(fields) < 3 or fields[0] not in ("P", "L", "A", "OB"):
            continue
        x, y = map(float, fields[1:3])
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("差异图层坐标无效。")
        points.append((x, y))
    return tuple(points)


def _check_token(request, token):
    if not request.token or request.token != token:
        raise ValueError("数据已变化，请刷新并重新确认。")


class OriginOperationsService(StepService):
    def __init__(self, client, job=None, step=None, *, action="construct_pads"):
        super().__init__(client, job, step)
        self.action = action

    def load_context(self, step=None):
        return load_origin_context(self._client, self._job, self._step, step, self.action)

    def preview(self, request: OriginRequest):
        return self._dispatch(request, "preview")

    def run(self, request: OriginRequest):
        return self._dispatch(request, "run")

    def locate(self, request: OriginRequest):
        return self._dispatch(request, "locate")

    def _dispatch(self, request, mode):
        notes = []
        try:
            if request.action != self.action or (mode == "locate" and self.action != "construct_pads"):
                raise ValueError("操作与当前功能不一致。")
            context = validate_origin(self._client, request)
            if any(not name or re.search(r"[\s,;/\\=]", name) for name in
                   (context.job, context.step, *request.layers)):
                raise ValueError("料号、Step 或图层名称无效。")
            if len(set(request.layers)) != len(request.layers):
                raise ValueError("请勿重复选择同一图层。")
            if self.action == "select_pad" and mode == "run":
                result = self._select(context, request, notes)
            elif self.action == "copy_edit":
                result = self._copy_step(context, request, mode)
            elif self.action == "delete_plus_layers":
                result = self._delete(context, request, mode)
            elif self.action == "construct_pads":
                result = self._convert(context, request, mode, notes)
            else:
                raise ValueError("不支持该操作。")
        except _ERRORS as exc:
            result = OriginResult(False, str(exc), stale=isinstance(exc, ValueError))
        if notes:
            return replace(result, ok=False, message="\n".join([result.message, *notes]))
        return result

    def _select(self, context, request, notes):
        client = self._client
        def com(command, **params):
            require_active(client, context.job, context.step)
            return client.checked_com(command, **params)

        work = com("get_work_layer").strip()
        if not work or work != context.work_layer or work not in {l.name for l in context.layers}:
            raise ValueError("请先指定有效的当前工作层。")
        if request.layers and request.layers != (work,):
            raise ValueError("当前工作层已切换，请重试。")
        affected = tuple(dict.fromkeys(com("get_affect_layer").split()))
        try:
            com("affected_layer", affected="no", mode="all")
            com("affected_layer", affected="yes", mode="single", name=work)
            if com("get_work_layer").strip() != work:
                raise ValueError("工作层已变化，未选择。")
            com("sel_clear_feat")
            com("filter_reset", filter_name="popup")
            try:
                com("filter_set", feat_types="pad", filter_name="popup", update_popup="no")
                com("filter_area_strt")
                com("filter_area_end", filter_name="popup", layer="", operation="select",
                    inside_area="no", intersect_area="no", area_type="none")
            finally:
                com("filter_reset", filter_name="popup")
            count = int(com("get_select_count").strip())
        finally:
            com("affected_layer", affected="no", mode="all")
            for name in affected:
                com("affected_layer", affected="yes", mode="single", name=name)
        return OriginResult(True, f"{work} 已选中 {count} 个 PAD。", count=count)

    def _features(self, job, step, layer):
        text = self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="mm")
        return _records(text)

    def _step_data(self, job, step, layers):
        content = tuple(fingerprint(self._features(job, step, layer.name)) for layer in layers)
        query = f"-t step -e {job}/{step} -d "
        length = self._client.do_info(query + "PROF_LENGTH", units="mm").get("gPROF_LENGTH")
        length = float(length or "nan")
        if not math.isfinite(length) or length < 0:
            raise RuntimeError(f"{step} 的 Profile 长度无效。")
        bounds = ()
        if length:
            info = self._client.do_info(query + "PROF_LIMITS", units="mm")
            bounds = tuple(float(info.get("gPROF_LIMITS" + k) or "nan") for k in ("xmin", "ymin", "xmax", "ymax"))
            if not all(map(math.isfinite, bounds)):
                raise RuntimeError(f"{step} 的 Profile 边界无效。")
        return content, length, bounds

    def _profile_digest(self, job, step):
        client = self._client
        name = temporary_name(client, job, "pr")
        require_active(client, job, step)
        try:
            client.checked_com("profile_to_rout", layer=name, width=1)
            records = self._features(job, step, name)
            if not records:
                raise RuntimeError(f"无法读取 {step} 的 Profile 轮廓。")
            return fingerprint(records)
        finally:
            if name in {l.name for l in client.list_layers(job)}:
                try:
                    require_active(client, job, step)
                    errors = client.delete_layers_quietly((name,))
                    if errors:
                        raise RuntimeError("、".join(errors))
                except _ERRORS as exc:
                    raise RuntimeError(f"临时层 {name} 清理未确认：{exc}") from exc

    def _copy_step(self, context, request, mode):
        client = self._client
        job, step, target = context.job, context.step, context.target
        if not target or request.target != target or re.search(r"[\s,;/\\=]", target):
            raise ValueError("单片名称已变化或无效，请刷新。")
        if context.target_exists or resolve_step_by_role(context.steps, ROLE_EDIT):
            raise ValueError(f"已有单片 Step（{target}），禁止覆盖。")
        content = self._step_data(job, step, context.layers)
        client.open_step(job, step)
        profile = self._profile_digest(job, step) if content[1] else ""
        token = fingerprint(job, step, target, context.steps, context.layers, content, profile)
        if mode == "preview":
            return OriginResult(True, f"{step} → {target}", token=token)
        _check_token(request, token)
        latest = validate_origin(client, request)
        if (latest.steps != context.steps or latest.layers != context.layers or latest.target != target
                or latest.target_exists or client.exists("step", f"{job}/{target}")):
            raise ValueError("单片 Step 已存在或目标发生变化，未复制。")
        require_active(client, job, step)
        try:
            client.checked_com("copy_entity", source_name=step, dest_database="", dest_job=job,
                               dest_name=target, source_job=job, type="step")
            if not client.exists("step", f"{job}/{target}"):
                raise RuntimeError(f"复制后未检测到 {target}。")
            if (tuple(client.list_layers(job)) != context.layers or
                    any(self._step_data(job, name, context.layers) != content for name in (step, target))):
                raise RuntimeError("源或目标图元、Profile 长度或边界与预览不符，未打开目标。")
            require_active(client, job, step)
            if profile and self._profile_digest(job, step) != profile:
                raise RuntimeError("源轮廓已变化，未打开目标。")
            require_active(client, job, step)
            client.open_step(job, target)
            try:
                require_active(client, job, target)
                if profile and self._profile_digest(job, target) != profile:
                    raise RuntimeError("目标 Profile 轮廓与原稿不一致。")
            except _ERRORS as err:
                require_active(client, job, target)
                client.open_step(job, step)
                raise RuntimeError(f"{err} 已返回源 Step，保留目标供核查。") from err
        except _ERRORS as exc:
            try:
                status = "已存在" if client.exists("step", f"{job}/{target}") else "未检出"
            except _ERRORS:
                status = "状态未知"
            raise RuntimeError(f"复制或打开失败，{target} {status}，请核查。{exc}") from exc
        return OriginResult(True, f"{step} 已复制为 {target}，已打开单片。")

    def _delete(self, context, request, mode):
        client = self._client
        layers = request.layers
        if not layers or not set(layers).issubset(plus_layers(context.layers)):
            raise ValueError("请选择以恰好三个加号结尾的图层。")
        # 矩阵删层影响所有 Step，任一 Step 的内容变化都使确认失效。
        def version(name):
            return tuple(fingerprint(self._features(context.job, step, name)) for step in context.steps)
        versions = {name: version(name) for name in layers}
        token = fingerprint(context.job, context.step, context.steps, context.layers, layers, versions)
        if mode == "preview" or not request.confirmed:
            return OriginResult(True, "将从整个料号删除 " + "、".join(layers), token=token,
                                requires_confirmation=True, count=len(layers))
        _check_token(request, token)
        latest = validate_origin(client, request)
        if latest.layers != context.layers or latest.steps != context.steps:
            raise ValueError("图层矩阵已变化，请重新确认。")
        deleted = []
        for layer in layers:
            try:
                expected = tuple(l for l in context.layers if l.name not in deleted)
                if (client.list_layers(context.job) != expected or client.list_steps(context.job) != context.steps
                        or version(layer) != versions[layer]):
                    raise ValueError("矩阵、Step 或图形已变化，请刷新。")
                require_active(client, context.job, context.step)
                client.checked_com("delete_layer", layer=layer)
                if layer in {item.name for item in client.list_layers(context.job)}:
                    raise RuntimeError("删除后仍存在。")
            except _ERRORS as exc:
                done = "、".join(deleted) or "无"
                return OriginResult(False, f"{layer} 删除未确认，已核实删除：{done}。{exc}", count=len(deleted))
            deleted.append(layer)
        return OriginResult(True, "已删除 " + "、".join(deleted), count=len(deleted))

    def _convert(self, context, request, mode, notes):
        if not request.layers or not set(request.layers).issubset(l.name for l in copper_layers(context.layers)):
            raise ValueError("请选择有效线路层。")
        client = self._client
        client.open_step(context.job, context.step)
        with client.metric_units(notes):
            batch = _PadBatch(client, context, notes)
            try:
                with client.preserve_editor_state(notes, guard=batch.check_active):
                    result = batch.process(request, mode)
            finally:
                batch.cleanup()
            if mode == "locate" and result.ok:
                require_active(client, context.job, context.step)
                x, y = result.points[request.index]
                layer = batch.markers[request.index][0]
                client.checked_com("display_layer", name=layer, display="yes", number=1)
                client.checked_com("work_layer", name=layer)
                client.checked_com("zoom_area", x1=x - .5, y1=y - .5, x2=x + .5, y2=y + .5)
        return result


class _PadBatch:
    """每轮重新试转，预览和定位结束即清理。只改写原层内图元，矩阵行保持不动。"""

    def __init__(self, client, context, notes):
        self.client = client
        self.context = context
        self.notes = notes
        self.temporary = []
        self.markers = []
        self.staged = {}
        self.backup = {}
        self.original = {}

    def _new(self, kind):
        self.check_active()
        name = temporary_name(self.client, self.context.job, kind)
        self.temporary.append(name)
        return name

    def check_active(self):
        require_active(self.client, self.context.job, self.context.step)

    def cleanup(self):
        if self.temporary:
            try:
                current = {l.name for l in self.client.list_layers(self.context.job)}
                for layer in self.temporary:
                    self.check_active()
                    self.notes.extend(self.client.delete_layers_quietly((layer,), known_existing=current))
                remaining = set(self.temporary).intersection(l.name for l in self.client.list_layers(self.context.job))
                if remaining:
                    self.notes.append("未清理的临时层：" + "、".join(sorted(remaining)))
            except _ERRORS as exc:
                self.notes.append(f"临时层清理未确认：{'、'.join(self.temporary)}。{exc}")

    def _read(self, layer):
        path = f"{self.context.job}/{self.context.step}/{layer}"
        return _records(self.client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm"))

    def _copy(self, source, target):
        self.check_active()
        with self.client.isolated_layer_scope(source, work_layer=source, restore_state=False, errors=self.notes):
            self._write("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        if self._read(target) != self._read(source):
            raise RuntimeError(f"{source} → {target} 图元复核不一致。")

    def _write(self, command, **params):
        # 隔离作用域退出会恢复 VON，需在每次写入前单独捕获非零状态。
        self.check_active()
        self.client.vof()
        try:
            self.client.checked_com(command, **params)
        finally:
            try:
                self.client.von()
            except _ERRORS as exc:
                self.notes.append(f"恢复 VON 失败：{exc}")

    def _replace(self, source, target):
        self.check_active()
        if not self._read(source):
            raise RuntimeError(f"{source} 无有效图元，禁止写回。")
        if self._read(target):
            with self.client.isolated_layer_scope(target, work_layer=target, restore_state=False, errors=self.notes):
                self._write("sel_delete")
        self._copy(source, target)

    def _construct(self, layer):
        self.check_active()
        params = (f"((pp_layer={layer})(pp_in_selected=All)(pp_tol=25.4)"
                  "(pp_rot_mode=ALL)(pp_connected=Yes)(pp_work=Features))")
        com = self.client.checked_com
        with self.client.isolated_layer_scope(layer, work_layer=layer, restore_state=False, errors=self.notes):
            com("chklist_single", action=_CHECKLIST, show="no")
            try:
                com("chklist_cupd", chklist=_CHECKLIST, nact="1", params=params, mode="regular")
                self.check_active()
                com("chklist_run", chklist=_CHECKLIST, nact="1", area="global")
            finally:
                com("chklist_close", chklist=_CHECKLIST, mode="hide")

    def _compare(self, name, stage):
        diff = self._new("df")
        self.check_active()
        answer = self.client.checked_com(
            "compare_layers", layer1=name, job2=self.context.job, step2=self.context.step, layer2=stage,
            layer2_ext="", tol=0, area="global", consider_sr="yes", ignore_attr="",
            map_layer=diff, map_layer_res=200,
        ).strip()
        if not answer.isdecimal():
            raise RuntimeError(f"{name} 未取得有效铜面差异数量，禁止写回。")
        count = int(answer)
        exists = any(layer.name == diff for layer in self.client.list_layers(self.context.job))
        points = _positions(self._read(diff)) if exists else ()
        if count != len(points):
            raise RuntimeError(f"{name} 铜面差异结果与定位图层不符，禁止写回。")
        self.markers.extend((name, point) for point in points)
        return count

    def process(self, request, mode):
        total = 0
        changes = []
        for layer in request.layers:
            records = self._read(layer)
            if not records:
                raise RuntimeError(f"{layer} 没有可转换图元，请取消勾选该层。")
            self.original[layer] = fingerprint(records)
            stage = self._new("pd")
            self._copy(layer, stage)
            self._construct(stage)
            output = self._read(stage)
            if not output:
                raise RuntimeError(f"{layer} 试转后未读到图元，禁止写回。")
            if output != records:
                self.staged[layer] = stage
                changes.append((layer, fingerprint(output)))
                total += self._compare(layer, stage)
        token = fingerprint(request.job, request.step, request.layers, self.context.layers,
                            self.original, changes, self.markers, total)
        if mode != "preview":
            _check_token(request, token)
        issues = tuple(f"{layer} ({x:.4f}, {y:.4f}) mm" for layer, (x, y) in self.markers)
        message = f"试转 {len(self.staged)} 层，铜面差异 {total} 处。" if changes else "未检出需要转换的焊盘。"
        result = OriginResult(True, message, token=token, requires_confirmation=bool(total),
                              issues=issues, points=tuple(p for _, p in self.markers), count=total)
        if mode == "locate":
            if not 0 <= request.index < len(issues):
                raise ValueError("差异位置无效。")
            return replace(result, message=issues[request.index])
        if mode == "preview" or (total and not request.confirmed) or not changes:
            return result
        self._commit(request, dict(changes))
        return OriginResult(True, f"已转换并复核 {len(changes)} 层，铜面差异 {total} 处。", count=len(changes))

    def _commit(self, request, expected):
        for layer in self.staged:
            self.backup[layer] = self._new("bk")
            self._copy(layer, self.backup[layer])
        current = validate_origin(self.client, request)
        if self.notes or tuple(l for l in current.layers if l.name not in self.temporary) != self.context.layers:
            raise ValueError("试转时环境变化，请刷新后重试。")
        if any(fingerprint(self._read(name)) != digest for name, digest in self.original.items()) or any(
            fingerprint(self._read(self.staged[name])) != digest or
            fingerprint(self._read(self.backup[name])) != self.original[name]
            for name, digest in expected.items()
        ):
            raise ValueError("原图形、试转或备份图形已变化，未写回。")
        touched = []
        try:
            for layer, stage in self.staged.items():
                touched.append(layer)
                self._replace(stage, layer)
                if self.notes or fingerprint(self._read(layer)) != expected[layer]:
                    raise RuntimeError("写回图形与预览不一致或编辑器状态异常。")
        except _ERRORS as exc:
            failed = []
            for name in reversed(touched):
                backup = self.backup[name]
                try:
                    self._replace(backup, name)
                    if fingerprint(self._read(name)) != self.original[name]:
                        raise RuntimeError("恢复后图元不一致。")
                except _ERRORS as err:
                    self.temporary.remove(backup)
                    failed.append(f"{name} 恢复失败，保留 {backup}：{err}")
            status = "、".join(failed) if failed else "已恢复并复核原始图元。"
            raise RuntimeError(f"写回失败：{exc}。{status}") from exc
