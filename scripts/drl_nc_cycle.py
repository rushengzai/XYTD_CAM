"""只读检查受控 GenFlex 的同步 Hook 时序与临时文件事件。只取固定名称的留存文件。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, Optional, Sequence, Tuple

from scripts.drl_hook_check import Fields, Report
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_nc_report import check_nc_report
from xytd_cam.modules.drl.basics import DrlFile


_PENDING = tuple(f"{i:03d}.pending" for i in range(1, 7))
_TRACE = ("select", "set", "confirm", "machine", "mm1", "auto", "register", "generate", "export")
_COMMANDS = ("ncset_cur", "ncset_cur", "ncd_get_current", "ncd_set_machine", "ncset_units",
             "ncd_auto_all", "ncd_register", "ncd_cre_drill", "ncd_ncf_export")
_PHASES = ("machine", "machine", "auto", "auto", "generate", "generate")
_REPORTS = ("summary.txt", "station.log", "lab_export.txt")
_SWITCH = ("ncTOOL_CHANGE", "ncTOOL_FINISH")


@dataclass(frozen=True)
class Cycle:
    sets: Tuple[str, ...]
    arguments: Tuple[str, ...]
    lt: bool


def _require(valid, reason: str) -> None:
    if not valid:
        raise ValueError(reason)


def _transcript(raw: bytes, trace: bytes, pending: Sequence[bytes], meta: dict) -> None:
    # 每份 pending 是在 Hook 入口复制的、尚未收到当前 COM 应答的脚本实录前缀。
    lines = raw.splitlines(keepends=True)
    selected = [i for i, line in enumerate(lines) if line.startswith(b"send select ")]
    _require(len(selected) == 1 and len(lines) >= selected[0] + 2 * len(_TRACE), "缺少完整的 NC 命令段")
    current = " ".join(meta[key] for key in ("job", "step", "layer", "ncset")).encode("ascii")
    expected, ends = [], {}
    for n, (tag, cmd) in enumerate(zip(_TRACE, _COMMANDS)):
        pos = selected[0] + n * 2
        name = tag.encode("ascii")
        start = b"send " + name + b" "
        line = lines[pos].rstrip()
        reply = name + b" 0" + (b" " + current if tag == "confirm" else b"")
        _require(line.startswith(start) and line[len(start):].split(b",", 1)[0] == b"COM " + cmd.encode("ascii")
                 and lines[pos + 1].rstrip() == reply, f"{tag} 命令、Set 回读或状态不符")
        expected.append(line[len(start):] + b" status=0")
        ends[tag] = pos + 1
    _require(trace.splitlines() == expected, "trace.log 与实际命令或状态不符")
    for i, (tag, prefix) in enumerate(zip(_PHASES, pending), 1):
        _require(prefix == b"".join(lines[:ends[tag]]), f"第 {i} 次 Hook 缺少对应 {tag} 的同步调用证据")


def read_cycle(folder: Path, meta: dict, report: Report) -> Optional[Cycle]:
    """仅按实测版本、同步时序、层和调用顺序给出每次预期 Set，实际数组值由入口逐次核对。"""
    try:
        calls = meta.get("calls") or []
        _require(meta["genesis_version"] == "V3.5(187654) (30Aug17)"
                 and meta["machine"] in ("lt_excellon", "xytd_excellon_proto")
                 and meta["layer"] == meta["ncset"] and meta["layer"].endswith("_")
                 and [c["hook"] for c in calls] == ["set_table"] * 5 + ["out_file"],
                 "未覆盖的机台、版本、临时层或调用顺序")
        args = []
        for i, call in enumerate(calls, 1):
            argv = call.get("argv") or []
            _require(call.get("exit_code") == call.get("program_exit_code") == 0
                     and (i == 6 or call.get("evidence_dir") == f"{i:03d}")
                     and len(argv) == (1 if i == 6 else 2) and all(argv),
                     f"第 {i} 次调用缺少实参、目录或成功回码")
            args.extend(argv)
        files = evidence_files(folder / "reports", ("lab_export.txt", *_PENDING))
        trace = evidence_files(folder, ("trace.log",))
        _require(len(files) == 7 and trace, "缺少同步命令、trace.log 或六次 Hook 入口实录")
        _transcript(files["lab_export.txt"].read_bytes(), trace["trace.log"].read_bytes(),
                    [files[name].read_bytes() for name in _PENDING], meta)
        report.details.append("Hook 入口实录对应设机 2 次配刀、自动处理 2 次配刀、生成 1 次配刀及 1 次输出。"
                              "仅第二和第四次预期 Set 带 +1，仍逐次核对行、刀径和返回字节")
        return Cycle(tuple(meta["ncset"] + tail for tail in ("", "+1", "", "+1", "")),
                     tuple(args), meta["machine"] == "lt_excellon")
    except (OSError, ValueError) as exc:
        report.issues.append(f"Hook 调用时序未核实，{exc}")
        return None


def _events(events: dict, names: Sequence[str], lt: bool) -> None:
    _require(isinstance(events, dict) and events.get("errors") == [], "目录监测报错或缺少状态")
    rows = events.get("events")
    _require(isinstance(rows, list) and rows and rows[0] == [1, "start.watch"] and rows[-1] == [1, "stop.watch"],
             "缺少目录监测起止记录")
    observed = []
    for row in rows:
        _require(isinstance(row, list) and len(row) == 2 and type(row[0]) is int and row[0] in (1, 2)
                 and isinstance(row[1], str) and row[1], "临时目录存在重命名或未知事件")
        name = row[1].casefold()
        if name in names:
            observed.append((row[0], name))
    # 五组输入和结果，然后是输出脚本与头、尾。换刀、收刀即使仅短暂出现也不能通过。
    expected = []
    for i in range(0, 11, 2):
        batch = names[i:i + (3 if i == 10 else 2)]
        # LT 侧输入在结果文件创建前就消失，专用侧等到返回结果后才释放输入。
        if lt:
            expected.extend(((1, batch[0]), (2, batch[0])))
            batch = batch[1:]
        expected.extend((action, name) for action in (1, 2) for name in batch)
    _require(observed == expected, "配刀文件、输出脚本、分块的创建或删除事件不符")


def _blocks(cycle: Cycle, output: Fields, drl: DrlFile, files: dict, station: bytes) -> FrozenSet[str]:
    numbers = output.get("ncTOOL_NUM", ())
    labels = [f"T{i + 1:02d}" for i in range(len(numbers))]
    _require(numbers == tuple(str(i + 1) for i in range(len(labels)))
             and [s.tool.number for s in drl.sections] == labels
             and all(drl.lines[s.line - 1].text == s.tool.number and drl.lines[s.line - 1].ending == "\n"
                     for s in drl.sections), "选刀行、行尾或次序与逐刀输出不符")
    paths = list(cycle.arguments)
    for key in ("ncHEADER_PATH", "ncEOF_PATH", *_SWITCH):
        values = output.get(key, ())
        _require(len(values) == (len(labels) if key in _SWITCH else 1), f"{key} 路径数不符")
        paths.extend(values)
    # 只解析记录中的字符串，不沿原始路径读取。所有路径必须属于同一临时目录及 GFX PID。
    names, identities = [], set()
    for path in paths:
        match = re.fullmatch(r"([A-Za-z]:/(?:[\w~-]+/)+lt/tmp/)(genflex[0-9a-f]+\.([1-9][0-9]*))", path)
        _require(match is not None, "缺少可交叉核对的私有文件名")
        names.append(match[2])
        identities.add((match[1], match[3]))
    _require(len(set(names)) == len(names) and len(identities) == 1, "临时文件重名、跨目录或 PID 不符")
    pid = next(iter(identities))[1].encode("ascii")
    _require(set(re.findall(rb" GFX ([0-9]+) ", station)) == {pid}, "临时文件与汇总日志 PID 不符")
    _events(json.loads(files["events.json"].read_bytes(), object_pairs_hook=unique_fields), names, cycle.lt)
    snap = json.loads(files["tmp.json"].read_bytes(), object_pairs_hook=unique_fields)
    _require(isinstance(snap, dict) and set(snap) == {"before", "after"}, "缺少输出前后快照")
    remaining = names[11:13] if cycle.lt else names[10:13]
    for key, expected in (("before", names[10:11]), ("after", remaining)):
        state = snap[key]
        _require(isinstance(state, dict) and {k for k in state if k.casefold() in names} == set(expected),
                 "输出前后快照与实参或分块不符")
        for name in expected:
            info = state[name]
            _require(isinstance(info, list) and len(info) == 3 and all(type(v) is int and v > 0 for v in info),
                     "输出快照缺少文件标识、字节数或修改时间")
    if not cycle.lt:
        _require(snap["before"][names[10]] == snap["after"][names[10]], "输出脚本在专用 Hook 内发生变化")
    head_len = sum(len(row.text) + len(row.ending) for row in drl.lines[:drl.sections[0].line - 1])
    tail_len = len(drl.lines[-1].text) + len(drl.lines[-1].ending)
    _require([snap["after"][name][1] for name in names[11:13]] == [head_len, tail_len],
             "输出快照中的头尾字节数与成品不符")
    return frozenset(f"{key}[{label}]" for key in _SWITCH for label in labels)


def check_nc_cycle(folder: Path, meta: dict, output: Fields, drl: DrlFile,
                   results: Sequence[Optional[bytes]], cycle: Optional[Cycle]) -> Tuple[Report, FrozenSet[str]]:
    files = evidence_files(folder / "reports", (*_REPORTS, "events.json", "tmp.json"))
    summary, station, transcript = (files[name].read_bytes() if name in files else None for name in _REPORTS)
    report = check_nc_report(meta, output, drl, results, summary, station, transcript)
    if cycle is None:
        return report, frozenset()
    try:
        _require(station and "events.json" in files and "tmp.json" in files, "缺少目录事件、快照或站点日志")
        _require(output.get("ncSET") == (meta["ncset"],), "输出 Set 缺失或与当前 Set 不符")
        optional = _blocks(cycle, output, drl, files, station)
        report.details.append(f"临时目录全程未见 {len(optional)} 个换刀、收刀文件，"
                              "输出前后快照吻合，成品选刀行完整。头、尾仍需独立核对")
        return report, optional
    except (OSError, ValueError) as exc:
        report.issues.append(f"分块生命周期未核实，{exc}")
        return report, frozenset()
