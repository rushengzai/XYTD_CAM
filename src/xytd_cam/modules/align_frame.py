"""将模板框对齐到拼板外形，并更新模板文字。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, Info
from xytd_cam.core.step_naming import ROLE_PNL, is_step_role, load_step_naming_config, primary_step_name
from xytd_cam.ui.contracts import (
    AlignFrameContext, AlignFrameLine, AlignFrameRequest, AlignFrameResult, LayerMeta,
)

logger = logging.getLogger(__name__)
_LAYER = "mk"
_LINE = re.compile(r"^\s*(?:#(\d+)\s+)?#L\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?")
_TEXT = re.compile(r"^\s*(?:#\d+\s+)?#T\s+([^']+?)\s+'((?:\\.|[^'\\])*)'")
_SPEC_RE = re.compile(r"\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+(?=\s*PCS/PNL\b)", re.IGNORECASE)
_LINE_MARGIN = 0.1
_TEXT_MARGIN = 0.3
_BREAK_LAYERS = {"ct", "cb", "ym-1", "ym-2"}
_NO_PROFILE = "当前 Step 未定义有效的拼板外形（Profile），无法计算目标高度。"


@dataclass(frozen=True)
class _Bounds:
    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True)
class _VerticalLine:
    line: AlignFrameLine
    xs: float
    xe: float
    symbol: str
    polarity: str


@dataclass(frozen=True)
class _TextFeature:
    x: float
    y: float
    fontname: str
    polarity: str
    angle: float
    mirror: str
    x_size: float
    y_size: float
    w_factor: float
    text: str


@dataclass
class _TextProgress:
    updated_layers: List[str] = field(default_factory=list)
    broken_layers: List[str] = field(default_factory=list)
    skipped_layers: List[str] = field(default_factory=list)
    spec_text: str = ""
    active_layer: str = ""
    active_action: str = ""
    completed_in_layer: int = 0


def _read_bounds(info: Info, prefix: str) -> Optional[_Bounds]:
    try:
        values = [float(info[prefix + field]) for field in ("xmin", "ymin", "xmax", "ymax")]
    except (KeyError, TypeError, ValueError):
        return None
    xmin, ymin, xmax, ymax = values
    if not all(isfinite(value) for value in values) or xmin > xmax or ymin > ymax:
        return None
    return _Bounds(xmin, ymin, xmax, ymax)


def _vertical_candidates(text: str, profile_ymin: float) -> List[_VerticalLine]:
    candidates = []
    for record in text.splitlines():
        match = _LINE.match(record)
        if not match:
            continue
        index, xs_text, ys_text, xe_text, ye_text, symbol, polarity_code = match.groups()
        try:
            xs, ys, xe, ye = map(float, (xs_text, ys_text, xe_text, ye_text))
        except ValueError:
            continue
        if not all(isfinite(value) for value in (xs, ys, xe, ye)) or abs(xs - xe) > 0.05:
            continue
        bottom, top = sorted((ys, ye))
        if abs(bottom - profile_ymin) <= 2.0 and top - bottom >= 50.0:
            start_at_top = ys > ye
            line = AlignFrameLine(int(index or 0), xs if start_at_top else xe, bottom, top, start_at_top)
            polarity = "negative" if (polarity_code or "").upper() == "N" else "positive"
            candidates.append(_VerticalLine(line, xs, xe, symbol or "r50.8", polarity))
    return candidates


def _at_template_top(candidates: List[_VerticalLine], ymax: float) -> List[_VerticalLine]:
    return sorted((item for item in candidates if abs(item.line.y_top - ymax) <= 1.0),
                  key=lambda item: (item.line.x, item.line.index))


def _coord(value: float) -> str:
    return f"{value:.15g}"


def _parse_text_features(text: str) -> Tuple[_TextFeature, ...]:
    features = []
    for record in text.splitlines():
        match = _TEXT.match(record)
        if not match:
            continue
        raw_fields, content = match.groups()
        fields = raw_fields.split()
        if len(fields) not in (8, 9):
            continue
        x, y, font, polarity, orientation, *mirror_field, x_size, y_size, w_factor = fields
        try:
            tx, ty, xs, ys, weight = map(float, (x, y, x_size, y_size, w_factor))
            if mirror_field:
                mirror_code = mirror_field[0].upper()
                if mirror_code not in ("Y", "N"):
                    continue
                angle = float(orientation) % 360
                mirrored = mirror_code == "Y"
            else:
                orient = int(orientation)
                if not 0 <= orient <= 7:
                    continue
                angle = (orient % 4) * 90
                mirrored = orient >= 4
        except ValueError:
            continue
        if not all(isfinite(value) for value in (tx, ty, xs, ys, weight, angle)):
            continue
        features.append(_TextFeature(tx, ty, font, "negative" if polarity.upper() == "N" else "positive",
                                     angle, "yes" if mirrored else "no", xs, ys, weight, content))
    return tuple(features)


def _fmt_dim(value: float) -> str:
    if abs(value - round(value)) < 0.005:
        return str(round(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def replace_spec_text(original: str, width: float, height: float, pcs: int) -> str:
    return _SPEC_RE.sub(f"{_fmt_dim(width)}*{_fmt_dim(height)}*{pcs}", original, count=1)


def _is_break_text(feature: _TextFeature) -> bool:
    return "-fk" in feature.text.lower()


def _is_break_layer(layer: LayerMeta) -> bool:
    return layer.name.lower() in _BREAK_LAYERS and (layer.layer_type or "").lower() != "drill"


def _as_list(value: Optional[object]) -> List[str]:
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) and value else []


class AlignFrameService:
    def __init__(self, client: GenesisClient) -> None:
        self._client = client
        self._job: Optional[str] = None

    def _read_verticals(self, entity: str, profile_ymin: float) -> List[_VerticalLine]:
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES -o feat_index", units="mm")
        return _vertical_candidates(text, profile_ymin)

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
        self, job: str, step: str, layers: Sequence[LayerMeta],
    ) -> Tuple[Dict[str, Tuple[_TextFeature, ...]], Tuple[str, ...], Tuple[str, ...], str]:
        text_by_layer = {}
        spec_layers, break_layers = [], []
        sample = ""
        seen = set()
        for layer in layers:
            name = layer.name.lower()
            allow_spec = layer.context == "board"
            allow_break = _is_break_layer(layer)
            if name in seen or not (allow_spec or allow_break):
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
            if not features:
                continue
            if allow_spec:
                spec = next((feature.text for feature in features if _SPEC_RE.search(feature.text)), "")
                if spec:
                    spec_layers.append(layer.name)
                    if not sample:
                        sample = spec
            if allow_break and any(_is_break_text(feature) for feature in features):
                break_layers.append(layer.name)
            text_by_layer[layer.name] = features
        return text_by_layer, tuple(spec_layers), tuple(break_layers), sample

    def _inspect(
        self, job: str, step: str, frame_layer: str, request=None,
    ) -> Tuple[AlignFrameContext, Optional[_Bounds], Dict[str, Tuple[_TextFeature, ...]]]:
        client = self._client
        layers = client.list_layers(job)
        _, steps = GenesisClient.resolve_step_context(self._client, job, step)
        context = AlignFrameContext(job, step, frame_layer, frame_layer in {layer.name for layer in layers},
                                    board_layer_count=sum(layer.context == "board" for layer in layers),
                                    steps=steps)
        if not context.frame_layer_exists:
            message = f"当前工单缺少必需图层 {frame_layer}，请先导入模板框后再执行。"
            return replace(context, error_message=message), None, {}

        profile = _read_bounds(client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm"), "gPROF_LIMITS")
        if profile is None:
            return replace(context, error_message=_NO_PROFILE), None, {}
        width, height = profile.xmax - profile.xmin, profile.ymax - profile.ymin
        if not all(isfinite(value) and value > 0 for value in (width, height)):
            return replace(context, error_message=_NO_PROFILE), None, {}
        context = replace(context, profile_width=width, profile_height=height,
                          profile_ymin=profile.ymin, profile_ymax=profile.ymax)

        candidates = self._read_verticals(f"{job}/{step}/{frame_layer}", profile.ymin)
        if not candidates:
            message = f"图层 {frame_layer} 中未检测到从底边延伸的模板贯穿竖线，无法自动对齐。"
            return replace(context, error_message=message), None, {}
        template_ymax = max(item.line.y_top for item in candidates)
        verticals = _at_template_top(candidates, template_ymax)
        delta_y = round(profile.ymax - template_ymax, 6)
        aligned = abs(delta_y) < 0.01
        warning = ""
        naming = load_step_naming_config()
        if not is_step_role(step, ROLE_PNL, naming):
            expected = primary_step_name(ROLE_PNL, naming)
            warning = f"当前 Step（{step}）未识别为拼板 Step（{expected}），请确认是否需要在此 Step 执行模板框对齐。"
        pcs = self._count_step_pcs(job, step)
        if request is not None:
            layers = tuple(item for item in layers if
                           (request.update_spec_text and item.context == "board") or
                           (request.break_top_text and _is_break_layer(item)))
        text_by_layer, spec_layers, break_layers, sample = self._scan_text_layers(job, step, layers)
        context = replace(context, template_height=round(template_ymax - profile.ymin, 6),
                          template_ymax=template_ymax, delta_y=delta_y, ready=True, already_aligned=aligned,
                          vertical_lines=tuple(item.line for item in verticals), warning_message=warning,
                          detected_pcs=pcs, spec_text_layers=spec_layers, break_text_layers=break_layers,
                          current_spec_sample=sample)
        return context, profile, text_by_layer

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


    def _selection_box(self, entity: str, profile: _Bounds, context: AlignFrameContext) -> Tuple[str, str, str, str]:
        try:
            bounds = _read_bounds(self._client.do_info(f"-t layer -e {entity} -d LIMITS", units="mm"), "gLIMITS")
        except (OSError, RuntimeError, ValueError):
            bounds = None
        if bounds is None:
            xs = [line.x for line in context.vertical_lines]
            bounds = _Bounds(min(xs), profile.ymin, max(xs), context.template_ymax)
        return (_coord(min(profile.xmin, bounds.xmin) - 500),
                _coord(profile.ymin + (context.template_ymax - profile.ymin) / 2),
                _coord(max(profile.xmax, bounds.xmax) + 500),
                _coord(max(context.template_ymax, bounds.ymax) + 500))

    def _cleanup(self, errors: List[str]) -> None:
        for command, params in (
            ("sel_clear_feat", {}), ("filter_reset", {"filter_name": "popup"}),
        ):
            try:
                self._client.checked_com(command, **params)
            except (OSError, RuntimeError) as exc:
                logger.exception("模板框对齐收尾失败")
                errors.append(str(exc))

    def _select_rectangle(self, box: Tuple[str, str, str, str], *, intersect: str = "no") -> None:
        x1, y1, x2, y2 = box
        com = self._client.checked_com
        com("filter_area_strt")
        com("filter_area_xy", x=x1, y=y1)
        com("filter_area_xy", x=x2, y=y2)
        com("filter_area_end", layer="", filter_name="popup", operation="select", area_type="rectangle",
            inside_area="yes", intersect_area=intersect)

    def _redraw_vertical(self, layer: str, item: _VerticalLine, target_y: float,
                         cleanup_errors: List[str]) -> None:
        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=cleanup_errors,
        ):
            line = item.line
            self._select_rectangle((_coord(min(item.xs, item.xe) - _LINE_MARGIN),
                                    _coord(line.y_bottom - _LINE_MARGIN),
                                    _coord(max(item.xs, item.xe) + _LINE_MARGIN),
                                    _coord(line.y_top + _LINE_MARGIN)))
            count_text = com("get_select_count").strip()
            try:
                selected = int(count_text)
            except ValueError:
                selected = 0
            if selected <= 0:
                raise RuntimeError(f"在 {layer} 层未选中 X={line.x:g} 处的原竖框线，已中止重绘，请检查图层。")
            if selected != 1:
                raise RuntimeError(f"在 {layer} 层 X={line.x:g} 处选中 {selected} 个图元，已中止重绘，请检查图层。")

            ys, ye = (target_y, line.y_bottom) if line.start_at_top else (line.y_bottom, target_y)
            com("sel_delete")
            try:
                com("add_line", attributes="no", xs=_coord(item.xs), ys=_coord(ys), xe=_coord(item.xe),
                    ye=_coord(ye), symbol=item.symbol, polarity=item.polarity)
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(f"{layer} 层 X={line.x:g} 处的旧竖线已删除，重绘未确认：{exc}") from exc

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
        progress: _TextProgress, cleanup_errors: List[str],
    ) -> None:
        com = self._client.checked_com
        self._display_text_layer(layer)
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=cleanup_errors,
        ):
            self._filter_features("text")
            for feature in features:
                new_text = replace_spec_text(feature.text, context.profile_width, context.profile_height, pcs)
                if any(separator in new_text for separator in (",", "\r", "\n")):
                    raise ValueError(f"{layer} 层的规格文字包含逗号或换行，无法安全传给 Genesis。")
                self._select_text(layer, feature)
                com("sel_change_txt", text=new_text, x_size=_coord(feature.x_size), x_space=0,
                    y_size=_coord(feature.y_size), w_factor=_coord(feature.w_factor), polarity=feature.polarity,
                    angle=_coord(feature.angle), mirror=feature.mirror, fontname=feature.fontname)
                progress.spec_text = new_text
                progress.completed_in_layer += 1
                com("sel_clear_feat")

    def _break_text_layer(
        self, layer: str, features: Sequence[_TextFeature], profile: _Bounds, progress: _TextProgress,
        cleanup_errors: List[str],
    ) -> None:
        com = self._client.checked_com
        self._display_text_layer(layer)
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=cleanup_errors,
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

                self._filter_features("text")
                self._select_text(layer, feature)
                com("sel_break")
                try:
                    self._filter_features("line")
                    self._select_rectangle(strip)
                    if self._selection_count(layer) <= 0:
                        raise RuntimeError("未选中打散后的笔画线段")
                    com("sel_line2pad")
                except (OSError, RuntimeError, ValueError) as exc:
                    raise RuntimeError(f"{layer} 层 ({x:g}, {y:g}) 的文字已打散，转焊盘未确认：{exc}") from exc
                progress.completed_in_layer += 1
                com("sel_clear_feat")

    def _process_text_layers(
        self, context: AlignFrameContext, profile: _Bounds, request: AlignFrameRequest,
        text_by_layer: Dict[str, Tuple[_TextFeature, ...]], progress: _TextProgress, cleanup_errors: List[str],
    ) -> None:
        pcs = context.detected_pcs if request.pcs_count is None else int(request.pcs_count)
        for update_spec, action, layers, completed in (
            (True, "更新规格文字", context.spec_text_layers if request.update_spec_text else (), progress.updated_layers),
            (False, "打散顶边文字并转焊盘", context.break_text_layers if request.break_top_text else (), progress.broken_layers),
        ):
            for layer in layers:
                features = (text_by_layer[layer] if context.already_aligned
                            else self._read_text_features(f"{context.job}/{context.step}/{layer}"))
                matches = tuple(feature for feature in features or ()
                                if (_SPEC_RE.search(feature.text) if update_spec else _is_break_text(feature)))
                if not matches:
                    progress.skipped_layers.append(f"{layer}（{action}）")
                    continue
                progress.active_layer = layer
                progress.active_action = action
                if update_spec:
                    self._update_spec_layer(layer, matches, context, pcs, progress, cleanup_errors)
                else:
                    self._break_text_layer(layer, matches, profile, progress, cleanup_errors)
                completed.append(layer)
                progress.active_layer = ""
                progress.completed_in_layer = 0

    def run(self, request: AlignFrameRequest) -> AlignFrameResult:
        job, step, layer = request.job.strip(), request.step.strip(), request.frame_layer.strip()
        if not (job and step and layer):
            return AlignFrameResult(False, message="请提供有效的工单、Step 和模板图层。")
        if request.pcs_count is not None and request.pcs_count < 0:
            return AlignFrameResult(False, message="PCS 数量不能为负数。")
        client = self._client
        com = client.checked_com
        cleanup_errors: List[str] = []
        failure = ""
        moved_delta = 0.0
        stretched = 0
        progress = _TextProgress()
        try:
            context, profile, text_by_layer = self._inspect(job, step, layer, request)
            if profile is None or not context.ready:
                return AlignFrameResult(False, message=context.error_message)
            need_align = not context.already_aligned
            need_spec = request.update_spec_text and bool(context.spec_text_layers)
            need_break = request.break_top_text and bool(context.break_text_layers)
            if not (need_align or need_spec or need_break):
                return AlignFrameResult(True, message="模板框高度已与当前 PNL 一致，且无需更新文字。")

            entity = f"{job}/{step}/{layer}"
            box = self._selection_box(entity, profile, context) if need_align else None
            client.open_step(job, step)
            with client.metric_units(cleanup_errors), client.preserve_editor_state(cleanup_errors):
                try:
                    if box is not None:
                        com("sel_clear_feat")
                        com("filter_reset", filter_name="popup")
                        com("affected_layer", mode="all", affected="no")
                        com("affected_layer", mode="board", affected="yes")
                        com("display_layer", name=layer, display="yes", number=1)
                        com("work_layer", name=layer)
                        com("affected_layer", name=layer, mode="single", affected="yes")
                        self._select_rectangle(box)
                        com("sel_move", dx=0, dy=_coord(context.delta_y))
                        moved_delta = context.delta_y
                        com("sel_clear_feat")

                        candidates = self._read_verticals(entity, profile.ymin)
                        post_lines = _at_template_top(candidates, context.template_ymax)
                        if not post_lines:
                            raise RuntimeError(f"上半区已移动，但在 {layer} 层未重新定位到待调整的贯穿竖线，请检查图层。")
                        if len(post_lines) != len(context.vertical_lines):
                            raise RuntimeError(f"上半区已移动，但 {layer} 层贯穿竖线数量发生变化，请检查图层。")
                        com("filter_reset", filter_name="popup")
                        com("filter_set", filter_name="popup", update_popup="no", feat_types="line")
                        for item in post_lines:
                            self._redraw_vertical(layer, item, profile.ymax, cleanup_errors)
                            stretched += 1
                    if need_spec or need_break:
                        self._process_text_layers(context, profile, request, text_by_layer, progress, cleanup_errors)
                finally:
                    self._cleanup(cleanup_errors)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("模板框对齐失败")
            failure = f"模板框对齐失败：{exc}"

        messages = []
        if moved_delta:
            if failure:
                messages.append(f"已平移上半区 {moved_delta:+g} mm，已调整 {stretched} 条竖框线")
            else:
                messages.append(f"模板框已对齐至 {context.profile_height:g} mm"
                                f"（移动 {moved_delta:+g} mm，已调整 {stretched} 条竖框线）")
        if progress.updated_layers:
            messages.append(f"已更新 {len(progress.updated_layers)} 层规格文字（{'、'.join(progress.updated_layers)}）")
        if progress.broken_layers:
            messages.append(f"已打散并转焊盘 {len(progress.broken_layers)} 层顶边文字（{'、'.join(progress.broken_layers)}）")
        if progress.spec_text:
            messages.append(f"已写入规格文字：{progress.spec_text}")
        if progress.skipped_layers:
            messages.append(f"未能确认待处理文字，已跳过 {'、'.join(progress.skipped_layers)}")

        ok = not (failure or cleanup_errors)
        if not ok:
            details = messages
            messages = [failure] if failure else []
            if cleanup_errors:
                messages.append("收尾失败：" + "、".join(cleanup_errors))
            if progress.active_layer:
                details.append(f"{progress.active_layer} 层{progress.active_action}已完成 {progress.completed_in_layer} 条")
            if details:
                messages.append("；".join(details) + "，请核对现场后再执行。")
        return AlignFrameResult(ok, moved_delta, stretched, "\n".join(messages) if not ok else "；".join(messages),
                                tuple(progress.updated_layers), tuple(progress.broken_layers), progress.spec_text)
