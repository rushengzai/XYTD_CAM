"""按同次 NC 刀表和展平层图元，独立核对普通入口的每一条钻带加工。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Tuple

from .drl_parser import DrlFile


def _decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:[0-9]{1,10}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})", value):
        raise ValueError(f"{label} 数值缺失或格式不明。")
    return Decimal(value)


def _um(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class DrillRegistration:
    x_scale: Decimal
    y_scale: Decimal
    width: Decimal
    height: Decimal
    angle: int
    mirror: bool

    @classmethod
    def from_profile(cls, limits: dict, sx: str, sy: str, angle: int, mirror: bool) -> DrillRegistration:
        x0, y0, x1, y1 = (_decimal(limits.get("gPROF_LIMITS" + key), "Profile 边界")
                          for key in ("xmin", "ymin", "xmax", "ymax"))
        if x0 or y0 or x1 <= 0 or y1 <= 0:
            raise ValueError("仅支持零原点、宽高为正的 Profile。")
        x_scale, y_scale = _decimal(sx, "X 涨缩"), _decimal(sy, "Y 涨缩")
        if x_scale <= 0 or y_scale <= 0 or angle not in (0, 90, 180, 270):
            raise ValueError("钻带注册参数无效。")
        return cls(x_scale, y_scale, x1 * x_scale, y1 * y_scale, angle, mirror)

    def point(self, x_mm: str, y_mm: str) -> Tuple[int, int]:
        x, y = _decimal(x_mm, "X") * self.x_scale, _decimal(y_mm, "Y") * self.y_scale
        if self.angle == 90:
            x, y = y, self.width - x
        elif self.angle == 180:
            x, y = self.width - x, self.height - y
        elif self.angle == 270:
            x, y = self.height - y, x
        if self.mirror:
            x = (self.height if self.angle in (90, 270) else self.width) - x
        return _um(x * 1000), _um(y * 1000)


_COLUMNS = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
_WORD = re.compile(r"""(?:'([^']*)'|"([^"]*)"|([A-Za-z0-9_./+:-]+))(?=\s|$)""")


def _table_rows(text: str):
    """报告为 C Shell 字面数组。拒绝重复字段、缺列和不等长的报告。"""
    columns = {}
    for line in text.replace("\\\r\n", " ").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"\s*set\s+ncrep([A-Z_]+)\s*=\s*\((.*)\)\s*", line)
        if not match or match[1] in columns:
            raise ValueError("NC 刀表格式无效或字段重复。")
        name, body = match.groups()
        values = []
        pos = 0
        for word in _WORD.finditer(body):
            if body[pos:word.start()].strip():
                raise ValueError(f"NC 刀表 {name} 字段无效。")
            values.append(next(value for value in word.groups() if value is not None))
            pos = word.end()
        if body[pos:].strip():
            raise ValueError(f"NC 刀表 {name} 字段不完整。")
        columns[name] = values
    count = len(columns.get("TOOL", ()))
    if not count or not set(_COLUMNS).issubset(columns) or any(len(c) != count for c in columns.values()):
        raise ValueError("NC 刀表为空、缺列或行数不符。")
    return zip(*(columns[name] for name in _COLUMNS))


def _tool_map(table: str, drl: DrlFile) -> Dict[Tuple[Decimal, bool], str]:
    tools = {}
    diameters = {}
    groups = set()
    counts = Counter()
    for number, size, hits, shape, step, plating, finish in _table_rows(table):
        if (not re.fullmatch(r"[0-9]{1,9}", number) or not int(number)
                or not re.fullmatch(r"[0-9]{1,10}", hits) or not int(hits)
                or shape not in ("hole", "slot") or step != ".overlay" or plating not in ("Plate", "Nplate")):
            raise ValueError("NC 刀表刀号、加工数、孔型、镀别或 Step 无法确认。")
        tool = f"T{int(number):02d}"
        raw = _decimal(size, "NC 刀径")
        if raw <= 0 or raw % 1 == Decimal("0.5"):
            raise ValueError(f"{tool} 刀径非正或处于未确认的半微米舍入边界。")
        slot = shape == "slot"
        if tools.setdefault((raw, slot), tool) != tool:
            raise ValueError(f"同径分刀缺少唯一图元归属，无法区分 {raw} µm 的多把刀。")
        if (raw, slot, plating) in groups:
            raise ValueError(f"{tool} NC 刀表原组重复，无法确认加工次数。")
        groups.add((raw, slot, plating))
        finished = _decimal(finish, "成品径")
        if finished != -1 and not 0 <= finished <= raw:
            raise ValueError(f"{tool} 成品径 {finish} µm 无法确认。")
        if diameters.setdefault(tool, raw) != raw:
            raise ValueError(f"NC 刀表 {tool} 对应多个刀径。")
        counts[tool, slot] += int(hits)
    if {t.number: t.diameter_um for t in drl.tools} != {tool: _um(d) for tool, d in diameters.items()}:
        raise ValueError("NC 刀号或刀径与钻带声明不符。")
    actual = Counter((s.tool.number, op.end is not None) for s in drl.sections for op in s.operations)
    if counts != actual:
        raise ValueError("NC 刀表与钻带逐刀圆孔、槽孔加工数不符。")
    return tools


def _feature(line: str, registration: DrillRegistration):
    body, _, attrs = line.partition(";")
    parts = re.sub(r"^#\d+\s+", "", body.strip()).split()
    slot = bool(parts and parts[0] in ("L", "#L"))
    index = 5 if slot else 3
    if (not parts or (not slot and parts[0] not in ("P", "#P"))
            or len(parts) not in ((8,) if slot else (6, 8))
            or not parts[index].startswith("r") or parts[index + 1] != "P"
            or not parts[index + 2].isdecimal()):
        raise ValueError("无法按正圆孔或直槽核对图元。")
    if not slot and len(parts) == 8:
        _decimal(parts[6], "圆孔角度")
        if parts[7] not in ("N", "Y"):
            raise ValueError("圆孔镜像字段无效。")
    start = registration.point(parts[1], parts[2])
    end = registration.point(parts[3], parts[4]) if slot else None
    tail = ".drill_first_last" in attrs.casefold()
    if tail and (slot or '"' in attrs or "'" in attrs or attrs.casefold().count(".drill_first_last") != 1
                 or ".drill_first_last=last" not in re.split(r"[,;\s]+", attrs)):
        raise ValueError("首尾孔属性无法确认。")
    return _decimal(parts[index][1:], "图元刀径"), start, end, tail


def verify_drl(drl: DrlFile, layer: str, features: str, table: str, registration: DrillRegistration) -> None:
    tools = _tool_map(table, drl)
    lines = iter(features.splitlines())
    if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
        raise ValueError("FEATURES 层名缺失或与展平层不一致。")
    expected, tails = Counter(), Counter()
    for number, line in enumerate(lines, 2):
        if not line.strip():
            continue
        try:
            raw, start, end, tail = _feature(line, registration)
        except ValueError as exc:
            raise ValueError(f"FEATURES 第 {number} 行，{exc}") from exc
        tool = tools.get((raw, end is not None))
        if not tool:
            raise ValueError(f"FEATURES 第 {number} 行 {raw} µm 无对应的 NC 刀径与孔型。")
        expected[tool, start, end] += 1
        if tail:
            tails[tool, start, end] += 1
    actual = Counter((s.tool.number, op.start, op.end) for s in drl.sections for op in s.operations)
    if expected != actual:
        missing, extra = expected - actual, actual - expected
        sample = next(iter(missing or extra))
        raise ValueError(f"{sample[0]} 孔位、槽方向、端点或加工次数不符，缺 {sum(missing.values())} 条，"
                         f"多 {sum(extra.values())} 条。请核对 {sample[1:]} µm。")
    ends = Counter((s.tool.number, s.operations[-1].start, s.operations[-1].end) for s in drl.sections)
    if tails - ends:
        raise ValueError("标记尾孔未按刀号、孔位和次数出现在刀段末尾。")
