"""单只处理铜皮工具：圆滑铜皮（smooth_copper）。

采用“先复制加工、确认非空后再移出原层铜皮至隔离备份层并写回”的不丢铜设计：
- 加工阶段完全在独立临时层（xytd_smt_tmp_<layer>）上执行，任一步异常时原层零改动；
- 写回阶段先将原层 surface 移入独立备份层（xytd_smt_bak_<layer>），仅在确认新圆滑铜皮
  成功写回并复核一致后才清理备份层；写回中途失败时绝不删除备份层，并在报错与备注中明确提示。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    CONTOURIZE,
    COPY_OTHER,
    CROSS_FILL,
    DEFAULT_SMOOTH_MODE,
    MOVE_OTHER,
    cleanup_layers,
    ensure_layers_absent,
    normalize_layers,
    require_copper_targets,
    require_selection_count,
    stop_on_cleanup,
    validate_command_tokens,
)
from xytd_cam.modules.copper_writeback import (
    CopperLayer, remaining_snapshot, same_snapshot, select_features, surface_snapshot,
)
from xytd_cam.modules.origin_translation import LayerSnapshot
from xytd_cam.ui.contracts import CopperRequest

SMOOTH_MODE_SIZES: Dict[str, str] = {
    "small": "100",
    "medium": "200",
    "large": "300",
}

_SMOOTH_FILL_TEMPLATE = {
    key: CROSS_FILL[key] for key in (
        "type", "origin_type", "solid_type", "std_type", "min_brush", "use_arcs", "symbol",
        "dx", "dy", "std_angle", "std_indent", "break_partial", "cut_prims", "outline_draw", "outline_invert",
    )
}

_ERRORS = (RuntimeError, OSError, EOFError, ValueError)
_RESULT_TYPES = "surface;line;arc;pad"

__all__ = [
    "SMOOTH_MODE_SIZES",
    "build_smooth_fill_params",
    "run_smooth_action",
    "smooth_parameters",
]


def build_smooth_fill_params(size: str) -> Dict[str, str]:
    """按录制口径构造圆滑铜皮交叉填充参数（线宽/步距/外框均为 S）。"""
    return dict(_SMOOTH_FILL_TEMPLATE, std_line_width=size, std_step_dist=size, outline_width=size)


def smooth_parameters(request: CopperRequest) -> Tuple[str, str]:
    """校验圆滑模式枚举并返回 (mode, size_um)。"""
    mode = (request.smooth_mode or DEFAULT_SMOOTH_MODE).strip()
    size = SMOOTH_MODE_SIZES.get(mode)
    if size is None:
        raise ValueError(f"圆滑铜皮模式无效（仅支持 small / medium / large）：{mode}")
    return mode, size


@dataclass
class _SmoothLayer(CopperLayer):
    """单层圆滑铜皮状态机：隔离加工、验证产物、备份移出与安全写回。"""

    @property
    def temp(self) -> str:
        return f"xytd_smt_tmp_{self.work}"

    @property
    def backup(self) -> str:
        return f"xytd_smt_bak_{self.work}"

    def _capture(self) -> Optional[Tuple[LayerSnapshot, LayerSnapshot]]:
        client, work = self.client, self.work
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            work, work_layer=work, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._active()
            count = select_features(client, "surface")
            if not count:
                self.notes.append(f"图层 {work} 无可圆滑铜皮（surface），已跳过。")
                return None
            original = self._snapshot(work)
            selected = self._snapshot(work, selection_count=count)
            if not same_snapshot(selected, surface_snapshot(original)):
                raise RuntimeError(f"图层 {work} 选区与 surface 图元不符，已停止圆滑。")
            self._active()
            ensure_layers_absent(client, self.job, (self.temp,), "圆滑临时层")
            self.temps.append(self.temp)
            self._guard(work)
            require_selection_count(client, count)
            client.checked_com("sel_copy_other", target_layer=self.temp, **COPY_OTHER)
            if not same_snapshot(self._snapshot(self.temp), selected):
                raise RuntimeError(f"图层 {work} 复制到临时层 {self.temp} 后图元不一致，已停止圆滑。")
            self.count = count
            return original, selected

    def _smooth(self, size: str) -> LayerSnapshot:
        client = self.client
        fill = build_smooth_fill_params(size)
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            self.temp, work_layer=self.temp, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._guard(self.temp)
            client.checked_com("fill_params", **fill)
            client.checked_com("sel_fill")
            client.checked_com("sel_resize", size=size, corner_ctl="no")
            client.checked_com("sel_contourize", **CONTOURIZE)
            client.checked_com("sel_resize", size=f"-{size}", corner_ctl="no")
            client.checked_com("sel_clear_feat")
            out_count = select_features(client, _RESULT_TYPES)
            if not out_count:
                raise RuntimeError(f"临时层 {self.temp} 未生成有效圆滑铜皮，已中止写回以保护原层 {self.work}。")
            product = self._snapshot(self.temp)
            if out_count != product.count:
                raise RuntimeError(f"临时层 {self.temp} 存在未选中的圆滑产物，已停止写回。")
            return product

    def _writeback(self, original: LayerSnapshot, selected: LayerSnapshot, product: LayerSnapshot) -> None:
        client, work = self.client, self.work
        retained = remaining_snapshot(original, selected)
        self._active()
        matrix = require_copper_targets(client, self.job, "smooth_copper", (work,))
        ensure_layers_absent(client, self.job, (self.backup,), "圆滑备份层", matrix=matrix)

        verified = False
        try:
            with stop_on_cleanup(self.errors), client.isolated_layer_scope(
                work, work_layer=work, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=self.errors,
            ):
                self._check_source(original)
                self._check_selection(selected)
                self.attempted = True
                client.checked_com("sel_move_other", target_layer=self.backup, **MOVE_OTHER)

            if not same_snapshot(self._snapshot(self.backup), selected):
                raise RuntimeError(f"原层 {work} 铜皮备份复核不一致。")

            self._append_product(self.temp, _RESULT_TYPES, retained, product,
                                 failure=f"临时层 {self.temp} 产物已变化，已停止写回。")
            self._verify_result(retained, product, failure=f"{work} 写回圆滑铜皮复核不一致。")
            verified = True
        except _ERRORS as exc:
            if self.attempted and not verified and self.backup not in str(exc):
                raise RuntimeError(
                    f"{exc}（已保留原层铜皮备份 {self.backup}，请核对后人工恢复）"
                ) from exc
            raise
        finally:
            # 写回未确认时绝不删除备份层，彻底避免异常导致整板铜皮永久丢失。
            if self.attempted and not verified:
                self.notes.append(
                    f"{self.job}/{self.step}/{work} 写回未确认，已保留原层铜皮备份 {self.backup}，请核对后人工恢复。"
                )
            elif verified:
                self.temps.append(self.backup)

    def run(self, size: str) -> None:
        with stop_on_cleanup(self.errors):
            try:
                self._active()
                captured = self._capture()
                if captured is None:
                    return
                product = self._smooth(size)
                self._writeback(*captured, product)
            finally:
                cleanup_layers(self.client, self.job, self.temps, self.notes, self.errors, step=self.step)


def run_smooth_action(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行圆滑铜皮（smooth_copper），返回 (selected_count, attempted, failure)。"""
    try:
        _, size = smooth_parameters(request)
    except ValueError as exc:
        return 0, False, f"参数设置错误：{exc}"

    targets = normalize_layers(layers)
    if not targets:
        return 0, False, "请至少指定一个目标信号层。"

    total = 0
    attempted = False
    try:
        batch = [_SmoothLayer(client, job, step, work, "smooth_copper", notes, errors) for work in targets]
        reserved = [name for item in batch for name in (item.temp, item.backup)]
        validate_command_tokens(job, step, *targets, *reserved)
        matrix = require_copper_targets(client, job, "smooth_copper", targets)
        ensure_layers_absent(client, job, reserved, "圆滑临时层或备份层", matrix=matrix)
        for item in batch:
            try:
                item.run(size)
            finally:
                total += item.count
                attempted |= item.attempted
    except _ERRORS as exc:
        return total, attempted, str(exc)
    return total, attempted, ""
