"""第四阶段单层实导。宿主从独立 LT 实录生成基准，隔离站只读核验本轮正式服务。

隔离站只加载介质内的最小标准库和已核验的采集工具。工单、路径、实录和
逐件基准不随项目分发。调用方须先核对基准来源、介质摘要和站点隔离状态。
"""

from __future__ import annotations

import json
import re
import stat
try:
    from hashlib import sha256
except ImportError:  # 兼容隔离站仅内置 _sha256 的最小解释器
    from _sha256 import sha256
from pathlib import Path

if __package__:
    from scripts.drl_hook_input import evidence_files, unique_fields
else:  # 隔离站光盘上的独立模块
    from drl_hook_input import evidence_files, unique_fields


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _read(path: Path) -> bytes:
    # 历史成品和交付件的名称可包含中文和空格，不使用实录中的字符串拼接路径。
    evidence_files(path.parent, ())
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
             and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
             f"{path.name} 不是独立普通文件")
    return path.read_bytes()


def _load(path: Path):
    return json.loads(_read(path), object_pairs_hook=unique_fields)


def _lt_export(root, job, xscale, yscale):
    from scripts.drl_lab_nc import Trial, _parse, _script

    data = _read(root / "evidence/reports/lab_export.txt")
    sync = re.findall(rb"(?m)^send sync2? COM update_dependent_step,job=\S+,step=(\S+)", data)
    steps = tuple(name.decode("ascii") for name in sync)
    trial = Trial(job, xscale, yscale, steps if len(steps) > 1 else next(iter(steps), ""))
    _, commands = _script(root, "export", 1, "lt_excellon", trial)
    # 早期的 C31a 额外回读一次工作层。保留该条命令的顺序、状态和应答检查。
    if b"send checktemp " in data:
        verified = {}
        for label, command in commands.items():
            verified[label] = command
            if label == "temp":
                verified["checktemp"] = "COM get_work_layer"
        commands = verified
        _require(b"checktemp 0 f01_" in data.splitlines(), "未确认展平后的工作层")
    result = _parse(data, commands, "export", trial)
    _require(result["ok"] and not result["warnings"], "LT 命令、注册、报告或收尾状态不符")
    return list(steps)


def build_reference(lt: Path, archive: Path, history: Path, *, job: str, archive_sha256: str,
                    history_sha256: str, xscale: str, yscale: str, step="pnl", layer="f01",
                    dedup_steps=None) -> dict:
    """仅接收独立 LT 的 evidence 目录及事先选定的历史版本。参数须保留 NC 注册精度。"""
    from scripts.drl_phase4_sources import archive_revision
    from scripts.drl_station_baseline import _snapshot

    lt, archive, history = (Path(p).absolute() for p in (lt, archive, history))
    job = job.lower()
    _require(".." not in lt.parts and lt.name == "evidence" and lt.parent.name == "lt"
             and (step, layer) == ("pnl", "f01"),
             "仅核查本批 pnl/f01 的完整 LT evidence")
    _require(archive.name.lower() == job + ".tgz" and history.suffix.lower() == ".drl"
             and all(lt.parent.parent not in p.parents and ".." not in p.parts for p in (archive, history)),
             "须使用独立的同名工单和历史成品")
    _require(sha256(_read(archive)).hexdigest() == archive_sha256
             and _read(lt.parent / "archive.sha256") == archive_sha256.encode("ascii"), "TGZ 摘要不符")
    revision = archive_revision(archive)
    _require(sha256(_read(archive)).hexdigest() == archive_sha256, "TGZ 在核对期间发生变化")
    _require(sha256(_read(history)).hexdigest() == history_sha256, "历史成品摘要不符")
    meta = _load(lt / "run.json")
    _require(isinstance(meta, dict) and meta.get("run_id") == lt.parent.parent.name and meta.get("drlopti") is True
             and tuple(meta.get(k) for k in ("job", "step", "layer", "ncset")) == (job, step, layer + "_", layer + "_"),
             "LT 轮次、优化许可、工单、Step、临时层或 Set 不符")
    _require(meta.get("revision") == revision, "TGZ 展开后的完整工单与 LT 工单快照不符")
    dependencies = _lt_export(lt.parent, job, xscale, yscale)
    ref = _snapshot(lt, "lt_excellon")
    _require(_load(lt / "run.json") == meta, "LT 实录在核对期间发生变化")
    _require(ref["drl_sha256"] == history_sha256, "LT 成品与指定历史件字节不符")
    ref["diameters"] = [call["diameters_mm"] for call in meta["calls"][:-1]]
    reference = dict(job=job, step=step, layer=layer, archive_sha256=archive_sha256,
                     history_sha256=history_sha256, lt_run_id=meta["run_id"], dependencies=dependencies, ref=ref)
    if dedup_steps is not None:
        reference["dedup_steps"] = list(_targets(dedup_steps, dependencies))
    return reference


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode("ascii")).hexdigest()


def _files(directory: Path):
    """先核对目录再下探，不遍历链接和目录联接。"""
    stack = [directory]
    while stack:
        folder = stack.pop()
        evidence_files(folder, ())
        for path in folder.iterdir():
            if stat.S_ISDIR(path.lstat().st_mode):
                stack.append(path)
            else:
                yield path


def _source(root, entry, run_id):
    job, ref = entry["job"], entry["ref"]
    _require(re.fullmatch(r"20261220_DV(?:[4-9]\d|[1-9]\d\d)", run_id, re.ASCII)
             and root.name == "lt" and root.parent.name == entry["run_id"] == run_id
             and ".." not in root.parts and root.is_absolute(), "非本批隔离站轮次")
    _require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", job) and job != "genesislib"
             and (entry["step"], entry["layer"]) == ("pnl", "f01")
             and ref["format"] == "xytd-drl-station-v1" and ref["genesis_version"] == "V3.5(187654) (30Aug17)"
             and ref["selection_sha256"] == _digest([job, "pnl", "f01_", "f01_"])
             and entry["lt_run_id"] != run_id and ref["run_sha256"] == _digest(entry["lt_run_id"])
             and ref["drl_sha256"] == entry["history_sha256"], "未绑定独立 LT 工单、注册层或历史件")
    options = ref["options"]
    _require(options == dict(thickness="0", units="mm", create_drill="no", xscale=options["xscale"],
                             yorigin="0", yoff="0", yscale_o="0", xorigin="0", xoff="0", yscale=options["yscale"],
                             version="1", mirror="no", angle="0", xscale_o="0", stage="1", split="1")
             and all(re.fullmatch(r"1\.[0-9]{4,5}", options[k]) for k in ("xscale", "yscale")),
             "LT 注册或导出选项不属于本批")
    for key in ("tool_count", "operations", "slots", "drl_bytes"):
        _require(type(ref[key]) is int and ref[key] >= (0 if key == "slots" else 1), key)
    _require(ref["operations"] >= ref["slots"] and len(ref["diameters"]) == len(ref["table_results_sha256"]) == 5,
             "加工数量或配刀次数不符")
    _require(_read(root / "archive.sha256") == entry["archive_sha256"].encode("ascii")
             and re.fullmatch("[0-9a-f]{64}", entry["archive_sha256"]), "工单归档摘要不符")
    current = sha256()
    files = sorted(_files(root / "fw/jobs" / job))
    for path in files:
        current.update(path.relative_to(root).as_posix().encode("utf8") + b"\0" + sha256(_read(path)).digest())
    _require(files and current.hexdigest() == ref["revision_sha256"], "隔离站完整工单与 LT 版本不符")


def drill_matrix(root: Path, job: str):
    """从已核验版本取回原有钻层。F02-JG 不是本轮的临时层。"""
    raw = _read(root / "fw/jobs" / job / "matrix/matrix")
    names = [s.decode("ascii").lower() for s in
             re.findall(rb"(?im)^[ \t]*NAME=(F0[12][^\r\n]*)\r?$", raw)]
    _require(names in (["f01"], ["f01", "f02-jg"]), "原始钻层组合未验证")
    return names


def _targets(steps, dependencies):
    """只接受宿主独立确认的顺序。受测服务的清孔次数不能指定清孔对象。"""
    _require(isinstance(steps, (tuple, list)) and len(steps) >= 2 and steps[-1] == "pnl"
             and all(isinstance(s, str) and re.fullmatch(r"[a-z0-9][a-z0-9_.+-]*", s)
                     and s != "orig" and s not in dependencies for s in steps)
             and len(set(steps)) == len(steps), "单层基准缺少有效的有序清孔目标")
    return steps


def _wire_commands(lines):
    """独立重建编辑页。AUX 只能紧随有组号的 open_entity，且必须使用其实际回执。"""
    commands = []
    group = ""
    _require(len(lines) >= 3, "缺少通信记录")
    for index, raw in enumerate(lines):
        row = json.loads(raw, object_pairs_hook=unique_fields)
        _require(isinstance(row, list) and len(row) == 3, "通信记录格式不符")
        if index in (0, len(lines) - 1):
            _require(row == [("VOF" if index == 0 else "VON"), "", []], "缺少首尾 VOF/VON")
            continue
        kind, command, answer = row
        _require(isinstance(command, str) and isinstance(answer, list) and len(answer) == 2
                 and answer[0] == "0" and isinstance(answer[1], str), "通信回执缺失或失败")
        if group:
            _require(kind == "AUX" and command == "set_group,group=" + group, "编辑页组号未确认")
            group = ""
            continue
        _require(kind == "COM" and command and not any(c in command for c in "\r\n\0"),
                 "VOF/VON 范围内出现无效命令或额外切换")
        if command.startswith("open_entity,"):
            group = answer[1].strip()
            _require(not group or re.fullmatch("[0-9]+", group), "编辑页组号无效")
        commands.append(command)
    _require(not group, "缺少编辑页切换")
    return commands


def _check_cleanup_order(commands, entry, service, flatten):
    # 隔离站独立核验，不从生产规划函数或本次结果推导预期。
    steps = _targets(entry.get("dedup_steps", ("edit", "pnl")), entry["dependencies"])
    _require(type(service["dedup"]) is int and service["dedup"] == len(steps), "清重孔次数不符")
    job = entry["job"]
    expected = []
    for step in steps:
        expected.extend((
            f"open_entity,name={step},type=step,iconic=no,job={job}",
            "affected_layer,affected=no,mode=all",
            "affected_layer,affected=yes,mode=single,name=f01",
            "chklist_single,show=no,action=valor_dfm_nfpr",
            "chklist_cupd,params=((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)"
            "(pp_drill=PTH;NPTH;Via;PTH - Pressfit;Via - Laser;Via - Photo)"
            "(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove)),mode=regular,nact=1,chklist=valor_dfm_nfpr",
            "chklist_run,area=global,nact=1,chklist=valor_dfm_nfpr",
            "chklist_close,mode=hide,chklist=valor_dfm_nfpr",
        ))
    expected.extend(f"update_dependent_step,job={job},step={dep}" for dep in entry["dependencies"])
    expected.extend((f"open_entity,name=pnl,type=step,iconic=no,job={job}", flatten))
    actual = []
    selecting = False
    for command in commands:
        op = command.partition(",")[0]
        if op == "open_entity":
            selecting = True
        elif op == "chklist_run":
            selecting = False  # 之后允许恢复原影响层，下一次清孔必须重新隔离。
        if (op in ("open_entity", "update_dependent_step", "flatten_layer") or op.startswith("chklist_")
                or (selecting and op == "affected_layer")):
            actual.append(command)
        elif op == "delete_layer":
            _require(command in ("delete_layer,layer=f01+++", "delete_layer,layer=f01_"), "删除了非预期图层")
        else:
            _require(op in ("info", "get_units", "units", "get_work_layer", "get_disp_layers", "get_affect_layer",
                            "affected_layer", "work_layer", "display_layer", "clear_layers", "matrix_layer_type",
                            "create_layer") or op.startswith(("ncset_", "ncd_")), "出现非本轮服务命令")
    _require(actual == expected, "清孔工单、Step、影响层、检查表或清孔与从属同步时序不符")


def _wire(root, entry, service, name):
    job, opts = entry["job"], entry["ref"]["options"]
    reports = (root / "evidence/reports").as_posix()
    commands = _wire_commands(_read(root / "logs/wire.jsonl").splitlines())
    nc = [i for i, c in enumerate(commands) if c.startswith(("ncset_", "ncd_"))]
    _require(len(nc) == 10 and nc[0] > 0 and nc == list(range(nc[0], nc[0] + 10)), "非本轮完整单层 NC")
    flatten = "flatten_layer,target_layer=f01_,source_layer=f01"
    cleanup = "delete_layer,layer=f01_"
    _check_cleanup_order(commands, entry, service, flatten)
    _require(commands.count(flatten) == commands.count(cleanup) == 1
             and commands.index(flatten) < nc[0] and commands.index(cleanup) > nc[-1], "展平或清理不符")
    selection = f",layer=f01_,step=pnl,job={job}"
    register = ("ncd_register,xscale={xscale},yorigin=0,yoff=0,yscale_o=0,xorigin=0,xoff=0,"
                "yscale={yscale},version=1,mirror=no,angle=0,xscale_o=0").format(**opts)
    expected = [
        f"info,out_file={reports}/tools-mm.txt,write_mode=replace,units=mm,args= -t layer -e {job}/pnl/f01_ -d TOOL -o break_sr",
        "ncset_cur,ncset=" + selection, "ncset_cur,ncset=f01_" + selection,
        "ncd_set_machine,thickness=0,machine=xytd_excellon_proto", "ncset_units,units=mm",
        "ncd_auto_all,create_drill=no", register, "ncd_cre_drill",
    ]
    _require(commands[nc[0] - 1:nc[7]] == expected and service["register"] == [register]
             and re.fullmatch(re.escape(f"ncd_ncf_export,stage=1,name={name},dir={root.as_posix()}/tmp/")
                              + r"xytd_export_[a-zA-Z0-9_-]+,split=1", commands[nc[7]])
             and commands[nc[8]:nc[9] + 1] == [
                 f"ncd_tool_sum_report,stage=1,split=1,path={reports}/summary.txt",
                 f"ncd_tools_table,stage=1,split=1,path={reports}/table.txt"], "实际注册、机台、导出或三报告命令不符")


def _recheck(root, ref, summary):
    # 复用受信介质的两个观察器，从实参、前缀、文件内容和进程记录重新计算，拒绝只读摘要放行。
    from svverify import verify
    from svcheck import inspect_run

    result = verify(root, ref, False)
    result["runner"] = summary["service"]["runner"]
    _require(result["issues"] == [] and result["calls"] == 6 and len(set(result["python_pids"])) == 6
             and _digest(result) == _digest(summary["checks"])
             and all(result[k] == ref[k] for k in ("table_inputs_sha256", "table_results_sha256",
                                                   "output_options_sha256", "header_sha256", "eof_sha256",
                                                   "drl_sha256", "drl_bytes")), "Hook、配刀或分块复验失败")
    audit = inspect_run(root, summary["processes"], result, False, summary["gfx_pid"])
    _require(audit["issues"] == [] and audit["nonzero"] == [] and audit["captures"] == 6 and audit["python"] == 12
             and audit["observed"] == audit["exited"] > 0 and _digest(audit) == _digest(summary["audit"]),
             "进程复验失败")


def _finish(root, summary, service):
    _require(summary["issues"] == [] and summary["revision"] is True and summary["service"] == service
             and [summary[k] for k in ("initial_sessions", "sessions", "final_sessions")] == [0, 1, 0]
             and summary["license_delta"] == [1, 1] and summary["original_machines"] == 38
             and _read(root / "logs/pass.txt") == b"SERVICE_OK", "服务、会话、许可或工单未正常收尾")
    temp = summary["temp_names"]
    evidence_files(root / "tmp", ())
    _require(temp["arguments"] == 11 and temp["blocks"] == 2 and temp["total"] == 13 + len(temp["other"])
             and len(temp["events"]) == len(temp["other"])
             and not any(p.name.startswith(("xytd_export_", "receipt_"))
                         or p.name.endswith("." + str(summary["get_pid"])) and p.name.startswith("genflex")
                         for p in (root / "tmp").iterdir()), "临时文件未核清或残留")
    mod = _load(root / "logs/module_samples.json")
    _require(mod["errors"] == [] and mod["unexpected"] == [] and mod["hits"]
             and any(p == "d:/python38.dll" for p in mod["images"][str(service["runner"])])
             and all("autocam.lt" not in p and not p.endswith(".lt.exe") and not p.startswith("//")
                     for group in mod["images"].values() for p in group), "模块抽查缺失或发现异常")


def verify_pair(reference: dict, root: Path, *, run_id: str) -> dict:
    """仅供受信隔离站介质在正式服务收尾后复验。调用方事前绑定本轮 ID 和专用模块摘要。"""
    try:
        root = Path(root)
        _source(root, reference, run_id)
        ref = reference["ref"]
        summary = _load(root / "logs/summary.json")
        service = _load(root / "logs/service.json")
        _finish(root, summary, service)
        _recheck(root, ref, summary)
        result = service["result"]
        delivery = list(_files(root / "evidence/delivery"))
        _require(len(delivery) == 1 and delivery[0].suffix.upper() == ".DRL", "交付件缺失、多余文件或事务残留")
        target = delivery[0]
        _require(result["ok"] is True and result["exported_files"] == service["files"] == [target.name]
                 and result["sorted_paths"] == [target.as_posix()] and service["staging"] == []
                 and service["matrix"] == drill_matrix(root, reference["job"]) and service["blocked_before_com"] == 3
                 and service["digests"] == service["generated"] == [ref["drl_sha256"]], "交付、拦截或临时层异常")
        _wire(root, reference, service, target.name)
        actual = {"delivery_sha256": sha256(_read(target)).hexdigest()}
        _require(actual["delivery_sha256"] == ref["drl_sha256"], "交付件与 LT 不符")
        for key, name in (("drl_sha256", "generated0.DRL"), ("tool_report_sha256", "tools-mm.txt"),
                          ("nc_table_sha256", "table.txt"), ("summary_sha256", "summary.txt")):
            data = _read(root / "evidence/reports" / name)
            actual[key] = sha256(data).hexdigest()
            _require(data and actual[key] == ref[key], f"{name} 与 LT 不符")
        return dict(job=reference["job"], run_id=run_id, lt_run_id=reference["lt_run_id"],
                    revision_sha256=ref["revision_sha256"], operations=ref["operations"], slots=ref["slots"],
                    tool_count=ref["tool_count"], drl_bytes=ref["drl_bytes"], **actual)
    except (ImportError, OSError, KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        raise ValueError(f"第四阶段证据未通过，{exc}") from exc
