"""按钻孔刀径计算并写入尾孔。"""

from __future__ import annotations

import logging
import math
from typing import Iterable, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    EndholeContext, EndholePlacement, EndholeRequest, EndholeResult, EndholeServiceProtocol,
)

logger = logging.getLogger(__name__)


def _valid_sizes(values: Iterable[float]) -> Tuple[float, ...]:
    return tuple(sorted({value for value in values if math.isfinite(value) and value > 0}))


def calculate_placements(tool_sizes_um: Iterable[float], start_x: float = 20.0,
                         start_y: float = -10.0, gap_mm: float = 1.0,
                         direction: str = "horizontal") -> Tuple[EndholePlacement, ...]:
    if direction not in ("horizontal", "vertical"):
        raise ValueError("尾孔方向必须为 horizontal 或 vertical。")
    sizes = _valid_sizes(tool_sizes_um)
    x, y = round(start_x, 6), round(start_y, 6)
    placements = []
    for index, size in enumerate(sizes):
        if index:
            distance = (sizes[index - 1] + size) / 2000.0 + gap_mm
            if direction == "horizontal":
                x = round(x + distance, 6)
            else:
                y = round(y + distance, 6)
        placements.append(EndholePlacement(f"r{size:g}", size, x, y))
    return tuple(placements)


class EndholeService(EndholeServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
        self._job = job
        self._step = step

    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        info = self._client.do_info(f"-t layer -e {job}/{step}/{drill_layer} -d TOOL -o break_sr", units="mm")
        values = info.get("gTOOLdrill_size")
        raw = values if isinstance(values, list) else [values] if isinstance(values, str) else []
        numbers = []
        for value in raw:
            try:
                numbers.append(float(value))
            except (TypeError, ValueError):
                continue
        return _valid_sizes(numbers)

    def load_context(self) -> EndholeContext:
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的加尾孔工单和 Step。")
        steps, layers = client.list_steps(job), client.list_layers(job)
        tables = []
        for layer in layers:
            if layer.layer_type == "drill":
                try:
                    tables.append((layer.name, self.load_tools(job, step, layer.name)))
                except (OSError, RuntimeError, ValueError):
                    logger.warning("预读 %s 刀具失败，选层时重试", layer.name, exc_info=True)
        return EndholeContext(job, step, steps, layers, tools_by_layer=tuple(tables))

    def apply(self, request: EndholeRequest) -> EndholeResult:
        job, step, layer = request.job.strip(), request.step.strip(), request.drill_layer.strip()
        if not job or not step or not layer:
            return EndholeResult(False, layer, message="请提供工单、Step 和目标钻孔层。")
        if (not all(math.isfinite(value) for value in (request.start_x, request.start_y, request.gap_mm))
                or request.gap_mm <= 0 or request.direction not in ("horizontal", "vertical")):
            return EndholeResult(False, layer, message="请提供有限坐标、正间距和有效的排布方向。")

        client = self._client
        written = 0
        cleanup_errors = []
        failure = ""
        try:
            if step not in client.list_steps(job):
                return EndholeResult(False, layer, message=f"工单 {job} 中不存在 Step {step}。")
            if layer not in {item.name for item in client.list_layers(job) if item.layer_type == "drill"}:
                return EndholeResult(False, layer, message=f"Step {step} 中不存在钻孔层 {layer}。")
            tools = self.load_tools(job, step, layer)
            placements = calculate_placements(tools, request.start_x, request.start_y, request.gap_mm, request.direction)
            if not placements:
                return EndholeResult(False, layer, message=f"图层 {layer} 未检测到有效钻孔刀径。")

            client.open_step(job, step)
            com = client.checked_com
            with client.metric_units(cleanup_errors), client.preserve_editor_state(cleanup_errors):
                com("clear_layers")
                with client.isolated_layer_scope(
                    layer, work_layer=layer, clear_selection=False, restore_state=False, errors=cleanup_errors,
                ):
                    try:
                        com("cur_atr_reset")
                        com("cur_atr_set", attribute=".drill_first_last", option="last")
                        for p in placements:
                            com("add_pad", xscale=1, symbol=p.symbol, nx=1, yscale=1, mirror="no", dx=0,
                                angle=0, x=f"{p.x:g}", y=f"{p.y:g}", ny=1, dy=0, polarity="positive", attributes="yes")
                            written += 1
                    finally:
                        try:
                            com("cur_atr_reset")
                        except (RuntimeError, OSError) as exc:
                            logger.exception("尾孔写入收尾失败")
                            cleanup_errors.append(str(exc))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("写入尾孔失败")
            failure = f"写入尾孔失败：{exc}"

        if failure or cleanup_errors:
            messages = [message for message in (failure, *cleanup_errors) if message]
            if written:
                messages.append(f"{layer} 已确认写入 {written} 颗尾孔，请核对后再执行。")
            return EndholeResult(False, layer, message="\n".join(messages))
        return EndholeResult(True, layer, placements, f"已向 {layer} 写入 {written} 颗尾孔")
