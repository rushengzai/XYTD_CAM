"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import logging
import math
import os
from typing import Mapping

from xytd_cam.core.genesis_client import GenesisClient, Info
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgRequest, MakeDwgResult, MakeDwgServiceProtocol,
)

logger = logging.getLogger(__name__)
COLS_PER_ROW = 3
GAP_MM = 20.0
GKO_SYMBOL = "r10"


def _limits(info: Info) -> tuple[float, float, float, float]:
    try:
        xmin, xmax, ymin, ymax = (
            float(info["gLIMITS" + field]) for field in ("xmin", "xmax", "ymin", "ymax")
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Genesis 图层边界 LIMITS 缺失或无效：{exc}") from exc
    if not all(map(math.isfinite, (xmin, xmax, ymin, ymax))) or xmax < xmin or ymax < ymin:
        raise RuntimeError("Genesis 图层边界 LIMITS 无效。")
    return xmin, xmax, ymin, ymax


class MakeDwgService(MakeDwgServiceProtocol):
    def __init__(self, client: GenesisClient, job: str | None = None,
                 step: str | None = None, pid: int | None = None):
        self._client = client
        self._job = job
        self._step = step
        self._pid = os.getpid() if pid is None else pid

    def load_context(self) -> MakeDwgContext:
        client = self._client
        job, step = client.resolve_context(
            self._job, self._step,
            error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
        )
        client.checked_com("delete_unused_sym", job=job)
        layers = client.list_layers(job)
        if not any(layer.name == "gko" for layer in layers):
            raise RuntimeError("当前 STEP 缺少外形层 gko，无法生成单体图。")
        steps = self._safe_list_steps(job, step)
        return MakeDwgContext(job, step, layers, steps)

    def _safe_list_steps(self, job: str, step: str) -> tuple[str, ...]:
        try:
            steps = self._client.list_steps(job)
            return steps if steps else (step,)
        except (OSError, RuntimeError, ValueError):
            return (step,)

    def _create(self, layer: str) -> None:
        self._client.checked_com("create_layer", ins_layer="", layer=layer, context="misc",
                  polarity="positive", type="signal")

    def _clear(self) -> None:
        self._client.checked_com("affected_layer", affected="no", mode="all")
        self._client.checked_com("clear_layers")

    def _select(self, name: str, affected: str = "yes") -> None:
        self._client.checked_com("affected_layer", affected=affected, mode="single", name=name)

    def _copy(self, source: str, target: str, *, deselect: bool = True) -> None:
        self._select(source)
        self._client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        if deselect:
            self._select(source, "no")

    def _transform(self, operation: str, angle: int, cx: float, cy: float) -> None:
        self._client.checked_com("sel_transform", x_offset=0, mode="anchor", angle=angle, x_scale=1,
                  y_offset=0, y_scale=1, x_anchor=cx, oper=operation, duplicate="no", y_anchor=cy)

    def _bounds(self, base: str, layer: str) -> tuple[float, float, float, float]:
        return _limits(self._client.do_info(f"-t layer -e {base}/{layer} -d LIMITS", units="mm"))

    def _layout(self, request: MakeDwgRequest, output: str, tmp: str, outline: str,
                layers: Mapping[str, LayerMeta]) -> bool:
        base = f"{request.job}/{request.step}"
        self._create(tmp)
        self._copy("gko", outline)
        self._select(outline)
        self._client.checked_com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
        self._select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        rotate = ymax - ymin > xmax - xmin

        for index, name in enumerate(request.selected_layers):
            self._copy(name, tmp)
            self._copy(outline, tmp, deselect=False)
            self._clear()
            self._select(tmp)
            if layers[name].side == "bottom":
                self._transform("mirror", 0, cx, cy)
            if rotate:
                self._transform("rotate", 90, cx, cy)
            if layers[name].layer_type == "solder_mask":
                self._client.checked_com("sel_surf2outline", width=0)
            left, right, bottom, top = self._bounds(base, tmp)
            row, col = divmod(index, COLS_PER_ROW)
            dx = round(col * (right - left + GAP_MM), 6)
            dy = round(row * (top - bottom + GAP_MM), 6)
            self._select(tmp)
            self._client.checked_com("sel_move_other", rotation=0, x_anchor=0, dy=dy, mirror="none",
                      target_layer=output, dx=dx, invert="no", y_anchor=0, size=0)
            self._clear()
        return rotate

    def _cleanup(self, job: str, outline: str, tmp: str, layout_completed: bool) -> list[str]:
        client = self._client
        errors = []
        for command, params in (("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {})):
            try:
                client.checked_com(command, **params)
            except RuntimeError as exc:
                errors.append(str(exc))
        try:
            existing = None if layout_completed else {layer.name for layer in client.list_layers(job)}
            errors.extend(client.delete_layers_quietly((outline, tmp), known_existing=existing))
        except RuntimeError as exc:
            errors.append(f"查询临时层：{exc}")
        return errors

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        if not request.selected_layers:
            return MakeDwgResult(ok=False, message="未选择任何图层。")
        output = f"{request.step}-dwg"
        tmp, outline = str(self._pid), f"{self._pid}gko"
        client = self._client
        cleanup_errors = []
        try:
            layers = {layer.name: layer for layer in client.list_layers(request.job)}
            missing = [name for name in ("gko", *request.selected_layers) if name not in layers]
            if missing:
                return MakeDwgResult(False, output_layer=output, message=f"Step {request.step} 缺少图层：{', '.join(missing)}")
            if {output, tmp, outline}.intersection(request.selected_layers):
                return MakeDwgResult(False, output_layer=output, message="所选图层与输出层或临时层重名。")
            client.open_step(request.job, request.step)
            with client.metric_units(cleanup_errors):
                self._clear()
                stale = client.delete_layers_quietly((tmp, outline, output), known_existing=layers)
                if stale:
                    raise RuntimeError("图层预清理失败：" + "、".join(stale))
                self._create(output)
                complete = False
                try:
                    rotated = self._layout(request, output, tmp, outline, layers)
                    complete = True
                finally:
                    cleanup_errors.extend(self._cleanup(request.job, outline, tmp, complete))
                if not cleanup_errors:
                    client.checked_com("display_layer", number=1, name=output, display="yes")
                    client.checked_com("work_layer", name=output)
                    client.checked_com("zoom_home")
            if cleanup_errors:
                raise RuntimeError("单体图收尾未完成")
        except Exception as exc:
            logger.exception("生成 %s 失败", output)
            message = f"单体图生成失败：{exc}"
            if cleanup_errors:
                message += "\n请检查临时层：" + "；".join(cleanup_errors)
            return MakeDwgResult(ok=False, output_layer=output, message=message)
        return MakeDwgResult(ok=True, output_layer=output, processed_layers=tuple(request.selected_layers),
                             message="单体图生成完成", rotated_90=rotated)
