"""只在本次导出的临时层规范钻字圆孔，保留原图并复核临时状态。"""

from __future__ import annotations

import logging
from typing import Callable, List, Tuple

from xytd_cam.core.diagnostic_trace import note_stage
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.output_drl_checks import (
    _CANNED_TEXT_TARGET_SYM, _canned_text_pads_to_normalize, _count_feature_records,
)

logger = logging.getLogger("xytd_cam.modules.output_drl")
_DISCONNECT = (GenesisCommunicationError, OSError, EOFError)


class _ExportCleanup:
    """一次导出共用断连状态。未发出的恢复命令也要逐项告知操作者。"""

    def __init__(self, client: GenesisClient, errors: List[str]):
        self.client = client
        self.errors = errors
        self.disconnected = False

    def attempt(self, label, action, *args, **kwargs) -> None:
        if self.disconnected or self.client.communication_failed:
            self.errors.append(f"{label}（通信中断，未执行）")
            return
        try:
            action(*args, **kwargs)
        except Exception as exc:
            self.disconnected = isinstance(exc, _DISCONNECT) or self.client.communication_failed
            self.errors.append(f"{label}：{exc}")
            logger.error("钻带收尾失败，%s：%s", label, exc)


def _normalize_canned_text_pads(
    client: GenesisClient, set_units: Callable[[str], None],
    job: str, step: str, layer: str, temp: str, features: str,
    cleanup: _ExportCleanup, notes: List[str],
) -> Tuple[str, Tuple[str, ...]]:
    """仅在展平临时层上将 399~401 µm 非镀钻字圆孔规范为标准 r400，不改动正式工单。"""
    count, symbols = _canned_text_pads_to_normalize(features, temp)
    if not count:
        return features, ()
    before_total = _count_feature_records(features, temp)
    com = client.checked_com
    errors_before = len(cleanup.errors)
    units_touched = False
    try:
        with client.isolated_layer_scope(
            temp, work_layer=temp, clear_selection=True, restore_state=True,
            errors=cleanup.errors, strict_snapshot=True,
        ):
            actual_affected = [name.casefold() for name in com("get_affect_layer").split()]
            if actual_affected != [temp.casefold()]:
                raise RuntimeError(
                    f"临时层钻字孔规范化前影响层隔离未确认（预期 {temp}，实际 {'、'.join(actual_affected) or '无'}）。"
                )
            units_touched = True
            set_units("mm")
            com("filter_reset", filter_name="popup")
            com("filter_set", filter_name="popup", update_popup="no", feat_types="pad",
                polarity="positive", include_syms=";".join(symbols))
            com("filter_atr_set", filter_name="popup", condition="yes", attribute=".canned_text")
            com("filter_atr_set", filter_name="popup", condition="yes", attribute=".drill", option="non_plated")
            com("filter_area_strt")
            com("filter_area_end", layer="", filter_name="popup", operation="select",
                area_type="none", inside_area="no", intersect_area="no")
            raw_count = com("get_select_count").strip()
            if not raw_count.isdecimal():
                raise RuntimeError(f"临时层钻字孔选中数量回读无效：{raw_count!r}，已停止规范化。")
            selected = int(raw_count)
            if selected != count:
                raise RuntimeError(f"临时层钻字孔选中数量不一致（预期 {count}，实际 {selected}），已停止规范化。")
            com("sel_change_sym", symbol=_CANNED_TEXT_TARGET_SYM, reset_angle="no")
    finally:
        cleanup.attempt("复位临时钻字孔过滤器", com, "filter_reset", filter_name="popup")
        if units_touched:
            cleanup.attempt("恢复导出单位 inch 未确认", set_units, "inch")
    if len(cleanup.errors) > errors_before:
        raise RuntimeError("临时层钻字孔规范化收尾未确认，已停止导出。")
    updated = client.do_info_text(f"-t layer -e {job}/{step}/{temp} -d FEATURES", units="mm")
    after_total = _count_feature_records(updated, temp)
    remaining, _ = _canned_text_pads_to_normalize(updated, temp)
    if after_total != before_total or remaining != 0:
        raise RuntimeError(
            f"临时层钻字孔规范化后回读校验失败（图元数 {before_total}→{after_total}，剩余待规范 {remaining}）。"
        )
    note_stage(
        "normalize_canned_text",
        current_layer=layer,
        normalized_canned_text_count=count,
        normalized_canned_text_syms=list(symbols),
    )
    summary = f"{layer} 临时层已将 {count} 个钻字孔（{'、'.join(symbols)}）规范为 {_CANNED_TEXT_TARGET_SYM}"
    notes.append(summary)
    logger.info("钻带%s", summary)
    return updated, symbols
