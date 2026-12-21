"""仅生成、复核新建试验副本的 C Shell 脚本，不选择会话、不启动 Gateway。"""

from __future__ import annotations

import ctypes
import re
import stat
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple, Union


_VERSION = "V3.5(187654) (30Aug17)"
_LAB = Path("D:/XYTD_DRL_LAB")
_REPORTS = ("installed", "tools", "summary", "table")
_MM = "ncset_units,units=mm"
_MIXED = ("edit1_rot80", "edit2_rot10")


@dataclass(frozen=True)
class Trial:
    """仅限隔离工单的 pnl/f01，保留注册指令原始精度。"""

    job: str = "2s43456a0"
    x: str = "1.0000"
    y: str = "1.0000"
    dependent: Union[str, Tuple[str, str]] = ""
    mirror: str = "no"
    angle: str = "0"

    def __post_init__(self):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", self.job) or self.job == "genesislib":
            raise ValueError("无效试验工单名")
        if self.dependent == _MIXED:
            if (self.x, self.y, self.mirror, self.angle) != ("1.0000", "1.0000", "no", "0"):
                raise ValueError("混拼仅限原大、无注册镜像旋转")
        elif not isinstance(self.dependent, str) or not re.fullmatch(r"(?:edit_rot[0-9]{1,3})?", self.dependent):
            raise ValueError("无效从属 Step")
        if (self.x, self.y) not in (("1.0000", "1.0000"), ("1.0001", "1.0003"),
                                    ("1.00001", "1.0003"), ("1.0002", "1.0005")):
            raise ValueError("未列入试验的涨缩组合")
        if self.mirror not in ("no", "yes") or self.angle not in ("0", "90"):
            raise ValueError("未列入试验的注册镜像或角度")
        if (self.mirror, self.angle) != ("no", "0") and (self.x, self.y) != ("1.0000", "1.0000"):
            raise ValueError("仅原大试验核实过注册镜像和旋转")

    @property
    def dependencies(self) -> Tuple[str, ...]:
        if isinstance(self.dependent, tuple):
            return self.dependent
        return (self.dependent,) if self.dependent else ()

    @property
    def current(self):
        return self.job + " pnl f01"

    @property
    def register(self):
        return (f"ncd_register,xscale={self.x},yorigin=0,yoff=0,yscale_o=0,xorigin=0,xoff=0,"
                f"yscale={self.y},version=1,mirror={self.mirror},angle={self.angle},xscale_o=0")


def _independent(path: Path, *, file: bool = False) -> None:
    meta = path.lstat()
    if (getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1 if file else stat.S_ISDIR(meta.st_mode))):
        raise ValueError(f"试验路径须为独立的普通{'文件' if file else '目录'}：{path}")


def _new(path: Path) -> None:
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError(f"拒绝覆盖试验留存：{path}")


def _validate(root: Path, phase: str, units: int, machine: str) -> None:
    if (root.parent.parent != _LAB or root.name != "lt"
            or not re.fullmatch(r"[A-Za-z0-9_-]+", root.parent.name)
            or root.parent.name.upper() in ("20261219_A", "20261220_B")):
        raise ValueError("只允许在新的私有试验副本生成脚本")
    if phase not in ("probe", "export") or type(units) is not int or units not in (1, 3):
        raise ValueError("试验仅支持 probe/export 和一次或三次设 mm")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", machine):
        raise ValueError("无效试验机台名")
    for directory in (root.parent.parent, root.parent, root, root / "tmp", root / "sys", root / "sys/scripts"):
        _independent(directory)


def _short_path(root: Path) -> str:
    short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    short_path.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(32768)
    length = short_path(str(root), buf, len(buf))
    if not 0 < length < len(buf):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buf.value).as_posix()


def _script(root: Path, phase: str, units: int, machine: str, trial: Trial):
    job = trial.job
    evidence = (root / "evidence").as_posix()
    reports = evidence + "/reports"
    dst = (root / f"tmp/lab_{phase}.txt").as_posix()
    lines = [
        "#!/bin/csh -f",
        "if ( ! $?GENESIS_DIR ) exit 1",
        f'if ( "$GENESIS_DIR" != "{root.as_posix()}" && "$GENESIS_DIR" != "{_short_path(root)}" ) exit 1',
        f"set dstfile = {dst}",
        "if ( -e $dstfile ) exit 1",
    ]
    if phase == "export":
        lines.extend([f"set tracefile = {evidence}/trace.log", "if ( -e $tracefile ) exit 1",
                      f"if ( -e {evidence}/output.DRL ) exit 1"])
    lines.extend(['echo "start" > $dstfile', "VOF"])
    commands = {}

    def send(label, command, fail="", *, trace=False, expected=None):
        wire = command if command.startswith("AUX ") else "COM " + command
        commands[label] = wire
        lines.extend([f'echo "send {label} {wire}" >> $dstfile', wire,
                      f'echo "{label} $STATUS $READANS" >> $dstfile'])
        if trace:
            lines.append(f'echo "{wire} status=$STATUS" >> $tracefile')
        if fail:
            lines.append(f'if ( "$STATUS" != "0" ) goto {fail}')
        if expected is not None:
            lines.append(f'if ( "$READANS" != "{expected}" ) goto {fail}')

    send("version", "get_version", "doneall", expected=_VERSION)
    send("open", "open_job,job=" + job, "doneall")
    if phase == "probe":
        send("select", f"ncset_cur,ncset=,layer=f01,step=pnl,job={job}", "jobdone")
        send("current", "ncd_get_current", "jobdone")
        send("set", f"ncset_cur,ncset=f01,layer=f01,step=pnl,job={job}", "jobdone")
        send("confirm", "ncd_get_current", "jobdone")
    else:
        # 交叉核对只读报告与 NC 调用分开留存，不在设机至导出之间插入查询。
        send("installed", f"license,op=installed,name=drlopti,out_file={reports}/license-installed.txt")
        for index, step in enumerate(trial.dependencies, 1):
            send("sync" if index == 1 else f"sync{index}", f"update_dependent_step,job={job},step={step}", "jobdone")
        send("editor", f"open_entity,name=pnl,type=step,iconic=no,job={job}", "jobdone")
        lines.append('if ( "$READANS" == "" || "$READANS" == "-1" ) goto jobdone')
        lines.append('set editor_group = "$READANS"')
        send("group", "AUX set_group,group=$editor_group", "jobdone")
        send("units", "get_units", "pagedone")
        lines.extend(['if ( "$READANS" != "inch" && "$READANS" != "mm" ) goto pagedone',
                      'set old_units = "$READANS"'])
        send("work", "get_work_layer", "pagedone")
        lines.extend(['set restore = "$READANS"', 'if ( "$restore" == "" ) set restore = f01',
                      "set lab_created = 0"])
        send("inch", "units,type=inch", "unitsdone")
        send("inch_check", "get_units", "unitsdone", expected="inch")
        send("display", "display_layer,number=1,name=f01,display=yes", "workdone")
        send("source", "work_layer,name=f01", "workdone")
        send("create", "create_layer,ins_layer=,layer=f01_,context=misc,polarity=positive,type=signal", "workdone")
        lines.append("set lab_created = 1")
        send("drill", f"matrix_layer_type,layer=f01_,type=drill,matrix=matrix,job={job}", "workdone")
        send("flatten", "flatten_layer,target_layer=f01_,source_layer=f01", "workdone")
        send("show", "display_layer,number=1,name=f01_,display=yes", "workdone")
        send("temp", "work_layer,name=f01_", "workdone")
        send("tools", f"info,out_file={reports}/tools-mm.txt,write_mode=replace,units=mm,"
                      f"args= -t layer -e {job}/pnl/f01_ -d TOOL -o break_sr")
        send("select", f"ncset_cur,ncset=,layer=f01_,step=pnl,job={job}", "workdone", trace=True)
        send("set", f"ncset_cur,ncset=f01_,layer=f01_,step=pnl,job={job}", "workdone", trace=True)
        send("confirm", "ncd_get_current", "workdone", trace=True, expected=trial.current + "_ f01_")
        send("machine", f"ncd_set_machine,thickness=0,machine={machine}", "workdone", trace=True)
        send("mm1", _MM, "workdone", trace=True)
        send("auto", "ncd_auto_all,create_drill=no", "workdone", trace=True)
        if units == 3:
            send("mm2", _MM, "workdone", trace=True)
        send("register", trial.register, "workdone", trace=True)
        send("generate", "ncd_cre_drill", "workdone", trace=True)
        if units == 3:
            send("mm3", _MM, "workdone", trace=True)
        lines.append(f"if ( -e {evidence}/output.DRL ) goto workdone")
        send("export", f"ncd_ncf_export,stage=1,name=output.DRL,dir={evidence},split=1", "workdone", trace=True)
        send("summary", f"ncd_tool_sum_report,stage=1,split=1,path={reports}/summary.txt")
        send("table", f"ncd_tools_table,stage=1,split=1,path={reports}/table.txt")

        # 只在创建确认后删临时层。关闭本轮新开的工单，绝不保存试验更改。
        lines.append("workdone:")
        send("redisplay", "display_layer,number=1,name=$restore,display=yes")
        send("restore", "work_layer,name=$restore")
        send("work_check", "get_work_layer")
        lines.append("if ( $lab_created == 1 ) then")
        send("delete", "delete_layer,layer=f01_")
        lines.extend(["endif", "unitsdone:"])
        send("reset", "units,type=$old_units")
        send("units_check", "get_units")
        lines.append("pagedone:")
        send("hide", "editor_page_close")
    lines.append("jobdone:")
    send("close", "close_job,job=" + job)
    lines.extend(["doneall:", "VON", 'echo "finish" >> $dstfile'])
    return ("\n".join(lines) + "\n").encode("ascii"), commands


def _check_rotation(steps: Path, dependent: str) -> None:
    if not re.fullmatch(r"edit_rot[0-9]{1,3}", dependent) and dependent not in _MIXED:
        raise ValueError("无效旋转子 Step")
    original, degrees = dependent.split("_rot")
    parent = "set" + original[4:]
    _independent(steps)
    for step, name in (("pnl", parent), (parent, dependent)):
        _independent(steps / step)
        source = steps / step / "stephdr"
        _independent(source, file=True)
        references = {s.lower() for s in re.findall(rb"(?im)^\s*NAME\s*=\s*([^\s]+)", source.read_bytes())}
        expected = {b"set1", b"set2"} if step == "pnl" else {name.encode("ascii")}
        if name.encode("ascii") not in references or (dependent in _MIXED and references != expected):
            raise ValueError("未核实试验副本的旋转子 Step 引用")
    _independent(steps / dependent)
    attrs = steps / dependent / "attrlist"
    _independent(attrs, file=True)
    angle = degrees.encode("ascii") + rb"(?:\.0+)?"
    expected = {b"rotated_of": original.encode("ascii"), b"source_name": original.encode("ascii"),
                b"rotation_angle": angle,
                b"transform_data": angle + rb"(?:\s+0(?:\.0+)?){3}"}
    values = {}
    for line in attrs.read_bytes().splitlines():
        field, _, value = line.partition(b"=")
        values.setdefault(field.strip().lower(), []).append(value.strip())
    for key, pattern in expected.items():
        entries = values.get(b"." + key, [])
        if len(entries) != 1 or not re.fullmatch(pattern, entries[0], re.I):
            raise ValueError("未核实试验副本的旋转子 Step 属性 " + key.decode("ascii"))


def prepare_nc(root: Path, phase: str, units: int = 1, machine: str = "lt_excellon", *,
               trial: Trial = Trial()) -> Path:
    """只允许一个新副本的一次探针和一次导出。调用方负责绑定唯一的新会话。"""
    _validate(root, phase, units, machine)
    script = root / f"sys/scripts/lab_{phase}.csh"
    _new(script)
    _new(root / f"tmp/lab_{phase}.txt")
    if phase == "export":
        probe = read_nc(root, "probe", trial=trial)
        if not probe["ok"]:
            raise ValueError("探针尚未通过：" + probe["error"])
        matrix = root / f"fw/jobs/{trial.job}/matrix/matrix"
        for directory in (root / "fw", root / "fw/jobs", matrix.parent.parent, matrix.parent):
            _independent(directory)
        _independent(matrix, file=True)
        names = re.findall(rb"(?im)^\s*NAME\s*=\s*([^\s]+)", matrix.read_bytes().upper())
        if names.count(b"F01") != 1 or b"F01_" in names:
            raise ValueError("试验副本矩阵中源层不唯一或临时层已存在")
        for dependent in trial.dependencies:
            _check_rotation(matrix.parent.parent / "steps", dependent)
        evidence = root / "evidence"
        evidence.mkdir(exist_ok=True)
        _independent(evidence)
        _new(evidence / "output.DRL")
        _new(evidence / "trace.log")
        (evidence / "reports").mkdir()
    body, _ = _script(root, phase, units, machine, trial)
    with script.open("xb") as writer:
        writer.write(body)
    return script


def read_nc(root: Path, phase: str, units: int = 1, machine: str = "lt_excellon", *,
            trial: Trial = Trial()) -> dict:
    """检查本轮应答的完整性和次序。ok 只代表 COM，不判断 Hook 或成品。"""
    _validate(root, phase, units, machine)
    script = root / f"sys/scripts/lab_{phase}.csh"
    body, commands = _script(root, phase, units, machine, trial)
    _independent(script, file=True)
    if script.read_bytes() != body:
        raise ValueError("试验脚本与本轮约定不一致")
    path = root / f"tmp/lab_{phase}.txt"
    try:
        _independent(path, file=True)
        data = path.read_bytes()
    except FileNotFoundError:
        data = b""
    return _parse(data, commands, phase, trial)


def _parse(data: bytes, commands: dict, phase: str, trial: Trial) -> dict:
    lines = data.decode("gbk", errors="replace").splitlines()
    job, step, layer = trial.current.split()
    selected = layer if phase == "probe" else layer + "_"
    finished = bool(lines and lines[-1] == "finish")
    errors, warnings, records = [], [], []
    answers = {}
    if not lines or lines[0] != "start":
        errors.append("缺少脚本启动记录")
    for pos in range(1, len(lines) - int(finished), 2):
        sent = lines[pos].split(" ", 2)
        if len(sent) != 3 or sent[0] != "send" or sent[1] not in commands or sent[1] in answers:
            errors.append(f"第 {pos + 1} 行发送记录异常")
            break
        _, label, wire = sent
        expected = commands[label].replace("$editor_group", answers.get("editor", ""))
        expected = expected.replace("$restore", answers.get("work") or "f01")
        expected = expected.replace("$old_units", answers.get("units", ""))
        if wire != expected:
            errors.append(f"{label} 命令不符")
        record = {"label": label, "command": wire, "status": None, "answer": None}
        records.append(record)
        reply = lines[pos + 1].split(" ", 2) if pos + 1 < len(lines) else []
        if len(reply) < 2 or reply[0] != label or not re.fullmatch(r"-?\d+", reply[1]):
            errors.append(f"{label} 未取得有效应答")
            break
        answer = reply[2] if len(reply) > 2 else ""
        record.update(status=reply[1], answer=answer)
        answers[label] = answer.strip()
        if reply[1] != "0":
            (warnings if label in _REPORTS else errors).append(f"{wire} status={reply[1]}")
        checks = {"version": _VERSION, "current": trial.current, "inch_check": "inch",
                  "confirm": f"{job} {step} {selected} {selected}",
                  "work_check": answers.get("work") or "f01", "units_check": answers.get("units")}
        if label in checks and answers[label] != checks[label]:
            errors.append(f"{label} 应答与预期不符")
        if label == "units" and answers[label] not in ("mm", "inch"):
            errors.append("未确认原始单位")
        if label == "editor" and not answers[label].isdigit():
            errors.append("未确认编辑器组")
    if not finished:
        errors.append("未取得脚本结束记录")
    if list(answers) != list(commands):
        errors.append("命令缺失或顺序不符")
    return {"ok": not errors, "version": answers.get("version"), "error": next(iter(errors), ""),
            "errors": errors, "warnings": warnings, "commands": records, "finished": finished}
