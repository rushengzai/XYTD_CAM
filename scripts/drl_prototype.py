"""仅在内存演练独立机台和两个 Hook。显式给定 NC 分刀与路径，不调用 Genesis。"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Sequence, Tuple

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "src"), str(root)]

from scripts.drl_hooks import PROTOTYPE, Machine, NcTool, TableRow, out_file, set_table
from xytd_cam.modules.drl.compare import compare_drl
from xytd_cam.modules.drl.selection import DrillLayer, parse_layer
from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE
from xytd_cam.modules.drl.basics import expand_text


@dataclass(frozen=True)
class Section:
    """模拟原生优化后的刀段。按展平并展开文字后的图元序号（从 1 起）给出加工路径。"""

    number: int
    features: Tuple[int, ...]


def expand_lettering(layer: DrillLayer, *, job: str, source_layer: str,
                     font: str, text_num: int) -> DrillLayer:
    """仅处理已核对模板。文字必须另给明确的合成刀表关联，不能把 T 行末尾数字当刀号。"""
    tool = layer.tools.get(text_num)
    if (type(text_num) is not int or text_num <= 0 or not tool or tool.fields["SHAPE"] != "HOLE"
            or not source_layer.strip()):
        raise ValueError("钻孔文字缺少源层名或明确的圆孔刀表关联")
    features = []
    for feature in layer.features:
        if feature.text is None:
            features.append(feature)
            continue
        if feature.last or feature.attributes.get(".drill_first_last") in ("1", "first"):
            raise ValueError(f"features:{feature.line} 文字带首尾孔标记，无法确认归属")
        for x, y, size in expand_text(feature.text, job, source_layer + "_", font):
            if size != tool.drill_size:
                raise ValueError(f"features:{feature.line} 文字点径与 NUM={text_num} 实际钻刀径冲突")
            features.append(replace(feature, start=(x, y), text=None, tool_number=text_num,
                                    diameter=size, symbol_size=size))
    return replace(layer, features=tuple(features))


def _axis(inches: Decimal, scale: Decimal) -> str:
    # 模拟已展平的零原点注册。与离线源核对一样，仅在输出端舍入一次。
    mm = inches * Decimal("25.4") * scale
    if not mm.is_finite() or abs(mm) >= Decimal("999.9995"):
        raise ValueError("NC 坐标超出公制 3.3 范围")
    value = mm.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    return str(value) if value else "0.000"


def simulate_nc(machine: Machine, layer: DrillLayer, rows: Sequence[TableRow],
                tools: Sequence[NcTool], sections: Sequence[Section], *,
                x_scale: Decimal = Decimal(1), y_scale: Decimal = Decimal(1)) -> bytes:
    """只有合成场景提供的刀表关联、刀序和孔序可用。不对实际 Genesis 路径作推断。"""
    table = set_table(machine, layer, rows)
    if any(not isinstance(s, Decimal) or not s.is_finite() or s <= 0 for s in (x_scale, y_scale)):
        raise ValueError("NC 涨缩系数必须为有限正数")

    def point(x, y):
        return f"X{_axis(x, x_scale)}Y{_axis(y, y_scale)}"

    blocks = out_file(machine, table, tools, stage=1, split=1, units="mm", tool_units="mm")
    # 一把 NC 刀可对应多行，行号、源 NUM、输出刀号三者相互独立。
    nc_by_num = {table[i - 1].tool.number: tool.number for tool in tools for i in tool.indices}
    used = set()
    parts = [blocks.header]
    for section in sections:
        number = section.number
        if type(number) is not int or number not in blocks.changes or not section.features:
            raise ValueError(f"未知刀号或空刀段 T{number}")
        parts.append(blocks.changes[number])
        for index in section.features:
            if (type(index) is not int or not 1 <= index <= len(layer.features) or index in used):
                raise ValueError(f"T{number:02d} 图元序号 {index} 无效或重复引用")
            used.add(index)
            feature = layer.features[index - 1]
            if nc_by_num[feature.tool_number] != number:
                raise ValueError(f"T{number:02d} 图元 {index} 与 NUM={feature.tool_number} 的分刀关联冲突")
            if feature.attributes.get(".drill_first_last") in ("1", "first") and index != section.features[0]:
                raise ValueError(f"T{number:02d} 图元 {index} 标为首孔却不在刀段开头")
            if feature.last and index != section.features[-1]:
                raise ValueError(f"T{number:02d} 图元 {index} 标为尾孔却不在刀段末尾")
            line = point(*feature.start)
            if feature.end is not None:
                line += "G85" + point(*feature.end)
            parts.append((line + "\n").encode("ascii"))
    if len(used) != len(layer.features):
        raise ValueError(f"NC 路径遗漏 {len(layer.features) - len(used)} 个图元")
    parts.append(blocks.eof)
    data = b"".join(parts)
    parse_drl(data, "合成输出")
    return data


def sample_drl(machine: str = PROTOTYPE_MACHINE, *, scaled: bool = False) -> bytes:
    """合成归档层，稀疏 NUM、同径异刀、同刀圆槽、斜槽、负坐标及仅含尾孔的刀段。"""
    tools = "".join(
        f"TOOLS {{\nNUM={num}\nSHAPE={shape}\nDRILL_SIZE=10\nFINISH_SIZE=10\n}}\n"
        for num, shape in ((7, "HOLE"), (21, "SLOT"), (9, "HOLE"))
    )
    layer = parse_layer(tools, "$0 r10\n@0 .drill_first_last\n"
                        "P 2 1 0 P 7 0;0=last\n"
                        "L -1.00001 2 3.00001 4 0 P 21\n"
                        "P 1 -1 0 P 9 0;0=last\n"
                        "P 0.5 0 0 P 7 0\n")
    size = Decimal("0.254")
    rows = (TableRow(21, "slot", size, 1), TableRow(9, "hole", size, 1), TableRow(7, "hole", size, 2))
    assigned = (NcTool(1, size, 3, (1, 3)), NcTool(2, size, 1, (2,)))
    path = (Section(1, (4, 2, 1)), Section(2, (3,)))
    return simulate_nc(replace(PROTOTYPE, name=machine), layer, rows, assigned, path,
                       x_scale=Decimal("1.00001" if scaled else "1"),
                       y_scale=Decimal("1.0003" if scaled else "1"))


# 手算的独立预期，不能由待测的配刀或格式化代码生成。
_HEADER = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.254\r\nT02C0.254\r\n"
           b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n")
_BODIES = (
    b"T01\nX12.700Y0.000\nX-25.400Y50.800G85X76.200Y101.600\nX50.800Y25.400\nT02\nX25.400Y-25.400\n",
    b"T01\nX12.700Y0.000\nX-25.401Y50.815G85X76.201Y101.630\nX50.801Y25.408\nT02\nX25.400Y-25.408\n",
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--machine", default=PROTOTYPE_MACHINE, help="仅允许离线原型专名")
    args = parser.parse_args(argv)
    print("仅使用合成数据，不运行 Genesis，不写成品，不用于生产。")
    try:
        for scaled, body in enumerate(_BODIES):
            expected = _HEADER + body + b"M30\r\n"
            data = sample_drl(args.machine, scaled=bool(scaled))
            actual = parse_drl(data, "合成输出")
            result = compare_drl(parse_drl(expected, "合成基准"), actual)
            label = "X 1.00001 / Y 1.0003" if scaled else "原大"
            print(f"{args.machine} {label}，{len(actual.tools)} 把刀，{len(actual.sections)} 个刀段，"
                  f"差异 {len(result.differences)} 项，告警 {len(result.warnings)} 项，"
                  f"字节{'一致' if expected == data else '不同'}")
            if not result.identical or result.warnings or data != expected:
                return 1
    except ValueError as exc:
        print(f"原型中止，{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
