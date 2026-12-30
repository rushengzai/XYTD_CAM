"""只在本次导出的临时层规范钻字圆孔，保留原图并复核临时状态。"""

from __future__ import annotations

import hashlib
import logging
import re
import stat
from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Callable, List, Tuple

from xytd_cam.core.diagnostic_trace import note_stage
from .drl_machine import MACHINE
from .selection import DUAL_UNIT_MACHINES, read_drill_font
from .machine_runtime import bind_rounds
from .measured import check_converted_numbers, needs_measured, needs_split, needs_via
from .review import ReviewLayer, check_fractional_origin, check_xytd_tools, registration_risk
from .basics import _decimal
from .registration import _is_canned_text_dot, _is_zero_length_tail_line, _lines, _non_plated_text
from .verify import _feature_structure, _split_feature_body, has_drill_text
from .verify_tools import checked_number_refresh, needs_flat_tools, needs_numbered_tools
from xytd_cam.core.genesis_client import ENCODING, GenesisClient, GenesisCommunicationError
from xytd_cam.modules.delete_dup_hole import require_drill_page
from xytd_cam.modules.align_frame_geometry import _coord, _parse_text_features, _TEXT_MARGIN
from xytd_cam.modules.copper.common import MOVE_OTHER
from .checks import (
    _CANNED_TEXT_TARGET_SYM, _DrillEvidence, _canned_text_pads_to_normalize, _check_export_slot, _count_feature_records,
)

logger = logging.getLogger("xytd_cam.modules.drl.service")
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


def _flat_tool_evidence(client, query, layer, temp, initial, prior, source, normalized, records,
                        *, xytd, need_numbers, converted=()):
    """独立机台的实测配对、同径 Via 及同声明分刀须在绑定前取齐原编号表并回读临时层。"""
    bind_numbers = xytd and (needs_measured(source) or needs_via(source) or needs_split(source))
    if xytd and not bind_numbers:
        bind_rounds(source, precise=check_xytd_tools(source, prior[0], temp))
    if not bind_numbers and not need_numbers:
        return *prior, None
    numbered = tuple(client.do_info_text(query + " -d TOOL", units=u) for u in ("mm", "inch"))
    if normalized:
        prior = _refresh_drill_numbers(client, query, layer, initial, prior, source, numbered, normalized, records)
    if bind_numbers:
        try:
            if not normalized:
                fresh = tuple(client.do_info_text(query + " -d FEATURES", units=u) for u in ("mm", "inch"))
                if prior != fresh:
                    check_converted_numbers(prior, fresh, converted)
                    prior = fresh
            groups = check_xytd_tools(source, prior[0], temp, inch_features=prior[1], numbered_tools=numbered)
        except (RuntimeError, OSError, ValueError, EOFError) as exc:
            record = ReviewLayer(layer, "export", *prior, source, normalized=normalized, numbered_tools=numbered)
            record.reject(str(exc))
            records.append(record)
            raise
        bind_rounds(source, precise=groups)
    return *prior, numbered


def _refresh_drill_numbers(client, query, layer, initial, prior, source, numbered, normalized, records):
    """钻字规范后原号表可能触发拆号。双单位各重读一次，任何疑点都在配刀前停止。"""
    fresh = prior
    try:
        fresh = tuple(client.do_info_text(query + " -d FEATURES", units=u) for u in ("mm", "inch"))
        if not all(fresh):
            raise ValueError("缺少 TOOL 生成后的双单位 FEATURES。")
        if initial == prior[0] or _canned_text_pads_to_normalize(initial, layer + "_")[1] != normalized:
            raise ValueError("钻字规范记录与改径前的图元不一致。")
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
    """仅在展平临时层上将非镀钻字圆孔规范为标准 r400。"""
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
    if after_total != before_total or remaining != 0 or not _only_pad_size_changed(features, updated, temp, symbols):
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


def _only_pad_size_changed(before, after, layer, symbols):
    for old, new in zip(_rows(before, layer), _rows(after, layer), strict=True):
        fields = _parts(old)
        if (len(fields) in (6, 8) and fields[0] in ("#P", "P") and fields[4] == "P"
                and fields[3] in symbols and _non_plated_text(old.partition(";")[2])):
            fields[3] = _CANNED_TEXT_TARGET_SYM
        if fields != _parts(new) or old.partition(";")[2] != new.partition(";")[2]:
            return False
    return True


_LAYER_VAR = re.compile(r"\$\$layer\b", re.IGNORECASE)


def _rows(features, name):
    return tuple(line for line in _lines(features, name) if line.strip())


def _parts(line):
    return _split_feature_body(line.partition(";")[0])[0]


def _identity(line, *, keep_tool=False):
    # 剪切到另一钻层时局部刀号和图元序号可变，几何、极性和属性必须相同。
    fields = _parts(line)
    if fields[0] in ("#P", "P", "#L", "L"):
        index = 5 if fields[0].endswith("P") else 7
        if len(fields) <= index or not fields[index].isdecimal():
            raise ValueError("零长尾孔线转换前后图元刀号无效。" if keep_tool else "钻字剪切前后图元刀号无效。")
        if not keep_tool:
            fields[index] = ""
        return tuple(fields), line.partition(";")[2]
    return line.strip()


def _select(cleanup, kind, expected, *, canned=False, at=None, tail=False):
    write = cleanup.write
    write("sel_clear_feat")
    write("filter_reset", filter_name="popup")
    write("filter_set", filter_name="popup", update_popup="no", feat_types=kind, polarity="positive")
    if canned:
        write("filter_atr_set", filter_name="popup", condition="yes", attribute=".canned_text")
    if tail:
        write("filter_atr_set", filter_name="popup", condition="yes", attribute=".drill_first_last", option="last")
    write("filter_area_strt")
    if at:
        for margin in (-_TEXT_MARGIN, _TEXT_MARGIN):
            write("filter_area_xy", x=_coord(at.x + margin), y=_coord(at.y + margin))
    write("filter_area_end", layer="", filter_name="popup", operation="select",
          area_type="rectangle" if at else "none", inside_area="yes" if at else "no",
          intersect_area="yes" if at else "no")
    count = cleanup.client.checked_com("get_select_count").strip()
    if not expected or not count.isdecimal() or int(count) != expected:
        label = "零长尾孔线" if tail else "钻字"
        raise RuntimeError(f"{label} {kind} 选中数量不一致（预期 {expected}，实际 {count}）。")


def _confirm_isolation(cleanup, name):
    if cleanup.client.checked_com("get_affect_layer").casefold().split() != [name.casefold()]:
        raise RuntimeError(f"钻字影响层隔离未确认：{name}。")


def _break_text(cleanup, layer, rows, count, read):
    texts = _parse_text_features("\n".join(rows))
    if len(texts) != count:
        raise RuntimeError("钻字文字格式无法完整解析。")
    expected = []
    for feature in texts:
        value = _LAYER_VAR.sub(layer.upper(), feature.text)
        if any(c in value for c in ",\r\n"):
            raise ValueError("钻字包含逗号或换行，无法安全写回。")
        expected.append(replace(feature, text=value))
        if feature.text != value:
            _select(cleanup, "text", 1, at=feature)
            cleanup.write("sel_change_txt", text=value, x_size=_coord(feature.x_size), x_space=0,
                          y_size=_coord(feature.y_size), w_factor=_coord(feature.w_factor), polarity=feature.polarity,
                          angle=_coord(feature.angle), mirror=feature.mirror, fontname=feature.fontname)
    if tuple(expected) != texts and Counter(_parse_text_features("\n".join(read()))) != Counter(expected):
        raise RuntimeError("钻字层名替换或文字参数回读不一致。")
    _select(cleanup, "text", count)
    cleanup.write("sel_break")
    return read()


def _positions(rows, kind):
    result = Counter()
    for line in rows:
        parts = _parts(line)
        if (not parts or parts[0] not in (kind, "#" + kind)
                or len(parts) not in ((8,) if kind == "L" else (6, 8))
                or parts[6 if kind == "L" else 4] != "P"):
            raise RuntimeError("钻字转换失败，残留文字、线段或出现非预期图元。")
        point = tuple(_decimal(v, "钻字坐标") for v in parts[1:3])
        if kind == "L" and point != tuple(_decimal(v, "钻字坐标") for v in parts[3:5]):
            raise RuntimeError("钻字打散后含非零长线段，无法转为点阵焊盘。")
        result[point] += 1
    if not result:
        raise RuntimeError("钻字转换未生成点阵线或焊盘。")
    return result


def _complete_attributes(cleanup, pads, read):
    def complete(rows):
        return all(_non_plated_text(line.partition(";")[2]) for line in rows)

    if not complete(pads):
        _select(cleanup, "pad", len(pads))
        try:
            cleanup.write("cur_atr_reset")
            cleanup.write("cur_atr_set", attribute=".canned_text")
            cleanup.write("cur_atr_set", attribute=".drill", option="non_plated")
            cleanup.write("sel_change_atr", mode="add")
        finally:
            cleanup.attempt("复位钻字属性", cleanup.client.checked_com, "cur_atr_reset")
        pads = read()
    if not complete(pads) or any(_parts(line)[3:4] != ["r400"] for line in pads):
        raise RuntimeError("钻字 r400 焊盘或非镀属性回读不一致。")
    return pads


def _convert_isolated(cleanup, layer, temp, sources, texts, read):
    name = f"{layer}_txt_"
    cleanup.confirm()
    with cleanup.client.isolated_layer_scope(
        name, work_layer=name, clear_selection=True, restore_state=True,
        errors=cleanup.errors, strict_snapshot=True, guard=cleanup.confirm,
    ):
        _confirm_isolation(cleanup, name)
        rows = read()
        if Counter(map(_identity, rows)) != Counter(map(_identity, sources)):
            raise RuntimeError("隔离层钻字与待转换图元不一致。")
        if texts:
            rows = _break_text(cleanup, layer, rows, texts, read)
            if len(rows) <= len(sources) - texts:
                raise RuntimeError("文字打散未生成点阵线。")
        points = _positions(rows, "L")
        _select(cleanup, "line", len(rows))
        cleanup.write("sel_line2pad")
        pads = read()
        if _positions(pads, "P") != points:
            raise RuntimeError("钻字转焊盘后点位或数量变化。")
        _select(cleanup, "pad", len(pads))
        cleanup.write("sel_change_sym", symbol="r400", reset_angle="no")
        pads = _complete_attributes(cleanup, read(), read)
        if _positions(pads, "P") != points:
            raise RuntimeError("钻字改径后点位或数量变化。")
        _select(cleanup, "pad", len(pads))
        cleanup.write("sel_move_other", target_layer=temp, **MOVE_OTHER)
        if read():
            raise RuntimeError("钻字移回后隔离层未清空。")
        return pads


def _convert_canned_text(service, cleanup, job, step, layer, temp, initial, notes):
    sources = []
    texts = 0
    for line in _lines(initial, temp):
        if "T" not in line and "L" not in line:
            continue
        parts = _parts(line)
        if parts[:1] in (["#T"], ["T"]):
            texts += 1
        elif not _is_canned_text_dot(parts, line.partition(";")[2]):
            continue
        elif ".drill_first_last" in line.casefold():
            raise RuntimeError("钻字点阵线同时含首尾孔属性，已停止转换。")
        sources.append(line)
    if not sources:
        return initial, (), ()
    name = f"{layer}_txt_"
    client = cleanup.client

    def features(target):
        return client.do_info_text(f"-t layer -e {job}/{step}/{target} -d FEATURES", units="mm")

    def read():
        return _rows(features(name), name)

    before = len(cleanup.errors)
    created = False
    cleanup.confirm()
    try:
        service._set_units("mm")
        cleanup.write("create_layer", ins_layer="", layer=name, context="misc", polarity="positive", type="signal")
        created = True
        cleanup.write("matrix_layer_type", layer=name, type="drill", matrix="matrix", job=job)
        if read():
            raise RuntimeError(f"钻字隔离层 {name} 非空。")
        cleanup.confirm()
        with client.isolated_layer_scope(
            temp, work_layer=temp, clear_selection=True, restore_state=True,
            errors=cleanup.errors, strict_snapshot=True, guard=cleanup.confirm,
        ):
            _confirm_isolation(cleanup, temp)
            if texts:
                _select(cleanup, "text", texts)
                cleanup.write("sel_move_other", target_layer=name, **MOVE_OTHER)
            if len(sources) > texts:
                _select(cleanup, "line", len(sources) - texts, canned=True)
                cleanup.write("sel_move_other", target_layer=name, **MOVE_OTHER)
        pads = _convert_isolated(cleanup, layer, temp, sources, texts, read)
    finally:
        cleanup.attempt("复位钻字过滤器", client.checked_com, "filter_reset", filter_name="popup")
        cleanup.attempt("恢复导出单位 inch 未确认", service._set_units, "inch")
        cleanup.attempt(f"工作层 {temp} 恢复未确认", service._restore_work_layer, temp)
        if created:
            cleanup.attempt(f"临时层 {name} 可能残留", service._remove_temp, job, name)
    if len(cleanup.errors) != before:
        raise RuntimeError("钻字隔离层收尾未确认。")
    updated = features(temp)
    expected = Counter(map(_identity, _rows(initial, temp)))
    expected.subtract(map(_identity, sources))
    expected.update(map(_identity, pads))
    if Counter(map(_identity, _rows(updated, temp))) != expected:
        raise RuntimeError("钻字移回后图元不一致，已停止导出。")
    summary = f"{layer} 临时层已将 {texts} 条文字、{len(sources) - texts} 条钻字点阵线转为 {len(pads)} 个 r400 非镀孔"
    notes.append(summary)
    logger.info("钻带%s", summary)
    return updated, tuple(sources), pads


def _tail_key(parts, attrs, symbol_index):
    return _decimal(parts[1], "尾孔 X"), _decimal(parts[2], "尾孔 Y"), parts[symbol_index], attrs


def _verify_tail_pads(rows, sources, updated, temp):
    after = _rows(updated, temp)
    if len(after) != len(rows):
        raise RuntimeError(f"零长尾孔线转孔后图元数量变化（{len(rows)}→{len(after)}）。")
    # 先按重数扣除原有孔槽，避免同位旧焊盘掩盖漏转。原有图元连局部刀号也须保留。
    unchanged = Counter(_identity(row, keep_tool=True) for row in rows)
    unchanged.subtract(_identity(row, keep_tool=True) for row in sources)
    expected = Counter(_tail_key(_parts(row), row.partition(";")[2], 5) for row in sources)
    actual = Counter()
    for row in after:
        key = _identity(row, keep_tool=True)
        if unchanged[key]:
            unchanged[key] -= 1
            continue
        body, _, attrs = row.partition(";")
        parts, slot, _, tail, oval = _feature_structure(body, attrs, True)
        if slot or oval or not tail:
            raise RuntimeError("零长尾孔线转换后原图元变化、未转为圆孔或尾孔属性丢失。")
        actual[_tail_key(parts, attrs, 3)] += 1
    if any(unchanged.values()) or actual != expected:
        raise RuntimeError("零长尾孔线转换后原图元或焊盘坐标、符号、属性、数量不一致。")


def _convert_zero_length_tail_lines(service, cleanup, query, layer, temp, initial, notes):
    if ".drill_first_last" not in initial.casefold():
        return initial
    rows = _rows(initial, temp)
    sources = []
    for row in rows:
        if ".drill_first_last" not in row.casefold():
            continue
        parts = _parts(row)
        if parts[:1] in (["#L"], ["L"]):
            if not _is_zero_length_tail_line(parts, row.partition(";")[2]):
                raise RuntimeError("临时层含无法确认的首尾孔线，已停止转换。")
            sources.append(row)
    if not sources:
        return initial
    if temp != f"{layer}_":
        raise RuntimeError("零长尾孔线转换目标不是本次展平临时层。")
    client = cleanup.client
    before = len(cleanup.errors)
    cleanup.confirm()
    with client.isolated_layer_scope(
        temp, work_layer=temp, clear_selection=True, restore_state=True,
        errors=cleanup.errors, strict_snapshot=True, guard=cleanup.confirm,
    ):
        try:
            cleanup.confirm()
            service._set_units("mm")
            if client.checked_com("get_affect_layer").split() != [temp]:
                raise RuntimeError(f"零长尾孔线转换前影响层隔离未确认：{temp}。")
            _select(cleanup, "line", len(sources), tail=True)
            cleanup.write("sel_line2pad")
        finally:
            cleanup.attempt("复位零长尾孔线过滤器", client.checked_com, "filter_reset", filter_name="popup")
            cleanup.attempt("恢复导出单位 inch 未确认", service._set_units, "inch")
    if len(cleanup.errors) != before:
        raise RuntimeError("零长尾孔线转换收尾未确认，已停止导出。")
    updated = client.do_info_text(query + " -d FEATURES", units="mm")
    _verify_tail_pads(rows, sources, updated, temp)
    note_stage("convert_zero_length_tail_lines", current_layer=layer, converted_tail_count=len(sources))
    summary = f"{layer} 临时层已将 {len(sources)} 条零长尾孔线转为圆孔焊盘"
    notes.append(summary)
    logger.info("钻带%s", summary)
    return updated


def _prepare_flat(service, job, step, layer, temp, request, cleanup, notes, records, registration, panel):
    try:
        query = f"-t layer -e {job}/{step}/{temp}"
        initial = cleanup.client.do_info_text(query + " -d FEATURES", units="mm")
        initial, sources, pads = _convert_canned_text(
            service, cleanup, job, step, layer, temp, initial, notes,
        )
        initial = _convert_zero_length_tail_lines(service, cleanup, query, layer, temp, initial, notes)
        features, normalized_symbols = _normalize_canned_text_pads(
            cleanup.client, service._set_units, job, step, layer, temp, initial, cleanup, notes,
        )
        inch_features, source_tools, font, numbered = None, "", b"", None
        if request.machine.strip() in DUAL_UNIT_MACHINES:
            inch_features = cleanup.client.do_info_text(query + " -d FEATURES", units="inch")
            if not inch_features:
                raise ValueError("缺少英寸 FEATURES。")
            has_text = has_drill_text(features)
            if request.machine.strip() == MACHINE or has_text or needs_flat_tools(features):
                source_tools = cleanup.client.do_info_text(query + " -d TOOL -o break_sr", units="mm")
                features, inch_features, numbered = _flat_tool_evidence(
                    cleanup.client, query, layer, temp, initial, (features, inch_features),
                    source_tools, normalized_symbols, records, xytd=request.machine.strip() == MACHINE,
                    need_numbers=needs_numbered_tools(source_tools, features), converted=pads,
                )
            if has_text:
                font = read_drill_font()
        if sources and registration is not None:
            risk = registration_risk(registration, request.machine.strip(), fractional=True, panel=panel)
            if risk:
                row = ReviewLayer(temp, "export", features, inch_features)
                check_fractional_origin(row, job, registration, risk, xytd=request.machine.strip() == MACHINE)
                if row.findings:
                    raise ValueError(row.findings[0].message)
        note_stage(
            "nc_setup",
            current_layer=layer,
            feature_counts={
                "pads": features.count("\n#P ") + (1 if features.startswith("#P ") else 0),
                "lines": features.count("\n#L ") + (1 if features.startswith("#L ") else 0),
                "texts": features.count("\n#T ") + (1 if features.startswith("#T ") else 0),
            },
        )
    except OSError as exc:
        raise RuntimeError(f"展平层 FEATURES 读取失败：{exc}") from exc
    return _DrillEvidence(job, features, "", inch_features, source_tools, font, normalized_symbols,
                          request.machine.strip(), sources, pads), numbered
