"""原稿处理中的选盘、线路焊盘转换、矩阵清理与单片复制。"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import replace

from xytd_cam.core.genesis_client import StepService
from xytd_cam.core.step_naming import ROLE_EDIT, resolve_step_by_role
from xytd_cam.modules.origin_common import (
    copper_layers, fingerprint, load_origin_context, plus_layers, require_active, validate_origin,
)
from xytd_cam.ui.contracts import OriginRequest, OriginResult
from .origin_pad_analysis import analyze_pads
from .origin_translation import _profile_matches, _TOL, layer_snapshot as _layer_snapshot
from .origin_profile_temp import profile_route

from .origin_pad_batch import (
    _check_token, _CHECKLIST, _ERRORS, _FEATURE, logger, _PadBatch, _positions, _records,
)


class _CopyMismatch(RuntimeError):
    """目标已创建，回读结果与原稿快照不一致。"""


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
            with self._client.command_scope(notes):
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
            if client.communication_failed:
                raise RuntimeError("通信中断，请核对 PAD 选区。")
            require_active(client, context.job, context.step)
            return client.checked_com(command, **params)

        def restore(label, command, **params):
            # 保留主操作的错误。单层恢复失败不应阻止其余层恢复，断管后不再发命令。
            if client.communication_failed:
                return None
            try:
                return com(command, **params)
            except _ERRORS as exc:
                notes.append(f"{label}失败：{exc}")
                return None

        work = com("get_work_layer").strip()
        if not work or work != context.work_layer or work not in {l.name for l in context.layers}:
            raise ValueError("请先指定有效的当前工作层。")
        if request.layers and request.layers != (work,):
            raise ValueError("当前工作层已切换，请重试。")
        affected = tuple(dict.fromkeys(com("get_affect_layer").split()))
        if not set(affected).issubset(layer.name for layer in context.layers):
            raise ValueError("原影响层与矩阵不匹配，未选择。")
        try:
            com("affected_layer", affected="no", mode="all")
            com("affected_layer", affected="yes", mode="single", name=work)
            if com("get_work_layer").strip() != work or com("get_affect_layer").split() != [work]:
                raise ValueError("工作层或影响层已变化，未选择。")
            com("sel_clear_feat")
            com("filter_reset", filter_name="popup")
            try:
                com("filter_set", feat_types="pad", filter_name="popup", update_popup="no")
                com("filter_area_strt")
                com("filter_area_end", filter_name="popup", layer="", operation="select",
                    inside_area="no", intersect_area="no", area_type="none")
            finally:
                restore("复位 PAD 过滤器", "filter_reset", filter_name="popup")
            count = int(com("get_select_count").strip())
            if count < 0:
                raise RuntimeError("选中 PAD 数量无效，请核对选区。")
        finally:
            restore("清空临时影响层", "affected_layer", affected="no", mode="all")
            for name in affected:
                restore(f"恢复影响层 {name}", "affected_layer", affected="yes", mode="single", name=name)
            actual = restore("复核原影响层", "get_affect_layer")
            if client.communication_failed:
                notes.append("通信中断，原影响层未恢复确认，请核对现场。")
            elif actual is not None and set(actual.split()) != set(affected):
                notes.append(f"影响层恢复不符，预期 {'、'.join(affected) or '无'}，实际 {actual.strip() or '无'}。")
        return OriginResult(True, f"{work} 已选中 {count} 个 PAD。", count=count)

    def _deletion_version(self, job, step, layer):
        path = f"{job}/{step}/{layer}"
        text = self._client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")
        snapshot = _layer_snapshot(text, path)
        count = self._client.do_info(f"-t layer -e {path} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if not str(count).isdecimal() or int(count) != snapshot.count:
            raise RuntimeError(f"{path} 图元数量无法确认，已停止删除。")
        return snapshot.digest()

    def _step_data(self, job, step, layers):
        content = []
        for layer in layers:
            path = f"{job}/{step}/{layer.name}"
            text = self._client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")
            content.append(_layer_snapshot(text, path))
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

    def _profile_geometry(self, job, step):
        with profile_route(self._client, job, step) as (_, edges):
            return edges

    def _check_profile(self, job, step, expected, message):
        actual = self._profile_geometry(job, step)
        if not _profile_matches(actual, expected, f"{job}/{step} Profile"):
            before, after = Counter(expected), Counter(actual)
            logger.error("Profile 校验失败 %s/%s 预期=%d 实际=%d 首个缺失=%r 首个新增=%r",
                         job, step, len(expected), len(actual),
                         next(iter(before - after), None), next(iter(after - before), None))
            raise _CopyMismatch(message)

    def _place_copy_after_source(self, job, source, target, original):
        client = self._client

        def columns():
            info = client.do_info(f"-t matrix -e {job}/matrix -d COL -p step_name", units="mm")
            names = info.get("gCOLstep_name")
            if not isinstance(names, list):
                raise RuntimeError("无法读取矩阵 Step 列。")
            return [name.strip().casefold() for name in names]

        order = columns()
        source, target = source.casefold(), target.casefold()
        if (order.count(source) != 1 or order.count(target) != 1
                or sorted(n for n in order if n and n != target) != sorted(n.casefold() for n in original)):
            raise RuntimeError("无法唯一定位源和目标 Step 的矩阵列。")
        old = order.index(target)
        order.pop(old)
        new = order.index(source) + 1
        if old == new:
            return
        order.insert(new, target)
        require_active(client, job, source)
        client.checked_com("matrix_move_col", job=job, matrix="matrix", col=old + 1, ins_col=new + 1)
        if columns() != order:
            raise RuntimeError("矩阵列顺序与预期不符，请核查单片位置。")

    def _verify_copy_data(self, context, content):
        job = context.job
        for name in (context.step, context.target):
            features, length, limits = self._step_data(job, name, context.layers)
            if bool(length) != bool(content[1]) or abs(length - content[1]) > _TOL + 1e-12:
                raise _CopyMismatch(f"{name} Profile 周长变化，预期 {content[1]} mm，实际 {length} mm。")
            for axis, expected, actual in zip(("Xmin", "Ymin", "Xmax", "Ymax"), content[2], limits):
                if abs(actual - expected) > _TOL + 1e-12:
                    raise _CopyMismatch(f"{name} Profile 边界 {axis} 变化，预期 {expected} mm，实际 {actual} mm。")
            for layer, original, copied in zip(context.layers, content[0], features):
                reason = original.difference(copied, for_copy=True)
                if reason:
                    raise _CopyMismatch(f"{name}/{layer.name} {reason}。")

    def _copy_step(self, context, request, mode):
        client = self._client
        job, step, target = context.job, context.step, context.target
        if not target or request.target != target or re.search(r"[\s,;/\\=]", target):
            raise ValueError("单片名称已变化或无效，请刷新。")
        if context.target_exists or resolve_step_by_role(context.steps, ROLE_EDIT):
            raise ValueError(f"已有单片 Step（{target}），禁止覆盖。")
        content = self._step_data(job, step, context.layers)
        client.open_step(job, step)
        profile = self._profile_geometry(job, step) if content[1] else ()
        token = fingerprint(job, step, target, context.steps, context.layers,
                            [item.digest() for item in content[0]], content[1:],
                            sorted(repr(e.normalized()) for e in profile))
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
        except _ERRORS as exc:
            try:
                status = "已存在" if client.exists("step", f"{job}/{target}") else "未检出"
            except _ERRORS:
                status = "状态未知"
            raise RuntimeError(f"单片创建未确认，{target} {status}，请核查。{exc}") from exc

        stage = "矩阵检查未完成"
        opened = False
        try:
            require_active(client, job, step)
            if tuple(client.list_layers(job, fresh=True)) != context.layers:
                raise RuntimeError("矩阵图层已变化，未打开目标。")
            self._place_copy_after_source(job, step, target, context.steps)
            require_active(client, job, step)
            if tuple(client.list_layers(job, fresh=True)) != context.layers:
                raise RuntimeError("矩阵图层已变化，未打开目标。")
            stage = "数据校验未完成"
            self._verify_copy_data(context, content)
            require_active(client, job, step)
            if profile:
                self._check_profile(job, step, profile, f"{step} 原稿 Profile 轮廓已变化。")
            require_active(client, job, step)
            stage = "打开单片未确认"
            client.open_step(job, target)
            opened = True
            try:
                require_active(client, job, target)
                stage = "目标 Profile 校验未完成"
                if profile:
                    self._check_profile(job, target, profile, "目标 Profile 轮廓与原稿不一致。")
            except _ERRORS as err:
                require_active(client, job, target)
                stage = "返回源 Step 未确认"
                client.open_step(job, step)
                require_active(client, job, step)
                if isinstance(err, _CopyMismatch):
                    raise
                stage = "目标校验未完成"
                raise RuntimeError(f"{err} 已返回源 Step，保留目标供核查。") from err
        except _CopyMismatch as exc:
            logger.error("%s/%s 单片校验差异：%s", job, target, exc)
            state = "已返回源 Step" if opened else "未自动打开"
            return OriginResult(False, f"单片 {target} 已创建，数据校验存在差异，{state}。\n{exc}",
                                issues=(str(exc),))
        except _ERRORS as exc:
            raise RuntimeError(f"单片 {target} 已创建，{stage}，请核查。{exc}") from exc
        return OriginResult(True, f"{step} 已复制为 {target}，已打开单片。")

    def _delete(self, context, request, mode):
        client = self._client
        layers = request.layers
        if not layers or not set(layers).issubset(plus_layers(context.layers)):
            raise ValueError("请选择以恰好三个加号结尾的图层。")
        # 矩阵删层影响所有 Step，任一 Step 的内容变化都使确认失效。
        def version(name):
            return tuple(self._deletion_version(context.job, step, name) for step in context.steps)
        versions = {name: version(name) for name in layers}
        token = fingerprint(context.job, context.step, context.steps, context.layers, layers, versions)
        if mode == "preview" or not request.confirmed:
            return OriginResult(True, "将从整个料号删除 " + "、".join(layers), token=token,
                                requires_confirmation=True, count=len(layers))
        _check_token(request, token)
        # 首轮图元回读期间可能发生外部修改，不能复用执行入口的只读缓存。
        client.invalidate_cache()
        latest = validate_origin(client, request)
        if latest.layers != context.layers or latest.steps != context.steps:
            raise ValueError("图层矩阵已变化，请重新确认。")
        deleted = []
        for layer in layers:
            try:
                if version(layer) != versions[layer]:
                    raise ValueError("矩阵、Step 或图形已变化，请刷新。")
                # 逐 Step 的统计回执期间仍可能发生等量改图。末轮只读 FEATURES，
                # 不再插入新的统计查询。回读和删除非原子操作，操作期间仍须独占编辑器。
                expected = tuple(l for l in context.layers if l.name not in deleted)
                client.invalidate_cache()
                for step, digest in zip(context.steps, versions[layer]):
                    path = f"{context.job}/{step}/{layer}"
                    text = client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")
                    if _layer_snapshot(text, path).digest() != digest:
                        raise ValueError(f"{step}/{layer} 图形已变化，请刷新。")
                current = client.list_layers(context.job, check_optional_metadata=True, fresh=True)
                if current != expected or client.list_steps(context.job, fresh=True) != context.steps:
                    raise ValueError("图层矩阵或 Step 已变化，请刷新。")
                require_active(client, context.job, context.step)
                client.checked_com("delete_layer", layer=layer)
                remaining = client.list_layers(context.job, check_optional_metadata=True, fresh=True)
                if layer in {item.name for item in remaining}:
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
        with client.working_units("mm", notes, guard=lambda: require_active(client, context.job, context.step)):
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
                # E105 标记的是 200 mil 网格中心，定位时完整显示该格并留边。
                radius = 2.8 if layer in batch.grid_maps else .5
                client.checked_com("zoom_area", x1=x - radius, y1=y - radius, x2=x + radius, y2=y + radius)
        return result
