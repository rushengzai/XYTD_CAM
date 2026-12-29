"""只读复算隔离试验的 pnl/f01 图元、有向槽和尾孔，不执行命令或沿日志路径读文件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP
from itertools import product
from pathlib import Path
from typing import Optional, Tuple

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from scripts.check_drl import _report
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_lab_nc import Trial, _check_rotation
from scripts.drl_nc_trace import read_nc_trace
from xytd_cam.modules.drl.delivery import DrillArchive, _check_path
from xytd_cam.modules.drl.compare import DrlIssue
from xytd_cam.modules.drl.selection import parse_layer
from xytd_cam.modules.drl.compare import _panel_features, _panel_holes, _parse_header, _round
from xytd_cam.modules.drl.basics import read_drl
from xytd_cam.modules.drl.selection import SourceComparison, _location, compare_holes


@dataclass(frozen=True)
class Geometry:
    trial: Trial
    strict: SourceComparison
    grid: Optional[SourceComparison]
    slots: int
    negative_x: int
    negative_y: int
    step_mirror: bool
    step_angle: int
    grid_models: Tuple[Tuple[str, SourceComparison], ...] = ()
    reversed_mismatches: Tuple[DrlIssue, ...] = ()


def _revision(source: Path) -> str:
    """按本批试验的 fw/jobs 相对路径和文件摘要核实整个工单副本版本。"""
    evidence_files(source, ())
    stack, files = [source], []
    while stack:
        for child in stack.pop().iterdir():
            directory = stat.S_ISDIR(child.lstat().st_mode)
            _check_path(child, directory)
            (stack if directory else files).append(child)
    digest = hashlib.sha256()
    for path in sorted(files):
        name = "fw/jobs/" + path.relative_to(source.parent).as_posix()
        content = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                content.update(chunk)
        digest.update(name.encode("utf-8") + b"\0" + content.digest())
    return digest.hexdigest()


def _trial(files: dict, source: Path, plus_two: bool) -> Trial:
    def data(name):
        doc = json.loads(files[name].read_text("utf-8-sig"), object_pairs_hook=unique_fields)
        if not isinstance(doc, dict):
            raise ValueError(f"{name} 须为对象")
        return doc

    run, log = data("run.json"), data("export.json")
    if (run.get("job") != source.name or run.get("step") != "pnl"
            or run.get("layer") != "f01_" or run.get("ncset") != "f01_"
            or run.get("machine") not in ("lt_excellon", "xytd_excellon_proto")
            or run.get("genesis_version") != "V3.5(187654) (30Aug17)"
            or log.get("version") != run["genesis_version"]):
        raise ValueError("工单、导出层、机台或版本不属于已验证的试验范围")
    rows = log.get("commands")
    if (log.get("ok") is not True or log.get("finished") is not True or log.get("errors") != []
            or log.get("error") != "" or log.get("warnings") != []
            or not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("status") == "0"
                                                    and isinstance(r.get("command"), str) for r in rows)):
        raise ValueError("export.json 命令或回码不完整，或导出有告警、错误或未正常结束")
    traces = read_nc_trace(files["trace.log"])
    if len(traces) != 1:
        raise ValueError(f"须有且只有一段 NC 日志，实际 {len(traces)} 段")
    trace = traces[0]
    if (trace.sequence != "single" or trace.missing_parameters or trace.machine != run["machine"]
            or any(c.status != "0" or c.error or c.notices for c in trace.commands)):
        raise ValueError("须有一段完整、成功且只设一次 mm 的 NC 日志")
    reg = next(c.params for c in trace.commands if c.name == "ncd_register")
    trial = Trial(source.name, reg["xscale"], reg["yscale"], mirror=reg["mirror"], angle=reg["angle"])
    commands = [row["command"] for row in rows]
    nc = [row for row in rows if row["command"].startswith("COM nc")]
    # 使用试验脚本的精确注册格式，拒绝未知字段、非零原点和偏移。日志中的目录不用于取证。
    suffix = f",layer=f01_,step=pnl,job={trial.job}"
    expected = [
        "COM ncset_cur,ncset=" + suffix, "COM ncset_cur,ncset=f01_" + suffix, "COM ncd_get_current",
        "COM ncd_set_machine,thickness=0,machine=" + run["machine"], "COM ncset_units,units=mm",
        "COM ncd_auto_all,create_drill=no", "COM " + trial.register, "COM ncd_cre_drill",
    ]
    context = [f"COM open_job,job={trial.job}", f"COM open_entity,name=pnl,type=step,iconic=no,job={trial.job}",
               "COM flatten_layer,target_layer=f01_,source_layer=f01"]
    context_names = ("COM open_job", "COM open_entity", "COM flatten_layer")
    if (len(nc) != 11 or [r["command"] for r in nc[:8]] != expected
            or nc[2].get("answer") != f"{trial.job} pnl f01_ f01_"
            or not nc[8]["command"].startswith("COM ncd_ncf_export,stage=1,name=output.DRL,dir=")
            or trace.commands[-1].params != {"stage": "1", "split": "1"}
            or not nc[9]["command"].startswith("COM ncd_tool_sum_report,")
            or not nc[10]["command"].startswith("COM ncd_tools_table,")
            or [c for c in commands if c.startswith(context_names)] != context
            or commands.index(context[-1]) >= commands.index(expected[0])
            or rows[commands.index(expected[0]):commands.index(nc[8]["command"]) + 1] != nc[:9]
            or files["trace.log"].read_text("ascii").splitlines() != [
                r["command"] + " status=0" for r in nc[:9]]):
        raise ValueError("未核实同轮展平、选层、注册与导出指令")
    updates = [c for c in commands if c.startswith("COM update_dependent_step")]
    if plus_two or updates:
        sync = f"COM update_dependent_step,job={trial.job},step=edit_rot45"
        if (updates != [sync]
                or not commands.index(context[0]) < commands.index(sync) < commands.index(context[1])
                or rows[commands.index(sync)].get("answer") != "0"):
            raise ValueError("未确认在展开前同步 edit_rot45")
        trial = replace(trial, dependent="edit_rot45")
    if run.get("revision") != _revision(source):
        raise ValueError("源工单副本与 run.json 的 revision 摘要不同")
    return trial


def _layout(archive: DrillArchive, trial: Trial, plus_two: bool):
    """仅在已核实的斜槽阵列上启用试验变换，不根据 DRL 范围反推轮廓。"""
    def repeat(name):
        repeats = _parse_header(archive.read_step(name, "f01")[0], allow_mirror=name == "pnl")
        if len(repeats) != 1:
            raise ValueError(f"{name} 必须只有一个子 Step 阵列")
        return repeats[0]

    top = repeat("pnl")
    registration = trial.mirror == "yes" or trial.angle != "0"
    child = top.mirror or top.angle != 0
    if plus_two and (registration or child):
        raise ValueError("槽孔 +2 未核实与注册或子 Step 变换叠加")
    if not (registration or child or plus_two):
        return top
    scaled = (trial.x, trial.y) != ("1.0000", "1.0000")
    scaled_child = child and (trial.x, trial.y) == ("1.00001", "1.0003")
    if ((registration and child) or (scaled and not scaled_child)
            or (top.step, top.nx, top.ny) != ("set", 1, 2) or top.angle not in (0, 90)):
        raise ValueError("未验证的子 Step、涨缩或注册变换组合")
    if scaled_child:
        if trial.dependent != "edit_rot45":
            raise ValueError("子 Step 变换和涨缩组合须先同步 edit_rot45")
        _check_rotation(archive.path / "steps", trial.dependent)
    inner = repeat("set")
    if ((inner.step, inner.nx, inner.ny, inner.angle) != ("edit_rot45", 14, 3, 90)
            or _parse_header(archive.read_step(inner.step, "f01")[0])):
        raise ValueError("变换试验的子阵列与实测层级不符")
    profile = archive._read("steps/pnl/profile")
    rows = [line.strip() for line in profile.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    # 仅这一种从零点起的 250 × 300 mm 矩形。不能将带孔、圆弧或近似相等的轮廓当作本例。
    if rows != ["S P 0", "OB 0 0 I", "OS 0 11.811023622047", "OS 9.842519685039 11.811023622047",
                "OS 9.842519685039 0", "OS 0 0", "OE", "SE"]:
        raise ValueError("仅核实过零原点 250 × 300 mm 的矩形 Profile")
    return top


_UNITS = 25400 * 400  # 每英寸的 0.0025 µm 网格数


def _units(inch: Decimal, per_inch: int = _UNITS) -> Decimal:
    return (inch * per_inch).to_integral_value(rounding=ROUND_HALF_UP)


def _grid(inch: Decimal, scale: Decimal, *, per_um: int = 400, rounding: str = ROUND_DOWN,
          divide: bool = False) -> int:
    """供解释涨缩边界的假设，严禁据此消除严格复算中的 1 µm 差异。"""
    per_inch = 25400 * per_um
    scaled = int((_units(inch, per_inch) * scale).to_integral_value(rounding=rounding))
    # 直接相除与乘预先算出的倒数在半微米边界可能相差一个末位。
    mm = (scaled / per_inch if divide else scaled * (1.0 / per_inch)) * 25.4
    return _round(Decimal(format(mm, ".17g")) * 1000)


def _slot_target(archive: DrillArchive, records):
    """从 edit 预测单次加量。按旋转后的有向端点关联，不沿用旧从属层的刀径或行号。"""
    _check_rotation(archive.path / "steps", "edit_rot45")
    root2 = Decimal(2).sqrt()

    def key(feature, rotate=False):
        def point(p):
            x, y = map(_units, p)
            if rotate:
                x, y = (v.to_integral_value(rounding=ROUND_HALF_UP)
                        for v in ((x + y) / root2, (y - x) / root2))
            return x, y

        if feature.issue or feature.last or feature.text or not feature.symbol.startswith("r"):
            raise ValueError(f"第 {feature.line} 行含未核实的刀径、尾孔或图元")
        return point(feature.start), point(feature.end) if feature.end else None

    header, tools, features = archive.read_step("edit", "f01")
    if _parse_header(header):
        raise ValueError("仅支持无子层的 edit")
    edit = parse_layer(tools, features)
    projected = {}
    for f in edit.features:
        position = key(f, True)
        tool = edit.tools[f.tool_number]
        # 本批原始刀表以 mil 序列化。仅接受能精确往返至该记录精度的整数微米刀径。
        um = _round(tool.drill_size * Decimal("25.4"))
        if (tool.fields.get("TYPE") != "PLATED" or tool.fields.get("TYPE2") != "STANDARD"
                or tool.finish_size != tool.drill_size or um <= 0
                or (um / Decimal("25.4")).quantize(Decimal("1e-14")) != tool.drill_size):
            raise ValueError(f"edit 刀号 {f.tool_number} 不是未补偿的整数微米标准镀孔刀")
        start, end = position
        if start == end or position in projected or (end, start) in projected:
            raise ValueError("edit 旋转投影存在重叠，刀号不能唯一关联")
        projected[position] = f

    rotated = parse_layer(*archive.read_step("edit_rot45", "f01")[1:])
    positions = {key(f) for f in rotated.features}
    if (not any(f.end for f in edit.features) or len(positions) != len(rotated.features)
            or positions != projected.keys()):
        raise ValueError("edit 与 edit_rot45 缺槽、重叠或有向端点不对应")
    for record in records:
        if record.step == "edit_rot45":
            f = projected[key(record.feature)]
            size = f.diameter + Decimal(2) / Decimal("25.4") if f.end else f.diameter
            yield replace(record, step="edit", feature=f, diameter=size)
        else:
            yield record


def _reversed_mismatches(drl, holes, result: SourceComparison):
    """错径和微米差异按无向端点分组。单列只可能反向命中的失配槽，保留严格差异。"""
    issues = {d.actual.line: d for d in result.differences if d.code in ("diameter", "rounding_delta")}
    cuts = [op for section in drl.sections for op in section.operations if op.end and op.line in issues]
    if not cuts:
        return
    slots = {(_location("f01", h), h.start, h.end) for h in holes if h.end}
    for op in cuts:
        issue = issues[op.line]
        offsets = (-1, 0, 1) if issue.code == "rounding_delta" else (0,)

        def matches(a, b):
            return any((issue.expected, (a[0] + x, a[1] + y), (b[0] + u, b[1] + v)) in slots
                       for x, y, u, v in product(offsets, repeat=4))

        # 每个源行可有多个阵列实例。正反向都有候选的短槽不据此判反。
        if not matches(op.start, op.end) and matches(op.end, op.start):
            yield DrlIssue("slot_reversed_mismatch",
                           f"{issue.code} 的源端点仅反向可对应成品 G85 {op.start} → {op.end}，单位 µm",
                           issue.expected, issue.actual)


def check_geometry(folder: Path, source: Path, font: Optional[Path] = None, *,
                   expect_slot_plus_two: bool = False, compare_grid_models: bool = False) -> Geometry:
    names = ("run.json", "export.json", "trace.log", "output.DRL")
    files = evidence_files(folder, names)
    if len(files) != len(names):
        raise ValueError("实录缺少 " + "、".join(n for n in names if n not in files))
    trial = _trial(files, source, expect_slot_plus_two)
    drl = read_drl(files["output.DRL"])
    sx, sy = Decimal(trial.x), Decimal(trial.y)
    with DrillArchive(source) as archive:
        top = _layout(archive, trial, expect_slot_plus_two)
        records = _panel_features(archive, "pnl", "f01", font, mirrored_repeat=top if top.mirror else None)
        if expect_slot_plus_two:
            records = list(_slot_target(archive, records))

    def registered(point):
        x, y = point[0] * 25400 * sx, point[1] * 25400 * sy
        if trial.angle == "90":
            x, y = y, 250000 - x
        if trial.mirror == "yes":
            x = (300000 if trial.angle == "90" else 250000) - x
        return _round(x), _round(y)

    holes = _panel_holes(records, registered)
    strict = compare_holes(drl, trial.job, "f01", holes)
    reversed_mismatches = tuple(_reversed_mismatches(drl, holes, strict))
    grid = None
    models = ()
    if sx != 1 or sy != 1:
        def on_grid(**options):
            projected = _panel_holes(records, lambda p: (_grid(p[0], sx, **options), _grid(p[1], sy, **options)))
            return compare_holes(drl, trial.job, "f01", projected)

        grid = on_grid()
        if compare_grid_models:
            # 每次仅改变一个假设。所有对照独立复算整层，含严格结果中已匹配的孔和槽。
            models = (
                ("0.005 µm 向零截断", on_grid(per_um=200)),
                ("0.00125 µm 向零截断", on_grid(per_um=800)),
                ("0.0025 µm 向下取整", on_grid(rounding=ROUND_FLOOR)),
                ("0.0025 µm 四舍五入", on_grid(rounding=ROUND_HALF_UP)),
                ("0.0025 µm 向零截断后直接相除", on_grid(divide=True)),
            )
    slots = negative_x = negative_y = 0
    for section in drl.sections:
        for op in section.operations:
            slots += int(op.end is not None)
            for point in (op.start, op.end):
                if point is not None:
                    negative_x += int(point[0] < 0)
                    negative_y += int(point[1] < 0)
    return Geometry(trial, strict, grid, slots, negative_x, negative_y, top.mirror, top.angle,
                    models, reversed_mismatches)


def _summary(label: str, result: SourceComparison) -> None:
    reversed_count = sum(w.code == "slot_reversed" for w in result.warnings)
    print(f"{label}  同径有向命中 {result.matched - reversed_count}/{result.source_count}，"
          f"同径同位反向槽 {reversed_count}，文字孔 {result.text_count}，末孔 {result.matched_tails}/{result.tails}，"
          f"差异 {len(result.differences)}，告警 {len(result.warnings)}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path, help="同轮 evidence 目录")
    parser.add_argument("--source", type=Path, required=True, help="同轮完整的 fw/jobs 下的工单副本目录")
    parser.add_argument("--font", type=Path, help="文字所用的 canned_57 字体")
    parser.add_argument("--expect-slot-plus-two", action="store_true",
                        help="仅核对已同步 edit_rot45 的原大试验，以 edit 逐刀预测槽孔单次 +2 µm")
    parser.add_argument("--grid-models", action="store_true",
                        help="涨缩件另对比不同网格、取整和单位转换假设，退出码仍以严格复算为准")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error("--limit 须为非负整数")
    try:
        check = check_geometry(args.folder, args.source, args.font, expect_slot_plus_two=args.expect_slot_plus_two,
                               compare_grid_models=args.grid_models)
    except (ValueError, OSError, DecimalException) as exc:
        print(f"无法复算坐标，{exc}", file=sys.stderr)
        return 2
    trial = check.trial
    print(f"{trial.job} pnl/f01  子 Step 镜像 {check.step_mirror}，角度 {check.step_angle}°  "
          f"NC 镜像 {trial.mirror}，角度 {trial.angle}°，涨缩 {trial.x} / {trial.y}")
    print(f"成品 G85 {check.slots} 条，负 X 端点 {check.negative_x} 个，负 Y 端点 {check.negative_y} 个")
    _summary("edit 槽孔 +2 µm 目标" if args.expect_slot_plus_two else "严格复算", check.strict)
    if check.strict.differences:
        _report("差异", check.strict.differences, args.limit, ("源图元", "成品"))
    if check.reversed_mismatches:
        _report("其中反向的失配槽", check.reversed_mismatches, args.limit, ("源图元", "成品"))
    if check.strict.warnings:
        _report("告警", check.strict.warnings, args.limit, ("源图元", "成品"))
    if check.grid is not None:
        _summary("0.0025 µm 网格假设（仅诊断）", check.grid)
    if check.grid_models:
        print("对照基准为涨缩后向零截断再乘英寸换算倒数。以下仅供诊断，不能据此确认内部算法。")
        for label, result in check.grid_models:
            _summary(label, result)
    elif args.grid_models:
        print("原大件未执行涨缩网格对照。")
    if args.expect_slot_plus_two:
        print("按写前 edit 的 45° 有向投影核实刀径，仍需另查写后刀表、图元及成品径。")
    else:
        print("按归档版本复算，未模拟会话内改刀、从属层同步或路径优化。仍需核实现场图元。")
    return int(bool(check.strict.differences or check.strict.warnings))


if __name__ == "__main__":
    raise SystemExit(main())
