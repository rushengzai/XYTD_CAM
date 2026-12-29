"""只在本次导出的临时层规范钻字圆孔，保留原图并复核临时状态。"""

from __future__ import annotations

import hashlib
import logging
import stat
from pathlib import Path
from typing import Callable, List, Tuple

from xytd_cam.core.diagnostic_trace import note_stage
from xytd_cam.core.drl_machine_cycle import bind_rounds
from xytd_cam.core.drl_measured import needs_measured
from xytd_cam.core.drl_split import needs_split
from xytd_cam.core.drl_via import needs_via
from xytd_cam.core.drl_review import check_xytd_tools
from xytd_cam.core.drl_review_store import ReviewLayer
from xytd_cam.core.drl_verify_tools import checked_number_refresh
from xytd_cam.core.genesis_client import ENCODING, GenesisClient, GenesisCommunicationError
from xytd_cam.modules.delete_dup_hole import require_drill_page
from xytd_cam.modules.output_drl_checks import (
    _CANNED_TEXT_TARGET_SYM, _canned_text_pads_to_normalize, _check_export_slot, _count_feature_records,
)

logger = logging.getLogger("xytd_cam.modules.output_drl")
_DISCONNECT = (GenesisCommunicationError, OSError, EOFError)


def _nc_table(client: GenesisClient, path: Path) -> str:
    # 仅在本批独占目录中新建报告，禁止读回上次或其他层的遗留数据。
    _check_export_slot(path)
    client.checked_com("ncd_tools_table", stage=1, split=1, path=path.as_posix())
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise RuntimeError("NC 刀表不是独立普通文件。")
        raw = path.read_bytes()
        # 取原始文件摘要以便与同版 LT 独立对照。保留既有文本读取的通用换行行为。
        logger.info("本批 NC 刀表 %s，%d 字节，SHA256=%s", path.name, len(raw), hashlib.sha256(raw).hexdigest())
        text = raw.decode(ENCODING).replace("\r\n", "\n").replace("\r", "\n")
        path.unlink()
        return text
    except OSError as exc:
        raise RuntimeError(f"NC 刀表读取或清理失败：{exc}") from exc


class _ExportCleanup:
    """一次导出共用断连状态。未发出的恢复命令也要逐项告知操作者。"""

    def __init__(self, client: GenesisClient, errors: List[str], page: tuple[str, str] | None = None):
        self.client = client
        self.errors = errors
        self.disconnected = False
        self.page = page
        self.lost_page = False

    def confirm(self) -> None:
        if self.lost_page:
            raise RuntimeError("未确认当前编辑页，已停止后续写入。")
        if self.page is not None:
            try:
                require_drill_page(self.client, *self.page)
            except (RuntimeError, OSError, ValueError, EOFError):
                self.lost_page = True
                raise

    def attempt(self, label, action, *args, **kwargs) -> None:
        if self.disconnected or self.client.communication_failed:
            self.errors.append(f"{label}（通信中断，未执行）")
            return
        try:
            self.confirm()
            action(*args, **kwargs)
        except Exception as exc:
            self.disconnected = isinstance(exc, _DISCONNECT) or self.client.communication_failed
            self.errors.append(f"{label}：{exc}")
            logger.error("钻带收尾失败，%s：%s", label, exc)

    def write(self, command: str, **params) -> str:
        self.confirm()
        return self.client.checked_com(command, **params)

    def work_layer(self, name: str) -> None:
        self.write("display_layer", number=1, name=name, display="yes")
        self.write("work_layer", name=name)


def _flat_tool_evidence(client, query, layer, temp, initial, prior, source, normalized, records, *, xytd, need_numbers):
    """独立机台的实测配对、同径 Via 及同声明分刀须在绑定前取齐原编号表并回读临时层。"""
    bind_numbers = xytd and (needs_measured(source) or needs_via(source) or needs_split(source))
    if xytd and not bind_numbers:
        bind_rounds(source, precise=check_xytd_tools(source, prior[0], temp))
    if not bind_numbers and not need_numbers:
        return *prior, None
    numbered = tuple(client.do_info_text(query + " -d TOOL", units=u) for u in ("mm", "inch"))
    if bind_numbers:
        try:
            fresh = tuple(client.do_info_text(query + " -d FEATURES", units=u) for u in ("mm", "inch"))
            if normalized or prior != fresh:
                raise ValueError("实测圆孔在配刀前发生图元变更或拆号，拒绝绑定。")
            groups = check_xytd_tools(source, prior[0], temp, inch_features=prior[1], numbered_tools=numbered)
        except (RuntimeError, OSError, ValueError, EOFError) as exc:
            record = ReviewLayer(layer, "export", *prior, source, normalized=normalized, numbered_tools=numbered)
            record.reject(str(exc))
            records.append(record)
            raise
        bind_rounds(source, precise=groups)
    elif normalized:
        prior = _refresh_drill_numbers(client, query, layer, initial, prior, source, numbered, normalized, records)
    return *prior, numbered


def _refresh_drill_numbers(client, query, layer, initial, prior, source, numbered, normalized, records):
    """钻字规范后原号表可能触发拆号。双单位各重读一次，任何疑点都在配刀前停止。"""
    fresh = prior
    try:
        fresh = tuple(client.do_info_text(query + " -d FEATURES", units=u) for u in ("mm", "inch"))
        if not all(fresh):
            raise ValueError("缺少 TOOL 生成后的双单位 FEATURES。")
        split = checked_number_refresh(initial, prior, fresh, source, numbered)
    except (RuntimeError, OSError, ValueError, EOFError) as exc:
        record = ReviewLayer(layer, "export", *fresh, source, normalized=normalized, numbered_tools=numbered)
        record.reject(f"{exc} 请核对钻字规范前后临时层的双单位图元和原编号 TOOL。")
        records.append(record)
        raise
    if split:
        logger.info("钻带 %s 钻字规范后，按同批双单位图元与 TOOL 确认普通非镀圆孔源刀号更新 %s", layer, split)
    return fresh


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
    cleanup.confirm()
    try:
        with client.isolated_layer_scope(
            temp, work_layer=temp, clear_selection=True, restore_state=True,
            errors=cleanup.errors, strict_snapshot=True, guard=cleanup.confirm,
        ):
            actual_affected = [name.casefold() for name in com("get_affect_layer").split()]
            if actual_affected != [temp.casefold()]:
                raise RuntimeError(
                    f"临时层钻字孔规范化前影响层隔离未确认（预期 {temp}，实际 {'、'.join(actual_affected) or '无'}）。"
                )
            units_touched = True
            cleanup.confirm()
            set_units("mm")
            write = cleanup.write
            write("filter_reset", filter_name="popup")
            write("filter_set", filter_name="popup", update_popup="no", feat_types="pad",
                  polarity="positive", include_syms=";".join(symbols))
            write("filter_atr_set", filter_name="popup", condition="yes", attribute=".canned_text")
            write("filter_atr_set", filter_name="popup", condition="yes", attribute=".drill", option="non_plated")
            write("filter_area_strt")
            write("filter_area_end", layer="", filter_name="popup", operation="select",
                  area_type="none", inside_area="no", intersect_area="no")
            raw_count = com("get_select_count").strip()
            if not raw_count.isdecimal():
                raise RuntimeError(f"临时层钻字孔选中数量回读无效：{raw_count!r}，已停止规范化。")
            selected = int(raw_count)
            if selected != count:
                raise RuntimeError(f"临时层钻字孔选中数量不一致（预期 {count}，实际 {selected}），已停止规范化。")
            cleanup.confirm()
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
