"""模板框对齐的现场校验、框线写入和收尾保护。"""

from __future__ import annotations

import logging
from typing import Callable, List, Optional, Sequence

from xytd_cam.core.genesis_client import GenesisClient

from ._align_frame_geometry import HorizontalLine, VerticalLine
from .align_frame_plan import _coord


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
