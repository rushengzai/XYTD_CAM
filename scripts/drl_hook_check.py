"""离线核对同一次 NC 调用的记录。只读静态数据，不运行 Hook 或打开脚本给出的路径。"""

from __future__ import annotations

import ntpath
import re
import stat
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional

from xytd_cam.modules.drl.compare import duplicate_warnings
from xytd_cam.modules.drl.basics import DrlFile

if __package__:
    from .drl_hook_table import (
        _candidates, check_hook_log, check_table, _columns, Fields, _integer,
        Report, _scalar, _size, _table_rows, _units,
    )
else:
    from drl_hook_table import (
        _candidates, check_hook_log, check_table, _columns, Fields, _integer,
        Report, _scalar, _size, _table_rows, _units,
    )


__all__ = [
    "Fields", "Report", "check_hook_log", "check_output", "check_table",
    "_columns", "_integer", "_scalar", "_size", "_table_rows",
]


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
