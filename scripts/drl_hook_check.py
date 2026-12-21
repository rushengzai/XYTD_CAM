"""离线核对同一次 NC 调用的记录。只读静态数据，不运行 Hook 或打开脚本给出的路径。"""

from __future__ import annotations

import ntpath
import re
import stat
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from xytd_cam.core.drl_compare import duplicate_warnings
from xytd_cam.core.drl_parser import DrlFile


Fields = Dict[str, Tuple[str, ...]]
_TO_MM = {"mm": Decimal(1), "μm": Decimal("0.001"), "mil": Decimal("0.0254"), "inch": Decimal("25.4")}


@dataclass
class Report:
    details: List[str] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)


def check_hook_log(report: Report, hook: str, path: Path) -> None:
    """从控制台实录中单独保留错误。外层脚本的退出码可能仍为 0。"""
    # 控制台会混用本机代码页和 CRCRLF，只匹配已见的 ASCII 标记，不输出日志中的路径。
    first = None
    diagnostics = 0
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for number, line in enumerate(data.split(b"\n"), 1):
        marker = re.match(br"\s*(file/dir causing error|WINDOWS fopen call error|Assertion failed"
                          br"|Status raised|csl_com\s*-\s*[0-9]+\s*-\s*Internal Error)\b", line, re.I)
        if marker:
            diagnostics += 1
            text = f"{hook} 控制台第 {number} 行 {marker[1].decode('ascii')}"
            if first is None:
                first = text
            report.details.append(text)
    if first:
        report.issues.append(f"{first}，共 {diagnostics} 条异常提示，不能用外层退出码判定成功")
    else:
        report.details.append(f"{hook} 控制台未见已知错误标记")


def _scalar(data: Fields, name: str) -> str:
    values = data.get(name, ())
    if len(values) != 1 or not values[0].strip():
        raise ValueError(f"{name} 须有一个非空值")
    return values[0]


def _columns(data: Fields, count: int, required: Sequence[str], optional: Sequence[str]) -> None:
    if not count:
        raise ValueError(f"{required[0]} 缺失或为空")
    for name in (*required, *optional):
        if name in required or name in data:
            if len(data.get(name, ())) != count:
                raise ValueError(f"{name} 缺失或长度不符，应为 {count} 项")


def _integer(value: str, where: str, *, zero: bool = False) -> int:
    if not re.fullmatch(r"[0-9]{1,12}", value) or (not zero and not int(value)):
        raise ValueError(f"{where} 整数值无效")
    return int(value)


def _size(value: str, where: str) -> Decimal:
    if (len(value) > 21 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value)
            or Decimal(value) <= 0):
        raise ValueError(f"{where} 刀径须为正十进制数")
    return Decimal(value)


def _candidates(value: Decimal, mm: Decimal, *, rounded: bool) -> set:
    # 只在对照最终三位小数声明时试算舍入。用独立基准核对中间刀表时必须精确。
    result = set()
    for unit, factor in _TO_MM.items():
        actual = value * factor
        if rounded:
            actual = actual.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if actual == mm:
            result.add(unit)
    return result


def _units(report: Report, name: str, matches: Sequence[Tuple[str, set]], basis: str = "独立刀径") -> None:
    common = set(_TO_MM)
    for where, candidates in matches:
        common.intersection_update(candidates)
        if not candidates:
            report.issues.append(f"{where} {name} 与{basis}不符，需核对补偿、单位或对应关系")
    if len(common) != 1:
        report.issues.append(f"{name} 无法确定全表一致的唯一候选单位")
        for where, candidates in matches:
            if candidates:
                report.details.append(f"{where} {name} 候选单位 {'、'.join(sorted(candidates))}")
    report.details.append(f"{name} 全表候选单位 {'、'.join(sorted(common)) or '无'}")


_COLUMN = re.compile(r"""(?:'[^']*'|"[^"]*"|[^ \t'"]+)(?=[ \t]|$)""")


def _table_rows(text: str, count: int):
    """按说明只解释原行号、刀径和引孔标记。保留其余列，不把扩展字段套用为 LT 参数。"""
    seen = set()
    for line, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        where = f"结果第 {line} 行"
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", raw):
            raise ValueError(f"{where} 含非法控制符")
        columns = []
        pos = 0
        while pos < len(raw):
            if raw[pos] in " \t":
                pos += 1
                continue
            match = _COLUMN.match(raw, pos)
            if not match:
                raise ValueError(f"{where} 引号或分隔不完整")
            token = match.group()
            columns.append(token[1:-1] if token[0] in "'\"" else token)
            pos = match.end()
        if not columns:
            continue
        if len(columns) < 11:
            raise ValueError(f"{where} 结果列不足，无法按已知示例核对")
        index = _integer(columns[0], where)
        if index > count:
            raise ValueError(f"{where} 原行号 {index} 越界")
        size = _size(columns[1], where)
        if columns[2] not in ("y", "n"):
            raise ValueError(f"{where} 引孔标记须为 y 或 n")
        pilot = columns[2] == "y"
        if not pilot:
            if index in seen:
                raise ValueError(f"{where} 原行号 {index} 重复返回主刀")
            seen.add(index)
        yield line, index, size, pilot, columns
    missing = sorted(set(range(1, count + 1)) - seen)
    if missing:
        raise ValueError(f"配刀结果缺少原行号 {missing} 的主刀")


def _check_lt_groups(report: Report, rows: Sequence[Tuple[str, str, Sequence[str]]]) -> None:
    """只比较受控 LT 主刀样例中的两个候选序号，保留 ncSIZE 原文和原行号。"""
    report.details.append("LT 样例第 13、14 列仅作候选序号比较，不能据此确定最终刀号或合并原行")
    by_group: Dict[int, Tuple[Decimal, str]] = {}
    by_size: Dict[Decimal, Tuple[int, str]] = {}
    for where, raw, columns in rows:
        location = f"{where} ncSIZE={raw}"
        if len(columns) < 15:
            # 连续空白按通用规则分隔，无法从剩余字段判断空列位置。
            report.issues.append(f"{location} LT 样例仅 {len(columns)} 列，疑似缺列，"
                                 "无法定位第 13、14 列候选序号")
            continue
        pair = columns[12:14]
        report.details.append(f"{location} 第 13、14 列候选序号 {pair[0]!r}、{pair[1]!r}")
        try:
            first, second = (_integer(value, where) for value in pair)
        except ValueError:
            report.issues.append(f"{location} 第 13、14 列候选序号缺失或不是有效正整数")
            continue
        if first != second:
            report.issues.append(f"{location} 第 13、14 列候选序号不同，需分别核对")
            continue
        size = Decimal(raw)
        other_size, source = by_group.setdefault(first, (size, location))
        if size != other_size:
            report.issues.append(f"候选序号 {first} 同组不同原始刀径，{source}，{location}")
        other_group, source = by_size.setdefault(size, (first, location))
        if first != other_group:
            report.issues.append(f"ncSIZE 同数值不同组，{source} 候选序号 {other_group}，"
                                 f"{location} 候选序号 {first}")


def check_table(data: Fields, result: Optional[str] = None,
                diameters_mm: Optional[Sequence[str]] = None, *, nc_references: bool = False) -> Report:
    """按输入原序提供独立的实际刀径。行号不代表源 NUM，也不代表最终刀号。"""
    machine, layer = _scalar(data, "ncMACHINE"), _scalar(data, "ncLAYER")
    count = len(data.get("ncSIZE", ()))
    _columns(data, count, ("ncSIZE", "ncSHAPE", "ncCOUNT"),
             ("ncTYPE", "ncTOUCH_COPPER", "ncFLAG", "ncPLUS_TOL", "ncMINUS_TOL", "ncDESIGNATOR"))
    report = Report([f"set_table 机台 {machine}，层 {layer}，输入 {count} 行"])
    basis = "NC 刀表" if nc_references else "独立刀径"
    if diameters_mm is not None and len(diameters_mm) != count:
        raise ValueError(f"独立刀径须按输入原序给足 {count} 行，不能按刀径合并")
    references = []
    matches = []
    for i, value in enumerate(data["ncSIZE"]):
        where = f"原行 {i + 1}"
        size = _size(value, f"{where} ncSIZE")
        hits = _integer(data["ncCOUNT"][i], f"{where} ncCOUNT", zero=True)
        shape = data["ncSHAPE"][i]
        if not shape.strip():
            raise ValueError(f"{where} ncSHAPE 为空")
        detail = f"{where} {shape} ncSIZE={value} ncCOUNT={hits}"
        if diameters_mm is not None:
            mm = _size(diameters_mm[i], f"{where} 独立基准")
            references.append(mm)
            matches.append((where, _candidates(size, mm, rounded=False)))
            detail += f" {basis} {mm} mm"
        report.details.append(detail)
    if matches:
        _units(report, "ncSIZE", matches, basis)
    else:
        report.issues.append("未提供逐行独立刀径，不能判断中间单位")
    if result is None:
        report.issues.append("未提供 set_table 结果，无法核对对应行和列")
        return report
    matches = []
    widths = set()
    pilots = []
    lt_rows = []
    for line, index, size, pilot, columns in _table_rows(result, count):
        where = f"结果第 {line} 行 → 原行 {index}"
        widths.add(len(columns))
        report.details.append(f"{where} {'引孔' if pilot else '主刀'} tool_size={columns[1]}，"
                              f"{len(columns)} 列，第 4 列起 {columns[3:]!r}")
        if pilot:
            pilots.append(line)
            continue
        if references:
            matches.append((where, _candidates(size, references[index - 1], rounded=False)))
        if (machine == "lt_excellon" and 13 <= len(columns) <= 15 and columns[3] in ("regular", "nibble")
                and (columns[6], columns[8]) == ("machine", "sep")):
            lt_rows.append((where, data["ncSIZE"][index - 1], columns))
            if columns[3] == "nibble":
                report.issues.append(f"{where} 为 nibble，返回刀径和原孔径须分开核实，尚未验证实际加工路径")
    if len(widths) > 1:
        report.issues.append("配刀结果列数不一致，需核对原始空列和引孔格式")
    report.details.append("通用结果仅解释前三列，列数不能证明 LT 记录完整或工艺参数正确")
    if lt_rows:
        _check_lt_groups(report, lt_rows)
    if pilots:
        report.issues.append(f"结果行 {pilots} 为引孔，未用主刀基准推定引孔刀径或单位")
    if matches:
        _units(report, "主刀 tool_size" if pilots else "tool_size", matches, basis)
    return report


def _reported_size(data: Fields, i: int, label: str, size: Decimal,
                   declared: int, hits: int, report: Report) -> None:
    """NC 报告保留微米值。四位 mm 不能再次舍入作为三位文件头的基准。"""
    if Decimal(data["ncTOOL_SIZE"][i]) != size:
        report.issues.append(f"{label} ncTOOL_SIZE 与 ncrepSIZE 不一致")
    secondary = data["ncTOOL_SIZE2"][i]
    # 两个显示值恰落在四位 mm 的半格时，两种末位都有实录。只校验量化，不推断舍入规则。
    candidates = {(size / 1000).quantize(Decimal("0.0001"), rounding=method)
                  for method in (ROUND_HALF_DOWN, ROUND_HALF_UP)}
    if not re.fullmatch(r"[0-9]*\.[0-9]{4}", secondary) or Decimal(secondary) not in candidates:
        report.issues.append(f"{label} ncTOOL_SIZE2 与 ncrepSIZE 的四位 mm 表示不一致")
    if size % 1 == Decimal("0.5"):
        report.issues.append(f"{label} ncrepSIZE={size} μm 位于半微米边界，成品 {declared} μm，"
                             f"涉及 {hits} 条，须单独确认舍入规则")
    if declared not in {size.to_integral_value(rounding=method) for method in (ROUND_HALF_DOWN, ROUND_HALF_UP)}:
        report.issues.append(f"{label} 成品刀径与 ncrepSIZE 不一致")


def _output_tools(data: Fields, drl: Optional[DrlFile], report: Report,
                  nc_sizes: Optional[Dict[str, Decimal]]) -> List[str]:
    count = len(data.get("ncTOOL_NUM", ()))
    _columns(data, count, ("ncTOOL_NUM", "ncTOOL_SIZE", "ncTOOL_SIZE2", "ncTOOL_HITS"),
             ("ncTOOL_CHANGE", "ncTOOL_FINISH", "ncTOOL_MAX_HITS", "ncTOOL_SPEED",
              "ncTOOL_FEED", "ncTOOL_NIBBLE", "ncTOOL_SLOT"))
    declarations = {}
    hits = Counter()
    slots = set()
    if drl is None:
        report.issues.append("未提供成品，不能核对刀径、加工数或分块字节")
    else:
        declarations = {tool.number: tool for tool in drl.tools}
        for section in drl.sections:
            hits[section.tool.number] += len(section.operations)
            if nc_sizes is not None and any(op.end is not None for op in section.operations):
                slots.add(section.tool.number)
        first = drl.sections[0].line
        for line in drl.lines:
            expected_ending = "\n" if first <= line.number < len(drl.lines) else "\r\n"
            if line.ending != expected_ending:
                report.issues.append(f"成品第 {line.number} 行换行与已观察的 LT 格式不同")
                break
        duplicates = duplicate_warnings(drl)
        if duplicates:
            report.issues.append(f"成品存在重复加工告警 {len(duplicates)} 项，请用 check_drl.py 定位")

    labels = []
    seen = set()
    matches = {"ncTOOL_SIZE": [], "ncTOOL_SIZE2": []}
    for i, value in enumerate(data["ncTOOL_NUM"]):
        number = _integer(value, f"ncTOOL_NUM[{i + 1}]")
        label = f"T{number:02d}"
        if label in seen:
            raise ValueError(f"ncTOOL_NUM[{i + 1}] 重复刀号 {label}")
        seen.add(label)
        labels.append(label)
        tool = declarations.get(label)
        expected = _integer(data["ncTOOL_HITS"][i], f"{label} ncTOOL_HITS", zero=True)
        detail = f"{label} ncTOOL_HITS={expected}"
        for name in matches:
            raw = data[name][i]
            size = _size(raw, f"{label} {name}")
            detail += f" {name}={raw}"
            if tool and nc_sizes is None:
                mm = Decimal(tool.diameter_um) / 1000
                matches[name].append((label, _candidates(size, mm, rounded=True)))
        if tool:
            if nc_sizes is not None and label in nc_sizes:
                _reported_size(data, i, label, nc_sizes[label], tool.diameter_um, hits[label], report)
                if ("ncTOOL_SLOT" not in data or data["ncTOOL_SLOT"][i] != ("yes" if label in slots else "no")
                        or "ncTOOL_NIBBLE" not in data or data["ncTOOL_NIBBLE"][i] != "no"):
                    report.issues.append(f"{label} ncTOOL_SLOT 与成品 G85 不符或 ncTOOL_NIBBLE 未确认关闭")
            detail += f" 成品第 {tool.line} 行 {tool.diameter_um} μm，加工 {hits[label]} 条"
            if hits[label] != expected:
                report.issues.append(f"{label} ncTOOL_HITS 与成品加工数不符（G85 按一条计）")
        elif drl:
            report.issues.append(f"成品缺少 {label} 的声明")
        report.details.append(detail)
    if drl:
        if labels != list(declarations):
            report.issues.append("成品声明刀号或顺序与 ncTOOL_NUM 不符")
        if nc_sizes is not None:
            if seen != nc_sizes.keys():
                report.issues.append("ncTOOL_NUM 与 NC 刀表的刀号不一致")
            report.details.append("按 ncrepSIZE 分别核对微米原值、四位 mm 和三位成品，未将低精度列再次舍入")
        elif seen == declarations.keys():
            for name, rows in matches.items():
                _units(report, name, rows)
    return labels


def _block_paths(data: Fields, labels: List[str]) -> Dict[str, str]:
    """保留空路径，不能把不存在的字段与存在但为空的路径混淆。"""
    paths = {}
    for name in ("ncHEADER_PATH", "ncEOF_PATH"):
        if name in data:
            if len(data[name]) != 1:
                raise ValueError(f"{name} 必须恰有一项")
            paths[name] = data[name][0]
    for name in ("ncTOOL_CHANGE", "ncTOOL_FINISH"):
        for label, value in zip(labels, data.get(name, ())):
            paths[f"{name}[{label}]"] = value
    for name in ("ncFULL_SR_START", "ncFULL_SR_END"):
        if name in data:
            if "ncFULL_STEP" not in data or len(data[name]) != len(data["ncFULL_STEP"]):
                raise ValueError(f"{name} 与 ncFULL_STEP 数量不符")
            for index, value in enumerate(data[name], 1):
                paths[f"{name}[{index}]"] = value
    return paths


def _references(drl: DrlFile) -> Dict[str, List[bytes]]:
    # 按已观察的 LT 成品划分候选边界，不能由此倒推出实际 Hook 的写入范围。
    parts = defaultdict(list)

    def raw(index: int) -> bytes:
        line = drl.lines[index]
        return (line.text + line.ending).encode("ascii")

    parts["ncHEADER_PATH"].append(b"".join(raw(i) for i in range(drl.sections[0].line - 1)))
    parts["ncEOF_PATH"].append(raw(-1))
    for section in drl.sections:
        parts[f"ncTOOL_CHANGE[{section.tool.number}]"].append(raw(section.line - 1))
    return parts


def _block_position(raw: bytes, content: bytes) -> str:
    """只定位非空分块的原始字节，保留重叠匹配，不据此推断写入者。"""
    start = raw.find(content)
    if start < 0:
        return "成品未见完整字节序列"
    prefix = "成品多处匹配，首处" if raw.find(content, start + 1) >= 0 else "成品"
    return f"{prefix}第 {start + 1} 至 {start + len(content)} 字节"


def _check_blocks(paths: Dict[str, str], folder: Path, drl: Optional[DrlFile], report: Report,
                  optional_blocks: FrozenSet[str]) -> None:
    # 只在调用者明确提供的平铺目录内查找同名普通文件，绝不拼接或打开输入脚本内的路径。
    optional_blocks = frozenset(key for key in optional_blocks if key.startswith(("ncTOOL_CHANGE[", "ncTOOL_FINISH[")))
    root = folder.lstat()
    if not stat.S_ISDIR(root.st_mode) or getattr(root, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("分块目录必须为真实目录，不能使用链接或联接")
    by_name = {}
    for key, path in paths.items():
        if not path:
            continue
        name = ntpath.basename(path).casefold()
        if not name or name in (".", "..") or name in by_name:
            raise ValueError(f"{key} 分块文件名为空、无效或与其他分块重名")
        by_name[name] = key
    if not by_name:
        report.issues.append("未记录非空分块路径")
    refs = _references(drl) if drl else {}
    for key in refs:
        if not paths.get(key):
            state = "路径为空" if key in paths else "未记录路径"
            report.issues.append(f"{key} {state}，未覆盖成品候选分块")
    compared = 0
    raw = None
    for file in sorted(folder.iterdir()):
        key = by_name.pop(file.name.casefold(), None)
        if not key:
            report.issues.append(f"发现未声明的旁文件或目录 {file.name!r}，未读取")
            continue
        if key in optional_blocks:
            report.issues.append(f"{key} 目录中存在分块，与本轮未生成该块的实录矛盾")
        info = file.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"{key} 不是独立普通文件，拒绝读取")
        content = file.read_bytes()
        crlf = content.count(b"\r\n")
        lf, cr = content.count(b"\n") - crlf, content.count(b"\r") - crlf
        report.details.append(f"{key} {len(content)} 字节，CRLF {crlf}，LF {lf}，孤立 CR {cr}")
        if key in refs:
            compared += 1
            if all(content == expected for expected in refs[key]):
                continue
            report.issues.append(f"{key} 与成品候选分块字节不同，需核对内容、换行和边界")
        elif drl and content:
            report.issues.append(f"{key} 有内容，无法从已知成品格式确认归属")
        if drl and content:
            if raw is None:
                raw = "".join(line.text + line.ending for line in drl.lines).encode("ascii")
            report.details.append(f"{key} {_block_position(raw, content)}")
    for key in by_name.values():
        if key in optional_blocks:
            report.details.append(f"{key} 路径非空，本轮实录确认未生成分块")
        else:
            report.issues.append(f"{key} 非空路径缺少对应分块")
    if drl:
        report.details.append(f"可对照成品的头、尾与换刀块已检查 {compared}/{len(refs)} 项")
        if not compared:
            report.issues.append("没有可与成品逐字节对照的分块")


def _check_output_args(paths: Dict[str, str], argc: Optional[int], arg2: Optional[str], report: Report) -> None:
    if arg2 is not None and not isinstance(arg2, str):
        raise ValueError("out_file $2 原值须为字符串")
    if argc is not None:
        if type(argc) is not int or argc < 0:
            raise ValueError("out_file argc 须为非负整数")
        report.details.append(f"out_file 实录参数个数 {argc}")
        if argc == 0:
            report.issues.append("out_file 未传第一参数，需核对输入脚本来源")
        if argc < 2:
            if arg2 is None:
                report.details.append("实录未传第二参数（$2）")
            else:
                report.issues.append("out_file 实录参数个数与 $2 记录矛盾")
            return
        if argc > 2:
            report.issues.append("out_file 有额外参数，未核对第三项及以后各项")
    if arg2 is None:
        report.issues.append("$2 未记录，无法确认参数个数或用途" if argc is None else "$2 原值未记录，无法核对内容")
    elif arg2 == "":
        report.details.append("$2 记录为空字符串")
    else:
        same = [key for key, path in paths.items() if path == arg2]
        report.details.append("$2 非空，" + ("逐字等于 " + "、".join(same) if same else "与各块路径均不同"))


def check_output(data: Fields, drl: Optional[DrlFile] = None, blocks: Optional[Path] = None,
                 arg2: Optional[str] = None, *, argc: Optional[int] = None,
                 optional_blocks: FrozenSet[str] = frozenset(),
                 nc_sizes: Optional[Dict[str, Decimal]] = None) -> Report:
    machine, layer = _scalar(data, "ncMACHINE"), _scalar(data, "ncLAYER")
    stage = _integer(_scalar(data, "ncSTAGE"), "ncSTAGE")
    split = _integer(_scalar(data, "ncSPLIT"), "ncSPLIT")
    units, tools = _scalar(data, "ncUNITS"), _scalar(data, "ncTOOL_UNITS")
    fmt, nf = _scalar(data, "ncFORMAT"), _scalar(data, "ncNF")
    report = Report([f"out_file 机台 {machine}，层 {layer}，stage={stage} split={split}，"
                     f"{fmt} {nf}，坐标 {units}，刀具 {tools}"])
    for name, current in (("ncNUM_STAGES", stage), ("ncNUM_SPLITS", split)):
        if name not in data:
            report.issues.append(f"{name} 未提供，无法确认阶段或分拆总数")
            continue
        total = _integer(_scalar(data, name), name)
        if current > total:
            raise ValueError(f"当前编号超出 {name}={total}")
        if total > 1:
            report.issues.append(f"{name}={total}，当前调用不能覆盖其余阶段或分拆")
    if (stage, split, fmt.lower(), nf, units.lower(), tools.lower()) != (1, 1, "excellon2", "3.3", "mm", "mm"):
        report.issues.append("当前对照仅覆盖 stage=1 split=1、公制 Excellon 2 和 3.3 格式")
    labels = _output_tools(data, drl, report, nc_sizes)
    paths = _block_paths(data, labels)
    for name in ("ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH",
                 "ncFULL_SR_START", "ncFULL_SR_END"):
        if name not in data:
            report.details.append(f"{name} 未提供")
            if not name.startswith("ncFULL_") or data.get("ncFULL_STEP"):
                report.issues.append(f"{name} 缺少路径记录，需核对机台是否启用该块")
        else:
            report.details.append(f"{name} 非空 {sum(bool(p) for p in data[name])}/{len(data[name])}")
    _check_output_args(paths, argc, arg2, report)
    if blocks is None:
        report.issues.append("未提供隔离的分块副本目录，无法检查换行和旁文件")
    else:
        _check_blocks(paths, blocks, drl, report, optional_blocks)
    return report
