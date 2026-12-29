"""将模板框对齐到拼板外形，并更新模板文字。"""

from __future__ import annotations

import logging
from dataclasses import replace
from math import isfinite
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import ROLE_PNL, is_step_role, load_step_naming_config, primary_step_name
from xytd_cam.contracts import (
    AlignFrameContext, AlignFrameRequest, AlignFrameResult, LayerMeta,
)

from .align_frame_geometry import (
    HorizontalLine, LayerGeometry, VerticalLine, matches_selected, matches_selected_horizontal, scan_geometry,
    _after_width_move, _alignment_result, _selection_box, _selection_box_x, _verify_width_layer,
    _verify_height_layer, _alignment_plan, _AlignmentPlan, _as_list, _Bounds, _coord, _is_break_layer,
    _is_break_text, _LAYER, _LINE_MARGIN, _NO_PROFILE, _parse_text_features, _read_bounds,
    replace_spec_text, _SPEC_RE, _TEXT_MARGIN, _TextFeature, _TextProgress,
)


logger = logging.getLogger(__name__)


class _AlignmentEditor:
    """INFO 可指定工单和 Step，编辑命令却跟随当前组，写入及还原前须分开核对。"""

    def __init__(self, client: GenesisClient, job: str, step: str, errors: List[str]) -> None:
        self.client = client
        self.target = (job, step)
        self.errors = errors

    def guard(self) -> None:
        active = self.client.get_active_context(live=True)
        if active != self.target:
            raise RuntimeError(f"当前编辑页面 {active[0]}/{active[1]} 与目标 "
                               f"{self.target[0]}/{self.target[1]} 不符，已停止操作。")

    def write(self, work: str, command: str, *, layers: Optional[Sequence[str]] = None, **params) -> None:
        if self.errors:
            raise RuntimeError("编辑器状态未能清理，已停止后续写入。")
        actual, affected = self.client.get_editor_layer_state(strict=True)
        if actual != work or set(affected) != set(layers if layers is not None else (work,)):
            raise RuntimeError(f"{work} 层工作层或影响层发生变化，已停止 {command}。")
        if self.client.get_units(fresh=True) != "mm":
            raise RuntimeError(f"当前单位未确认是 mm，已停止 {command}。")
        self.guard()
        try:
            self.client.checked_com(command, **params)
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(f"{work} 层 {command} 写入结果未确认，请核对现场：{exc}") from exc

    def normalize_text_pads(
        self, layer: str, existing: int, existing_canned: int, select_pads: Callable[[bool], int],
    ) -> None:
        added = select_pads(False) - existing
        if existing == 0:
            if added <= 0:
                raise RuntimeError("未选中转出的文字焊盘")
        else:
            # 旧钻字也可能带同一属性，恰好抵消新增焊盘的属性缺失。
            selected = select_pads(True) if added > 0 else 0
            if existing < 0 or existing_canned or added <= 0 or selected != added:
                logger.warning("%s 层条带原有焊盘 %d（钻字 %d），新增 %d，属性命中 %d，"
                               "跳过 r400，保留钻带输出临时层规范化。", layer, existing,
                               existing_canned, added, selected)
                return
        self.write(layer, "sel_change_sym", symbol="r400", reset_angle="no")

    def add_horizontal(self, layer: str, item: HorizontalLine, target_x: float) -> None:
        xs, xe = (target_x, item.x_left) if item.start_at_right else (item.x_left, target_x)
        try:
            self.write(layer, "add_line", attributes="no", xs=_coord(xs), ys=_coord(item.y),
                       xe=_coord(xe), ye=_coord(item.y), symbol=item.symbol, polarity=item.polarity)
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(f"{layer} 层 Y={item.y:g} 处的旧横线已删除，重绘未确认：{exc}") from exc

    def add_vertical(self, layer: str, item: VerticalLine, target_y: float) -> None:
        line = item.line
        ys, ye = (target_y, line.y_bottom) if line.start_at_top else (line.y_bottom, target_y)
        try:
            self.write(layer, "add_line", attributes="no", xs=_coord(item.xs), ys=_coord(ys), xe=_coord(item.xe),
                       ye=_coord(ye), symbol=item.symbol, polarity=item.polarity)
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(f"{layer} 层 X={line.x:g} 处的旧竖线已删除，重绘未确认：{exc}") from exc

    def cleanup(self) -> None:
        for command, params in (
            ("sel_clear_feat", {}), ("filter_reset", {"filter_name": "popup"}),
        ):
            try:
                self.guard()
            except (OSError, RuntimeError, ValueError) as exc:
                self.errors.append(f"跳过选区和筛选器清理：{exc}")
                return
            try:
                self.client.checked_com(command, **params)
            except (OSError, RuntimeError, ValueError) as exc:
                logger.exception("模板框对齐收尾失败")
                self.errors.append(str(exc))


class AlignFrameService:
    def __init__(self, client: GenesisClient) -> None:
        self._client = client
        self._job: Optional[str] = None

    def _read_geometry(self, entity: str, profile_ymin: float) -> LayerGeometry:
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES -o feat_index", units="mm")
        return scan_geometry(text, profile_ymin)

    def _count_step_pcs(self, job: str, step: str) -> int:
        visiting = set()
        cache: Dict[str, int] = {}

        def count(current: str, *, root: bool = False) -> int:
            key = current.lower()
            if key in visiting:
                raise ValueError(f"SR 存在循环引用：{current}")
            if key in cache:
                return cache[key]
            visiting.add(key)
            try:
                info = self._client.do_info(f"-t step -e {job}/{current} -d SR", units="mm")
                steps = _as_list(info.get("gSRstep"))
                nxs = _as_list(info.get("gSRnx"))
                nys = _as_list(info.get("gSRny"))
                total = 0 if root else 1
                if steps:
                    if not (len(steps) == len(nxs) == len(nys)):
                        raise ValueError(f"{current} 的 SR 步骤和排版数量不匹配")
                    total = sum(max(1, int(nx)) * max(1, int(ny)) * count(child)
                                for child, nx, ny in zip(steps, nxs, nys))
                cache[key] = total
                return total
            finally:
                visiting.remove(key)

        try:
            return count(step, root=True)
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法统计 %s/%s 的 PCS 数量", job, step, exc_info=True)
            return 0

    def _read_text_features(self, entity: str) -> Optional[Tuple[_TextFeature, ...]]:
        try:
            return _parse_text_features(self._client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm"))
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法读取 %s 的文字图元", entity, exc_info=True)
            return None

    def _scan_text_layers(
        self, job: str, step: str, layers: Sequence[LayerMeta], mid_y: float, check_width: bool = False,
    ) -> Tuple[Dict[str, Tuple[_TextFeature, ...]], Tuple[str, ...], Tuple[str, ...], str]:
        text_by_layer = {}
        spec_layers, break_layers = [], []
        sample = ""
        seen = set()
        for layer in layers:
            name = layer.name.lower()
            allow_spec = layer.context == "board"
            allow_break = _is_break_layer(layer)
            if name in seen or not (allow_spec or allow_break or check_width):
                continue
            seen.add(name)
            entity = f"{job}/{step}/{layer.name}"
            try:
                hist = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
                if hist.get("gFEAT_HISTtext") == "0":
                    continue
            except (RuntimeError, OSError, ValueError):
                logger.debug("无法预判文字层 %s", entity, exc_info=True)
            features = self._read_text_features(entity)
            if check_width and features is None:
                raise ValueError(f"{layer.name} 层文字读取失败，无法安全对齐宽度。")
            if not features:
                continue
            if allow_spec:
                spec = next((feature.text for feature in features if _SPEC_RE.search(feature.text)), "")
                if spec:
                    spec_layers.append(layer.name)
                    if not sample:
                        sample = spec
            if allow_break and any(_is_break_text(feature, mid_y) for feature in features):
                break_layers.append(layer.name)
            text_by_layer[layer.name] = features
        return text_by_layer, tuple(spec_layers), tuple(break_layers), sample

    def _inspect(
        self, job: str, step: str, frame_layer: str, request=None,
    ) -> Tuple[AlignFrameContext, Optional[_AlignmentPlan], Dict[str, Tuple[_TextFeature, ...]]]:
        client = self._client
        layers = client.list_layers(job)
        _, steps = GenesisClient.resolve_step_context(self._client, job, step)
        context = AlignFrameContext(job, step, frame_layer, frame_layer in {layer.name for layer in layers},
                                    board_layer_count=sum(layer.context == "board" for layer in layers),
                                    steps=steps, all_layer_count=len(layers))
        profile = _read_bounds(client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm"), "gPROF_LIMITS")
        if profile is None:
            return replace(context, error_message=_NO_PROFILE), None, {}
        width, height = profile.xmax - profile.xmin, profile.ymax - profile.ymin
        if not all(isfinite(value) and value > 0 for value in (width, height)):
            return replace(context, error_message=_NO_PROFILE), None, {}
        context = replace(context, profile_width=width, profile_height=height,
                          profile_xmin=profile.xmin, profile_xmax=profile.xmax,
                          profile_ymin=profile.ymin, profile_ymax=profile.ymax)

        geometry = {layer.name: self._read_geometry(f"{job}/{step}/{layer.name}", profile.ymin)
                    for layer in layers}
        try:
            plan = _alignment_plan(profile, geometry, frame_layer)
        except ValueError as exc:
            return replace(context, error_message=str(exc)), None, {}
        if plan.reference_layers and height < 50:
            return replace(context, error_message="目标板高小于 50 mm，无法可靠复核五点定位，请检查拼板外形。"), None, {}
        template_ymax = plan.top
        delta_y = round(profile.ymax - template_ymax, 6)
        need_x = abs(plan.delta_x) >= 0.01
        aligned = not need_x and abs(delta_y) < 0.01
        warning = ""
        naming = load_step_naming_config()
        if not is_step_role(step, ROLE_PNL, naming):
            expected = primary_step_name(ROLE_PNL, naming)
            warning = f"当前 Step（{step}）未识别为拼板 Step（{expected}），请确认是否需要在此 Step 执行模板框对齐。"
        pcs = self._count_step_pcs(job, step)
        if request is not None and not need_x:
            layers = tuple(item for item in layers if
                           (request.update_spec_text and item.context == "board") or
                           (request.break_top_text and _is_break_layer(item)))
        # 中部孔组可能下调框选边界。文字所属的上下半区仍由模板原始中线判断。
        text_by_layer, spec_layers, break_layers, sample = self._scan_text_layers(
            job, step, layers, (profile.ymin + template_ymax) / 2, check_width=need_x,
        )
        if need_x:
            safe_x = plan.cut_x + min(0.0, plan.delta_x)
            for name, features in text_by_layer.items():
                if any(f.x >= safe_x and f.y >= profile.ymin - 15 for f in features):
                    return replace(context, error_message=f"{name} 层文字位于右侧移动区域，无法安全对齐宽度。"), None, {}
        context = replace(context, template_width=round(plan.right - plan.left, 6),
                          template_xmax=plan.right, delta_x=plan.delta_x,
                          horizontal_line_count=sum(map(len, plan.horizontal_lines.values())),
                          template_height=round(template_ymax - profile.ymin, 6),
                          template_ymax=template_ymax, delta_y=delta_y, ready=True, already_aligned=aligned,
                          vertical_lines=tuple(item.line for group in plan.lines.values() for item in group),
                          frame_layers=tuple(plan.lines), reference_layers=plan.reference_layers,
                          warning_message=warning,
                          detected_pcs=pcs, spec_text_layers=spec_layers, break_text_layers=break_layers,
                          current_spec_sample=sample)
        return context, plan, text_by_layer

    def load_context(self, step: Optional[str] = None) -> AlignFrameContext:
        job = self._job or ""
        target_step = step.strip() if step else ""
        try:
            if not job or not target_step:
                job, current_step = self._client.resolve_context()
                self._job = job
                target_step = target_step or current_step
            return self._inspect(job, target_step, _LAYER)[0]
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取模板框对齐条件失败")
            return AlignFrameContext(job, target_step, error_message=str(exc))

    def _selection_limits(self, plan: _AlignmentPlan, context: AlignFrameContext) -> _Bounds:
        profile = plan.profile
        xs = [profile.xmin, profile.xmax, plan.right, *(line.x for line in context.vertical_lines)]
        ymax = plan.top
        for name in plan.layers:
            entity = f"{context.job}/{context.step}/{name}"
            bounds = _read_bounds(self._client.do_info(f"-t layer -e {entity} -d LIMITS", units="mm"), "gLIMITS")
            if bounds:
                xs.extend((bounds.xmin, bounds.xmax))
                ymax = max(ymax, bounds.ymax)
        return _Bounds(min(xs), profile.ymin, max(xs), ymax)

    def _select_rectangle(self, box: Tuple[str, str, str, str], *, intersect: str = "no") -> None:
        x1, y1, x2, y2 = box
        com = self._client.checked_com
        com("filter_area_strt")
        com("filter_area_xy", x=x1, y=y1)
        com("filter_area_xy", x=x2, y=y2)
        com("filter_area_end", layer="", filter_name="popup", operation="select", area_type="rectangle",
            inside_area="yes", intersect_area=intersect)

    def _check_vertical(self, entity: str, item: VerticalLine) -> None:
        layer = entity.rsplit("/", 1)[-1]
        line = item.line
        margin = max(_LINE_MARGIN, item.width_mm / 2 + 0.01)
        self._select_rectangle((_coord(min(item.xs, item.xe) - margin),
                                _coord(line.y_bottom - margin),
                                _coord(max(item.xs, item.xe) + margin),
                                _coord(line.y_top + margin)))
        try:
            selected = int(self._client.checked_com("get_select_count").strip())
        except ValueError:
            selected = 0
        if selected <= 0:
            raise RuntimeError(f"在 {layer} 层未选中 X={line.x:g} 处的原竖框线，已中止重绘，请检查图层。")
        if selected != 1:
            raise RuntimeError(f"在 {layer} 层 X={line.x:g} 处选中 {selected} 个图元，已中止重绘，请检查图层。")
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES -o select", units="mm")
        if not matches_selected(text, item):
            raise RuntimeError(f"{layer} 层 X={line.x:g} 选中图元与原竖框线不符，已停止，未删除该图元。")

    def _check_horizontal(self, entity: str, item: HorizontalLine) -> None:
        layer = entity.rsplit("/", 1)[-1]
        margin = max(_LINE_MARGIN, item.width_mm / 2 + 0.01)
        self._select_rectangle((_coord(item.x_left - margin), _coord(item.y - margin),
                                _coord(item.x_right + margin), _coord(item.y + margin)))
        count = self._selection_count(layer)
        if count != 1:
            raise RuntimeError(f"{layer} 层 Y={item.y:g} 处选中 {count} 个图元，无法唯一确认原横框线。")
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES -o select", units="mm")
        if not matches_selected_horizontal(text, item):
            raise RuntimeError(f"{layer} 层 Y={item.y:g} 选中图元与原横框线不符，已停止，未删除该图元。")

    def _verify_moved_x(self, plan: _AlignmentPlan, context: AlignFrameContext) -> None:
        for name in dict.fromkeys((*plan.reference_layers, *plan.horizontal_lines, *plan.moving_groups)):
            geometry = self._read_geometry(f"{context.job}/{context.step}/{name}", plan.profile.ymin)
            _verify_width_layer(plan, name, geometry)

    def _verify_moved(self, plan: _AlignmentPlan, context: AlignFrameContext) -> None:
        # 先核对所有层，再开始第一笔删除。移动可能改变图元索引，不能拿旧索引定位。
        for layer in dict.fromkeys((*plan.reference_layers, *plan.lines, *plan.moving_groups)):
            geometry = self._read_geometry(f"{context.job}/{context.step}/{layer}", plan.profile.ymin)
            _verify_height_layer(plan, layer, geometry, context.delta_y)

    def _display_text_layer(self, layer: str) -> None:
        com = self._client.checked_com
        com("clear_layers")
        com("display_layer", name=layer, display="yes", number=1)

    def _filter_features(self, feature_type: str) -> None:
        com = self._client.checked_com
        com("sel_clear_feat")
        com("filter_reset", filter_name="popup")
        com("filter_set", filter_name="popup", update_popup="no", feat_types=feature_type)

    def _select_text(self, layer: str, feature: _TextFeature) -> None:
        x, y = feature.x, feature.y
        self._select_rectangle((_coord(x - _TEXT_MARGIN), _coord(y - _TEXT_MARGIN),
                                _coord(x + _TEXT_MARGIN), _coord(y + _TEXT_MARGIN)), intersect="yes")
        selected = self._selection_count(layer)
        if selected != 1:
            raise RuntimeError(f"{layer} 层 ({x:g}, {y:g}) 选中 {selected} 个文字图元，预期恰好 1 个。")

    def _selection_count(self, layer: str) -> int:
        answer = self._client.checked_com("get_select_count").strip()
        try:
            return int(answer)
        except ValueError as exc:
            raise RuntimeError(f"{layer} 层的选中数量无法确认：{answer}") from exc

    def _update_spec_layer(
        self, layer: str, features: Sequence[_TextFeature], context: AlignFrameContext, pcs: int,
        progress: _TextProgress, editor: _AlignmentEditor,
    ) -> None:
        com = self._client.checked_com
        self._display_text_layer(layer)
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=editor.errors,
        ):
            self._filter_features("text")
            for feature in features:
                new_text = replace_spec_text(feature.text, context.profile_width, context.profile_height, pcs)
                if any(separator in new_text for separator in (",", "\r", "\n")):
                    raise ValueError(f"{layer} 层的规格文字包含逗号或换行，无法安全传给 Genesis。")
                self._select_text(layer, feature)
                editor.write(layer, "sel_change_txt", text=new_text, x_size=_coord(feature.x_size), x_space=0,
                             y_size=_coord(feature.y_size), w_factor=_coord(feature.w_factor), polarity=feature.polarity,
                             angle=_coord(feature.angle), mirror=feature.mirror, fontname=feature.fontname)
                progress.spec_text = new_text
                progress.completed_in_layer += 1
                editor.guard()
                com("sel_clear_feat")

    def _break_text_layer(
        self, layer: str, features: Sequence[_TextFeature], profile: _Bounds, progress: _TextProgress,
        editor: _AlignmentEditor,
    ) -> None:
        com = self._client.checked_com
        self._display_text_layer(layer)
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=editor.errors,
        ):
            for feature in features:
                x, y = feature.x, feature.y
                if feature.mirror == "yes":
                    xmin, xmax = min(x - 120.0, profile.xmin - 5.0), x + 2.0
                else:
                    xmin, xmax = x - 2.0, max(x + 120.0, profile.xmax + 5.0)
                strip = (_coord(xmin), _coord(y - 2.0), _coord(xmax), _coord(y + max(feature.y_size, 4.5) + 3.0))

                self._filter_features("line")
                self._select_rectangle(strip)
                if self._selection_count(layer) != 0:
                    raise RuntimeError(f"{layer} 层 ({x:g}, {y:g}) 的文字条带已有线段，已停止打散，避免误转焊盘。")

                def select_pads(canned: bool) -> int:
                    self._filter_features("pad")
                    if canned:
                        com("filter_atr_set", filter_name="popup", condition="yes", attribute=".canned_text")
                    self._select_rectangle(strip)
                    return self._selection_count(layer)

                existing_pads = select_pads(False)
                existing_canned = select_pads(True) if existing_pads else 0
                self._filter_features("text")
                self._select_text(layer, feature)
                editor.write(layer, "sel_break")
                try:
                    editor.guard()
                    self._filter_features("line")
                    self._select_rectangle(strip)
                    if self._selection_count(layer) <= 0:
                        raise RuntimeError("未选中打散后的笔画线段")
                    editor.write(layer, "sel_line2pad")
                    editor.guard()
                    editor.normalize_text_pads(layer, existing_pads, existing_canned, select_pads)
                except (OSError, RuntimeError, ValueError) as exc:
                    raise RuntimeError(f"{layer} 层 ({x:g}, {y:g}) 的文字已打散，转焊盘未确认：{exc}") from exc
                progress.completed_in_layer += 1
                editor.guard()
                com("sel_clear_feat")

    def _process_text_layers(
        self, context: AlignFrameContext, profile: _Bounds, request: AlignFrameRequest,
        text_by_layer: Dict[str, Tuple[_TextFeature, ...]], progress: _TextProgress, editor: _AlignmentEditor,
    ) -> None:
        need_y = abs(context.delta_y) >= 0.01
        moved = abs(context.delta_x) >= 0.01 or need_y
        pcs = context.detected_pcs if request.pcs_count is None else int(request.pcs_count)
        for update_spec, action, layers, completed in (
            (True, "更新规格文字", context.spec_text_layers if request.update_spec_text else (), progress.updated_layers),
            (False, "打散顶边文字并转焊盘", context.break_text_layers if request.break_top_text else (), progress.broken_layers),
        ):
            for layer in layers:
                features = (text_by_layer[layer] if not moved
                            else self._read_text_features(f"{context.job}/{context.step}/{layer}"))
                if update_spec:
                    matches = tuple(f for f in features or () if _SPEC_RE.search(f.text))
                else:
                    original_mid = (profile.ymin + context.template_ymax) / 2
                    originals = [f for f in text_by_layer[layer] if _is_break_text(f, original_mid)]
                    dy = context.delta_y if need_y else 0.0
                    # 缩矮模板后，原本不动的底部文字也可能进入新的上半区，必须对应原顶边。
                    matches = tuple(f for f in features or () if
                                    _is_break_text(f, (profile.ymin + profile.ymax) / 2) and
                                    any(f.text == old.text and abs(f.x - old.x) <= 0.01 and
                                        abs(f.y - old.y - dy) <= 0.01 for old in originals))
                if not matches:
                    progress.skipped_layers.append(f"{layer}（{action}）")
                    continue
                editor.guard()
                progress.active_layer = layer
                progress.active_action = action
                if update_spec:
                    self._update_spec_layer(layer, matches, context, pcs, progress, editor)
                else:
                    self._break_text_layer(layer, matches, profile, progress, editor)
                completed.append(layer)
                progress.active_layer = ""
                progress.completed_in_layer = 0
                if editor.errors:
                    raise RuntimeError("文字处理后未能清理图层状态，已停止后续调整。")

    def run(self, request: AlignFrameRequest) -> AlignFrameResult:
        job, step, layer = request.job.strip(), request.step.strip(), request.frame_layer.strip()
        if not (job and step and layer):
            return AlignFrameResult(False, message="请提供有效的工单、Step 和模板图层。")
        if request.pcs_count is not None and request.pcs_count < 0:
            return AlignFrameResult(False, message="PCS 数量不能为负数。")
        client = self._client
        com = client.checked_com
        cleanup_errors: List[str] = []
        context = None
        failure = ""
        moved_delta = moved_delta_x = 0.0
        stretched_h = stretched = 0
        progress = _TextProgress()
        try:
            context, plan, text_by_layer = self._inspect(job, step, layer, request)
            if plan is None or not context.ready:
                return AlignFrameResult(False, message=context.error_message)
            need_spec = request.update_spec_text and bool(context.spec_text_layers)
            need_break = request.break_top_text and bool(context.break_text_layers)
            if context.already_aligned and not (need_spec or need_break):
                return AlignFrameResult(True, message="模板框高度已与当前 PNL 一致，且无需更新文字。")

            limits = self._selection_limits(plan, context) if not context.already_aligned else None
            box_x = _selection_box_x(plan, limits) if limits and abs(context.delta_x) >= 0.01 else None
            box_y = _selection_box(plan, limits) if limits and abs(context.delta_y) >= 0.01 else None
            client.open_step(job, step)
            editor = _AlignmentEditor(client, job, step, cleanup_errors)
            editor.guard()
            with client.metric_units(cleanup_errors, guard=editor.guard), client.preserve_editor_state(
                cleanup_errors, guard=editor.guard, strict_snapshot=True,
            ):
                try:
                    for along_x, box in ((True, box_x), (False, box_y)):
                        if box is None:
                            continue
                        edges = plan.horizontal_lines if along_x else plan.lines
                        check = self._check_horizontal if along_x else self._check_vertical
                        for name, lines in edges.items():
                            editor.guard()
                            with client.isolated_layer_scope(name, work_layer=name, restore_state=False,
                                                             errors=cleanup_errors):
                                for item in lines:
                                    self._filter_features("line")
                                    check(f"{job}/{step}/{name}", item)
                        if cleanup_errors:
                            raise RuntimeError("预检后未能清理图层状态，已停止移动。")
                        work = plan.reference_layers[0] if plan.reference_layers else layer
                        editor.guard()
                        with client.isolated_layer_scope(plan.layers, work_layer=work, restore_state=False,
                                                         errors=cleanup_errors):
                            if along_x:
                                # 与实际平移一样只选完整落入右区的文字，避免误拦跨切分线的长料号。
                                self._filter_features("text")
                                self._select_rectangle((_coord(plan.cut_x + min(0.0, plan.delta_x)), *box[1:]),
                                                       intersect="no")
                                if self._selection_count(work) != 0:
                                    raise RuntimeError("右侧移动区域内存在文字，已停止移动。")
                                editor.guard()
                                com("sel_clear_feat")
                            com("filter_reset", filter_name="popup")
                            self._select_rectangle(box)
                            if self._selection_count(work) <= 0:
                                region = "右侧" if along_x else "上半区"
                                raise RuntimeError(f"未选中模板{region}图元，已停止移动。")
                            if along_x:
                                editor.write(work, "sel_move", layers=plan.layers, dx=_coord(context.delta_x), dy=0)
                                moved_delta_x = context.delta_x
                            else:
                                editor.write(work, "sel_move", layers=plan.layers, dx=0, dy=_coord(context.delta_y))
                                moved_delta = context.delta_y
                        if cleanup_errors:
                            raise RuntimeError("移动后未能清理图层状态，已停止重绘。")
                        if along_x:
                            plan = _after_width_move(plan)
                            self._verify_moved_x(plan, context)
                        else:
                            self._verify_moved(plan, context)
                        for name, lines in edges.items():
                            editor.guard()
                            with client.isolated_layer_scope(name, work_layer=name, restore_state=False,
                                                             errors=cleanup_errors):
                                for item in lines:
                                    editor.guard()
                                    self._filter_features("line")
                                    check(f"{job}/{step}/{name}", item)
                                    editor.write(name, "sel_delete")
                                    if along_x:
                                        editor.add_horizontal(name, item, plan.profile.xmax)
                                        stretched_h += 1
                                    else:
                                        editor.add_vertical(name, item, plan.profile.ymax)
                                        stretched += 1
                            if cleanup_errors:
                                raise RuntimeError("重绘后未能清理图层状态，已停止后续调整。")
                    if need_spec or need_break:
                        self._process_text_layers(context, plan.profile, request, text_by_layer, progress, editor)
                finally:
                    editor.cleanup()
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("模板框对齐失败")
            failure = f"模板框对齐失败：{exc}"

        return _alignment_result(context, moved_delta_x, moved_delta, stretched_h, stretched,
                                 progress, failure, cleanup_errors)
