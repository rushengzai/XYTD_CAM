"""只读回查 DRL，可与另一份 DRL 或指定的工单钻层对照。"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Sequence, Tuple

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xytd_cam.modules.drl.compare import DrlIssue, compare_drl, duplicate_warnings
from xytd_cam.modules.drl.basics import DrlFile, read_drl
from xytd_cam.modules.drl.selection import compare_source


def _summary(label: str, drl: DrlFile) -> None:
    total = sum(len(section.operations) for section in drl.sections)
    print(f"{label} {drl.source}  单位 {drl.unit}  声明 {len(drl.tools)} 把刀，"
          f"{len(drl.sections)} 个刀段，{total} 条加工记录")
    endings = Counter(line.ending for line in drl.lines)
    print("  CRLF {}，LF {}，末行无换行 {}".format(endings["\r\n"], endings["\n"], endings[""]))
    for index, section in enumerate(drl.sections, 1):
        tool = section.tool
        mm, um = divmod(tool.diameter_um, 1000)
        slots = sum(op.end is not None for op in section.operations)
        holes = len(section.operations) - slots
        print(f"  第 {index} 段，第 {section.line} 行  {tool.number}  直径 {mm}.{um:03d} mm"
              f"  圆孔 {holes}，槽孔 {slots}，合计 {holes + slots}")


def _report(label: str, issues: Sequence[DrlIssue], limit: int, roles: Tuple[str, str] = ("基准", "待查")) -> None:
    print(f"{label}共 {len(issues)} 项")
    if issues:
        counts = Counter(issue.code for issue in issues)
        print("  " + "，".join(f"{code} {count}" for code, count in counts.items()))
    for issue in issues[:limit]:
        locations = []
        for role, loc in zip(roles, (issue.expected, issue.actual)):
            if loc is not None:
                locations.append(f"{role} {loc.source} 第 {loc.line} 行 {loc.tool}")
        print(f"  [{issue.code}] {' / '.join(locations)}  {issue.message}")
    if len(issues) > limit:
        print(f"  另有 {len(issues) - limit} 项未显示")


def _scale(value: str) -> Decimal:
    try:
        scale = Decimal(value)
    except DecimalException:
        raise argparse.ArgumentTypeError("请输入十进制涨缩系数")
    if not scale.is_finite() or scale <= 0:
        raise argparse.ArgumentTypeError("涨缩系数必须是有限正数")
    return scale


def _check_source(drl: DrlFile, args: argparse.Namespace) -> int:
    x_scale, y_scale = args.x_scale or Decimal(1), args.y_scale or Decimal(1)
    result = compare_source(drl, args.source, step=args.step, layer=args.layer,
                            x_scale=x_scale, y_scale=y_scale, font=args.font,
                            mirror_x_before_nc=args.mirror_x_before_nc)
    _summary("成品", drl)
    print(f"源工单 {result.job}  {args.source}  Step {args.step}  钻层 {args.layer}"
          f"  X 系数 {x_scale}  Y 系数 {y_scale}")
    if args.mirror_x_before_nc:
        print("已模拟展平后、NC 前按原点将 X 取反，仅核对原大。")
    print(f"源图元展开 {result.source_count} 条，精确匹配 {result.matched} 条，文字孔 {result.text_count} 个")
    print(f"源尾孔 {result.tails} 个，命中刀段末孔 {result.matched_tails} 个")
    if any(issue.code == "source_tool" for issue in result.warnings):
        print("有图元无法确认刀具，相关记录仅按符号核对几何，刀径及刀号仍待确认。")
    print("几何与重复次数", "一致" if result.geometry_equal else "不一致")
    print("图元展开顺序与成品加工顺序", "一致" if result.source_order_equal else "不一致")
    print("无法从展开图元确认成品对应的工单版本或路径优化后的实际刀序。仅顺序不同不计为异常。")
    roles = ("源图元", "成品")
    _report("差异", result.differences, args.limit, roles)
    _report("告警", result.warnings, args.limit, roles)
    return int(bool(result.differences or result.warnings))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="离线检查 DRL 格式、刀段和重复记录。可与另一份 DRL 或源工单对照。仅用于诊断。",
        epilog="退出码 0 无差异和告警，1 有差异或告警，2 参数、读取或解析失败。",
        allow_abbrev=False,
    )
    parser.add_argument("expected", type=Path, metavar="DRL", help="基准 DRL，源工单对照时为成品 DRL")
    other = parser.add_mutually_exclusive_group()
    other.add_argument("actual", type=Path, nargs="?", metavar="OTHER_DRL", help="待查 DRL")
    other.add_argument("--source", type=Path, help="单个工单根目录或 .tgz 归档，与 OTHER_DRL 互斥")
    group = parser.add_argument_group("源工单对照选项，仅用于 --source")
    group.add_argument("--step", help="导出 Step，必填")
    group.add_argument("--layer", help="原始钻层名，必填")
    group.add_argument("--font", type=Path, help="工单使用的 canned_57 字体文件路径")
    group.add_argument("--x-scale", type=_scale, help="X 涨缩系数，默认 1")
    group.add_argument("--y-scale", type=_scale, help="Y 涨缩系数，默认 1")
    group.add_argument("--mirror-x-before-nc", action="store_true", help="展平后、NC 前按原点将 X 取反，仅限原大")
    parser.add_argument("--limit", type=int, default=20, help="差异和告警各显示的最大条数，默认 20")
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error("--limit 必须为非负整数")
    source_options = (args.step, args.layer, args.font, args.x_scale, args.y_scale)
    if args.source is not None:
        if not (args.step and args.step.strip() and args.layer and args.layer.strip()):
            parser.error("--source 必须同时指定 --step 和 --layer")
        if args.mirror_x_before_nc and any(scale not in (None, 1) for scale in (args.x_scale, args.y_scale)):
            parser.error("--mirror-x-before-nc 仅限原大，X 和 Y 系数都必须为 1")
    elif args.mirror_x_before_nc or any(arg is not None for arg in source_options):
        parser.error("--step、--layer、--font、--x-scale、--y-scale、--mirror-x-before-nc 只能与 --source 同用")

    print("仅供离线诊断，不能作为生产放行依据。")
    try:
        expected = read_drl(args.expected)
        if args.source is not None:
            return _check_source(expected, args)
        actual = read_drl(args.actual) if args.actual is not None else None
    except (OSError, ValueError, DecimalException) as exc:
        print(f"DRL 诊断失败，未得出结论。{exc}", file=sys.stderr)
        return 2

    _summary("基准", expected)
    if actual is None:
        warnings = duplicate_warnings(expected)
        _report("告警", warnings, args.limit)
        return int(bool(warnings))

    _summary("待查", actual)
    result = compare_drl(expected, actual)
    print("几何与重复次数（按刀径，槽孔不计方向）", "一致" if result.geometry_equal else "不一致")
    print("刀表与有序加工记录", "一致" if result.identical else "不一致")
    _report("差异", result.differences, args.limit)
    _report("告警", result.warnings, args.limit)
    return int(not result.identical or bool(result.warnings))


if __name__ == "__main__":
    # 重定向到旧版 Windows 代码页时，避免因个别路径字符无法编码而丢失整份报告。
    sys.stdout.reconfigure(errors="backslashreplace")
    raise SystemExit(main())
