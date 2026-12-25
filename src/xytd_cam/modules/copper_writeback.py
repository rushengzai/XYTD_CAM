"""网格互转和铜皮圆滑的单层保护。备份范围、原图移除和恢复策略由各工艺决定。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional

from xytd_cam.core.genesis_client import GenesisClient, info_lines
from xytd_cam.modules.copper_common import (
    COPY_OTHER,
    get_select_count,
    require_copper_targets,
    require_selection_count,
    stop_on_cleanup,
    verify_active_context,
    verify_write_scope,
)
from xytd_cam.modules.origin_snapshots import (
    LayerDigest,
    LayerSnapshot,
    layer_digest_from_lines,
    layer_snapshot_from_lines,
    snapshot_digest,
    snapshot_digest_chain,
)


def select_features(client: GenesisClient, types: str) -> int:
    client.checked_com("sel_multi_feat", operation="select", feat_types=types, include_syms="")
    return get_select_count(client)


def same_snapshot(left: LayerSnapshot, right: LayerSnapshot) -> bool:
    # 顺序未变时直接比较完整图元，换序时仍须保持连续同极性分组。
    return left == right or left.digest() == right.digest()


def remaining_snapshot(original: LayerSnapshot, selected: LayerSnapshot) -> LayerSnapshot:
    """只移除选中图元，保留其余图元的极性顺序和重数。"""
    remove = Counter(selected.geometry)
    available = Counter(original.geometry)
    if any(available[item] != count for item, count in remove.items()):
        raise RuntimeError("选区与原层不一致或包含无法区分的重叠图元，已停止写回。")
    kept = tuple(item for item in original.geometry if item not in remove)
    return LayerSnapshot(len(kept), kept)


def surface_snapshot(original: LayerSnapshot) -> LayerSnapshot:
    surfaces = tuple(item for item in original.geometry if item[0][0][0] == "S")
    return LayerSnapshot(len(surfaces), surfaces)


@dataclass
class CopperLayer:
    """隔离加工期间按原图、选区、保留图元和产物依次核验写入范围。"""

    client: GenesisClient
    job: str
    step: str
    work: str
    action: str
    notes: List[str]
    errors: List[str]
    temps: List[str] = field(default_factory=list, init=False)
    count: int = field(default=0, init=False)
    attempted: bool = field(default=False, init=False)

    def _active(self) -> None:
        verify_active_context(self.client, self.job, self.step, check_step=True)

    def _guard(self, layer: str) -> None:
        verify_write_scope(self.client, self.job, self.step, (layer,), work=layer)

    def _snapshot(self, layer: str, *, selection_count: Optional[int] = None) -> LayerSnapshot:
        entity = f"{self.job}/{self.step}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selection_count is not None else "")
        with info_lines(self.client, args, units="mm") as lines:
            snapshot = layer_snapshot_from_lines(lines, entity)
        if selection_count is not None:
            count = selection_count
        else:
            hist = self.client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            count = hist.get("gFEAT_HISTtotal")
        if str(snapshot.count) != str(count):
            raise RuntimeError(f"{layer} 图元数量与回读不一致，已停止处理。")
        return snapshot

    def _digest(self, layer: str, *, selection_count: Optional[int] = None) -> LayerDigest:
        entity = f"{self.job}/{self.step}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selection_count is not None else "")
        with info_lines(self.client, args, units="mm") as lines:
            digest = layer_digest_from_lines(lines, entity)
        if selection_count is not None:
            count = selection_count
        else:
            hist = self.client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            count = hist.get("gFEAT_HISTtotal")
        if str(digest.count) != str(count):
            raise RuntimeError(f"{layer} 图元数量与回读不一致，已停止处理。")
        return digest

    def _check_source(self, original: LayerSnapshot) -> None:
        self._active()
        require_copper_targets(self.client, self.job, self.action, (self.work,))
        if self._digest(self.work) != snapshot_digest(original):
            raise RuntimeError(f"原层 {self.work} 图元已变化，已停止写回。")

    def _check_selection(self, selected: LayerSnapshot, *, partial: bool = False) -> None:
        """紧邻删除或移出前复核原选区。局部模式必须沿用现场选择。"""
        count = get_select_count(self.client) if partial else select_features(self.client, "surface")
        self._guard(self.work)
        actual = self._digest(self.work, selection_count=count)
        if actual != snapshot_digest(selected):
            raise RuntimeError(
                f"原层 {self.work} 选区已变化（预期 {selected.count} 处，当前 {actual.count} 处），已中止写回。"
            )
        require_selection_count(self.client, count)

    def _append_product(self, output: str, types: str, retained: LayerSnapshot,
                        product: LayerSnapshot, *, failure: str) -> None:
        with stop_on_cleanup(self.errors), self.client.isolated_layer_scope(
            output, work_layer=output, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._check_source(retained)
            count = select_features(self.client, types)
            self._guard(output)
            if self._digest(output, selection_count=count) != snapshot_digest(product):
                raise RuntimeError(failure)
            require_selection_count(self.client, count)
            self.client.checked_com("sel_copy_other", target_layer=self.work, **COPY_OTHER)

    def _verify_result(self, retained: LayerSnapshot, product: LayerSnapshot, *, failure: str) -> None:
        self._active()
        if self._digest(self.work) != snapshot_digest_chain(retained, product):
            raise RuntimeError(failure)
