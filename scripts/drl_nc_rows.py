"""只读关联展平层 TOOL、各次配刀、原生 NC 分行报告与实际加工。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Optional, Tuple

from scripts.drl_hook_check import Fields, Report, _columns, _integer, _size, _table_rows
from scripts.drl_hook_input import parse_tool_report, read_hook_text
from scripts.drl_nc_trace import NcTrace, _valid_param
from xytd_cam.modules.drl.basics import DrlFile


REPORT_FILES = ("tools-mm.txt", "table.txt", "features.txt")
_SOURCE = ("gTOOLdrill_size", "gTOOLcount", "gTOOLshape", "gTOOLtype", "gTOOLfinish_size")
_NATIVE = ("ncrepSIZE", "ncrepHITS", "ncrepSHAPE", "ncrepTYPE", "ncrepFINISH_SIZE",
           "ncrepTOOL", "ncrepSTEP")
_KEY = Tuple[Decimal, str, str]


def _rows(path: Path, required: Tuple[str, ...], count: Optional[int] = None):
    data = parse_tool_report(read_hook_text(path))
    _columns(data, count if count is not None else len(data.get(required[0], ())), required, ())
    if any(not name.startswith(required[0][:5]) or len(values) != len(data[required[0]])
           for name, values in data.items()):
        raise ValueError(f"{path.name} 报告字段混用或行数不同")
    return zip(*(data[name] for name in required))


def _original(trace: Optional[NcTrace], label: str) -> None:
    registration = [c.params for c in trace.commands if c.name == "ncd_register"] if trace else []
    if len(registration) != 1 or registration[0].get("mirror") != "no":
        raise ValueError(f"{label} 缺少无镜像注册实录")
    for key in ("xscale", "yscale", "xorigin", "yorigin", "xscale_o", "yscale_o", "xoff", "yoff", "angle"):
        value = registration[0].get(key)
        if (not value or not _valid_param(key, value)
                or Decimal(value) != (1 if key in ("xscale", "yscale") else 0)):
            raise ValueError(f"{label} 未覆盖注册参数 {key}")


def _features(path: Path, layer: str, trace: Optional[NcTrace]) -> Counter:
    """只核对已展平、原大、零偏移、无旋转镜像的显式正圆 Pad。"""
    _original(trace, "FEATURES")
    lines = read_hook_text(path).splitlines()
    if not layer.endswith("_") or not lines or lines[0] != f"### Layer - {layer[:-1]} features data ###":
        raise ValueError("FEATURES 层名缺失或不符")
    points = Counter()
    for number, line in enumerate(lines[1:], 2):
        match = re.fullmatch(r"#P (-?[0-9.]{1,20}) (-?[0-9.]{1,20}) r([0-9.]{1,21}) P 0 0 N", line)
        if not match or any(not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", v) for v in match.groups()[:2]):
            raise ValueError(f"FEATURES 第 {number} 行不是支持的圆 Pad")
        center = tuple(int((Decimal(v) * 1000).to_integral_value(rounding=ROUND_HALF_UP))
                       for v in match.groups()[:2])
        points[_size(match[3], "FEATURES"), center] += 1
    if not points:
        raise ValueError("FEATURES 没有圆 Pad")
    return points


@dataclass(frozen=True)
class _Row:
    tool: str
    hits: int
    finish: str
    adjusted_slot: bool


def _check_f01_groups(layer: str, native: Dict[_KEY, _Row], *, with_reference: bool) -> None:
    """零成品径或 1272/1270 槽须核对整表，不能按单行推广或混用两种条件。"""
    zero = next((row for row in native.values() if row.finish == "0"), None)
    second = native.get((Decimal(1272), "slot", "Plate"))
    if with_reference and (zero or not second or not second.adjusted_slot):
        raise ValueError("补偿前基准仅用于 381 圆孔和两组已加量槽孔的原大对照")
    if zero is None and not (second and second.adjusted_slot):
        return
    # C4P07a 的 400 µm 为独立文字刀。与共刀文字的 -1 及圆孔双镀别的 0 分开判断。
    text = native.get((Decimal(400), "text", "Nplate"))
    if text and text.finish == "0":
        expected = [(f"T{i:02d}", Decimal(size), "hole", "Plate", str(size))
                    for i, size in enumerate((201, 2010, 200, 400, 900, 1000, 2000), 1)]
        expected[3] = ("T04", Decimal(400), "text", "Nplate", "0")
        if layer != "f01_" or [(r.tool, *k, r.finish) for k, r in native.items()] != expected:
            raise ValueError(f"{text.tool} 独立文字刀的层、刀序或完整分组不符")
        return
    required = {(Decimal(s), "hole", "Plate", s) for s in ("201", "2010", "250", "1000", "2000")}
    if with_reference:
        required.add((Decimal(381), "hole", "Plate", "381"))
    required.update({(Decimal(400), "hole", kind, "0" if zero else "-1") for kind in ("Plate", "Nplate")})
    if zero:
        required.add((Decimal(1300), "slot", "Plate", "1300"))
        first_sizes = (1000, 1002)
    else:
        required.add((Decimal(1272), "slot", "Plate", "1270"))
        first_sizes = (1002,)
    groups = {(*key, row.finish) for key, row in native.items()}
    if (layer != "f01_" or not any(groups == required | {(Decimal(size), "slot", "Plate", "1000")}
                                   for size in first_sizes)
            or len({row.tool for row in native.values()}) != len({size for size, _, _ in native})):
        # 沿用首个零成品径或未验证槽所在刀号的原诊断，便于与既有反例逐项复验。
        tool = (zero or second).tool
        raise ValueError(f"{tool} NC 刀表数据冲突、原组重复或超出已核实范围")


@dataclass
class NcRows:
    source: Counter
    native: Dict[_KEY, _Row]
    sizes: Dict[str, Decimal]
    features: Optional[Counter]
    drl: DrlFile
    trace: Optional[NcTrace] = None
    layer: str = ""

    def _shared_finish(self, key: _KEY, row: _Row, finish: str) -> bool:
        """原大 F01 共刀时，NC 两行都可能显示 Plate 的成品径。源 TOOL 两行仍须分别核对。"""
        if (self.layer != "f01_" or key != (400, "hole", "Nplate")
                or (finish, row.finish) != ("-1", "400")):
            return False
        plated = self.native.get((Decimal(400), "hole", "Plate"))
        if not plated or plated.tool != row.tool or plated.finish != row.finish:
            return False
        # 只核实过整数圆孔，其他组均为 Plate，成品径与钻径相同。
        if any(shape != "hole" or kind != "Plate" or size != size.to_integral_value()
               or item.finish != str(size)
               for (size, shape, kind), item in self.native.items() if item is not row):
            return False
        if {tool.number: tool.diameter_um for tool in self.drl.tools} != self.sizes:
            return False
        _original(self.trace, "共刀成品径")
        return True

    def _check_slot_change(self, before: NcRows, report: Report) -> None:
        """以独立的同版原大实录核对加量前后，允许加工换序，不允许槽反向或数量互换。"""
        _original(before.trace, "补偿前")
        _original(self.trace, "补偿后")
        expected = {(Decimal(row.finish) if shape == "slot" else size, shape, kind, row.finish): row.hits
                    for (size, shape, kind), row in self.native.items()}
        actual = {(*key, row.finish): row.hits for key, row in before.native.items()}
        issues = []
        if expected != actual or len(before.sizes) != len({size for size, _, _ in before.native}):
            issues.append("补偿前后逐组核对失败，请检查镀别、成品径、同径分组与圆槽加工数")
        for rows in (before, self):
            if {t.number: t.diameter_um for t in rows.drl.tools} != rows.sizes:
                raise ValueError("补偿对照要求 DRL 声明与 NC 刀表逐刀精确一致")
        target = Counter((op.start, op.end, s.tool.diameter_um + (2 if op.end is not None else 0))
                         for s in before.drl.sections for op in s.operations)
        result = Counter((op.start, op.end, s.tool.diameter_um) for s in self.drl.sections for op in s.operations)
        if target != result:
            issues.append(f"按原大圆孔及槽孔 +2 μm 逐点核对，目标未配对 {sum((target - result).values())}，"
                          f"成品未配对 {sum((result - target).values())}，请检查孔位、刀径和槽方向")
        if issues:
            raise ValueError("。".join(issues))
        report.details.append(f"补偿前后共 {sum(target.values())} 条按直径及有向端点一致，"
                              "圆孔不变，仅两组槽孔增加 2 μm，原刀号与图元归属仍须在源层核对")

    def _precision(self, key: _KEY, row: _Row, source: Decimal, report: Report) -> None:
        size, shape, _ = key
        if size == source:
            return
        # 只在实际值按已观测的两种表示分别可复算时记录精度差。绝不合刀或用 DRL 反推刀径。
        inches = (size / 25400).quantize(Decimal(".00001"), rounding=ROUND_HALF_UP)
        if (shape == "slot" and row.finish != "-1" and size == size.to_integral_value()
                and (inches * 25400).quantize(Decimal(".01"), rounding=ROUND_HALF_UP) == source):
            why = "与英寸五位再换算为微米两位的算例相同，未证实换算过程"
        elif (self.features and shape == "hole" and row.finish == "-1"
              and size.quantize(Decimal(".01")) == size and source - size == Decimal(".01")
              and size % 1 != Decimal(".5")
              and source.to_integral_value(rounding=ROUND_HALF_UP) == size.to_integral_value(rounding=ROUND_HALF_UP)):
            why = "微米百分位相邻，另按 FEATURES 原始组径逐点核对，未证实内部取舍"
        else:
            raise ValueError(f"{row.tool} TOOL {source} μm 与 NC {size} μm 的刀径差未验证")
        report.details.append(f"{row.tool} TOOL {source} μm，NC {size} μm，{why}")

    def match(self, data: Fields, result: str, diameters: Tuple[Decimal, ...], report: Report) -> Tuple[str, ...]:
        """独立刀径仍逐行精确匹配源 TOOL。配刀回传另用同次 ncrepSIZE 按组核对。"""
        count = len(self.native)
        _columns(data, count, ("ncSIZE", "ncSHAPE", "ncTYPE", "ncCOUNT", "ncSLOTLEN", "ncFINISH_SIZE"), ())
        if len(diameters) != count:
            raise ValueError("独立刀径数与 NC 刀表行数不同")
        groups = {}
        for line, index, size, pilot, columns in _table_rows(result, count):
            if (pilot or len(columns) != 15 or columns[3] != "regular" or columns[10] != str(index)
                    or columns[11] != columns[1] or columns[12] != columns[13]):
                raise ValueError(f"第 {line} 行不符合实测主刀的原行、刀径及分组列")
            groups[index] = (size, f"T{_integer(columns[12], '配刀序号'):02d}")
        pending = self.native.copy()
        source = self.source.copy()
        origins = {}
        references = []
        shared = None
        for i, mm in enumerate(diameters):
            here = f"原行 {i + 1}"
            size = _size(data["ncSIZE"][i], f"{here} ncSIZE")
            shape, kind = data["ncSHAPE"][i], data["ncTYPE"][i]
            key = (size, shape, kind)
            row = pending.pop(key, None)
            if not row or groups[i + 1] != (size, row.tool):
                raise ValueError(f"{here} 分组、刀径、孔型或镀别与 NC 刀表不符")
            hits, finish, length = (data[name][i] for name in ("ncCOUNT", "ncFINISH_SIZE", "ncSLOTLEN"))
            if shape == "text":
                if row.finish == "0":
                    _original(self.trace, "独立文字刀")
                    if ((hits, kind, finish, length) != ("1", "Nplate", "0", "0.47")
                            or {tool.number: tool.diameter_um for tool in self.drl.tools} != self.sizes):
                        raise ValueError(f"{here} 独立文字刀对象数、分组参数或 DRL 声明不符")
                    report.details.append(f"{row.tool} 独立文字刀，Nplate，TOOL、配刀与 NC 分行成品径均为 0")
                elif length == "0.47" or (hits, kind, finish, row.finish) != ("1", "Nplate", "0", "-1"):
                    raise ValueError(f"{here} 文字对象数、镀别或成品径未验证")
                report.details.append(f"{here} {row.tool} 1 个文字对象展开为 {row.hits} 个圆孔，"
                                      "按 TOOL 和 NC 分行计数，字形和位置须另核对")
            elif _integer(hits, f"{here} ncCOUNT") != row.hits:
                raise ValueError(f"{here} ncCOUNT 或 ncFINISH_SIZE 与 NC 刀表不符")
            elif finish != row.finish:
                if not self._shared_finish(key, row, finish):
                    raise ValueError(f"{here} ncCOUNT 或 ncFINISH_SIZE 与 NC 刀表不符")
                shared = row
            if shape == "hole":
                if length != "0":
                    raise ValueError(f"{here} 圆孔 ncSLOTLEN 应为 0")
            else:
                _size(length, f"{here} ncSLOTLEN")
            raw = _size(str(mm), f"{here} 独立刀径") * 1000
            source_finish = 0 if row.finish in ("-1", "0") or row is shared else raw
            if row.adjusted_slot:
                # 此组的 TOOL 钻径和成品径都须精确匹配，不能套用英寸往返的精度候选。
                if raw != size:
                    raise ValueError(f"{here} 槽孔 TOOL 独立刀径与 NC 钻径不一致")
                source_finish = Decimal(row.finish)
            source_key = (raw, "hole" if shape == "text" else shape, kind, row.hits, source_finish)
            if source.pop(source_key, 0) != 1:
                raise ValueError(f"{here} 独立刀径、镀别、孔型、成品径与加工数未唯一匹配 TOOL")
            if origins.setdefault(row.tool, raw) != raw:
                raise ValueError(f"{row.tool} 合并了不同 TOOL 组径")
            self._precision(key, row, raw, report)
            if row.adjusted_slot:
                report.details.append(f"{here} {row.tool} 槽孔（Plate）TOOL、配刀与 NC 刀表一致，"
                                      f"钻径 {size} μm，成品径 {row.finish} μm，按钻径回传")
            references.append(format(size / 1000, "f"))
        if source or pending:
            raise ValueError("TOOL 或 NC 刀表有未匹配行")
        if shared:
            report.details.append(f"{shared.tool} 400 μm 圆孔共刀，Nplate {shared.hits} 孔成品径在 TOOL 为 0，"
                                  "配刀为 −1，NC 分行与同刀 Plate 均为 400，分组及加工数已分别核对")
        if any(row.finish == "0" and shape == "hole" for (_, shape, _), row in self.native.items()):
            report.details.append("400 μm 圆孔 Plate、Nplate 两行成品径在 TOOL、配刀和 NC 刀表中均为 0，"
                                  "原始工单刀号与图元归属仍须另核对")
        if self.features is not None:
            # FEATURES 中只有原组径和圆心。若两把 NC 刀对应相同原组径，换过孔位也能通过总数检查。
            if len(set(origins.values())) != len(origins):
                raise ValueError("FEATURES 缺少原刀号，无法按相同 TOOL 组径区分多把 NC 刀")
            actual = Counter((origins[s.tool.number], op.start) for s in self.drl.sections for op in s.operations)
            if actual != self.features:
                report.issues.append(f"FEATURES 按原组径与圆心严格配对，源未配对 {sum((self.features - actual).values())}，"
                                     f"成品未配对 {sum((actual - self.features).values())}，请核对坐标和分刀")
            else:
                report.details.append(f"FEATURES 与成品按原组径和圆心逐点一致，共 {sum(actual.values())} 孔")
        report.details.append(f"独立刀径逐行对应 TOOL 共 {count} 行，以下配刀单位基准为同轮 NC 报告")
        return tuple(references)


def read_nc_rows(files: Dict[str, Path], drl: DrlFile, trace: Optional[NcTrace], layer: str, report: Report,
                 *, slot_reference: Optional[NcRows] = None) -> NcRows:
    for name in REPORT_FILES[:2]:
        if name not in files:
            raise ValueError(f"缺少 reports/{name}")
    source = Counter()
    for raw, count, shape, kind, finish in _rows(files["tools-mm.txt"], _SOURCE):
        plating = {"non_plated": "Nplate", "plated": "Plate"}.get(kind)
        if not plating or shape not in ("hole", "slot"):
            raise ValueError("TOOL 镀别或孔型未验证")
        source[_size(raw, "TOOL"), shape, plating, _integer(count, "TOOL 加工数"),
               0 if finish == "0" else _size(finish, "TOOL 成品径")] += 1
    native = {}
    sizes = {}
    expected = Counter()
    for raw, count, shape, kind, finish, number, step in _rows(files["table.txt"], _NATIVE, sum(source.values())):
        tool = f"T{_integer(number, 'ncrepTOOL'):02d}"
        size = _size(raw, "ncrepSIZE")
        key = (size, shape, kind)
        adjusted_slot = ((layer, shape, kind) == ("f01_", "slot", "Plate")
                         and (raw, finish) in (("1002", "1000"), ("1272", "1270")))
        if (step != ".overlay" or shape not in ("hole", "slot", "text")
                or (finish not in ("-1", "0", raw) and not adjusted_slot)
                or key in native or sizes.setdefault(tool, size) != size):
            raise ValueError(f"{tool} NC 刀表数据冲突、原组重复或超出已核实范围")
        hits = _integer(count, "ncrepHITS")
        native[key] = _Row(tool, hits, finish, adjusted_slot)
        expected[tool, shape == "slot"] += hits
    _check_f01_groups(layer, native, with_reference=slot_reference is not None)
    actual = Counter((s.tool.number, op.end is not None) for s in drl.sections for op in s.operations)
    if expected != actual:
        raise ValueError("NC 刀表与成品逐刀圆孔、槽孔加工数不一致")
    features = None
    if "features.txt" in files:
        if any(shape != "hole" for _, shape, _ in native):
            raise ValueError("FEATURES 仅覆盖全圆孔")
        features = _features(files["features.txt"], layer, trace)
    elif (all(shape == "hole" for _, shape, _ in native)
          and len({tool.diameter_um for tool in drl.tools}) < len(drl.tools)):
        report.issues.append("成品同径分刀缺少 reports/features.txt，不能按原组径和圆心核对刀号")
    for tool in sizes:
        report.details.append(f"{tool} NC 刀表与成品一致，圆孔 {actual[tool, False]}，G85 {actual[tool, True]}")
    rows = NcRows(source, native, sizes, features, drl, trace, layer)
    if slot_reference is not None:
        rows._check_slot_change(slot_reference, report)
    return rows
