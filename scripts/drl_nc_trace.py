"""只读核对 Genesis 或 XYTD 日志中的 NC 指令。日志中的路径不会被打开。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple


_MACHINE = "ncd_set_machine"
_UNITS = "ncset_units"
_EXPORT = "ncd_ncf_export"
_DISPLAY = ("disp_on", "origin_on")
_PARAMS = {
    _MACHINE: ("machine", "thickness"),
    _UNITS: ("units",),
    "ncd_auto_all": ("create_drill",),
    "ncd_register": ("xscale", "yscale", "xorigin", "yorigin", "xoff", "yoff",
                     "xscale_o", "yscale_o", "version", "mirror", "angle"),
    "ncd_cre_drill": (),
    _EXPORT: ("stage", "split"),
    **dict.fromkeys(_DISPLAY, ()),
}
_SINGLE = (_MACHINE, _UNITS, "ncd_auto_all", "ncd_register", "ncd_cre_drill", _EXPORT)
_TRIPLE = (_MACHINE, _UNITS, "ncd_auto_all", _UNITS, "ncd_register", "ncd_cre_drill", _UNITS, _EXPORT)
_HEADER = re.compile(r"^\*{11}COMMAND\b")
_GFX = re.compile(r"\bGFX\s+([0-9]+)\s+[0-9]+\s+([0-9]+(?:\.[0-9]+)+(?:\([0-9]+\))*)(?:\s|$)")
_GENESIS = re.compile(r"(.+?)\s+\((-?[0-9]+)\)")
_COM = re.compile(
    r"(?:[0-9-]+ [0-9:,]+ (?:INFO|ERROR) xytd_cam\.core\.genesis_client )?COM(?:[ \t]+|$)"
)
_REPLY = re.compile(r"(.+?) (?:status=(-?[0-9]+)|通信失败(?:（状态码 (-?[0-9]+)）)?)")
_NOTICE = re.compile(r"^\*{11}(ERROR|WARNING|INFORMATION)\b|^(Status raised)\s*:")


@dataclass
class NcCommand:
    line: int
    name: str
    params: Dict[str, str]
    status: Optional[str] = None
    disconnected: bool = False
    notices: List[Tuple[int, str]] = field(default_factory=list)

    @property
    def error(self) -> Optional[str]:
        if self.disconnected:
            return f"第 {self.line} 行 {self.name} 通信失败"
        if self.status is not None and self.status != "0":
            return f"第 {self.line} 行 {self.name} COM 状态 {self.status}"
        for line, kind in self.notices:
            if kind == "ERROR":
                return f"第 {line} 行 {self.name} 指令后出现 ERROR"
        return None


@dataclass(frozen=True)
class NcTrace:
    source: str
    group: Optional[str]
    commands: Tuple[NcCommand, ...]
    gfx_version: Optional[str] = None

    @property
    def machine(self) -> Optional[str]:
        return self.commands[0].params.get("machine")

    @property
    def units(self) -> Tuple[str, ...]:
        return tuple(cmd.params.get("units", "?") for cmd in self.commands if cmd.name == _UNITS)

    @property
    def has_export_command(self) -> bool:
        return self.commands[-1].name == _EXPORT

    @property
    def missing_parameters(self) -> Tuple[str, ...]:
        return tuple(f"第 {cmd.line} 行 {key}" for cmd in self.commands for key in _PARAMS[cmd.name]
                     if cmd.params.get(key, "?") == "?")

    @property
    def sequence(self) -> str:
        """只按见到的命令和单位分组，不能判定入口程序或执行结果。"""
        names = tuple(cmd.name for cmd in self.commands)
        if names == _SINGLE and self.units == ("mm",):
            return "single"
        if names == _TRIPLE and self.units == ("mm",) * 3:
            return "triple"
        return "other"

    @property
    def first_error(self) -> Optional[str]:
        for cmd in self.commands:
            if error := cmd.error:
                return error
        return None


def _valid_param(key: str, value: str) -> bool:
    if not (1 <= len(value) <= 80):
        return False
    if key == "machine":
        return bool(re.fullmatch(r"[A-Za-z0-9_+-][A-Za-z0-9._+-]*", value))
    if key == "units":
        return value in ("mm", "inch")
    if key in ("create_drill", "mirror"):
        return value in ("yes", "no")
    if key in ("stage", "split", "version"):
        return bool(re.fullmatch(r"[0-9]+", value))
    # 日志中的板厚、涨缩、原点、偏移、角度均按十进制原样保留，不作浮点转换。
    return bool(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value))


def _params(name: str, parts: List[str]) -> Dict[str, str]:
    # 不记录工单、路径或原文，重复字段和异常字符均不作为已知值。
    params = {}
    for part in parts:
        key, sep, value = part.partition("=")
        if sep and key in _PARAMS[name]:
            known = key not in params and _valid_param(key, value)
            params[key] = value if known else "?"
    return params


def _com_payload(body: str) -> Tuple[str, Optional[str], bool]:
    match = _REPLY.fullmatch(body)
    if not match:
        return body.partition(" status=")[0], None, False
    payload, status, partial = match.groups()
    return payload, status or partial, status is None


def read_nc_trace(path: Path) -> Tuple[NcTrace, ...]:
    """单文件顺序读取。截断的开头和结尾独立报告，不跨文件或编辑器组拼接。"""
    traces: List[NcTrace] = []
    commands: List[NcCommand] = []
    source, group, gfx = "", None, None
    pending = False
    last: Optional[NcCommand] = None

    def finish() -> None:
        if commands:
            # 旧流程在生成与导出间切换显示和原点。无异常的切换不计入 NC 顺序。
            kept = tuple(cmd for cmd in commands if cmd.name not in _DISPLAY or cmd.notices or cmd.error)
            traces.append(NcTrace(source, group, kept, gfx[1] if gfx else None))
            commands.clear()

    # log-genflex 的 NC 字段均为 ASCII，原始文件可含本地编码的工单名。
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for number, raw in enumerate(stream, 1):
            line = raw.rstrip("\r\n")
            if _HEADER.match(line):
                if pending:
                    finish()
                last = None
                pending = True
                header = _GFX.search(line)
                current_gfx = header.groups() if header else None
                continue
            status, disconnected = None, False
            if (prefix := _COM.match(line)):
                pending = False
                last = None
                current_source, current_group, current_gfx = "XYTD", None, None
                payload, status, disconnected = _com_payload(line[prefix.end():])
            elif pending:
                pending = False
                match = _GENESIS.fullmatch(line.strip())
                if not match:
                    finish()
                    continue
                payload, current_group = match.groups()
                current_source = "Genesis"
            else:
                if last and (notice := _NOTICE.match(line)):
                    last.notices.append((number, notice[1] or notice[2]))
                continue

            name, *parts = payload.split(",")
            if ((source, group, gfx) != (current_source, current_group, current_gfx) or name == _MACHINE
                    or (commands and commands[-1].name == _EXPORT)):
                finish()
            if name not in _PARAMS or (name in _DISPLAY and not commands):
                finish()
                continue
            source, group, gfx = current_source, current_group, current_gfx
            cmd = NcCommand(number, name, _params(name, parts), status, disconnected)
            commands.append(cmd)
            if source == "Genesis":
                last = cmd
            elif status is None and not disconnected:
                # 缺回复不等于已断管。保留能识别的指令，但不跨残缺行拼接。
                cmd.notices.append((number, "COM 状态未确认"))
                finish()
    finish()
    return tuple(traces)


def check_nc_selection(path: Path, *, job: str, step: str, layer: str, ncset: str) -> Tuple[str, ...]:
    """仅查单段日志中设机前可见的选层或建表记录，不推定未记录的工单归属。"""
    expected = {"job": job, "step": step, "layer": layer, "ncset": ncset}
    issues = []
    origin = None
    pending = selected = watching = False
    gfx = None
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for number, raw in enumerate(stream, 1):
            line = raw.rstrip("\r\n")
            if _HEADER.match(line):
                if pending and origin:
                    issues.append(f"第 {number} 行前选层指令残缺")
                header = _GFX.search(line)
                gfx = header.groups() if header else None
                pending, watching = True, False
                continue
            status, disconnected = None, False
            if prefix := _COM.match(line):
                payload, status, disconnected = _com_payload(line[prefix.end():])
                source, group, gfx = "XYTD", None, None
            elif pending and (match := _GENESIS.fullmatch(line.strip())):
                payload, group = match.groups()
                source = "Genesis"
            else:
                if watching and (notice := _NOTICE.match(line)):
                    issues.append(f"第 {number} 行选层后出现 {notice[1] or notice[2]}")
                if (re.match(r"^\s*ncset_cur\b", line)
                        or origin and (pending or re.match(r"^\s*(?:ncset_create|ncd_get_current)\b", line))):
                    issues.append(f"第 {number} 行选层记录残缺，无法确认来源或组号")
                pending = False
                continue
            pending = watching = False
            name, *parts = payload.split(",")
            if name != "ncset_cur" and re.match(r"^\s*ncset_cur\b", name):
                issues.append(f"第 {number} 行 ncset_cur 记录残缺或分隔符错误")
                continue
            if name == _MACHINE:
                if origin and origin != (source, group, gfx):
                    issues.append(f"第 {number} 行设机与选层的日志来源、组号或 GFX 进程不一致")
                break
            if name == "ncset_cur" and not origin:
                origin = (source, group, gfx)
            if not origin and name not in ("ncset_create", "ncd_get_current"):
                continue
            # Genesis 可在当前组选择目标后由同一 GFX 进程以 -1 组创建同名 Set。
            context_group = origin[1] if origin and name == "ncset_create" and group == "-1" else group
            if origin and origin != (source, context_group, gfx):
                issues.append(f"第 {number} 行选层期间日志来源、组号或 GFX 进程变化")
            watching = source == "Genesis"
            if disconnected:
                issues.append(f"第 {number} 行选层期间通信失败")
            elif source == "XYTD" and status != "0":
                issues.append(f"第 {number} 行选层期间 COM 状态 {status or '未确认'}")
            if name == "info" or (name == "ncd_get_current" and not parts):
                continue  # 不从 info 的路径、查询命令或无字段的返回文本猜测归属。
            if name not in ("ncset_cur", "ncset_create", "ncd_get_current"):
                selected = False
                continue
            required = {"name": ncset} if name == "ncset_create" else expected
            values = {}
            for part in parts:
                key, sep, value = part.partition("=")
                if not sep or key not in required or key in values:
                    issues.append(f"第 {number} 行 {name} 字段残缺、重复或不受支持")
                    break
                values[key] = value
            if name == "ncset_cur":
                selected = values.get("ncset") == ncset
            for key, target in required.items():
                if name == "ncset_cur" and key == "ncset" and values.get(key) == "":
                    continue  # 允许先清空，设机前必须再明确选定目标。
                if values.get(key) != target:
                    issues.append(f"第 {number} 行 {name} 的 {key} 缺失或与试验记录不一致")
        else:
            if origin:
                issues.append("选层后未见 ncd_set_machine，无法确认对应关系")
    if origin and not selected:
        issues.append("设机前未确认最终 ncset_cur 选定的 NC Set")
    return tuple(issues)


def compare_nc_conditions(reference: NcTrace, candidate: NcTrace, *, vary: str) -> Tuple[str, ...]:
    """核对设 mm 次数或机台的单因素对照。只比较日志可见条件，不推断未记录的状态。"""
    if vary not in ("units", "machine"):
        raise ValueError("NC 对照因素须为 units 或 machine")
    issues = []
    for label, trace in (("基准", reference), ("对照", candidate)):
        if trace.sequence == "other":
            issues.append(f"{label} NC 指令不完整或不符合一次、三次设 mm 的已知顺序")
        if missing := trace.missing_parameters:
            issues.append(f"{label} NC 参数未确认，" + "、".join(missing))
        for cmd in trace.commands:
            if error := cmd.error:
                issues.append(f"{label} {error}")
            issues.extend(f"{label} 第 {line} 行 {cmd.name} {kind}"
                          for line, kind in cmd.notices if kind != "ERROR")
    if reference.gfx_version != candidate.gfx_version:
        issues.append(f"GFX 版本不一致或仅一侧有记录，基准 {reference.gfx_version or '未知'}，"
                      f"对照 {candidate.gfx_version or '未知'}")

    # 只有这两种完整顺序在去掉设单位指令后才可逐条对齐。
    if "other" in (reference.sequence, candidate.sequence):
        return tuple(issues)
    if vary == "units" and reference.sequence == candidate.sequence:
        issues.append("设单位次数对照须分别为一次 mm 和三次 mm")
    if vary == "machine" and reference.sequence != candidate.sequence:
        issues.append("机台对照须保持相同的设 mm 次数和次序")

    left = (cmd for cmd in reference.commands if cmd.name != _UNITS)
    right = (cmd for cmd in candidate.commands if cmd.name != _UNITS)
    for before, after in zip(left, right):
        for key in _PARAMS[before.name]:
            a, b = before.params.get(key, "?"), after.params.get(key, "?")
            if "?" in (a, b):
                continue  # 上面已逐侧报告缺失、无效或重复的参数。
            if key == "machine" and vary == "machine":
                if a == b:
                    issues.append(f"机台对照须使用不同机台，两侧均为 {a}")
                continue
            same = a == b if key in ("machine", "create_drill", "mirror") else Decimal(a) == Decimal(b)
            if not same:
                issues.append(f"{before.name} 的 {key} 不一致，基准第 {before.line} 行 {a}，"
                              f"对照第 {after.line} 行 {b}")
    return tuple(issues)


def format_nc_trace(trace: NcTrace) -> str:
    """摘要保留命令顺序和原始行号。组号、模块行号均不作 COM 状态。"""
    group = f" 组 {trace.group}" if trace.group is not None else ""
    version = f" GFX {trace.gfx_version or '未知'}" if trace.source == "Genesis" else ""
    pattern = {"single": "一次 mm", "triple": "三次 mm", "other": "其他或不完整"}[trace.sequence]
    export = "见导出指令，结果待核实" if trace.has_export_command else "未见导出指令"
    lines = [f"{trace.source}{version}{group}  机台 {trace.machine or '未知'}  NC 单位设置 {len(trace.units)} 次"
             f"（{pattern}）  {export}"]
    for cmd in trace.commands:
        params = "".join(f",{key}={value}" for key, value in cmd.params.items())
        status = f"COM 状态 {cmd.status or '未知'}"
        if cmd.disconnected:
            status += " 通信失败"
        lines.append(f"  第 {cmd.line} 行 {cmd.name}{params}  {status}")
        lines.extend(f"    第 {line} 行 {kind}" for line, kind in cmd.notices)
    if trace.first_error:
        lines.append(f"  首个可见错误  {trace.first_error}")
    if trace.missing_parameters:
        lines.append("  未确认参数  " + "、".join(trace.missing_parameters))
    return "\n".join(lines)
