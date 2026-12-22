"""按同次 NC 刀表和展平层图元，独立核对普通入口的每一条钻带加工。"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from itertools import product, zip_longest
from typing import Callable, Optional, Tuple

from .drl_parser import DrlFile
from .drl_text import expand_lt_text

logger = logging.getLogger(__name__)
_PER_MM = 400000  # 一个网格单位为 0.0025 µm
_PER_INCH = 10160000


def _decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:[0-9]{1,10}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})", value):
        raise ValueError(f"{label} 数值缺失或格式不明。")
    return Decimal(value)


def _um(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _axis_ticks(mm: str, inch: str) -> Tuple[int, ...]:
    """只从两份 FEATURES 确定网格候选。不能用成品反选源坐标。"""
    metric = _decimal(mm, "毫米坐标") * _PER_MM
    imperial = _decimal(inch, "英寸坐标") * _PER_INCH
    if metric % 1:
        raise ValueError("毫米坐标不在 Genesis 网格上。")
    # E105 的毫米回显会将距整数微米至多 12 个网格的点简写成整数微米。
    # 英寸回显保留七位小数，末位的半个单位是 0.508 个网格。
    span = 12 if metric % 400 == 0 else 0
    near = _um(imperial)
    candidates = tuple(t for t in range(near - 1, near + 2)
                       if abs(t - metric) <= span and abs(t - imperial) <= Decimal("0.508"))
    if not candidates:
        raise ValueError(f"毫米与英寸坐标不一致（{mm} mm，{inch} inch）。")
    return candidates


def _lt_um(ticks: int) -> int:
    # 与实导对照过的单位换算顺序。直接除法或先转十进制毫米都会改变半微米边界。
    mm = ticks * (1.0 / _PER_INCH) * 25.4
    return _um(Decimal(format(mm, ".17g")) * 1000)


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

    def _orient(self, x, y, width, height):
        if self.angle == 90:
            x, y = y, width - x
        elif self.angle == 180:
            x, y = width - x, height - y
        elif self.angle == 270:
            x, y = height - y, x
        if self.mirror:
            x = (height if self.angle in (90, 270) else width) - x
        return x, y

    def point(self, x_mm: str, y_mm: str) -> Tuple[int, int]:
        """未指定 LT 双单位证据的机台保留原有十进制算法。"""
        x, y = _decimal(x_mm, "X") * self.x_scale, _decimal(y_mm, "Y") * self.y_scale
        x, y = self._orient(x, y, self.width, self.height)
        return _um(x * 1000), _um(y * 1000)

    def lt_point(self, x: int, y: int) -> Tuple[int, int]:
        """LT 先涨缩并向零截断回网格，再按注册方向变换有向端点。"""
        x, y = int(x * self.x_scale), int(y * self.y_scale)
        width, height = int(self.width * _PER_MM), int(self.height * _PER_MM)
        x, y = self._orient(x, y, width, height)
        return _lt_um(x), _lt_um(y)

    def paired_point(self, mm, inch) -> Tuple[int, int]:
        xs, ys = (_axis_ticks(m, i) for m, i in zip(mm, inch))
        points = {self.lt_point(x, y) for x, y in product(xs, ys)}
        if len(points) != 1:
            raise AmbiguousPosition("双单位坐标存在多个不同的加工位置，无法唯一核验。")
        return points.pop()


_COLUMNS = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
_WORD = re.compile(r"""(?:'([^']*)'|"([^"]*)"|([A-Za-z0-9_./+:-]+))(?=\s|$)""")


def _table_rows(text: str, prefix="ncrep", fields=_COLUMNS):
    """报告为 C Shell 字面数组。拒绝重复字段、缺列和不等长的报告。"""
    columns = {}
    field_pattern = r"([A-Z_]+)" if prefix == "ncrep" else r"([a-z0-9_]+)"
    for line in text.replace("\\\r\n", " ").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = re.fullmatch(r"\s*set\s+" + prefix + field_pattern + r"\s*=\s*\((.*)\)\s*", line)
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
    count = len(columns.get(fields[0], ()))
    if not count or not set(fields).issubset(columns) or any(len(c) != count for c in columns.values()):
        raise ValueError("NC 刀表为空、缺列或行数不符。")
    return zip(*(columns[name] for name in fields))


def _tool_map(table: str, drl: DrlFile, allow_text: bool):
    """NC 报告分列文字与普通孔，成品按同一刀号合并核对圆孔次数。"""
    tools = {}
    diameters = {}
    groups = set()
    counts = Counter()
    text_hits = 0
    for number, size, hits, shape, step, plating, finish in _table_rows(table):
        if (not re.fullmatch(r"[0-9]{1,9}", number) or not int(number)
                or not re.fullmatch(r"[0-9]{1,10}", hits) or not int(hits)
                or shape not in ("hole", "slot", "text") or step != ".overlay" or plating not in ("Plate", "Nplate")):
            raise ValueError("NC 刀表刀号、加工数、孔型、镀别或 Step 无法确认。")
        tool = f"T{int(number):02d}"
        raw = _decimal(size, "NC 刀径")
        if raw <= 0 or raw % 1 == Decimal("0.5"):
            raise ValueError(f"{tool} 刀径非正或处于未确认的半微米舍入边界。")
        slot = shape == "slot"
        if shape == "text":
            if (not allow_text or text_hits or raw != 400 or plating != "Nplate"
                    or _decimal(finish, "文字成品径") not in (-1, 0, raw)):
                raise ValueError("NC 文字刀组未核实。")
            text_hits = int(hits)
        if tools.setdefault((raw, shape), tool) != tool:
            raise ValueError(f"同径分刀缺少唯一图元归属，无法区分 {raw} µm 的多把刀。")
        if (raw, shape, plating) in groups:
            raise ValueError(f"{tool} NC 刀表原组重复，无法确认加工次数。")
        groups.add((raw, shape, plating))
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
    return tools, text_hits


class AmbiguousPosition(ValueError):
    """同一对回显跨越了加工舍入边界，需要同次 S&R 佐证。"""


@dataclass(frozen=True)
class DrillRepeat:
    metric: dict
    imperial: dict
    child_mm: str
    child_inch: str
    local_mm: str
    local_inch: str

    def resolve(self, layer: str, mm: str, inch: str):
        """用直接子板坐标和阵列偏移交叉核对每一行。只接受单条无旋转、无镜像的直线阵列。"""
        def field(name):
            a, b = self.metric.get("gSR" + name), self.imperial.get("gSR" + name)
            if not isinstance(a, list) or not isinstance(b, list) or len(a) != 1 or len(b) != 1:
                raise ValueError(f"S&R {name} 不是单行。")
            return a[0], b[0]

        def single(name):
            a, b = field(name)
            if a != b:
                raise ValueError(f"S&R {name} 双单位不一致。")
            return a

        def ticks(name):
            values = _axis_ticks(*field(name))
            if len(values) != 1:
                raise ValueError(f"S&R {name} 网格不唯一。")
            return values[0]

        if (not single("step") or single("angle") != "0" or single("mirror") != "no"
                or any(info.get("gSRflip") not in (None, [], ["no"]) for info in (self.metric, self.imperial))):
            raise ValueError("无法按平移阵列复核 S&R。")
        sizes = single("nx"), single("ny")
        if not all(re.fullmatch("[1-9][0-9]{0,5}", value) for value in sizes) or "1" not in sizes:
            raise ValueError("S&R 不是单行或单列阵列。")
        nx, ny = map(int, sizes)
        x0, y0, dx, dy = (ticks(key) for key in ("xa", "ya", "dx", "dy"))
        if (nx > 1 and not dx) or (ny > 1 and not dy):
            raise ValueError("S&R 重复间距为零。")

        def pads(text, name):
            result = []
            for line in _lines(text, name):
                parts = line.split()
                if len(parts) < 6 or parts[0] != "#P" or not parts[5].isdecimal():
                    raise ValueError("S&R 补充核验仅支持有序圆孔。")
                # 展平后会重新编号，刀径、极性、角度、镜像和属性仍须一致。
                result.append((parts[1:3], parts[3:5] + parts[6:]))
            return result

        if not layer.endswith("_"):
            raise ValueError("无法确定 S&R 源图层。")
        source = layer[:-1]
        flat = pads(mm, layer), pads(inch, layer)
        child = pads(self.child_mm, source), pads(self.child_inch, source)
        local = pads(self.local_mm, source), pads(self.local_inch, source)
        if (not child[0] or any(len(a) != len(b) for a, b in (flat, child, local))
                or len(flat[0]) != nx * ny * len(child[0]) + len(local[0])):
            raise ValueError("S&R 展开数量与展平层不一致。")
        for full, own in zip(flat, local):
            if own and full[-len(own):] != own:
                raise ValueError("S&R 本层圆孔与展平层不一致。")
        resolved = {}
        for i in range(nx * ny * len(child[0])):
            index, pos = divmod(i, len(child[0]))
            offsets = x0 + (index % nx) * dx, y0 + (index // nx) * dy
            if any(full[i][1] != part[pos][1] for full, part in zip(flat, child)):
                raise ValueError("S&R 圆孔属性或顺序不一致。")
            point = []
            for axis, offset in enumerate(offsets):
                targets = _axis_ticks(*(rows[i][0][axis] for rows in flat))
                origins = _axis_ticks(*(rows[pos][0][axis] for rows in child))
                common = set(targets).intersection(t + offset for t in origins)
                if len(common) != 1:
                    raise ValueError("S&R 与展平层无法确定唯一网格位置。")
                point.append(common.pop())
            resolved[i + 2] = tuple(point)
        return resolved


def _feature(line: str, registration: DrillRegistration, inch: Optional[str], resolved=None):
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
    raw = _decimal(parts[index][1:], "图元刀径")
    if inch is None:
        start = registration.point(parts[1], parts[2])
        end = registration.point(parts[3], parts[4]) if slot else None
    else:
        other, _, other_attrs = inch.partition(";")
        imperial = re.sub(r"^#\d+\s+", "", other.strip()).split()
        if (len(imperial) != len(parts) or imperial[0] != parts[0]
                or imperial[index + 1:] != parts[index + 1:] or attrs != other_attrs
                or other.split()[0] != body.split()[0] or not imperial[index].startswith("r")):
            raise ValueError("双单位图元类型、编号或属性不一致。")
        mil = _decimal(imperial[index][1:], "英制图元刀径")
        # 英制符号按 mil 保留三位，成品和 NC 原径仍逐值比较。
        if (raw / Decimal("25.4")).quantize(Decimal(".001"), rounding=ROUND_HALF_UP) != mil:
            raise ValueError("双单位图元刀径不一致。")
        start = (registration.lt_point(*resolved) if resolved is not None
                 else registration.paired_point(parts[1:3], imperial[1:3]))
        end = registration.paired_point(parts[3:5], imperial[3:5]) if slot else None
    tail = ".drill_first_last" in attrs.casefold()
    if tail and (slot or '"' in attrs or "'" in attrs or attrs.casefold().count(".drill_first_last") != 1
                 or ".drill_first_last=last" not in re.split(r"[,;\s]+", attrs)):
        raise ValueError("首尾孔属性无法确认。")
    return raw, start, end, tail


def _source_rows(text: str):
    fields = ("drill_size", "finish_size", "shape", "type", "type2", "count", "min_tol", "max_tol")
    for size, finish, shape, plating, kind, hits, lo, hi in _table_rows(text, "gTOOL", fields):
        if not re.fullmatch(r"[1-9][0-9]{0,9}", hits):
            raise ValueError("展平 TOOL 加工数无效。")
        yield (_decimal(size, "TOOL 钻径"), _decimal(finish, "TOOL 成品径"), shape,
               plating, kind, int(hits), _decimal(lo, "下公差"), _decimal(hi, "上公差"))


def _slot_conversion(source: str, table: str) -> int:
    """仅限实导证实的 r51.18 槽。禁止按最近刀径猜分刀或补偿。"""
    size = Decimal("1299.97")
    origin = [row for row in _source_rows(source) if row[2] == "slot" and row[0] in (size, 1300)]
    assigned = [row for row in _table_rows(table) if row[3] == "slot" and Decimal(row[1]) == 1300]
    if len(origin) == len(assigned) == 1:
        _, _, hits, _, _, plating, finish = assigned[0]
        if (plating == "Plate" and Decimal(finish) == 1300
                and origin[0] == (size, size, "slot", "plated", "standard", int(hits), 0, 0)):
            return int(hits)
    raise ValueError("1299.97 µm 直槽缺少唯一同批 TOOL、NC 刀径、成品径和加工数依据。")


def _text_points(mm: str, inch: str, job: str, layer: str, font: bytes, reg: DrillRegistration):
    def origin(line, width, height):
        parts = line.split()
        template = ["canned_57", "P", "0", "N", width, height, "1.31234", "'$$job", "$$layer",
                    "-FK'", "1;.canned_text,.nomenclature,.drill=non_plated"]
        if parts[:1] != ["#T"] or parts[3:] != template:
            raise ValueError("未核实的钻孔文字格式、字号、方向或属性。")
        return parts[1:3]

    metric = origin(mm, "3.0226", "4.2164")
    imperial = origin(inch, "0.119", "0.166")
    ticks = [_axis_ticks(a, b) for a, b in zip(metric, imperial)]
    if any(len(values) != 1 for values in ticks):
        raise ValueError("钻孔文字原点不唯一。")
    position = tuple(Decimal(values[0]) / _PER_INCH for values in ticks)
    for x, y, diameter in expand_lt_text(position, job, layer, font):
        if _um(diameter * Decimal("25.4")) != 400:
            raise ValueError("文字钻径与字体不符。")
        yield reg.lt_point(_um(x * _PER_INCH), _um(y * _PER_INCH))


def _lines(features: str, layer: str):
    lines = iter(features.splitlines())
    if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
        raise ValueError("FEATURES 层名缺失或与展平层不一致。")
    return lines


def verify_drl(drl: DrlFile, layer: str, features: str, table: str, registration: DrillRegistration, *,
               inch_features: Optional[str] = None, source_tools: str = "", job: str = "", font: bytes = b"",
               read_repeat: Optional[Callable[[], DrillRepeat]] = None) -> None:
    paired = inch_features is not None
    tools, text_hits = _tool_map(table, drl, paired)
    lines = _lines(features, layer)
    inches = _lines(inch_features, layer) if paired else ()
    expected, tails = Counter(), Counter()
    source_lines = {}
    resolved = None
    converted = text_count = 0
    slot_hits = None
    for number, (line, inch) in enumerate(zip_longest(lines, inches), 2):
        if line is None or (paired and (inch is None or bool(line.strip()) != bool(inch.strip()))):
            raise ValueError(f"FEATURES 第 {number} 行，双单位图元数量或顺序不一致。")
        if not line.strip():
            continue
        try:
            if paired and line.lstrip().startswith("#T "):
                if not text_hits or text_count:
                    raise ValueError("无唯一 NC 文字刀组或存在多条文字。")
                for point in _text_points(line, inch, job, layer, font, registration):
                    key = (tools[400, "text"], point, None)
                    source_lines[key] = number
                    expected[key] += 1
                    text_count += 1
                continue
            try:
                raw, start, end, tail = _feature(line, registration, inch)
            except AmbiguousPosition:
                if read_repeat is None or not paired:
                    raise
                if resolved is None:
                    resolved = read_repeat().resolve(layer, features, inch_features)
                if number not in resolved:
                    raise
                raw, start, end, tail = _feature(line, registration, inch, resolved[number])
            shape = "slot" if end is not None else "hole"
            tool = tools.get((raw, shape))
            if not tool and paired and end is not None and raw == Decimal("1299.97"):
                if ".drill=non_plated" in line.casefold():
                    raise ValueError("直槽镀别与已核实的换算条件冲突。")
                if slot_hits is None:
                    slot_hits = _slot_conversion(source_tools, table)
                tool = tools.get((1300, shape))
                converted += 1
            if not tool:
                raise ValueError(f"{raw} µm 无对应的 NC 刀径与孔型。")
        except ValueError as exc:
            raise ValueError(f"FEATURES 第 {number} 行，{exc}") from exc
        source_lines[tool, start, end] = number
        expected[tool, start, end] += 1
        if tail:
            tails[tool, start, end] += 1
    if slot_hits is not None and slot_hits != converted:
        raise ValueError("直槽图元与展平 TOOL 的加工数不符。")
    if text_count != text_hits:
        raise ValueError("文字点阵与 NC 文字加工数不符。")
    if text_count:
        rows = [r for r in _source_rows(source_tools) if r[0] == 400 and r[2:4] == ("hole", "non_plated")]
        if (len(rows) != 1 or rows[0][1] not in (0, 400)
                or rows[0][4:] != ("standard", text_count, 0, 0)):
            raise ValueError("文字点阵与展平 TOOL 的刀径、成品径、镀别或加工数不符。")
    actual = Counter((s.tool.number, op.start, op.end) for s in drl.sections for op in s.operations)
    if expected != actual:
        missing, extra = expected - actual, actual - expected
        sample = next(iter(missing or extra))
        # 分开保留差集和原始行号，不能将最近邻当成同一个加工。
        logger.error("钻带差集 %s/%s 注册=%s 缺项=%s 多项=%s 多项行号=%s",
                     job, layer, registration, missing, extra,
                     [op.line for s in drl.sections for op in s.operations
                      if (s.tool.number, op.start, op.end) in extra])
        if missing and paired:
            metric_lines, inch_lines = features.splitlines(), inch_features.splitlines()
            for key in list(missing)[:50]:
                line_number = source_lines[key]
                logger.error("钻带缺项 %s 关联 FEATURES 第 %s 行 mm=%s inch=%s",
                             key, line_number, metric_lines[line_number - 1], inch_lines[line_number - 1])
        other = next(iter(extra), None)
        detail = f"多项示例 {other[0]} {other[1:]} µm。" if other else ""
        raise ValueError(f"{sample[0]} 孔位、槽方向、端点或加工次数不符，缺 {sum(missing.values())} 条，"
                         f"多 {sum(extra.values())} 条。请核对 {sample[1:]} µm。{detail if missing else ''}")
    ends = Counter((s.tool.number, s.operations[-1].start, s.operations[-1].end) for s in drl.sections)
    if tails - ends:
        raise ValueError("标记尾孔未按刀号、孔位和次数出现在刀段末尾。")
