"""解析同批 TOOL 与 NC 刀表。先验证配刀依据，再核对成品声明和实际加工数。"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

from .drl_findings import DrillReport, feature_context
from .drl_numbered import check_split_numbers, numbered_holes
from .drl_numbers import _decimal, _um
from .drl_parser import DrlFile
from .drl_types import NC_REPORT_SHAPES, NC_REPORT_TYPES, TOOL_TYPE2_VALUES, TOOL_TYPES


_COLUMNS = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE")
_ALLOWED_NC_SHAPES = NC_REPORT_SHAPES
_ALLOWED_NC_TYPES = NC_REPORT_TYPES
_ALLOWED_TOOL_TYPES = TOOL_TYPES
_ALLOWED_TOOL_TYPE2 = TOOL_TYPE2_VALUES
_WORD = re.compile(r"""(?:'([^']*)'|"([^"]*)"|([A-Za-z0-9_./+:-]+))(?=\s|$)""")
_TABLE_ROW_RES = {
    "ncrep": re.compile(r"\s*set\s+ncrep([A-Z_]+)\s*=\s*\((.*)\)\s*"),
    "gTOOL": re.compile(r"\s*set\s+gTOOL([a-z0-9_]+)\s*=\s*\((.*)\)\s*"),
}
_SAFE_FIELD_RE = re.compile(r"[#A-Za-z0-9_.+ -]{0,64}")
_NC_TOOL_NO_RE = re.compile(r"[0-9]{1,9}")
_NC_HITS_RE = re.compile(r"[0-9]{1,10}")
_SOURCE_HITS_RE = re.compile(r"[1-9][0-9]{0,9}")
_LT_HOLE_ROUNDING_UM = Decimal("0.01")
# 同版 LT 在 pnl 独立实导的普通圆孔。不得据此类推其他原径、孔型或放宽偏差。
_LT_ROUND_HOLES = {
    Decimal("400.64"): ("15.773", Decimal("400.63")),
    Decimal("600.64"): ("23.647", Decimal("600.63")),
}
_LT_SLOT_MILS = {diameter: Decimal(mil) for raw, (mil, nc) in _LT_ROUND_HOLES.items() for diameter in (raw, nc)}
# 此组仅适用于单一原编号的标准镀圆孔，不参与同径共刀、直槽或通用取整。
_LT_PLATED_300 = Decimal("299.98")
_LT_HOLE_PAIRS = {**_LT_ROUND_HOLES, _LT_PLATED_300: ("11.81", Decimal("300"))}
_PLATED_PAD = re.compile(r"(?m)^[ \t]*#P[ \t]+\S+[ \t]+\S+[ \t]+r299\.980*(?=\s)")
_FLAT_SYMBOL = re.compile(r"\br0*(?:1299\.97|[46]00\.6[34])0*(?=\s)")


def needs_flat_tools(features: str) -> bool:
    if "299.98" in features and _PLATED_PAD.search(features):
        return True
    if not any(s in features for s in ("1299.97", "00.63", "00.64")):
        return False
    return bool(_FLAT_SYMBOL.search(features))


def _columns(text: str, prefix="ncrep", fields=_COLUMNS):
    """报告为 C Shell 字面数组。拒绝重复字段、缺列和不等长的报告。"""
    columns, label = {}, ("NC 刀表" if prefix == "ncrep" else "TOOL 刀表")
    row_re = _TABLE_ROW_RES.get(prefix) or re.compile(
        r"\s*set\s+" + prefix + (r"([A-Z_]+)" if prefix == "ncrep" else r"([a-z0-9_]+)") + r"\s*=\s*\((.*)\)\s*"
    )
    for line in text.replace("\\\r\n", " ").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = row_re.fullmatch(line)
        if not match or match[1] in columns:
            raise ValueError(f"{label}格式无效或字段重复。")
        name, body = match.groups()
        values, pos = [], 0
        for word in _WORD.finditer(body):
            if body[pos:word.start()].strip():
                raise ValueError(f"{label} {name} 字段无效。")
            values.append(next(value for value in word.groups() if value is not None))
            pos = word.end()
        if body[pos:].strip():
            raise ValueError(f"{label} {name} 字段不完整。")
        columns[name] = values
    count = len(columns.get(fields[0], ()))
    if prefix == "gTOOL" and not columns.get("type"):
        raise ValueError("TOOL 刀表为空或缺少 gTOOLtype。")
    if not count or not set(fields).issubset(columns) or any(len(c) != count for c in columns.values()):
        raise ValueError(f"{label}为空、缺列或行数不符。")
    return columns


def _table_rows(text: str, prefix="ncrep", fields=_COLUMNS):
    columns = _columns(text, prefix, fields)
    return zip(*(columns[name] for name in fields))


def _field_value(value: str) -> str:
    """故障摘要只回显短协议值，不带出路径、属性或任意引号内容。"""
    return repr(value) if _SAFE_FIELD_RE.fullmatch(value) else "[已隐藏]"


def _unconfirmed_lt_declaration(raw: Decimal, declaration: int) -> bool:
    """仅用于区分待复核与已确认错误，绝不能用这个现场假设放行刀径。"""
    # LT 多组声明与先留四位毫米再按三位毫米输出相容。半微米处仍无通用工艺结论。
    mm = (raw / 1000).quantize(Decimal(".0001"), rounding=ROUND_HALF_UP)
    return (mm * 1000 % 1 == Decimal(".5") and abs(_um(raw) - declaration) == 1
            and Decimal(format(float(mm), ".3f")) * 1000 == declaration)


def _check_declarations(drl, diameters, counts, report, *, paired, trusted=None):
    headers = {t.number: t for t in drl.tools}
    for tool in sorted(headers.keys() | diameters.keys() if trusted is None else trusted):
        actual = headers.get(tool)
        raw = diameters.get(tool)
        if actual is None:
            detail = f"{tool} NC 钻径 {raw} µm，DRL 缺少此刀声明。"
        elif raw is None:
            detail = f"{tool} DRL 第 {actual.line} 行多出 {actual.diameter_um} µm 刀，NC 刀表无此刀。"
        elif raw % 1 == Decimal("0.5") and actual.diameter_um in (int(raw), int(raw) + 1):
            # 已在刀表行记录半微米停批。两种相邻声明均不能据此确定为错刀。
            continue
        elif actual.diameter_um != _um(raw):
            detail = (f"{tool} NC 钻径 {raw} µm，预期 {_um(raw)} µm，"
                      f"DRL 第 {actual.line} 行声明 {actual.diameter_um} µm。")
            if paired and _unconfirmed_lt_declaration(raw, actual.diameter_um):
                report.reject("NC 刀号或刀径与钻带声明不符，LT 半微米舍入路径待复核。",
                              detail + "LT 中间精度可能落在半微米边界，请核对同版刀表、刀径声明和取整依据。")
                continue
        else:
            continue
        report.reject("NC 刀号或刀径与钻带声明不符。", detail + "请核对刀号和刀径。", confirmed=True)
    hits = Counter([(s.tool.number, op.end is not None) for s in drl.sections for op in s.operations])
    if counts != hits:
        for tool, slot in sorted(counts.keys() | hits.keys()):
            if trusted is not None and tool not in trusted:
                continue
            want, actual = counts[tool, slot], hits[tool, slot]
            if want != actual:
                size = diameters[tool] if tool in diameters else headers[tool].diameter_um
                detail = (f"{tool} 钻径 {size} µm，{'槽孔' if slot else '圆孔'}加工数不符，"
                          f"NC {want} 次，DRL {actual} 次。请核对加工次数和孔型。")
                report.reject("NC 刀表与钻带逐刀圆孔、槽孔加工数不符。", detail, confirmed=True)


def _tool_map(table: str, drl: DrlFile, paired: bool, report: DrillReport):
    """NC 报告分列文字与普通孔，钻带成品按同一刀号合并核对圆孔次数。"""
    tools, diameters, groups, counts, text_hits = {}, {}, set(), Counter(), 0
    uncertain = set()
    declarations = {t.number: t for t in drl.tools}
    try:
        rows = _table_rows(table)
    except ValueError as exc:
        report.reject(str(exc), f"{exc}请核对同批 NC 刀表是否完整。")
        return {}, 0, {}, False
    for row, (number, size, hits, shape, step, plating) in enumerate(rows, 1):
        issues = []
        tool = ""
        if not _NC_TOOL_NO_RE.fullmatch(number) or not int(number):
            issues.append(f"NC 刀表刀号（ncrepTOOL）无效：{_field_value(number)}。")
        else:
            tool = f"T{int(number):02d}"
        if not _NC_HITS_RE.fullmatch(hits) or not int(hits):
            issues.append(f"NC 刀表加工数（ncrepHITS）无效：{_field_value(hits)}。")
        if shape not in _ALLOWED_NC_SHAPES:
            issues.append(f"NC 刀表孔型（ncrepSHAPE）暂不支持：{_field_value(shape)}。")
        if step != ".overlay":
            issues.append(f"NC 刀表 Step（ncrepSTEP）异常：{_field_value(step)}，预期 '.overlay'。")
        if plating not in _ALLOWED_NC_TYPES:
            issues.append(f"NC 刀表镀别（ncrepTYPE）暂不支持：{_field_value(plating)}。")
        try:
            raw = _decimal(size, "NC 刀径")
            if raw <= 0:
                issues.append(f"{tool} 刀径非正或处于未确认的半微米舍入边界。")
        except ValueError as exc:
            raw = None
            issues.append(str(exc))
        context = f"NC 第 {row} 行 {tool}" + (f" 钻径 {raw} µm" if raw is not None else "")
        if raw is not None and raw > 0 and raw % 1 == Decimal("0.5"):
            issue = f"{tool} NC 钻径 {raw} µm 处于未确认的半微米舍入边界。"
            if issues:
                issues.append(issue)
            else:
                # 只是不知声明如何取整。原径、刀号和次数仍可用于本批的独立差异检查。
                actual = declarations.get(tool)
                header = f"DRL 第 {actual.line} 行声明 {actual.diameter_um} µm，" if actual else ""
                report.reject(issue, f"{context}，{header}半微米舍入未确认。请核对对应机台的取整依据。")
        if issues:
            uncertain.add(tool)
            for issue in issues:
                report.reject(issue, f"{context}，{issue}请核对同批 NC 刀表。")
            continue
        if shape == "text":
            if not paired or text_hits or raw != 400 or plating != "Nplate":
                uncertain.update((tool, tools.get((400, "text"), tool)))
                report.reject("NC 文字刀组未核实。", f"{context}，请核对文字刀组、镀别与钻径。")
            text_hits = int(hits)
        assigned = tools.setdefault((raw, shape), tool)
        if assigned != tool:
            uncertain.update((assigned, tool))
            msg = f"同径分刀缺少唯一图元归属，无法区分 {raw} µm 的多把刀。"
            report.reject(msg, f"{context}，{msg}请核对 {assigned} 和 {tool} 的分刀依据。")
        if (raw, shape, plating) in groups:
            uncertain.add(tool)
            msg = f"{tool} NC 刀表原组重复，无法确认加工次数。"
            report.reject(msg, f"{context}，{msg}请核对孔型和镀别。")
        groups.add((raw, shape, plating))
        if diameters.setdefault(tool, raw) != raw:
            uncertain.add(tool)
            report.reject(f"NC 刀表 {tool} 对应多个刀径。", f"{context}，请核对与 {diameters[tool]} µm 的刀号冲突。")
        counts[tool, shape == "slot"] += int(hits)
    complete = not uncertain
    if complete:
        _check_declarations(drl, diameters, counts, report, paired=paired)
    elif "" not in uncertain:
        # 刀号全可辨时，仅比较两端均有声明且该刀所有 NC 行均可信的刀径和加工数。
        # 不从局部刀表推断缺刀、多刀或图元归属。
        trusted = (diameters.keys() & {t.number for t in drl.tools}) - uncertain
        if trusted:
            _check_declarations(drl, diameters, counts, report, paired=paired, trusted=trusted)
    return tools, text_hits, diameters, complete


def check_source_types(text: str, report: DrillReport) -> None:
    """清孔会改变加工数，预检仅核对源刀表已有的类型及子类型。"""
    try:
        columns = _columns(text, "gTOOL", ("type",))
    except ValueError as exc:
        report.reject(str(exc), f"{exc}请核对 TOOL 回显是否完整。")
        return
    for i in range(len(columns["type"])):
        for check, key in ((_check_tool_type, "type"), (_check_tool_type2, "type2")):
            if key not in columns:
                continue
            try:
                check(i + 1, columns[key][i])
            except ValueError as exc:
                fields = []
                if "num" in columns and _NC_TOOL_NO_RE.fullmatch(columns["num"][i]) and int(columns["num"][i]):
                    fields.append(f"源刀号 {columns['num'][i]}")
                if "drill_size" in columns:
                    try:
                        fields.append(f"钻径 {_decimal(columns['drill_size'][i], '钻径')} µm")
                    except ValueError:
                        pass
                detail = "，".join(fields) + "。" if fields else ""
                report.reject(str(exc), f"{exc}{detail}请核对源刀表类型。")


def _check_tool_type(number: int, plating: str) -> None:
    if plating not in _ALLOWED_TOOL_TYPES:
        raise ValueError(f"TOOL 第 {number} 行，钻孔类型（gTOOLtype）暂不支持：{_field_value(plating)}。")


def _check_tool_type2(number: int, kind: str) -> None:
    if kind and kind not in _ALLOWED_TOOL_TYPE2:
        raise ValueError(f"TOOL 第 {number} 行，钻孔子类型（gTOOLtype2）暂不支持：{_field_value(kind)}。")


def _source_rows(text: str):
    fields = ("drill_size", "shape", "type", "type2", "count", "min_tol", "max_tol")
    for number, row in enumerate(_table_rows(text, "gTOOL", fields), 1):
        size, shape, plating, kind, hits, lo, hi = row
        _check_tool_type(number, plating)
        _check_tool_type2(number, kind)
        if not _SOURCE_HITS_RE.fullmatch(hits):
            raise ValueError("展平 TOOL 加工数无效。")
        yield (_decimal(size, "TOOL 钻径"), shape,
               plating, kind, int(hits), _decimal(lo, "下公差"), _decimal(hi, "上公差"))


def _slot_conversion(source: str, table: str) -> int:
    """仅限实导证实的 r51.18 槽。禁止按最近刀径猜分刀或补偿。"""
    size = Decimal("1299.97")
    origin = [row for row in _source_rows(source) if row[1] == "slot" and row[0] in (size, 1300)]
    assigned = [row for row in _table_rows(table) if row[3] == "slot" and Decimal(row[1]) == 1300]
    if len(origin) == len(assigned) == 1:
        _, _, hits, _, _, plating = assigned[0]
        if (plating == "Plate"
                and origin[0] == (size, "slot", "plated", "standard", int(hits), 0, 0)):
            return int(hits)
    raise ValueError("1299.97 µm 直槽缺少唯一同批 TOOL、NC 刀径和加工数依据。")


def needs_numbered_tools(source: str, features: str = "") -> bool:
    """镀孔、Via、同原径多源或直槽需要追溯原编号。仅单源非镀圆孔沿用原取证路径。"""
    try:
        targets = [r for r in _source_rows(source)
                   if r[0] in _LT_ROUND_HOLES or (r[1] == "slot" and r[0] in _LT_SLOT_MILS)
                   or (r[0] == _LT_PLATED_300 and r[1:3] == ("hole", "plated"))]
    except ValueError:
        return False  # 不从残缺刀表猜测。实际核验时仍会检查该表。
    if any(row[1:3] == ("hole", "plated") for row in targets):
        return True
    if not targets or not features:
        return False
    if any(row[1:3] != ("hole", "non_plated") for row in targets):
        return True
    first = {}
    symbols = {f"r{r[0]}" for r in targets}
    for line in features.splitlines():
        parts = line.partition(";")[0].split()
        if (len(parts) == 8 and parts[0] == "#P" and parts[3] in symbols
                and first.setdefault(parts[3], parts[5]) != parts[5]):
            return True
    return False


def _numbered_rows(text):
    numbers = _columns(text, "gTOOL", ("num",))["num"]
    if len(set(numbers)) != len(numbers) or not all(_SOURCE_HITS_RE.fullmatch(n) for n in numbers):
        raise ValueError("临时层原编号 TOOL 存在重复或无效刀号。")
    return dict(zip(numbers, _source_rows(text), strict=True))


def checked_number_refresh(initial, prior, fresh, source, numbered):
    """仅核对本次查询的原文，禁止补号或从 NC 和成品推测新号。"""
    if fresh == prior:
        return {}
    return check_split_numbers(initial, prior, fresh, _source_rows(source), *map(_numbered_rows, numbered))


def _lt_hole_hits(source, table, raw, size, tool, numbered, features, first_number):
    """同一声明范围限同原径、同一把 NC 圆刀。按真实源编号逐个验证，不从成品反推。"""
    if not source:
        raise ValueError(f"{raw} µm 普通圆孔缺少同批展平 TOOL，无法确认 {tool} 的 {size} µm 配刀。")
    nominal = _um(raw)
    summary = list(_source_rows(source))
    rows = [row for row in summary if _um(row[0]) == nominal]
    nc = [row for row in _table_rows(table) if _um(Decimal(row[1])) == nominal]
    if any(row[1] == "slot" for row in rows) or any(row[3] == "slot" for row in nc):
        raise ValueError(f"{tool} {raw} µm 圆孔同档含槽刀，圆孔取整不能用于直槽，请核对分刀和有向槽端点。")
    if raw != _LT_PLATED_300 and len(rows) == len(nc) == 1 and not numbered:
        number, diameter, count, shape, step, plating = nc[0]
        if (rows[0] == (raw, "hole", "non_plated", "standard", int(count), 0, 0)
                and (f"T{int(number):02d}", Decimal(diameter), shape, step, plating)
                == (tool, size, "hole", ".overlay", "Nplate")):
            return {("non_plated", first_number): int(count)}
    if nc and all(f"T{int(r[0]):02d}" == tool and Decimal(r[1]) == size
                  and r[3:5] == ("hole", ".overlay") for r in nc):
        hits = {r[5]: int(r[2]) for r in nc}
        try:
            if not numbered or len(numbered) != 2 or len(hits) != len(nc):
                raise ValueError("未取得同批双单位原编号 TOOL 或 NC 镀别分行不唯一。")
            metric, imperial = map(_numbered_rows, numbered)
            columns = [_columns(text, "gTOOL", ("drill_size",)) for text in (source, *numbered)]
            return numbered_holes(raw, Decimal(_LT_HOLE_PAIRS[raw][0]), hits, summary,
                                  metric, imperial, features, columns, single_plated=raw == _LT_PLATED_300)
        except ValueError as exc:
            counts = "、".join(f"{k} {v} 次" for k, v in hits.items())
            raise ValueError(f"{tool} {size} µm 圆刀含 {counts}，缺少唯一依据确认 {raw} µm 原孔归属。"
                             f"{exc}请按镀别核对原刀号和配刀明细。") from exc
    raise ValueError(f"{raw} µm 普通圆孔与 {tool} {size} µm 缺少唯一同批 TOOL、NC 镀别和加工数依据。")


_HOLE_LABELS = {"plated": "镀孔", "non_plated": "普通非镀孔", "via": "Via 孔"}


class HoleTools:
    """只用同批输入判定 LT 圆孔配刀。需原编号的孔逐行核属性及源刀号，不走快捷缓存。"""

    def __init__(self, tools, source, table, numbered=None, features=("", None), measured=None):
        self.tools, self.source, self.table = tools, source, table
        self.measured = measured
        self.numbered, self.features = numbered, features
        self.by_um = Counter(_um(size) for size, shape in tools if shape == "hole")
        self.origins, self.required = {}, {}
        self.seen = Counter()
        self.slots = Counter()
        self.slot_examples = {}
        self._failed = {}
        self._candidates = None

    def unmatched(self, raw, shape):
        """只作诊断。相同整数声明值不能证明原始刀径等效，也不用于反推归属。"""
        if self._candidates is None:
            self._candidates = {}
            for (size, kind), number in self.tools.items():
                key = _um(size), kind
                self._candidates[key] = None if key in self._candidates else (number, size)
        message = f"{raw} µm 无对应的 NC 刀径与孔型。"
        other = self._candidates.get((_um(raw), shape))
        if other:
            tool, size = other
            if shape == "slot" and raw in _LT_ROUND_HOLES and size == _LT_ROUND_HOLES[raw][1]:
                return (f"{tool} 直槽原径 {raw} µm，NC {size} µm。该换算仅核实圆孔，"
                        "请人工复核槽刀、走向和两端坐标。")
            message += f"请核对同孔型 {tool} 的 NC 钻径 {size} µm，不能凭整数取整结果配刀。"
        return message

    def _require_group(self, tool, raw, size, attrs, number):
        # 整组不成立时复用拒绝原因，仍逐孔核对属性、位置并记行号。
        if tool in self._failed:
            raise ValueError(self._failed[tool])
        if tool not in self.required:
            try:
                self.required[tool] = _lt_hole_hits(self.source, self.table, raw, size, tool,
                                                    self.numbered, self.features, number)
            except ValueError as exc:
                self._failed[tool] = str(exc)
                raise
        kind = attrs.removeprefix(".drill=") if attrs else "plated"
        if (kind, number) not in self.required[tool]:
            raise ValueError(f"{tool} {raw} µm 源刀号 {number} 与原编号 TOOL 的镀别或刀号不一致。")
        self.seen[tool, kind, number] += 1

    def match(self, raw, line, inch):
        tool = self.tools.get((raw, "hole"))
        if not tool and self.measured and raw == self.measured.raw:
            tool = self.tools.get((self.measured.nc, "hole"))
        if not tool:
            nominal = _um(raw)
            if abs(raw - nominal) <= _LT_HOLE_ROUNDING_UM and self.by_um[nominal] == 1:
                tool = self.tools.get((nominal, "hole"))
            elif raw in _LT_HOLE_PAIRS:
                mil, size = _LT_HOLE_PAIRS[raw]
                tool = self.tools.get((size, "hole"))
                if tool:
                    body, _, attrs = line.partition(";")
                    parts = body.split()
                    if (len(parts) != 8 or parts[0] != "#P" or parts[3] != f"r{raw}"
                            or inch.partition(";")[0].split()[3] != f"r{mil}"
                            or attrs not in ("", ".drill=plated", ".drill=non_plated", ".drill=via")
                            or not _SOURCE_HITS_RE.fullmatch(parts[5])):
                        raise ValueError(f"{tool} {raw} µm 的双单位符号、普通圆孔属性或源刀号不一致。")
                    self._require_group(tool, raw, size, attrs, parts[5])
        if tool and self.origins.setdefault(tool, raw) != raw:
            raise ValueError(f"{tool} 对应多个圆孔图元刀径（{self.origins[tool]}、{raw} µm），无法确认取整归属。"
                             "请核对这两种原径是否被合刀。")
        return tool

    def observe_slot(self, raw, line, oval):
        if raw in _LT_SLOT_MILS and (not oval or self.source):
            # 两个原径可能有同一 mil 符号和整数声明，不能用其中任一值代替公制原径。
            parts = line.partition(";")[0].split()
            self.slots[raw, parts[-3 if oval else -1]] += 1
            if raw not in self.slot_examples:
                self.slot_examples[raw] = feature_context(parts[-8:])

    def _check_slots(self, report):
        if self.features[1] is None or not (self.slots or self.numbered or "slot" in self.source):
            return
        actual, summary = Counter(), Counter()
        for (raw, _), count in self.slots.items():
            actual[raw] += count
        if self.source:
            for raw, shape, _, _, count, *_ in _source_rows(self.source):
                if shape == "slot" and raw in _LT_SLOT_MILS:
                    summary[raw] += count
        for raw in sorted(actual.keys() | summary.keys()):
            if actual[raw] != summary[raw]:
                tool = self.tools.get((raw, "slot"), "")
                evidence = f"{summary[raw]} 次" if self.source else "缺失"
                report.reject(f"{tool} 直槽 {raw} µm 图元 {actual[raw]} 次，同批展平 TOOL {evidence}。"
                              f"{self.slot_examples.get(raw, '')}请人工核对原槽刀、槽向与端点。")
        if self.numbered:
            metric, imperial = map(_numbered_rows, self.numbered)
            keys = set(self.slots)
            keys.update((r[0], n) for n, r in metric.items() if r[1] == "slot" and r[0] in _LT_SLOT_MILS)
            for n, row in imperial.items():
                if row[1] == "slot" and row[0] in _LT_SLOT_MILS.values() and n not in metric:
                    report.reject(f"直槽 {row[0]} mil 源刀号 {n} 缺少公制原编号 TOOL，请人工核对槽刀。")
            for raw, n in sorted(keys):
                row = metric.get(n)
                if (not row or row[:2] != (raw, "slot") or row[4] != self.slots[raw, n]
                        or imperial.get(n) != (_LT_SLOT_MILS[raw], *row[1:])):
                    report.reject(f"直槽 {raw} µm 源刀号 {n} 与双单位原编号 TOOL 不符。"
                                  f"{self.slot_examples.get(raw, '')}请人工核对原刀径、加工数及端点。")

    def check_counts(self, report):
        try:
            self._check_slots(report)
        except ValueError as exc:
            report.reject(f"直槽原径无法核实，{exc}请人工核对同批 TOOL。")
        for tool, groups in self.required.items():
            for (kind, n), expected in groups.items():
                seen = self.seen[tool, kind, n]
                if seen != expected:
                    report.reject(f"{tool} {_HOLE_LABELS[kind]} {self.origins[tool]} µm 源刀号 {n} 图元 {seen} 次，"
                                  f"同批刀表依据为 {expected} 次，请核对加工数和分刀依据。")

    def record(self, report, diameters):
        for tool, raw in self.origins.items():
            size = diameters[tool]
            if self.measured and raw == self.measured.raw:
                pair = self.measured
                report.add("equivalent", f"{tool} 独立机台镀圆孔 {raw} µm / {pair.mil} mil，"
                           f"普通源刀号 {pair.ordinary} 共 {pair.hits - 1} 次，尾孔源刀号 {pair.tail} 1 次，"
                           f"NC {size} µm，DRL {_um(size)} µm。")
            elif tool in self.required:
                mil, _ = _LT_HOLE_PAIRS[raw]
                for kind, n in self.required[tool]:
                    report.add("equivalent", f"{tool} {_HOLE_LABELS[kind]} {raw} µm / {mil} mil，源刀号 {n}，"
                               f"NC {size} µm，DRL {_um(size)} µm，同批 TOOL、次数及孔位均相符，"
                               f"共 {self.seen[tool, kind, n]} 次。")
            elif raw != size:
                report.add("equivalent", f"{tool} LT 圆孔 {raw} µm 唯一匹配 {size} µm，已核对取整及孔位。")
