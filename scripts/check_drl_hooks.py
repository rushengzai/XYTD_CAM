"""离线只读核对机台定义、NC 日志及已留存的 Hook 实录。不启动 Genesis、C Shell 或 LT。"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "src"), str(root)]

from scripts.drl_hook_check import Report, check_hook_log, check_output, check_table
from scripts.drl_hook_input import decode_hook_text, read_hook_input
from scripts.drl_machine_check import compare_machines
from scripts.drl_nc_trace import format_nc_trace, read_nc_trace
from scripts.drl_run_check import check_runs
from scripts.drl_table_replay import replay_table
from xytd_cam.modules.drl.basics import read_drl


def _trace(files, summary: bool) -> Report:
    report = Report()
    counts = Counter()
    for number, path in enumerate(files, 1):
        traces = read_nc_trace(path)
        if not traces:
            counts["empty"] += 1
            if not summary:
                report.details.append(f"日志 {number}  未识别到 NC 指令")
        for trace in traces:
            if not summary:
                report.details.append(f"日志 {number}  {format_nc_trace(trace)}")
            counts[trace.sequence if trace.has_export_command else "missing"] += 1
            if trace.first_error:
                counts["errors"] += 1
            if trace.missing_parameters:
                counts["missing_parameters"] += 1
            if any(cmd.status is None or cmd.disconnected for cmd in trace.commands):
                counts["unknown"] += 1
            if trace.source == "Genesis" and any(cmd.notices for cmd in trace.commands):
                counts["notices"] += 1
    exported = counts["single"] + counts["triple"] + counts["other"]
    if not exported and not counts["missing"]:
        raise ValueError("未识别到 NC 指令，无法核对调用顺序")
    report.details.append(f"{len(files)} 份日志，见导出指令 {exported} 段，其中一次 mm {counts['single']} 段，"
                          f"三次 mm {counts['triple']} 段，其他或不完整 {counts['other']} 段")
    if counts["empty"]:
        report.issues.append(f"{counts['empty']} 份日志未识别到 NC 指令")
    for key, message in (("missing", "未见导出指令"), ("other", "调用次序或单位需核对"),
                         ("missing_parameters", "有 NC 参数未确认"),
                         ("errors", "有错误或通信失败"), ("unknown", "的 COM 状态未全部确认"),
                         ("notices", "有 Genesis 提示或状态记录")):
        if counts[key]:
            report.issues.append(f"{counts[key]} 段{message}")
    return report


def _run(args: argparse.Namespace) -> Report:
    if args.action == "machine":
        issues = compare_machines(args.reference, args.candidate)
        return Report([f"机台静态对照有 {len(issues)} 项差异或待核对项，未验证生效配置及许可"], list(issues))
    if args.action == "trace":
        return _trace(args.logs, args.summary)
    if args.action == "run":
        return check_runs(args.reference, args.candidate, vary=args.vary, reports=args.reports,
                          slot_reference=args.slot_reference)
    data = read_hook_input(args.input)
    if args.action == "set_table":
        raw = args.result.read_bytes() if args.result else None
        report = check_table(data, decode_hook_text(raw) if raw is not None else None, args.diameters_mm)
        if args.replay:
            if raw is None or not args.diameters_mm:
                raise ValueError("--replay 须同时提供 --result 和 --diameters-mm")
            try:
                replay = replay_table(data, args.diameters_mm)
            except ValueError as exc:
                report.issues.append(f"无法按受控配刀样例复算，{exc}")
            else:
                if raw == replay:
                    report.details.append(f"受控配刀复算与结果逐字节一致，共 {len(raw)} 字节")
                else:
                    report.issues.append("受控配刀复算与结果字节不同，需核对列值、空格和换行")
    else:
        drl = read_drl(args.drl) if args.drl else None
        report = check_output(data, drl, args.blocks, args.arg2, argc=args.argc)
    if args.exit_code is not None:
        message = f"{args.action} 实录退出码 {args.exit_code}"
        report.details.append(message)
        if args.exit_code:
            report.issues.append(message)
    if args.hook_log:
        check_hook_log(report, args.action, args.hook_log)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog="退出码 0 本次对照未发现待核对项，1 有差异或证据不足，2 参数、读取或格式错误。",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    machine = actions.add_parser("machine", help="对比两份机台定义的静态设置", allow_abbrev=False)
    machine.add_argument("reference", type=Path, help="基准机台定义")
    machine.add_argument("candidate", type=Path, help="对照机台定义")
    trace = actions.add_parser("trace", help="核查日志内的 NC 指令、单位、首错及已知状态", allow_abbrev=False)
    trace.add_argument("logs", nargs="+", type=Path, help="Genesis 或 XYTD 日志，不跨文件拼接")
    trace.add_argument("--summary", action="store_true", help="只显示汇总")
    table = actions.add_parser("set_table", help="逐行核查配刀输入、输出和刀径单位", allow_abbrev=False)
    table.add_argument("input", type=Path, help="含 ncSIZE 的输入脚本副本")
    table.add_argument("--result", type=Path, help="同次调用的配刀结果文件")
    table.add_argument("--diameters-mm", nargs="+", metavar="MM", help="按输入行顺序提供独立的实际刀径，单位 mm")
    table.add_argument("--replay", action="store_true", help="仅在内存按受控整数微米样例复算并核对结果字节")
    output = actions.add_parser("out_file", help="核查输出刀表、分块与成品", description=__doc__, allow_abbrev=False)
    output.add_argument("input", type=Path, help="含 ncTOOL_NUM 的输入脚本副本")
    output.add_argument("--drl", type=Path, help="同次导出的成品 DRL")
    output.add_argument("--blocks", type=Path, help="只放本次分块副本的独立目录，保留原文件名")
    output.add_argument("--argc", type=int, help="实录参数个数，确认只传第一参数时填 1，未知时省略")
    output.add_argument("--arg2", help="实录的第二参数，空字符串写 --arg2=，未记录时省略，只比较字符串，不打开路径")
    for action in (table, output):
        action.add_argument("--hook-log", type=Path, help="本次 Hook 的控制台记录，独立检查已知错误标记")
        action.add_argument("--exit-code", type=int, help="该调用的实录退出码，未知时省略，不替代 COM 状态")
    run = actions.add_parser(
        "run", help="离线核对单轮试验实录或对照两轮试验", allow_abbrev=False,
        description="只用已留存的试验实录离线核对，不启动程序，不执行脚本。每个目录各含一轮记录。",
        epilog="单轮用 run reference，两轮示例为 run reference candidate --vary units。"
               "单项证据缺失或解析失败时保留其他结果并返回 1，参数、目录或清单无效时返回 2。",
    )
    run.add_argument("reference", type=Path, metavar="REFERENCE", help="含 run.json 的基准试验目录")
    run.add_argument("candidate", type=Path, metavar="CANDIDATE", nargs="?", help="另一轮对照试验目录")
    run.add_argument("--vary", choices=("units", "machine"),
                     help="仅两轮对照时必填，units 只改变设 mm 次数，machine 只改变机台")
    run.add_argument("--reports", action="store_true",
                     help="同时核对本轮 reports 目录的 TOOL、NC 报告、调用时序及临时文件事件，缺证据返回非零")
    run.add_argument("--slot-reference", type=Path, metavar="BEFORE",
                     help="配合 --reports，用同版同层补偿前的原大完整实录核对含 381 µm 圆孔的双槽组")
    args = parser.parse_args(argv)
    try:
        report = _run(args)
    except (ValueError, OSError) as exc:
        print(f"无法核对，{exc}", file=sys.stderr)
        return 2
    for line in report.details:
        print(line)
    for issue in report.issues:
        print(f"待核对  {issue}")
    print("仅供离线诊断，单位候选及指令记录不能证明实际 Hook 协议、导出成功或工艺合格。")
    return int(bool(report.issues))


if __name__ == "__main__":
    sys.exit(main())
