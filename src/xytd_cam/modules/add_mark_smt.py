"""按当前板框在四角添加 MARK 点和 SMT 定位孔。"""

from __future__ import annotations

import logging
from dataclasses import replace
from math import isfinite
from typing import Iterator, List, NamedTuple, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    AddMarkSmtServiceProtocol,
    LayerMeta,
    MarkSmtCorner,
    MarkSmtLayerTarget,
)

logger = logging.getLogger(__name__)
_NO_PROFILE = "当前 Step 未定义有效的板框外形（Profile），无法自动计算四角坐标。"
_NO_TARGETS = "当前工单未命中任何目标图层（f01/t/b/ct/cb/ym-1/ym-2/gko/mk），无法执行。"
_LAYER_SPECS = (
    ("copper", "t", "donut_r3200x2900", "donut_r2000x1000", True),
    ("copper", "b", "donut_r3200x2900", "donut_r2000x1000", True),
    ("solder_mask", "ct", "r2500", "r1500", False),
    ("solder_mask", "cb", "r2500", "r1500", False),
    ("emi", "ym-1", "r2500", "r2500", False),
    ("emi", "ym-2", "r2500", "r2500", False),
    ("outline", "gko", "r2000", "r1000", False),
    ("outline", "mk", "r2000", "r1000", False),
)


class _Label(NamedTuple):
    text: str
    x: float
    y: float
    x_size: float
    y_size: float
    w_factor: float
    angle: int


def resolve_targets(layers: Sequence[LayerMeta]) -> Tuple[MarkSmtLayerTarget, ...]:
    by_lower = {layer.name.lower(): layer.name for layer in layers}
    drill = by_lower.get("f01")
    if drill is None:
        drill = next((layer.name for layer in layers if layer.layer_type.strip().lower() == "drill"), None)
    return (MarkSmtLayerTarget("drill", drill or "f01", drill is not None, "r2000"),) + tuple(
        MarkSmtLayerTarget(role, by_lower.get(name, name), name in by_lower, smt, mark, add_labels)
        for role, name, smt, mark, add_labels in _LAYER_SPECS
    )


def calculate_corners(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    *,
    edge_side: str = "left_right",
    edge_x_mm: float = 2.5,
    edge_y_mm: float = 2.5,
    mark_spacing_mm: float = 5.0,
    asymmetric_offset_mm: float = 5.0,
) -> Tuple[MarkSmtCorner, ...]:
    width, height = xmax - xmin, ymax - ymin
    if not all(isfinite(size) and size > 0 for size in (width, height)):
        raise ValueError(_NO_PROFILE)
    if edge_side not in ("left_right", "top_bottom"):
        raise ValueError("请选择左右工艺边或上下工艺边。")

    spacing, offset = mark_spacing_mm, asymmetric_offset_mm
    if not all(isfinite(value) for value in (edge_x_mm, edge_y_mm, spacing, offset)):
        raise ValueError("边距、MARK 间距和防呆偏移必须为有限数值。")
    if edge_x_mm <= 0 or edge_y_mm <= 0:
        raise ValueError("X / Y 边距必须大于 0 mm。")
    if spacing <= 0:
        raise ValueError("MARK 距 SMT 间距必须大于 0 mm。")
    if offset < 0:
        raise ValueError("右下角防呆偏移不能为负数。")
    if 2 * edge_x_mm >= width:
        raise ValueError(f"X 边距过大（2 × {edge_x_mm:g} ≥ 板宽 {width:g} mm）。")
    if 2 * edge_y_mm >= height:
        raise ValueError(f"Y 边距过大（2 × {edge_y_mm:g} ≥ 板高 {height:g} mm）。")

    horizontal = edge_side == "top_bottom"
    if horizontal and 2 * (edge_x_mm + spacing) + offset >= width:
        raise ValueError(f"上下工艺边参数超出板宽 {width:g} mm。")
    if not horizontal and 2 * (edge_y_mm + spacing) + offset >= height:
        raise ValueError(f"左右工艺边参数超出板高 {height:g} mm。")

    left, right = xmin + edge_x_mm, xmax - edge_x_mm
    bottom, top = ymin + edge_y_mm, ymax - edge_y_mm
    positions = (("BL", "左下", left, bottom), ("TL", "左上", left, top),
                 ("TR", "右上", right, top), ("BR", "右下", right, bottom))
    corners = []
    for corner, label, x, y in positions:
        asymmetric = corner == "BR" and offset > 0
        mark_x, mark_y = x, y
        if horizontal:
            mark_x = x + spacing if corner in ("BL", "TL") else x - spacing
            if asymmetric:
                mark_x -= offset
        else:
            mark_y = y + spacing if corner in ("BL", "BR") else y - spacing
            if asymmetric:
                mark_y += offset
        if asymmetric:
            label += "（防呆）"
        corners.append(MarkSmtCorner(corner, label, round(x, 6), round(y, 6),
                                     round(mark_x, 6), round(mark_y, 6), asymmetric))
    return tuple(corners)


def calculate_labels(corners: Sequence[MarkSmtCorner], edge_side: str) -> Tuple[_Label, ...]:
    labels = []
    for corner in corners:
        if edge_side == "top_bottom":
            left = corner.corner in ("BL", "TL")
            smt_x, smt_y = corner.smt_x + (2.4 if left else -3.2), corner.smt_y + 1.1
            mark_x, mark_y = corner.mark_x + (1.51 if left else -2.51), corner.mark_y - 0.5
            angle = 90
        else:
            bottom = corner.corner in ("BL", "BR")
            smt_x, smt_y = corner.smt_x - 1.1, corner.smt_y + (2.15 if bottom else -2.95)
            mark_x, mark_y = corner.mark_x - 0.5, corner.mark_y + (1.51 if bottom else -2.51)
            angle = 0
        labels.extend((
            _Label("SMT", round(smt_x, 6), round(smt_y, 6), 0.8, 0.8, 0.42651, angle),
            _Label("M", round(mark_x, 6), round(mark_y, 6), 1.0, 1.0, 0.49213, 0),
        ))
    return tuple(labels)


def _coord(value: float) -> str:
    return f"{value:.15g}"


class AddMarkSmtService(AddMarkSmtServiceProtocol):
    def __init__(self, client: GenesisClient) -> None:
        self._client = client
        self._job: Optional[str] = None

    def _inspect(self, job: str, step: str) -> AddMarkSmtContext:
        targets = resolve_targets(self._client.list_layers(job))
        steps = self._safe_list_steps(job, step)
        context = AddMarkSmtContext(job, step, targets=targets, steps=steps)
        info = self._client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
        try:
            xmin, ymin, xmax, ymax = (
                float(info[f"gPROF_LIMITS{field}"]) for field in ("xmin", "ymin", "xmax", "ymax")
            )
        except (KeyError, TypeError, ValueError):
            return replace(context, error_message=_NO_PROFILE)
        if not all(isfinite(size) and size > 0 for size in (xmax - xmin, ymax - ymin)):
            return replace(context, error_message=_NO_PROFILE)
        context = replace(context, profile_xmin=xmin, profile_ymin=ymin, profile_xmax=xmax, profile_ymax=ymax)
        if not context.matched_layers:
            return replace(context, error_message=_NO_TARGETS)
        warning = ""
        if not context.is_set_step:
            warning = f"当前 Step 为 {step}（非 set），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
        return replace(context, ready=True, warning_message=warning)

    def load_context(self, step: Optional[str] = None) -> AddMarkSmtContext:
        job = self._job or ""
        target_step = step.strip() if step else ""
        try:
            if target_step:
                if not job:
                    job, _ = self._client.resolve_context()
                    self._job = job
                return self._inspect(job, target_step)
            job, current_step = self._client.resolve_context()
            self._job = job
            target_step = current_step
            return self._inspect(job, current_step)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取 MARK/SMT 执行条件失败")
            return AddMarkSmtContext(job, target_step, error_message=str(exc))

    def _safe_list_steps(self, job: str, step: str) -> tuple[str, ...]:
        try:
            steps = self._client.list_steps(job)
            return steps if steps else (step,)
        except (OSError, RuntimeError, ValueError):
            return (step,)

    def _write_layer(
        self, target: MarkSmtLayerTarget, corners: Tuple[MarkSmtCorner, ...], labels: Tuple[_Label, ...],
        cleanup_errors: List[str],
    ) -> Iterator[None]:
        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            target.layer_name, work_layer=target.layer_name, clear_selection=False, restore_state=False,
            errors=cleanup_errors,
        ):
            com("clear_layers")
            com("display_layer", number=1, name=target.layer_name, display="yes")
            com("cur_atr_reset")

            for symbol, points in (
                (target.smt_symbol, ((corner.smt_x, corner.smt_y) for corner in corners)),
                (target.mark_symbol, ((corner.mark_x, corner.mark_y) for corner in corners)),
            ):
                if not symbol:
                    continue
                for x, y in points:
                    com("add_pad", attributes="no", x=_coord(x), y=_coord(y), symbol=symbol, polarity="positive",
                        angle=0, mirror="no", nx=1, ny=1, dx=0, dy=0, xscale=1, yscale=1)
                    yield
            if target.add_labels:
                for label in labels:
                    com("add_text", attributes="no", type="string", x=_coord(label.x), y=_coord(label.y),
                        text=label.text, x_size=_coord(label.x_size), y_size=_coord(label.y_size),
                        w_factor=_coord(label.w_factor), polarity="positive", angle=label.angle,
                        mirror="no", fontname="simple", ver=1)
                    yield

    def _cleanup(self, errors: List[str]) -> None:
        try:
            self._client.checked_com("cur_atr_reset")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("MARK/SMT 收尾命令 cur_atr_reset 失败")
            errors.append(f"cur_atr_reset：{exc}")

    def run(self, request: AddMarkSmtRequest) -> AddMarkSmtResult:
        job, step = request.job.strip(), request.step.strip()
        if not (job and step):
            return AddMarkSmtResult(False, message="请提供有效的工单和 Step。")

        client = self._client
        skipped_layers: Tuple[str, ...] = ()
        corners: Tuple[MarkSmtCorner, ...] = ()
        try:
            context = self._inspect(job, step)
            skipped_layers = context.missing_layers
            if not context.ready:
                return AddMarkSmtResult(False, skipped_layers=skipped_layers, message=context.error_message)
            corners = calculate_corners(
                context.profile_xmin, context.profile_ymin, context.profile_xmax, context.profile_ymax,
                edge_side=request.edge_side, edge_x_mm=request.edge_x_mm, edge_y_mm=request.edge_y_mm,
                mark_spacing_mm=request.mark_spacing_mm, asymmetric_offset_mm=request.asymmetric_offset_mm,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            return AddMarkSmtResult(False, skipped_layers=skipped_layers, message=str(exc))

        labels = calculate_labels(corners, request.edge_side) if request.include_labels else ()
        cleanup_errors: List[str] = []
        written_counts = {}
        layer_name = ""
        failure = ""
        try:
            client.open_step(job, step)
            with client.metric_units(cleanup_errors), client.preserve_editor_state(cleanup_errors):
                try:
                    for target in context.targets:
                        if not target.exists:
                            continue
                        layer_name = target.layer_name
                        for _ in self._write_layer(target, corners, labels, cleanup_errors):
                            written_counts[layer_name] = written_counts.get(layer_name, 0) + 1
                finally:
                    self._cleanup(cleanup_errors)
                layer_name = ""
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("添加 MARK/SMT 失败")
            location = f"（{layer_name} 层）" if layer_name else ""
            failure = f"添加 MARK/SMT 失败{location}：{exc}"

        written_layers = tuple(written_counts)
        total_features = sum(written_counts.values())
        if failure or cleanup_errors:
            messages = [failure] if failure else []
            if cleanup_errors:
                messages.append("收尾失败：" + "、".join(cleanup_errors))
            if written_layers or layer_name:
                confirmed = "、".join(written_layers) or "无"
                messages.append(f"已确认写入图层：{confirmed}，共 {total_features} 个图元，请核对现场后再执行。")
            return AddMarkSmtResult(False, written_layers, skipped_layers, corners, total_features, "\n".join(messages))

        message = f"MARK/SMT 已写入 {len(written_layers)} 个图层，共 {total_features} 个图元。"
        if skipped_layers:
            message += " 缺失图层已跳过：" + "、".join(skipped_layers) + "。"
        return AddMarkSmtResult(True, written_layers, skipped_layers, corners, total_features, message)
