"""复核隔离试验的进给记录及导出后汇总读回。只处理调用方已经核实来源的字节。"""

from __future__ import annotations

import re
from collections import Counter
from typing import Optional, Sequence

from scripts.drl_hook_check import Fields, Report
from xytd_cam.modules.drl.basics import DrlFile


# 仅适用同一份公制机台配置和同一版 GFX。清单中的摘要本身不能证明文件来源。
_MACHINE_SHA256 = "66227b9b6a63c4d756f0ff698d5533c811551a46f4f4116798b6bf84704bcfd4"
_HEADINGS = ("Tool Tool Spindle Feed Hits Max Bits UnOpt Opt Path UnOpt Opt Time",
             "Size Speed Rate Hits Path Path Red(%) Time Time Red(%)")
_GFX = re.compile(rb"\*{11}(COMMAND|WARNING) +\S+ GFX ([1-9][0-9]*) 1 03\.05\(187654\)\(05\) Windows$")
_TRANSLATOR = (
    b"The following Configuration params may affect the Input  :",
    b"=" * 58,
    b"iol_drl_def_drill - 0 (Excellon)",
    b"iol_exc_use_header - no",
    b"iol_exc_g00_canc_comp - yes",
    b"iol_read_rout_chain - yes",
    b"iol_reset_after_tool_change - no",
    b"iol_exc_g32_g33_comp - no",
    b"iol_inp_sym_from_wheel - yes",
    b"=" * 58,
)
_WARNINGS = (
    b"Warning ! Some unrecognized lines were detected - see log file",
    b'Line #0 not recognized : "DETECT,ON"',
    b"Error in line: ATC,ON",
)


def _table_sizes(tables: Sequence[Optional[bytes]]) -> dict:
    # 同刀可有多原行，逐行核实两列候选刀号。不能只取其中一行的进给。
    if len(tables) != 5 or not tables[0] or len(set(tables)) != 1:
        raise ValueError("五次 set_table 结果缺失或字节不同")
    sizes = {}
    for pos, line in enumerate(tables[0].decode("ascii").splitlines(), 1):
        cols = line.split()
        if (len(cols) != 15 or cols[0] != str(pos) or cols[10:12] != cols[:2]
                or cols[2:10] != "n regular 300 85 machine 1 sep 500".split()
                or cols[12] != cols[13] or not re.fullmatch("[1-9][0-9]?", cols[12])
                or cols[14] != "400" or not re.fullmatch(r"[1-9][0-9]{0,3}(?:\.[0-9]{1,2})?", cols[1])):
            raise ValueError(f"set_table 原行 {pos} 不是已验证的 15 列配刀记录（进给 85）")
        if sizes.setdefault(cols[12], cols[1]) != cols[1]:
            raise ValueError(f"set_table 原行 {pos} 同一候选刀号存在不同刀径")
    return sizes


def _summary(raw: bytes, output: Fields, drl: DrlFile, tables: Sequence[Optional[bytes]]) -> str:
    lines = raw.decode("ascii").splitlines()
    if (len(lines) < 6 or tuple(" ".join(s.split()) for s in lines[:2]) != _HEADINGS
            or lines[2] != "=" * 90 or lines[-2] != "-" * 90):
        raise ValueError("summary.txt 表头、分隔或行数不符合原生刀具汇总")
    sizes = _table_sizes(tables)
    rows = lines[3:-2]
    for name in ("ncTOOL_NUM", "ncTOOL_SIZE", "ncTOOL_SPEED", "ncTOOL_FEED", "ncTOOL_HITS", "ncTOOL_MAX_HITS"):
        if len(output.get(name, ())) != len(rows):
            raise ValueError(f"summary.txt 刀数与 {name} 不符或缺列")
    hits = Counter()
    for section in drl.sections:
        hits[section.tool.number] += len(section.operations)
    labels = [f"T{i + 1:02d}" for i in range(len(rows))]
    if ([tool.number for tool in drl.tools] != labels or set(hits) != set(labels)
            or set(sizes) != set(output["ncTOOL_NUM"])):
        raise ValueError("配刀、summary.txt、out_file 或成品刀号不一致")
    for i, (label, row) in enumerate(zip(labels, rows)):
        cols = row.split()
        number = str(i + 1)
        if (len(cols) != 13 or cols[0] != label or output["ncTOOL_NUM"][i] != number
                or cols[1] != sizes[number] or cols[1] != output["ncTOOL_SIZE"][i]
                or cols[4] != str(hits[label]) or cols[4] != output["ncTOOL_HITS"][i]
                or not all(re.fullmatch(r"[0-9]+\.[0-9]", v) for v in cols[6:])):
            raise ValueError(f"summary.txt {label} 的列格式、刀号、原始刀径或加工数不一致")
        if (cols[2:4] != ["300.0", "85.0"] or cols[5] != "500"
                or output["ncTOOL_SPEED"][i] != "300" or output["ncTOOL_MAX_HITS"][i] != "500"
                or output["ncTOOL_FEED"][i] != "84"):
            raise ValueError(f"summary.txt 或 out_file {label} 的转速、进给或寿命超出已验证范围")
    total = lines[-1].split()
    if (len(total) != 9 or total[:2] != ["Total", str(sum(hits.values()))]
            or not all(re.fullmatch(r"[0-9]+\.[0-9]", v) for v in total[2:])):
        raise ValueError("summary.txt 汇总格式或总加工数与成品不一致")
    return (f"{len(rows)} 刀 {total[1]} 条，配刀第 6 列 85、汇总 Feed Rate 85.0、ncTOOL_FEED 84，"
            "与本版公制机台实录相符。成品未写进给指令，不能推定设备实际进给")


def _commands(transcript: bytes, run_id: str) -> list:
    # COM 状态取自本次脚本的直接回执，不能把 GFX 括号内的组号当状态。
    lines = [line.rstrip() for line in transcript.splitlines()]
    tags = (b"export", b"summary", b"table")
    prefixes = tuple(b"send " + tag + b" " for tag in tags)
    starts = [i for i, line in enumerate(lines) if line.startswith(prefixes)]
    if len(starts) != 3 or starts != [starts[0], starts[0] + 2, starts[0] + 4] or starts[-1] + 1 >= len(lines):
        raise ValueError("lab_export.txt 缺少唯一连续的导出、汇总和刀表命令及回执")
    path = re.fullmatch(rb"send export COM ncd_ncf_export,stage=1,name=output\.DRL,dir=([^,\s]+),split=1",
                        lines[starts[0]])
    if not path or not path[1].endswith(b"/" + run_id.encode("ascii") + b"/lt/evidence"):
        raise ValueError("lab_export.txt 导出路径与本轮标识不符")
    commands = [lines[starts[0]].partition(b" COM ")[2],
                b"ncd_tool_sum_report,stage=1,split=1,path=" + path[1] + b"/reports/summary.txt",
                b"ncd_tools_table,stage=1,split=1,path=" + path[1] + b"/reports/table.txt"]
    for i, tag, command in zip(starts, tags, commands):
        if (lines[i] != b"send " + tag + b" COM " + command or lines[i + 1] != tag + b" 0"
                or sum(line.startswith(tag + b" ") for line in lines) != 1):
            raise ValueError(f"lab_export.txt {tag.decode()} 命令或 COM 状态异常")
    return commands


def _editor_group(transcript: bytes, meta: dict) -> bytes:
    """GFX 括号记录编辑器组。只用同轮开工单、开 Step 和切组的直接回执确认。"""
    lines = [line.rstrip() for line in transcript.splitlines()]
    # 同时找命令名和标签，防止另换标签切组或出现重复回执。
    binding = [i for i, line in enumerate(lines) if re.search(
        rb"^\s*(?:send\s+)?(?:open|editor|group)\b|\b(?:open_job|open_entity|set_group)\b", line)]
    if not binding:
        # 旧的局部实录不含编辑器段，只沿用原先的 (0) 严格匹配。
        return b"0"
    select = [i for i, line in enumerate(lines) if line.startswith((b"send select ", b"select "))]
    export = next((i for i, line in enumerate(lines) if line.startswith(b"send export ")), -1)
    if (len(binding) != 6 or len(select) != 2 or select[1] != select[0] + 1
            or not binding[-1] < select[0] < export):
        raise ValueError("lab_export.txt 缺少选层前唯一的编辑器组绑定记录")
    start, editor = binding[0], binding[2]
    if binding != [start, start + 1, editor, editor + 1, editor + 2, editor + 3]:
        raise ValueError("lab_export.txt 开工单或编辑器切组命令与回执不连续")
    job, step, layer = (meta.get(key) for key in ("job", "step", "layer"))
    reply = re.fullmatch(rb"editor 0 ([01])", lines[editor + 1])
    if (not job or not step or not layer or not reply
            or lines[start] != f"send open COM open_job,job={job}".encode("ascii")
            or lines[start + 1] != b"open 0"
            or lines[editor] != f"send editor COM open_entity,name={step},type=step,iconic=no,job={job}".encode("ascii")
            or lines[editor + 2] != b"send group AUX set_group,group=" + reply[1]
            or lines[editor + 3] != b"group 0"
            or lines[select[0]] != f"send select COM ncset_cur,ncset=,layer={layer},step={step},job={job}".encode("ascii")
            or lines[select[1]] != b"select 0"):
        raise ValueError("lab_export.txt 工单、Step、编辑器组、选层或调用状态与本轮不符")
    return reply[1]


def _station(raw: bytes, commands: list, group: bytes = b"0") -> str:
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    positions = [i for i, line in enumerate(lines) if line.startswith(
        (b"ncd_ncf_export,", b"ncd_tool_sum_report,", b"ncd_tools_table,"))]
    if len(positions) != 3 or positions[0] < 1 or positions[1] != positions[0] + 2:
        raise ValueError("station.log 导出至汇总命令不连续或出现多轮")
    pid = None
    for i, command in zip(positions, commands):
        # GFX 会将前一条 Script message 的尾部和 COMMAND 标记写在同一行。
        marker = _GFX.search(lines[i - 1]) if i == positions[0] else _GFX.fullmatch(lines[i - 1])
        if (not marker or marker[1] != b"COMMAND" or pid not in (None, marker[2])
                or lines[i] != command + b" (" + group + b")"):
            raise ValueError("station.log 与 COM 实录的命令、编辑器组、版本或 GFX 进程不一致")
        pid = marker[2]
    # 仅识别导出后、刀表前的完整汇总翻译过程。多余一条警告也必须保留为异常。
    body = lines[positions[1] + 1:positions[2] - 1]
    if (not body or not re.fullmatch(rb"Translating - \S+/tmp/NCD-\S+\." + pid + rb" \.\.\.", body[0])
            or tuple(body[1:1 + len(_TRANSLATOR)]) != _TRANSLATOR):
        raise ValueError("station.log 缺少同一进程的 Excellon 读回记录或参数变化")
    warnings = body[1 + len(_TRANSLATOR):]
    if not warnings:
        return "导出、汇总和刀表 COM 状态均为 0，汇总读回区间未见警告"
    if len(warnings) != 2 * len(_WARNINGS) + 1 or warnings[-1] != b"Further error messages suppressed":
        raise ValueError("station.log 汇总读回存在未知告警、错误或记录不完整")
    for i, known in enumerate(_WARNINGS):
        marker = _GFX.fullmatch(warnings[i * 2])
        if not marker or marker.groups() != (b"WARNING", pid) or warnings[i * 2 + 1] != known:
            raise ValueError(f"station.log 汇总读回第 {i + 1} 项为未知告警或进程不一致")
    return ("导出、汇总和刀表 COM 状态均为 0。导出后 ncd_tool_sum_report 的 Excellon 读回"
            "未识别 DETECT,ON 和 ATC,ON，后续错误被抑制。成品已独立严格回读，不能据此排除被抑制的错误")


def check_nc_report(meta: dict, output: Optional[Fields], drl: Optional[DrlFile],
                    tables: Sequence[Optional[bytes]], summary: Optional[bytes],
                    station: Optional[bytes], transcript: Optional[bytes]) -> Report:
    """限受控副本的完整证据。保留缺件、配置变化和实测范围外的告警。"""
    report = Report()
    for name, data in (("summary.txt", summary), ("station.log", station), ("lab_export.txt", transcript)):
        if not data:
            report.issues.append(f"缺少或为空 {name}")
    if (meta.get("genesis_version") != "V3.5(187654) (30Aug17)"
            or meta.get("machine_source") != _MACHINE_SHA256
            or meta.get("machine") not in ("lt_excellon", "xytd_excellon_proto")
            or not meta.get("run_id") or drl is None or not output
            or output.get("ncMACHINE") != (meta["machine"],)
            or output.get("ncUNITS") != ("mm",) or output.get("ncTOOL_UNITS") != ("mm",)
            or output.get("ncFORMAT") != ("Excellon2",) or output.get("ncNF") != ("3.3",)):
        report.issues.append("缺少已严格回读的成品，或机台配置、版本及公制格式不在汇总验证范围")
    if report.issues:
        return report
    try:
        report.details.append(_summary(summary, output, drl, tables))
    except ValueError as exc:
        report.issues.append(str(exc))
    try:
        commands = _commands(transcript, meta["run_id"])
        report.details.append(_station(station, commands, _editor_group(transcript, meta)))
    except ValueError as exc:
        report.issues.append(str(exc))
    return report
