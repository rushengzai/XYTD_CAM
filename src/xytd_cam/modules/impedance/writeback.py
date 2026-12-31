"""阻抗线临时作图、预选子集替换与原层复核。外层负责命令、毫米及编辑页保护。"""

import math
import re
from collections import Counter

from xytd_cam.core.export_sorter import genesis_export_tempdir
from xytd_cam.core.genesis_client import info_lines
from xytd_cam.modules.copper.common import (
    REF_FEAT_COVER_ALL, CopperLayer, cleanup_command, cleanup_layers, get_select_count, same_snapshot, stop_on_cleanup,
    validate_command_tokens,
)
from xytd_cam.modules.origin.common import (
    LayerSnapshot, layer_snapshot_from_lines, remaining_snapshot, snapshot_digest, temporary_names,
)

from .model import Line, e105_coordinate

_LINE = re.compile(r"[rR]([0-9]+(?:\.[0-9]+)?)\s+P(?:\s+(0|[1-9][0-9]{1,3}))?\s*;?\s*")
_ERRORS = (OSError, EOFError, RuntimeError, ValueError)


def round_line(item) -> Line | None:
    """无属性正片圆头线。D0 直接作图，D10–D9999 用 Gerber 光圈重建。"""
    signature, coords = item
    if len(signature) != 1 or len(coords) != 4 or len(signature[0]) != 2 or signature[0][0] != "L":
        return None
    match = _LINE.fullmatch(signature[0][1])
    if not match:
        return None
    width = float(match[1]) / 1000
    if not math.isfinite(width) or width <= 0 or coords[:2] == coords[2:]:
        return None
    return Line(coords[:2], coords[2:], width, int(match[2] or 0))


def _coordinate(mm: float, inch: float) -> float:
    """英制七位小数有半格 1.27 nm 误差。仅在公制省略尾数时还原唯一可证实的网格点。"""
    converted = inch * 25.4
    half = 0.00000127 + 1e-12
    if abs(converted - mm) <= half:
        return mm
    candidate = e105_coordinate(converted)
    if (mm == round(mm, 3) and abs(candidate - mm) <= 0.00003 + 1e-12
            and abs(converted - candidate) < 0.0000025 - half):
        return candidate
    raise RuntimeError(f"公英制坐标无法唯一核实（{mm} mm / {inch} inch），已停止写回。")


def _precise_snapshot(metric, imperial):
    if metric.count != imperial.count:
        raise RuntimeError("公英制图元数量不符，请刷新。")
    geometry = []
    for item, other in zip(metric.geometry, imperial.geometry, strict=True):
        signature, coords = item
        line = round_line(item)
        if line is not None:
            ref = round_line(other)
            if ref is None or ref.dcode != line.dcode or abs(line.width - ref.width * 25.4) > 0.0000127 + 1e-12:
                raise RuntimeError("公英制直线顺序、极性、D 码或光圈尺寸不符。")
            coords = tuple(_coordinate(a, b) for a, b in zip(coords, other[1], strict=True))
        elif signature[0][0] != other[0][0][0]:
            raise RuntimeError("公英制图元类型不一致。")
        geometry.append((signature, coords))
    return LayerSnapshot(metric.count, tuple(geometry), metric.headers)


def read_snapshot(client, job, step, work, *, selected=False) -> LayerSnapshot:
    """预选只查询指定层，不依赖其他影响层上的 get_select_count。"""
    validate_command_tokens(job, step, work)
    entity = f"{job}/{step}/{work}"
    args = f"-t layer -e {entity} -d "
    query = args + ("FEATURES -o select" if selected else "FEATURES")
    with info_lines(client, query, units="mm") as lines:
        snapshot = layer_snapshot_from_lines(lines, entity)
    if any(round_line(item) is not None for item in snapshot.geometry):
        with info_lines(client, query, units="inch") as lines:
            snapshot = _precise_snapshot(snapshot, layer_snapshot_from_lines(lines, entity))
    if not selected:
        count = client.do_info(args + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if str(snapshot.count) != str(count):
            raise RuntimeError(f"{work} 图元数量与统计不一致。")
    return snapshot


def _gerber(lines):
    """E105 的 add_line 不接受 dcode。仅用本次计划生成无属性的独立正片。"""
    apertures = {}
    for line in lines:
        if not 10 <= line.dcode <= 9999 or apertures.setdefault(line.dcode, line.width) != line.width:
            raise RuntimeError(f"D{line.dcode} 无法定义唯一的圆形光圈。")
    yield "%FSLAX46Y46*%"
    yield "%MOMM*%"
    for code, width in apertures.items():
        diameter = f"{width:.10f}".rstrip("0").rstrip(".")
        yield f"%ADD{code}C,{diameter}*%"
    for line in lines:
        yield f"D{line.dcode}*"
        for (x, y), op in ((line.start, "02"), (line.end, "01")):
            # 1 nm 取整误差小于 E105 半格，导入后仍须逐段核对实际网格点。
            a, b = round(x * 1_000_000), round(y * 1_000_000)
            if max(abs(a), abs(b)) >= 10**10:
                raise RuntimeError("阻抗线坐标超出临时 Gerber 的 4.6 格式范围。")
            yield f"X{a}Y{b}D{op}*"
    yield "M02*"


def _symbol(line):
    width = round(line.width * 1000)
    if width <= 0 or width / 1000 != line.width:
        raise RuntimeError("目标线宽必须是正整数微米。")
    return f"r{width}"


class _Replacement(CopperLayer):
    """保留铜皮工具的临时层、备份及图元复核，工作对象允许单独分离出的 misc 层。"""

    def _snapshot(self, layer, *, selection_count=None):
        snapshot = read_snapshot(self.client, self.job, self.step, layer, selected=selection_count is not None)
        if selection_count is not None and snapshot.count != selection_count:
            raise RuntimeError(f"{layer} 选区数量与实际回读不一致。")
        return snapshot

    def _digest(self, layer, *, selection_count=None):
        return snapshot_digest(self._snapshot(layer, selection_count=selection_count))

    def _guard(self, layer):
        super()._guard(layer)
        if self.client.get_units(fresh=True) != "mm":
            raise RuntimeError("工作单位已变化，已停止阻抗线调整。")

    def _matrix(self):
        self._active()
        matrix = self.client.list_layers(self.job, strict_metadata=True, fresh=True)
        rows = self.client.do_info(f"-t matrix -e {self.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = rows.get("gROWname"), rows.get("gROWpolarity")
        if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
                or [n for n in names if n] != [m.name for m in matrix]
                or [n for n in names if n and n.casefold() == self.work.casefold()] != [self.work]
                or signs[names.index(self.work)] != "positive"):
            raise RuntimeError(f"无法确认 {self.work} 为唯一正片工作层。")
        return matrix

    def _check_source(self, original):
        if self._matrix() != self.matrix or self._digest(self.work) != snapshot_digest(original):
            raise RuntimeError(f"矩阵或原层 {self.work} 图元已变化，已停止写回。")

    def _confirm_new(self, name):
        matrix = self._matrix()
        matches = [m for m in matrix if m.name.casefold() == name.casefold()]
        if (len(matches) != 1 or matches[0].name != name
                or tuple(m for m in matrix if m.name != name) != self.matrix):
            raise RuntimeError(f"无法核实唯一新增层 {name}，请检查矩阵。")
        self.matrix = matrix
        return matches[0]

    def _import_lines(self, name, lines):
        with genesis_export_tempdir() as directory:
            path = directory / f"{name}.gbr"
            with path.open("x", encoding="ascii") as stream:
                stream.writelines(row + "\n" for row in _gerber(lines))
            com = self.client.checked_com
            com("input_manual_reset")
            com("input_manual_set", path=path.as_posix(), job=self.job, step=self.step, format="Gerber274x",
                data_type="ascii", units="mm", coordinates="absolute", zeroes="leading", nf1=4, nf2=6,
                decimal="no", separator="*", tool_units="mm", wheel="", wheel_template="", nf_comp=0,
                multiplier=1, text_line_width=0.0024, signed_coords="no", break_sr="yes", drill_only="no",
                merge_by_rule="no", threshold=200, resolution=3, layer=name)
            self._check_absent("阻抗线临时层", name)
            com("input_manual", script_path="")

    def _draw(self, name, drawings):
        client = self.client
        self._check_absent("阻抗线临时层", name)
        coded = tuple(line for line, _ in drawings if line.dcode)
        plain = tuple((line, symbol) for line, symbol in drawings if not line.dcode)
        try:
            if coded:
                self._import_lines(name, coded)
            else:
                client.checked_com("create_layer", ins_layer="", layer=name, context="misc",
                                   polarity="positive", type="signal")
        except _ERRORS as exc:
            raise RuntimeError(f"未确认创建临时层 {name}，请检查矩阵。{exc}") from exc
        if self._confirm_new(name).context != "misc" or (not coded and self._snapshot(name).count):
            raise RuntimeError(f"临时层 {name} 与预期不符，已保留。")
        self.temps.append(name)
        if plain:
            self._draw_plain(name, plain)
        self._active()
        product = self._snapshot(name)
        self.scratch[name] = product
        actual = tuple(map(round_line, product.geometry))
        if None in actual or Counter(map(Line.key, actual)) != Counter(line.key() for line, _ in drawings):
            raise RuntimeError(f"临时层 {name} 实际坐标、线宽、D 码或图元与计划不一致。")
        return product

    def _draw_plain(self, name, drawings):
        client = self.client
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            name, work_layer=name, clear_selection=False, strict_snapshot=True, errors=self.errors, guard=self._active,
        ):
            self._guard(name)
            client.checked_com("cur_atr_reset")
            for line, symbol in drawings:
                self._guard(name)
                client.checked_com("add_line", xs=line.start[0], ys=line.start[1],
                                   xe=line.end[0], ye=line.end[1],
                                   symbol=symbol, polarity="positive", attributes="no")

    def _release(self, backup):
        def verify(name):
            if name == backup:
                self._check_backup(backup, self.releasable)
            elif name in self.scratch and not same_snapshot(self._snapshot(name), self.scratch[name]):
                raise RuntimeError(f"临时层 {name} 图元已变化，已保留。")

        names = [*self.temps, backup] if self.releasable is not None else self.temps
        cleanup_layers(self.client, self.job, names, self.notes, self.errors, step=self.step,
                       snapshot=self.matrix, before_delete=verify)

    def _reselect(self, reference):
        client = self.client
        self._guard(self.work)
        client.checked_com("sel_clear_feat")
        client.checked_com("filter_reset", filter_name="popup")
        try:
            client.checked_com("filter_set", filter_name="popup", update_popup="no",
                               feat_types="line", polarity="positive")
            client.checked_com("sel_ref_feat", layers=reference,
                               **{**REF_FEAT_COVER_ALL, "f_types": "line", "polarity": "positive"})
        finally:
            cleanup_command(client, self.errors, "复位选区过滤器", "filter_reset", filter_name="popup")
        if self.errors:
            raise RuntimeError("复位选区过滤器失败，已停止写回。")

    def _replace(self, original, selected, removed, retained, reference, output, product, backup):
        client = self.client
        if client.checked_com("get_work_layer").strip() != self.work:
            raise RuntimeError("当前工作层已变化，已停止写回。")
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            self.work, work_layer=self.work, clear_selection=False, strict_snapshot=True,
            errors=self.errors, guard=self._active,
        ):
            # E105 在临时层作图并恢复显示时可能清掉原层预选。只认已见证的空选，
            # 有任何非空选区都必须先核对完整原选区，不能用参考层掩盖用户换选。
            if not self.lost_selection or get_select_count(client):
                self._check_selection(selected, partial=True)
            if reference:
                if self._digest(reference) != snapshot_digest(self.scratch[reference]):
                    raise RuntimeError("阻抗线参考层已变化，已停止写回。")
                self._reselect(reference)
            self._check_backup(backup, original)
            self._check_source(original)
            if not same_snapshot(self._snapshot(output), product):
                raise RuntimeError("已生成的阻抗线发生变化。")
            self._check_selection(removed, partial=True)
            self.attempted = True
            client.checked_com("sel_delete")
            if get_select_count(client):
                raise RuntimeError("替换旧线后选区未清空。")
        self._append_product(output, "line", retained, product, failure="待追加的新线与计划不一致。")
        self._verify_result(retained, product, failure="工作层写回复核失败。")

    def apply(self, original, selected, removed, added):
        if not added or not removed.count or removed.count != len(removed.geometry):
            raise RuntimeError("没有可写入的阻抗线调整计划。")
        remaining_snapshot(selected, removed)
        retained = remaining_snapshot(original, removed)
        old = tuple(map(round_line, removed.geometry))
        if None in old:
            raise RuntimeError("待替换图元存在不能无损重绘的线或属性。")
        if {line.dcode for line in old} != {line.dcode for line in added}:
            raise RuntimeError("待替换图元与调整计划的 D 码不一致。")
        self.matrix = self._matrix()
        self.scratch = {}
        if (self.client.checked_com("get_work_layer").strip() != self.work
                or not same_snapshot(read_snapshot(self.client, self.job, self.step, self.work, selected=True), selected)):
            raise RuntimeError("当前工作层或选区已变化，请重新确认。")
        output, ref, backup = temporary_names(self.client, self.job, ("ipnew", "ipref", "ipbak"))
        try:
            product = self._draw(output, tuple((line, _symbol(line)) for line in added))
            current = read_snapshot(self.client, self.job, self.step, self.work, selected=True)
            if current.count and current.digest() != selected.digest():
                raise RuntimeError("原层选区已变化，请重新确认。")
            self.lost_selection = current.count == 0
            reference = ref if self.lost_selection or removed.count != selected.count else ""
            if reference:
                self._draw(ref, tuple((line, item[0][0][1].split()[0]) for line, item in zip(old, removed.geometry)))
                self.lost_selection = not read_snapshot(
                    self.client, self.job, self.step, self.work, selected=True,
                ).count
            self._check_source(original)
            self._check_absent("阻抗线恢复备份", backup)
            try:
                self.client.checked_com("copy_layer", source_job=self.job, source_step=self.step, source_layer=self.work,
                                        dest="layer_name", dest_layer=backup, mode="replace", invert="no")
                self._confirm_new(backup)
                self._check_backup(backup, original)
            except _ERRORS as exc:
                raise RuntimeError(f"备份 {backup} 未确认，已停止写回。{exc}") from exc
            try:
                self._replace(original, selected, removed, retained, reference, output, product, backup)
            except _ERRORS as exc:
                if self.attempted:
                    raise RuntimeError(f"{exc}。{self._recovery_note(backup, original)}") from exc
                self.releasable = original
                raise
            self.releasable = original
        finally:
            self._release(backup)


def writeback(client, job, step, work, original, selected, removed, added, errors) -> None:
    """仅替换本批实际修改的预选线。写回不明时停止并保留恢复副本。"""
    try:
        validate_command_tokens(job, step, work)
        with stop_on_cleanup(errors):
            change = _Replacement(client, job, step, work, "impedance_adjust", [], errors)
            change.apply(original, selected, removed, added)
    except _ERRORS as exc:
        raise RuntimeError("；".join((str(exc), *errors))) from exc
