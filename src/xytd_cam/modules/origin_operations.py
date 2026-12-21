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
    copper_layers, fingerprint, load_origin_context, plus_layers, require_active, temporary_name, validate_origin,
)
from xytd_cam.ui.contracts import OriginRequest, OriginResult
from .origin_pad_analysis import analyze_pads
from .origin_translation import LayerSnapshot, _profile_matches, _records as feature_rows, _TOL, profile_edges

logger = logging.getLogger(__name__)
_CHECKLIST = "valor_cleanup_auto_subst"
_ERRORS = (RuntimeError, ValueError, OSError)
_FEATURE = re.compile(r"^(?:#\d+\s+)?#?(?:L|A|P|S|T|B|OB|OS|OC|OE|SE)\b")


def _records(text):
    return tuple(s for s in map(str.strip, text.splitlines()) if _FEATURE.match(s))


def _layer_snapshot(text, layer):
    try:
        rows = feature_rows(text)
        # 兼容无标题的图元流。存在标题时核对图层，不能把错页回显或未知行当成空层。
        header = f"### Layer - {layer.rsplit('/', 1)[-1]} features data ###"
        raw = (line.strip() for line in text.splitlines() if line.strip())
        first = next(raw, "")
        count = sum(1 for _ in raw) + int(bool(first) and first.casefold() != header.casefold())
        if count != len(rows):
            raise ValueError("图元回读层名不符或含未知记录")
        return LayerSnapshot.complete(rows)
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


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
        client = self._client
        name = temporary_name(client, job, "pr")
        require_active(client, job, step)
        try:
            client.checked_com("profile_to_rout", layer=name, width=1)
            path = f"{job}/{step}/{name}"
            return profile_edges(client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm"))
        finally:
            if name in {l.name for l in client.list_layers(job)}:
                try:
                    require_active(client, job, step)
                    errors = client.delete_layers_quietly((name,))
                    if errors:
                        raise RuntimeError("、".join(errors))
                except _ERRORS as exc:
                    raise RuntimeError(f"临时层 {name} 清理未确认：{exc}") from exc

    def _check_profile(self, job, step, expected, message):
        actual = self._profile_geometry(job, step)
        if not _profile_matches(actual, expected, f"{job}/{step} Profile"):
            before, after = Counter(expected), Counter(actual)
            logger.error("Profile 校验失败 %s/%s 预期=%d 实际=%d 首个缺失=%r 首个新增=%r",
                         job, step, len(expected), len(actual),
                         next(iter(before - after), None), next(iter(after - before), None))
            raise RuntimeError(message)

    def _place_copy_after_source(self, job, source, target):
        client = self._client

        def columns():
            info = client.do_info(f"-t matrix -e {job}/matrix -d COL -p step_name", units="mm")
            names = info.get("gCOLstep_name")
            if not isinstance(names, list):
                raise RuntimeError("无法读取矩阵 Step 列。")
            return [name.strip().casefold() for name in names]

        order = columns()
        source, target = source.casefold(), target.casefold()
        if order.count(source) != 1 or order.count(target) != 1:
            raise RuntimeError("无法唯一定位源和目标 Step 的矩阵列。")
        old = order.index(target)
        order.pop(old)
        new = order.index(source) + 1
        if old == new:
            return
        order.insert(new, target)
        client.checked_com("matrix_move_col", job=job, matrix="matrix", col=old + 1, ins_col=new + 1)
        if columns() != order:
            raise RuntimeError("矩阵列顺序与预期不符，请核查单片位置。")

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
            self._place_copy_after_source(job, step, target)
            if tuple(client.list_layers(job)) != context.layers:
                raise RuntimeError("矩阵图层已变化，未打开目标。")
            for name in (step, target):
                features, length, limits = self._step_data(job, name, context.layers)
                if (bool(length) != bool(content[1]) or abs(length - content[1]) > _TOL + 1e-12
                        or any(abs(a-b) > _TOL + 1e-12 for a, b in zip(limits, content[2]))):
                    logger.error("%s/%s Profile 周长和边界：预期 %s，实际 %s", job, name,
                                 content[1:], (length, limits))
                    raise RuntimeError(f"{name} 的 Profile 长度或边界与预览不符，未打开目标。")
                for layer, original, copied in zip(context.layers, content[0], features):
                    if not original.matches(copied, f"{job}/{name}/{layer.name}"):
                        raise RuntimeError(f"{name}/{layer.name} 图元与预览不符，未打开目标。")
            require_active(client, job, step)
            if profile:
                self._check_profile(job, step, profile, "源轮廓已变化，未打开目标。")
            require_active(client, job, step)
            client.open_step(job, target)
            try:
                require_active(client, job, target)
                if profile:
                    self._check_profile(job, target, profile, "目标 Profile 轮廓与原稿不一致。")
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
            return tuple(self._deletion_version(context.job, step, name) for step in context.steps)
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
        with client.working_units("mm", notes):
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
        if kind == "pd":
            derived = name + "+++"
            if any(item.name.casefold() == derived.casefold() for item in self.client.list_layers(self.context.job)):
                raise RuntimeError("临时层的派生名称已存在，请重试。")
            self.temporary.append(derived)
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
        text = self.client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")
        return _layer_snapshot(text, layer)

    def _copy(self, source, target):
        self.check_active()
        with self.client.isolated_layer_scope(source, work_layer=source, restore_state=False, errors=self.notes):
            self._confirm_layer(source)
            self.client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        if not self._read(source).matches(self._read(target), f"{source} → {target}"):
            raise RuntimeError(f"{source} → {target} 图元复核不一致。")

    def _confirm_layer(self, layer):
        if (self.client.checked_com("get_work_layer").strip() != layer
                or self.client.checked_com("get_affect_layer").split() != [layer]):
            raise RuntimeError(f"工作层或影响层与 {layer} 不一致，已停止。")
        self.check_active()

    def _replace(self, source, target, *, expected, touched=None):
        self.check_active()
        incoming = self._read(source)
        if not incoming.count:
            raise RuntimeError(f"{source} 无有效图元，禁止写回。")
        if touched is not None:
            if (incoming.digest() != expected.digest() or self.notes or
                    not self.original[target].matches(self._read(self.backup[target]), f"{target} 写前备份")):
                raise RuntimeError(f"{target} 试转图形或备份已变化，已停止。")
        current = self._read(target)
        if touched is None and current.count and current.digest() != expected.digest():
            raise RuntimeError(f"{target} 含未确认的图元，保留现场。")
        if current.count:
            with self.client.isolated_layer_scope(target, work_layer=target, restore_state=False, errors=self.notes):
                before = self._read(target).digest()
                if before != current.digest() or (touched is not None and before != self.original[target].digest()):
                    raise RuntimeError(f"{target} 在写回前已变化，已停止。")
                self._confirm_layer(target)
                if touched is not None:
                    touched.append(target)
                self.client.checked_com("sel_delete")
            if self._read(target).count:
                raise RuntimeError(f"{target} 清空未确认。")
        elif touched is not None:
            raise RuntimeError(f"{target} 在写回前已清空，已停止。")
        self._copy(source, target)

    def _mask(self, name):
        layers = self.context.layers
        side = next(item.side for item in layers if item.name == name)
        if side not in ("top", "bottom"):
            return ""
        candidates = [item.name for item in layers if item.side == side and item.context == "board"
                      and item.layer_type == "solder_mask" and not item.name.endswith("+++")
                      and re.fullmatch(r"[A-Za-z0-9_.+-]+", item.name)]
        preferred = ("gts", "ct") if side == "top" else ("gbs", "cb")
        return next((item for key in preferred for item in candidates if item.lower() == key), "")

    def _construct(self, layer, mask):
        self.check_active()
        # metric_units 下 E105 的物理尺寸参数以微米给出。
        params = (f"((pp_layer={layer})(pp_in_selected=All)(pp_min_smd=100)(pp_max_smd=5000)"
                  f"(pp_tol=12.7)(pp_ref_sm={mask})(pp_auto_ref=.None)"
                  "(pp_work=Features)(pp_construct=No))")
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
        # E105 的比较容差和差异图分辨率均以 mil 指定。
        with self.client.working_units("inch", self.notes):
            answer = self.client.checked_com(
                "compare_layers", layer1=name, job2=self.context.job, step2=self.context.step, layer2=stage,
                layer2_ext="", tol=0.03, area="global", consider_sr="yes", ignore_attr="",
                map_layer=diff, map_layer_res=200,
            ).strip()
        if not answer.isdecimal():
            raise RuntimeError(f"{name} 未取得有效铜面差异数量，禁止写回。")
        count = int(answer)
        exists = any(layer.name == diff for layer in self.client.list_layers(self.context.job))
        points = ()
        if exists:
            path = f"{self.context.job}/{self.context.step}/{diff}"
            points = _positions(_records(self.client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")))
        if count != len(points):
            raise RuntimeError(f"{name} 铜面差异结果与定位图层不符，禁止写回。")
        self.markers.extend((name, point) for point in points)
        return count

    def process(self, request, mode):
        total = 0
        changes = []
        counts = []
        matrix = self.client.do_info(f"-t matrix -e {request.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = matrix.get("gROWname"), matrix.get("gROWpolarity")
        if not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs):
            raise RuntimeError("无法确认线路层极性，未执行转换。")
        polarity = dict(zip(names, signs))
        for layer in request.layers:
            if polarity.get(layer, "").lower() != "positive":
                raise RuntimeError(f"{layer} 非正片或极性未知，禁止转换。")
            records = self._read(layer)
            if not records.count:
                raise RuntimeError(f"{layer} 没有可转换图元，请取消勾选该层。")
            self.original[layer] = records
        version = fingerprint(request.job, request.step, request.layers, self.context.layers,
                              [(k, v.digest()) for k, v in self.original.items()])
        if mode != "preview" and not request.token.startswith(version + "."):
            raise ValueError("原图形或图层已变化，请重新检查。")
        for layer, records in self.original.items():
            stage = self._new("pd")
            self.client.checked_com("create_layer", ins_layer="", layer=stage, context="misc",
                                    polarity="positive", type="signal")
            self._copy(layer, stage)
            mask = self._mask(layer)
            self._construct(stage, mask)
            output = self._read(stage)
            if not output.count:
                raise RuntimeError(f"{layer} 试转后未读到图元，禁止写回。")
            if not records.matches(output):
                try:
                    added = analyze_pads(records, output, bool(mask))
                except ValueError as exc:
                    raise RuntimeError(f"{layer}：{exc}，禁止写回。") from exc
                counts.append((layer, added))
                logger.info("自动构建 PAD %s/%s/%s 参考层=%s 新增=%d", request.job, request.step,
                            layer, mask or "无", added)
                self.staged[layer] = stage
                changes.append((layer, output))
                total += self._compare(layer, stage)
        token = version + "." + fingerprint([(k, v.digest()) for k, v in changes], self.markers, total)
        if mode != "preview":
            _check_token(request, token)
        issues = tuple(f"{layer} ({x:.4f}, {y:.4f}) mm" for layer, (x, y) in self.markers)
        added = sum(n for _, n in counts)
        summary = "、".join(f"{layer} 新增 {n} 个" for layer, n in counts)
        message = f"{summary}，铜面差异 {total} 处。" if changes else "未识别到可转换的焊盘，未写回。"
        if total:
            message += "请定位检查，差异清零后才能写回。"
        result = OriginResult(True, message, token=token,
                              issues=issues, points=tuple(p for _, p in self.markers), count=total, added_pads=added)
        if mode == "locate":
            if not 0 <= request.index < len(issues):
                raise ValueError("差异位置无效。")
            return replace(result, message=issues[request.index])
        if mode == "run" and (total or not added):
            return replace(result, ok=False)
        if mode == "preview" or not changes:
            return result
        self._commit(request, dict(changes))
        return OriginResult(True, f"已写回 {len(changes)} 层，新增 {added} 个 PAD，铜面差异 0 处。",
                            added_pads=added)

    def _commit(self, request, expected):
        for layer in self.staged:
            self.backup[layer] = self._new("bk")
            self._copy(layer, self.backup[layer])
        current = validate_origin(self.client, request)
        if self.notes or tuple(l for l in current.layers if l.name not in self.temporary) != self.context.layers:
            raise ValueError("试转时环境变化，请刷新后重试。")
        if any(self._read(name).digest() != original.digest() for name, original in self.original.items()) or any(
            self._read(self.staged[name]).digest() != staged.digest() or
            not self.original[name].matches(self._read(self.backup[name]), f"{name} 备份")
            for name, staged in expected.items()
        ):
            raise ValueError("原图形、试转或备份图形已变化，未写回。")
        touched = []
        verified = {}
        try:
            for layer, stage in self.staged.items():
                self.check_active()
                if tuple(item for item in self.client.list_layers(request.job)
                         if item.name not in self.temporary) != self.context.layers:
                    raise RuntimeError("写回期间矩阵发生变化，已停止。")
                self._replace(stage, layer, touched=touched, expected=expected[layer])
                actual = self._read(layer)
                if self.notes or not expected[layer].matches(actual, f"{layer} 写回"):
                    raise RuntimeError("写回图形与预览不一致或编辑器状态异常。")
                verified[layer] = actual.digest()
                if self._compare(layer, self.backup[layer]):
                    raise RuntimeError(f"{layer} 写回后铜面与备份不一致。")
            if any(self._read(name).digest() != digest for name, digest in verified.items()):
                raise RuntimeError("写回期间已复核的图形再次变化。")
        except _ERRORS as exc:
            failed = []
            for name in reversed(touched):
                backup = self.backup[name]
                try:
                    self.check_active()
                    current = self._read(name)
                    if current.digest() == self.original[name].digest():
                        continue
                    if name in verified and current.digest() != verified[name]:
                        raise RuntimeError("写回后图形又被修改，请人工核查。")
                    if not self.original[name].matches(self._read(backup), f"{name} 恢复备份"):
                        raise RuntimeError("恢复备份已变化。")
                    # 已复核写回的层可含 Genesis 的坐标舍入，按当时实读值做回滚保护。
                    self._replace(backup, name, expected=current if name in verified else expected[name])
                    if not self.original[name].matches(self._read(name), f"{name} 恢复"):
                        raise RuntimeError("恢复后图元不一致。")
                except _ERRORS as err:
                    self.temporary.remove(backup)
                    failed.append(f"{name} 恢复失败，保留 {backup}：{err}")
            status = "、".join(failed) if failed else ("已恢复并复核原始图元。" if touched else "未写回。")
            raise RuntimeError(f"写回失败：{exc}。{status}") from exc
