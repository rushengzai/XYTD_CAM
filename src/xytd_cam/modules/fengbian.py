"""执行 2 层或 4 层封边。"""

from __future__ import annotations

import logging
from typing import List, Optional, Set, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    FengbianContext, FengbianLayerStatus, FengbianRequest, FengbianResult, FengbianServiceProtocol,
)

logger = logging.getLogger(__name__)

_LayerPairs = Tuple[Tuple[str, str, str], ...]
_TOP = ("t", "t++", "gtl")
_BOTTOM = ("b", "b++", "gbl")
_MODES = {
    "2l": ("2 层封边", (_TOP, _BOTTOM)),
    "4l": ("4 层封边", (_TOP, ("2", "2++", "l2"), ("3", "3++", "l3"), _BOTTOM)),
}
_SR_FILL = dict(
    polarity="positive", step_margin_x=1, step_margin_y=1.5,
    step_max_dist_x=2540, step_max_dist_y=2540, sr_margin_x=0.3, sr_margin_y=0.3,
    sr_max_dist_x=0, sr_max_dist_y=0, nest_sr="yes", stop_at_steps="", consider_feat="no",
    consider_drill="no", consider_rout="no", dest="affected_layers", attributes="no",
    use_profile="use_profile",
)


def _mode_config(mode: str) -> Tuple[str, _LayerPairs]:
    try:
        return _MODES[mode]
    except KeyError:
        raise ValueError(f"不支持的封边模式：{mode}") from None


class FengbianService(FengbianServiceProtocol):
    def __init__(
        self, client: GenesisClient, mode: str = "2l", job: Optional[str] = None,
        step: Optional[str] = None,
    ) -> None:
        _mode_config(mode)
        self._client = client
        self._mode = mode
        self._job = job
        self._step = step

    def _context(self, job: str, step: str, mode: str, names: Set[str]) -> FengbianContext:
        title, pairs = _mode_config(mode)
        layers = tuple(
            FengbianLayerStatus(source, temp, target, source in names, target in names)
            for source, temp, target in pairs
        )
        return FengbianContext(job, step, mode, title, layers)

    def load_context(self) -> FengbianContext:
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的封边工单和 Step。")
        return self._context(job, step, self._mode, {layer.name for layer in client.list_layers(job)})

    def run_if_ready(self) -> Tuple[FengbianContext, Optional[FengbianResult]]:
        context = self.load_context()
        if context.missing_layers:
            return context, None
        return context, self.run(FengbianRequest(context.job, context.step, context.mode))

    def _apply(self, pairs: Tuple[FengbianLayerStatus, ...], created: List[str], cleanup_errors: List[str]) -> None:
        com = self._client.checked_com
        com("affected_layer", affected="no", mode="all")
        com("clear_layers")
        com("display_layer", name="t", display="yes", number=1)
        com("work_layer", name="t")
        com("display_sr", display="yes")
        for pair in pairs:
            com("flatten_layer", source_layer=pair.source_layer, target_layer=pair.temp_layer, selective="no")
            created.append(pair.temp_layer)
        com("display_layer", name="t", display="no", number=1)
        targets = tuple(pair.target_layer for pair in pairs)
        with self._client.isolated_layer_scope(
            targets, clear_selection=False, restore_state=False, errors=cleanup_errors,
        ):
            com("sel_delete")
            com("sr_fill", **_SR_FILL)
            for pair in reversed(pairs):
                com("merge_layers", source_layer=pair.temp_layer, dest_layer=pair.target_layer, invert="yes")

    def run(self, request: FengbianRequest) -> FengbianResult:
        job, step, mode = request.job.strip(), request.step.strip(), request.mode
        title, _ = _mode_config(mode)
        if not job or not step:
            return FengbianResult(False, mode, message="未提供有效的封边工单和 Step。")
        client = self._client
        created: List[str] = []
        cleanup_errors: List[str] = []
        failure = ""
        try:
            names = {layer.name for layer in client.list_layers(job)}
            context = self._context(job, step, mode, names)
            if context.missing_layers:
                missing = ", ".join(context.missing_layers)
                return FengbianResult(False, mode, message=f"当前 STEP 缺少必需图层：{missing}")

            client.open_step(job, step)
            with client.metric_units(cleanup_errors), client.preserve_editor_state(cleanup_errors):
                stale = client.delete_layers_quietly((pair.temp_layer for pair in context.pairs), known_existing=names)
                if stale:
                    raise RuntimeError("临时层预清理失败：" + "、".join(stale))
                try:
                    self._apply(context.pairs, created, cleanup_errors)
                finally:
                    cleanup_errors.extend(client.delete_layers_quietly(created))
                    try:
                        client.checked_com("clear_layers")
                    except (OSError, RuntimeError) as exc:
                        cleanup_errors.append(f"清除显示图层：{exc}")
                client.checked_com("display_layer", name="gtl", display="yes", number=1)
        except (OSError, RuntimeError) as exc:
            logger.exception("%s失败", title)
            failure = f"{title}失败：{exc}"

        if cleanup_errors:
            cleanup_message = "收尾失败：" + "、".join(cleanup_errors)
            failure = f"{failure}\n{cleanup_message}" if failure else cleanup_message
        if failure:
            return FengbianResult(False, mode, message=failure)
        targets = tuple(pair.target_layer for pair in context.pairs)
        return FengbianResult(True, mode, targets, f"{title}完成")
