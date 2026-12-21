"""只读生成或核对跨站钻带基准。摘要一致不能证明实录来源、无 LT 环境或其他机台行为。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from decimal import DecimalException
from pathlib import Path
from typing import Optional, Tuple

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from scripts.drl_hook_check import _references
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_run_check import _read_run


_FORMAT = "xytd-drl-station-v1"
_REPORTS = ("tools-mm.txt", "table.txt", "summary.txt")
_PATHS = {"ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH", "ncFULL_SR_START", "ncFULL_SR_END"}
_MAX_SIZE = 16384


def _json(data) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _digest(data) -> str:
    raw = data if isinstance(data, bytes) else _json(data).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _options(folder: Path, trace) -> dict:
    # trace 解析器只保留已知字段。跨站核对还需拒绝额外参数，防止两个不同注册条件落入同一摘要。
    files = evidence_files(folder, ("trace.log",))
    if "trace.log" not in files:
        raise ValueError("缺少 NC 指令实录")
    lines = files["trace.log"].read_text("ascii").splitlines()
    options = {}
    for cmd in trace.commands:
        if cmd.line > len(lines) or not lines[cmd.line - 1].endswith(" status=0"):
            raise ValueError("NC 指令或状态在核对期间发生变化")
        if cmd.name != "ncd_ncf_export":  # 导出含动态目录，已由同轮报告逐字核实。
            raw = lines[cmd.line - 1].partition(" status=")[0].split(",")
            expected = [f"{k}={v}" for k, v in cmd.params.items()]
            if raw[0] != "COM " + cmd.name or sorted(raw[1:]) != sorted(expected):
                raise ValueError("存在未识别的 NC 指令参数")
        options.update((k, v) for k, v in cmd.params.items() if k != "machine")
    return options


def _station_run(folder: Path, machine: str, *, before=None):
    """先走同轮完整实录核对。拒绝有差异或证据不全的轮次，绝不回退到仅比较 DRL。"""
    run = _read_run(folder, reports=True, slot_reference=before)
    if run.report.issues:
        raise ValueError("同轮实录未通过完整核对，请在本机用 check_drl_hooks.py run --reports 查看详情")
    meta = run.meta
    if meta["machine"] != machine:
        raise ValueError("生成基准须用 LT 实录，核对须用专用机台实录")
    if not re.fullmatch("[0-9a-f]{64}", meta["revision"]):
        raise ValueError("缺少本批试验的工单快照 SHA-256")
    if (not run.drl or not run.raw or not run.output or not run.rows or not run.trace
            or run.trace.sequence != "single" or list(run.tables) != [1, 2, 3, 4, 5]
            or not all(t.matched and t.data and t.result and t.diameters for t in run.tables.values())):
        raise ValueError("须有一次设 mm、五次配刀及完整的报告、头尾和成品实录")
    return run, _options(folder, run.trace)


def _snapshot(folder: Path, machine: str, *, slot_reference: Optional[Path] = None) -> dict:
    """指定补偿前实录时，两轮都须通过同机台完整核对，另由 NC 刀表核对同版有向槽 +2 μm。"""
    before = None
    if slot_reference is not None:
        before, original_options = _station_run(slot_reference, machine)
    run, options = _station_run(folder, machine, before=before)
    if before is not None and options != original_options:
        raise ValueError("槽孔补偿前后须使用相同的原大注册及输出参数")
    meta = run.meta
    # 不保留脚本、实参、路径、工单名、层名或逐刀内容。仅去掉要替换的机台名和每轮变动的文件名。
    inputs = [({k: v for k, v in t.data.items() if k != "ncMACHINE"}, tuple(map(str, t.diameters)))
              for t in run.tables.values()]
    output = {k: tuple(map(bool, v)) if k in _PATHS else v
              for k, v in run.output.items() if k != "ncMACHINE"}
    # --reports 已将实际头尾块逐字与成品相应区间核实。复用内存中的同一份成品，避免重读动态文件名。
    blocks = _references(run.drl)
    reports = evidence_files(folder / "reports", _REPORTS)
    if len(reports) != len(_REPORTS):
        raise ValueError("缺少 TOOL、NC 分行表或汇总报告")
    return {
        "format": _FORMAT,
        "run_sha256": _digest(meta["run_id"]),
        "selection_sha256": _digest([meta[k] for k in ("job", "step", "layer", "ncset")]),
        "revision_sha256": meta["revision"],
        "machine_source_sha256": meta["machine_source"],
        "genesis_version": meta["genesis_version"],
        "options": options,
        "tool_count": len(run.drl.tools),
        "operations": sum(len(s.operations) for s in run.drl.sections),
        "slots": sum(op.end is not None for s in run.drl.sections for op in s.operations),
        "drl_bytes": len(run.raw),
        "drl_sha256": _digest(run.raw),
        "header_sha256": _digest(blocks["ncHEADER_PATH"][0]),
        "eof_sha256": _digest(blocks["ncEOF_PATH"][0]),
        "table_inputs_sha256": _digest(inputs),
        "table_results_sha256": [_digest(t.result) for t in run.tables.values()],
        "output_options_sha256": _digest(output),
        "tool_report_sha256": _digest(reports["tools-mm.txt"].read_bytes()),
        "nc_table_sha256": _digest(reports["table.txt"].read_bytes()),
        "summary_sha256": _digest(reports["summary.txt"].read_bytes()),
    }


def export_baseline(folder: Path) -> str:
    return _json(_snapshot(folder, "lt_excellon"))


def verify_baseline(raw: str, folder: Path) -> Tuple[str, ...]:
    """清单须来自可信来源。两轮标识应不同，其余键、类型和值均须相同。"""
    if len(raw) > _MAX_SIZE:
        raise ValueError("清单超过长度限制")
    ref = json.loads(raw.lstrip("\ufeff"), object_pairs_hook=unique_fields)
    if (not isinstance(ref, dict) or ref.get("format") != _FORMAT
            or not isinstance(ref.get("run_sha256"), str) or not re.fullmatch("[0-9a-f]{64}", ref["run_sha256"])):
        raise ValueError("基准清单格式或参考轮次摘要无效")
    candidate = _snapshot(folder, "xytd_excellon_proto")
    if ref.keys() != candidate.keys():
        raise ValueError("基准清单字段缺失或存在额外字段")
    issues = []
    if ref.pop("run_sha256") == candidate.pop("run_sha256"):
        issues.append("两侧轮次标识相同")
    # 规范 JSON 比较可区分 true、1 和 1.0，避免把布尔值当作加工次数。
    issues.extend(k for k, value in candidate.items() if _json(ref[k]) != _json(value))
    return tuple(issues)


def _read_manifest(name: str) -> str:
    if name == "-":
        return sys.stdin.read(_MAX_SIZE + 1)
    path = Path(name)
    files = evidence_files(path.parent, (path.name,))
    if path.name not in files or path.name == "blocks":
        raise ValueError("须指定普通清单文件")
    with files[path.name].open(encoding="utf-8-sig") as stream:
        return stream.read(_MAX_SIZE + 1)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    export = commands.add_parser("export", help="将 LT 同轮核对后的精简 JSON 写到标准输出")
    export.add_argument("evidence", type=Path, help="LT 参考轮 evidence 目录")
    verify = commands.add_parser("verify", help="核对可信清单与另一轮专用机台实录")
    verify.add_argument("manifest", help="基准 JSON 文件名，或 - 从标准输入读取")
    verify.add_argument("evidence", type=Path, help="新站专用机台的 evidence 目录")
    args = parser.parse_args(argv)
    try:
        if args.mode == "export":
            print(export_baseline(args.evidence))
            return 0
        issues = verify_baseline(_read_manifest(args.manifest), args.evidence)
    except (OSError, ValueError, DecimalException, RecursionError) as exc:
        print(f"无法核对基准，{exc}", file=sys.stderr)
        return 2
    if issues:
        print("基准与实录不符，" + "、".join(issues))
        return 1
    print("两轮工单与工艺摘要、五次配刀、头尾、报告和成品摘要一致。仍需独立验收站点、依赖与其他机台。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
