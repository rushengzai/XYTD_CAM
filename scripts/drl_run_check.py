"""只读核对单轮 NC 试验或两轮对照的留存资料，不执行脚本。"""

from __future__ import annotations

import json
import re
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field as dataclass_field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from scripts import drl_nc_cycle
from scripts.drl_hook_check import Fields, Report, check_hook_log, check_output, check_table
from scripts.drl_hook_input import decode_hook_text, evidence_files, read_hook_input, unique_fields
from scripts.drl_nc_rows import NcRows, REPORT_FILES, read_nc_rows
from scripts.drl_nc_trace import NcTrace, check_nc_selection, compare_nc_conditions, format_nc_trace, read_nc_trace
from xytd_cam.modules.drl.compare import compare_drl
from xytd_cam.modules.drl.basics import DrlFile, parse_drl


_INPUTS = ("run.json", "trace.log", "out_file.csh", "output.DRL", "blocks")
_TABLE_FILES = ("set_table.csh", "set_table.txt", "set_table.log")
_SAME = ("genesis_version", "job", "revision", "step", "layer", "ncset")
_IDENTITY = ("run_id", "machine", "machine_source", *_SAME)


@dataclass
class _Table:
    data: Optional[Fields] = None
    result: Optional[bytes] = None
    diameters: Optional[Tuple[Decimal, ...]] = None
    matched: bool = False


@dataclass
class _Run:
    meta: dict
    report: Report
    trace: Optional[NcTrace] = None
    tables: Dict[int, _Table] = dataclass_field(default_factory=dict)
    output: Optional[Fields] = None
    output_argv: Optional[List[Optional[str]]] = None
    drl: Optional[DrlFile] = None
    raw: Optional[bytes] = None
    rows: Optional[NcRows] = None
    sets: Tuple[str, ...] = ()


def _check_diameters(meta: dict) -> None:
    diameters = meta.get("diameters_mm")
    if diameters is not None and (not isinstance(diameters, list) or not all(isinstance(d, str) for d in diameters)):
        raise ValueError("run.json diameters_mm 须为按原行排列的十进制字符串数组")


def _manifest(path: Path) -> dict:
    meta = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(meta, dict):
        raise ValueError("run.json 须为对象")
    for name in _IDENTITY:
        value = meta.get(name)
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError(f"run.json {name} 须为非空可打印字符串")
    if meta.get("drlopti") is not None and type(meta["drlopti"]) is not bool:
        raise ValueError("run.json drlopti 须为布尔值或 null")
    _check_diameters(meta)
    return meta


def _calls(run: _Run) -> bool:
    """仅显式登记调用子目录时接受多次配刀，不按路径猜测或回退到根目录。"""
    report = run.report
    calls = run.meta.get("calls")
    if calls is None:
        calls = []
    if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
        raise ValueError("run.json calls 须为按调用顺序排列的数组")
    order = [call.get("hook") for call in calls]
    one_output = order.count("out_file") == 1
    numbered = any("evidence_dir" in call or "diameters_mm" in call for call in calls)
    for pos, call in enumerate(calls, 1):
        hook = call.get("hook")
        if hook not in ("set_table", "out_file"):
            raise ValueError(f"第 {pos} 次调用的 hook 无效")
        if hook == "out_file" and ("evidence_dir" in call or "diameters_mm" in call):
            raise ValueError("out_file 仅使用根目录，不接受 evidence_dir 或 diameters_mm")
        if hook == "set_table" and numbered:
            if "evidence_dir" not in call:
                report.issues.append(f"第 {pos} 次调用 set_table 缺少 evidence_dir")
            elif pos > 999 or call["evidence_dir"] != f"{pos:03d}":
                raise ValueError(f"第 {pos} 次调用 evidence_dir 须为与调用顺序相同的三位序号")
            _check_diameters(call)
        code, argv = call.get("exit_code"), call.get("argv")
        if code is not None and type(code) is not int:
            raise ValueError(f"{hook} exit_code 须为整数或 null")
        label = f"第 {pos} 次调用 {hook}"
        status = f"{label} 退出码 " + ("未知" if code is None else str(code))
        report.details.append(status)
        if code != 0:
            report.issues.append(status)
        if "program_exit_code" in call:
            inner = call["program_exit_code"]
            if inner is not None and type(inner) is not int:
                raise ValueError(f"{hook} program_exit_code 须为整数或 null")
            detail = f"{label} 内部程序退出码 " + ("未知" if inner is None else str(inner))
            report.details.append(detail)
            if inner != 0 or inner != code:
                report.issues.append(f"{detail}，须与外层 Hook 退出码分开核实")
        if argv is None:
            report.issues.append(f"{label} argv 未记录，无法确认参数个数")
            continue
        if not isinstance(argv, list) or any(v is not None and not isinstance(v, str) for v in argv):
            raise ValueError(f"{hook} argv 应为实录字符串数组，未知值用 null")
        report.details.append(f"{label} argc={len(argv)}")
        for index, item in enumerate(argv, 1):
            if item is None:
                report.issues.append(f"{label} ${index} 未记录")
        if not argv or argv[0] == "":
            report.issues.append(f"{label} 缺少非空输入脚本参数")
        if hook == "set_table" and (len(argv) != 2 or argv[1] == ""):
            report.issues.append(f"{label} 应传输入脚本和结果文件两个非空参数")
        if hook == "out_file" and one_output:
            run.output_argv = argv
    count = order.count("set_table")
    if not count or order != ["set_table"] * count + ["out_file"] or (count > 1 and not numbered):
        report.issues.append("调用记录缺失、重复或顺序不符，多次 set_table 须逐次登记，末次仅可有一次 out_file")
    return numbered


def _trace(run: _Run, path: Path) -> None:
    report = run.report
    traces = read_nc_trace(path)
    for trace in traces:
        report.details.append(format_nc_trace(trace))
        if error := trace.first_error:
            report.issues.append(f"NC 首个可见错误 {error}")
        if any(cmd.status is None or cmd.disconnected for cmd in trace.commands):
            report.issues.append("NC 指令的 COM 状态未全部确认")
        if any(cmd.notices for cmd in trace.commands):
            report.issues.append("NC 日志有提示或异常记录，需逐行核实")
    if len(traces) != 1:
        report.issues.append(f"trace.log 识别到 {len(traces)} 段 NC 记录，须有且仅有一段，不拼接或择取")
        return
    run.trace = trace = traces[0]
    report.issues.extend(check_nc_selection(path, job=run.meta["job"], step=run.meta["step"],
                                            layer=run.meta["layer"], ncset=run.meta["ncset"]))
    if trace.sequence == "other" or trace.missing_parameters:
        report.issues.append("NC 顺序、单位或参数不完整，请核对逐行记录")
    if trace.machine != run.meta["machine"]:
        report.issues.append("NC 机台与 run.json 不一致")
    if trace.source == "Genesis" and trace.gfx_version != run.meta["genesis_version"]:
        report.issues.append("GFX 版本未记录或与 run.json 不一致")
    if not trace.has_export_command or any(trace.commands[-1].params.get(k, "").lstrip("0") != "1"
                                          for k in ("stage", "split")):
        report.issues.append("NC 未确认 stage=1 split=1 的导出指令")


@contextmanager
def _evidence(report: Report, name: str):
    """一项取证失败时保留此前的退出码与首错，并继续核对其他独立资料。"""
    try:
        yield
    except (OSError, ValueError, InvalidOperation) as exc:
        report.issues.append(f"{name} 无法核对，{exc}")


def _hook(meta: dict, report: Report, path: Path) -> Fields:
    data = read_hook_input(path)
    for field, key in (("ncLAYER", "layer"), ("ncMACHINE", "machine"), ("ncSET", "ncset"),
                       ("ncJOB", "job"), ("ncSTEP", "step")):
        # 现场 out_file 注释中 JOB/STEP 在环境中，未承诺脚本包含 ncSET。
        if field not in data and (field in ("ncJOB", "ncSTEP") or
                                  (field == "ncSET" and path.name == "out_file.csh")):
            continue
        if data.get(field) != (meta[key],):
            report.issues.append(f"{path.name} {field} 缺失或与 run.json 不一致")
        if field == "ncSET" and len(data.get(field, ())) == 1 and re.fullmatch(r"[A-Za-z0-9_+.-]{1,64}", data[field][0]):
            report.details.append(f"{path.name} ncSET={data[field][0]}")
    return data


def _merge(report: Report, other: Report, prefix: str = "") -> None:
    report.details.extend(prefix + item for item in other.details)
    report.issues.extend(prefix + item for item in other.issues)


def _cross_check(run: _Run, table: _Table, report: Report) -> None:
    """只发现相互矛盾的资料，不能从相同的统计值推定刀号、孔位或调用归属。"""
    if not table.data:
        return
    if run.trace and "ncTHICKNESS" in table.data:
        values = table.data["ncTHICKNESS"]
        thickness = run.trace.commands[0].params.get("thickness")
        if len(values) != 1 or not re.fullmatch(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+", values[0]):
            report.issues.append("set_table 的 ncTHICKNESS 无法核实")
        elif thickness not in (None, "?") and Decimal(values[0]) != Decimal(thickness):
            report.issues.append("ncTHICKNESS 与设机 thickness 数值不同，需核实单位与调用归属")
    if not table.diameters or not run.drl or table.matched:
        # 已按原生分行报告核对时，文字对象数不能再与实际加工数相加。
        return
    # 只在 check_table 验证原行数、独立刀径和加工数后使用。圆槽可以共刀，同径也可分刀。
    expected = Counter()
    for mm, shape, count in zip(table.diameters, table.data["ncSHAPE"], table.data["ncCOUNT"]):
        if shape not in ("hole", "slot"):
            report.issues.append("存在未核实的 ncSHAPE，无法交叉核对圆孔和槽孔加工数")
            return
        um = int((mm * 1000).to_integral_value(rounding=ROUND_HALF_UP))
        expected[um, shape == "slot"] += int(count)
    actual = Counter((section.tool.diameter_um, op.end is not None)
                     for section in run.drl.sections for op in section.operations)
    report.details.append(f"逐刀径和圆槽分类核对 ncCOUNT 合计 {sum(expected.values())}，"
                          f"成品 {sum(actual.values())}，{'一致' if +expected == +actual else '有差异'}")
    for key in sorted(expected.keys() | actual.keys()):
        if expected[key] != actual[key]:
            um, slot = key
            report.issues.append(f"{um} μm {'槽孔' if slot else '圆孔'} 配刀 ncCOUNT 合计 {expected[key]}，"
                                 f"成品 {actual[key]}，需核对同次资料、引孔、补偿或加工方式")


def _read_table(run: _Run, pos: int, files: Dict[str, Path], meta: dict, *, numbered: bool) -> None:
    report = Report()
    run.tables[pos] = table = _Table()
    diameters = meta.get("diameters_mm")
    if not diameters:
        report.issues.append("缺少逐行独立刀径 diameters_mm")
    for name in _TABLE_FILES:
        if name not in files and (numbered or name != "set_table.log"):
            report.issues.append(f"缺少 {name}")
    if "set_table.log" in files:
        with _evidence(report, "set_table.log"):
            check_hook_log(report, "set_table", files["set_table.log"])
    if "set_table.csh" in files:
        with _evidence(report, "set_table.csh"):
            identity = dict(run.meta, ncset=run.sets[pos - 1]) if pos <= len(run.sets) else run.meta
            table.data = _hook(identity, report, files["set_table.csh"])
    result = None
    if "set_table.txt" in files:
        with _evidence(report, "set_table.txt"):
            table.result = files["set_table.txt"].read_bytes()
            result = decode_hook_text(table.result)
    if table.data is not None:
        with _evidence(report, "set_table"):
            # 输入单独验证，返回表损坏也应保留对成品的加工数核对。
            checked = check_table(table.data, None, diameters)
            if diameters:
                table.diameters = tuple(map(Decimal, diameters))
            if run.rows and result is not None and table.diameters:
                with _evidence(report, "TOOL 与 NC 逐行关联"):
                    diameters = run.rows.match(table.data, result, table.diameters, report)
                    table.matched = True
            _merge(report, checked if result is None else
                   check_table(table.data, result, diameters, nc_references=table.matched))
        _cross_check(run, table, report)
    _merge(run.report, report, f"配刀 {pos:03d} " if numbered else "")


def _read_tables(run: _Run, files: Dict[str, Path], numbered: bool) -> None:
    folder = files["run.json"].parent
    # 子目录名称只从数组位置生成。清单只作比对，绝不作为任意路径打开。
    present = {p.name for p in folder.iterdir() if re.fullmatch(r"[0-9]{3}", p.name)}
    if not numbered:
        _read_table(run, 1, files, run.meta, numbered=False)
    else:
        if "diameters_mm" in run.meta or any(name in files for name in _TABLE_FILES):
            run.report.issues.append("逐次配刀不得混用根目录 set_table 文件或顶层 diameters_mm")
        for pos, call in enumerate(run.meta["calls"], 1):
            if call["hook"] != "set_table" or "evidence_dir" not in call:
                continue
            name = f"{pos:03d}"
            present.discard(name)
            try:
                child = evidence_files(folder / name, _TABLE_FILES)
            except FileNotFoundError:
                child = {}
            _read_table(run, pos, child, call, numbered=True)
            if pos - 1 in run.tables:
                pair = Report()
                _compare_table(run.tables[pos - 1], run.tables[pos], None, pair)
                _merge(run.report, pair, f"配刀 {pos - 1:03d} 与 {pos:03d} ")
    for name in sorted(present):
        run.report.issues.append(f"未登记的配刀序号 {name}，请核对调用顺序及清单")


def _read_run(folder: Path, *, reports: bool = False, slot_reference: Optional[_Run] = None) -> _Run:
    files = evidence_files(folder, (*_INPUTS, *_TABLE_FILES, "out_file.log"))
    if "run.json" not in files:
        raise ValueError("试验目录缺少 run.json")
    report = Report()
    run = _Run(_manifest(files["run.json"]), report)
    numbered = _calls(run)
    argv = run.output_argv
    if "out_file.log" in files:
        with _evidence(report, "out_file.log"):
            check_hook_log(report, "out_file", files["out_file.log"])
    if "trace.log" in files:
        with _evidence(report, "trace.log"):
            _trace(run, files["trace.log"])
    if run.meta.get("drlopti") is not True:
        report.issues.append("drlopti 许可未确认有效")
    for name in _INPUTS:
        if name not in files:
            report.issues.append(f"缺少 {name}")
    if "output.DRL" in files:
        with _evidence(report, "output.DRL"):
            run.raw = files["output.DRL"].read_bytes()
            run.drl = parse_drl(run.raw, "output.DRL")
    cycle = None
    if reports:
        cycle = drl_nc_cycle.read_cycle(folder, run.meta, report)
        if cycle:
            run.sets = cycle.sets
        if run.drl:
            with _evidence(report, "TOOL 与 NC 报告"):
                source = evidence_files(folder / "reports", REPORT_FILES)
                if slot_reference is not None:
                    if (slot_reference.meta["run_id"] == run.meta["run_id"] or slot_reference.rows is None
                            or any(slot_reference.meta[k] != run.meta[k] for k in _SAME)):
                        raise ValueError("补偿前基准须为同版、同层工单的另一轮完整实录")
                run.rows = read_nc_rows(source, run.drl, run.trace, run.meta["layer"], report,
                                        slot_reference=slot_reference.rows if slot_reference else None)
    _read_tables(run, files, numbered)
    if "out_file.csh" in files:
        with _evidence(report, "out_file"):
            run.output = _hook(run.meta, report, files["out_file.csh"])
            optional_blocks = frozenset()
            if reports and run.drl:
                with _evidence(report, "NC 调用与分块"):
                    results = [table.result for table in run.tables.values()]
                    extra, optional_blocks = drl_nc_cycle.check_nc_cycle(
                        folder, run.meta, run.output, run.drl, results, cycle)
                    _merge(report, extra)
            _merge(report, check_output(run.output, run.drl, files.get("blocks"),
                                        argv[1] if argv and len(argv) > 1 else None,
                                        argc=len(argv) if argv is not None else None,
                                        optional_blocks=optional_blocks,
                                        nc_sizes=run.rows.sizes if run.rows else None))
    return run


def _compare_table(left: _Table, right: _Table, vary: Optional[str], report: Report) -> None:
    scope = "两轮" if vary else "同轮"
    # 同轮逐次核对行序，单值身份字段已与清单分别对照。
    excluded = {None: {"ncSET", "ncJOB", "ncSTEP", "ncLAYER", "ncMACHINE", "ncTHICKNESS"},
                "machine": {"ncMACHINE", "ncSIZE"}, "units": set()}[vary]
    if left.data and right.data:
        # 换机台可能改变中间单位，两侧各自按独立刀径检验 ncSIZE。行序仍须逐项对应。
        for key in sorted((left.data.keys() | right.data.keys()) - excluded):
            if left.data.get(key) != right.data.get(key):
                report.issues.append(f"{scope} set_table 输入 {key} 或原行顺序不一致")
    else:
        report.issues.append(f"无法核对{scope} set_table 输入")
    if left.diameters is None or right.diameters is None:
        report.issues.append(f"无法核对{scope}独立刀径 diameters_mm 的原行对应关系")
    elif left.diameters != right.diameters:
        report.issues.append(f"{scope}独立刀径 diameters_mm 或原行顺序不一致")
    if left.result is None or right.result is None:
        report.issues.append(f"无法核对{scope} set_table 结果字节")
    elif left.result != right.result:
        report.issues.append(f"{scope} set_table 结果字节不同，需核对列值、行序与换行")
    if not report.issues:
        qualifier = {None: "行数据", "machine": "（除 ncMACHINE 和 ncSIZE）", "units": ""}[vary]
        report.details.append(f"{scope} set_table 输入{qualifier}、逐行独立刀径、结果字节一致")


def _compare_calls(left: _Run, right: _Run, report: Report) -> None:
    a, b = left.meta.get("calls") or [], right.meta.get("calls") or []
    order = ["set_table"] * len(left.tables) + ["out_file"]
    if any([call["hook"] for call in calls] != order for calls in (a, b)):
        report.issues.append("两轮调用数或顺序与已登记的配刀及输出记录不一致")
        return
    for pos, (before, after) in enumerate(zip(a, b), 1):
        label = f"两轮第 {pos} 次调用 {before['hook']}"
        for key in ("exit_code", "program_exit_code"):
            if key == "program_exit_code" and (key not in before or key not in after):
                continue  # 部分机台没有独立的内部程序。
            if before.get(key) is None or after.get(key) is None or before[key] != after[key]:
                report.issues.append(f"{label} {key} 未确认或不同")
        argv, other = before.get("argv"), after.get("argv")
        if not argv or not other or None in argv or None in other:
            report.issues.append(f"无法核对{label} 实参")
        elif len(argv) != len(other):
            report.issues.append(f"{label} 实参个数不同")
        elif len(argv) >= 2 and bool(argv[1]) != bool(other[1]):
            report.issues.append(f"{label} 的 $2 空值状态不同")


def _compare(left: _Run, right: _Run, vary: str, report: Report) -> None:
    if left.meta["run_id"] == right.meta["run_id"]:
        report.issues.append("两轮 run_id 相同，无法区分试验")
    for field in _SAME + (("machine", "machine_source") if vary == "units" else ()):
        if left.meta[field] != right.meta[field]:
            report.issues.append(f"两轮 {field} 不一致")
    if left.trace and right.trace:
        report.issues.extend(compare_nc_conditions(left.trace, right.trace, vary=vary))
    else:
        report.issues.append("无法核对两轮 NC 条件")
    _compare_calls(left, right, report)
    if left.tables.keys() != right.tables.keys() or not left.tables:
        report.issues.append("两轮 set_table 调用次数或登记的配刀序号不一致，无法逐次完整对照")
    for pos in sorted(left.tables.keys() & right.tables.keys()):
        pair = Report()
        _compare_table(left.tables[pos], right.tables[pos], vary, pair)
        _merge(report, pair, f"配刀 {pos:03d} ")
    if left.output and right.output:
        # 仅对照记录值。临时路径每轮不同，分块字节已分别对照各自成品。
        for key in ("ncTOOL_NUM", "ncTOOL_SIZE", "ncTOOL_SIZE2", "ncTOOL_HITS", "ncTOOL_MAX_HITS",
                    "ncTOOL_SPEED", "ncTOOL_FEED", "ncTOOL_NIBBLE", "ncTOOL_SLOT", "ncFULL_STEP"):
            if left.output.get(key) != right.output.get(key):
                report.issues.append(f"两轮 out_file 的 {key} 原始记录不一致")
        for key in ("ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH",
                    "ncFULL_SR_START", "ncFULL_SR_END"):
            a, b = left.output.get(key), right.output.get(key)
            if (a is None) != (b is None) or tuple(map(bool, a or ())) != tuple(map(bool, b or ())):
                report.issues.append(f"两轮 {key} 路径的有无或空值分布不同")
    else:
        report.issues.append("无法核对两轮 out_file 输入")
    if not left.drl or not right.drl:
        report.issues.append("成品缺失或解析失败，无法对照两轮 DRL")
        return
    comparison = compare_drl(left.drl, right.drl)
    report.details.append(f"成品几何{'一致' if comparison.geometry_equal else '有差异'}，"
                          f"差异 {len(comparison.differences)} 项，告警 {len(comparison.warnings)} 项")
    if comparison.differences:
        first = comparison.differences[0]
        report.issues.append(f"成品首项差异 {first.code}，{first.message}")
    if comparison.warnings:
        report.issues.append("成品存在重复加工告警")
    if left.raw != right.raw:
        report.issues.append("两份成品原始字节不同")
    else:
        report.details.append("两份成品原始字节一致")


def check_runs(reference: Path, candidate: Optional[Path] = None, *, vary: Optional[str] = None,
               reports: bool = False, slot_reference: Optional[Path] = None) -> Report:
    """一轮或两轮对照。slot_reference 须为可信的同版工单补偿前原大导出实录目录。"""
    if (candidate is None and vary is not None) or (candidate is not None and vary not in ("units", "machine")):
        raise ValueError("仅两轮对照时须指定 vary 为 units 或 machine")
    report = Report(["目录和记录只能用于交叉核对，不能证明资料来自同次调用、同版工单或无 LT 环境。"])
    baseline = None
    if slot_reference is not None:
        if not reports:
            raise ValueError("补偿前基准须配合完整报告核对")
        baseline = _read_run(slot_reference, reports=True)
        _merge(report, baseline.report, "补偿前 ")
        if baseline.report.issues:
            report.issues.append("补偿前实录未通过核对，不能作为槽孔 +2 μm 的基准")
            baseline = None
    left = _read_run(reference, reports=reports, slot_reference=baseline)
    _merge(report, left.report, "基准 " if candidate is not None else "")
    if candidate is not None:
        right = _read_run(candidate, reports=reports, slot_reference=baseline)
        _merge(report, right.report, "对照 ")
        pair = Report()
        _compare(left, right, vary, pair)
        _merge(report, pair)
        if pair.issues:
            report.details.append(f"两轮对照有 {len(pair.issues)} 项差异或证据不足，单轮告警另列")
        else:
            report.details.append("两轮按指定变量核对的项目未见差异，单轮证据缺口与告警仍须单独核实")
    return report
