"""只读复核三轮专用实录和部署前后两轮通用实录。批次摘要的来源与站点隔离须另行核实。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import DecimalException
from pathlib import Path
from typing import Optional, Tuple

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from scripts import check_drl_deployment as deploy
from scripts import drl_lab_nc as nc
from scripts import drl_station_baseline as baseline
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_station_baseline import _digest, _json


_FORMAT = "xytd-drl-suite-v1"
# 顺序与规格「副本内运行与跨站基准」一致。计数用于确认样本角色，实际比较覆盖整个单轮清单。
_PROFILES = {
    "scaled": ("1.00001", "1.0003", 6, 1484, 0, 24526),
    "slots": ("1.0000", "1.0000", 7, 2086, 252, 38809),
    "shared": ("1.0000", "1.0000", 9, 2209, 0, 36385),
}
_DIGESTS = ("run", "selection", "revision", "machine_source", "drl", "header", "eof", "table_inputs",
            "output_options", "tool_report", "nc_table", "summary")
_GENERIC = "default_excellon"
_PRODUCTS = ("output.DRL", *("reports/" + name for name in baseline._REPORTS))
_TRACE = ("select", "set", "confirm", "machine", "mm1", "auto", "register", "generate", "export")
_OPTIONS = dict(angle="0", create_drill="no", mirror="no", split="1", stage="1", thickness="0", units="mm",
                version="1", xoff="0", xorigin="0", xscale_o="0", yoff="0", yorigin="0", yscale_o="0")
_LABELS = {"scaled": "五位涨缩", "slots": "有向槽", "shared": "共刀", "generic": "通用成品和报告",
           "common": "通用脚本和机台"}
# 仅适用于本批 GenFlex 版本。五份副本与单独核对的安装介质逐项一致，摘要不证明安装来源。
_GENESIS_SHA256 = {
    "e105/nt/bin/csh.exe": "c1c3c33b6447191d735ccc4728e9e972557f3d3207e2e1cef14601767c840b67",
    "e105/gnd/gnd.exe": "77fe75bd81e0f12958da48cf69f2a3e8e4ae4e62c5f3a610fb2277befb5e2e07",
    "e105/get/gfx.exe": "3b058aad28cc1aa112b81d281a25f7e4bfb8189b78e41e0fe7da812072fa33c8",
    "e105/get/get.exe": "24e44ca9ba3c9932707052b6bbe57e8b1be74125b107694c94a94ba0117605eb",
    "e105/misc/gateway.exe": "6d5a19891bd49197f568450419ad59f9823946f415473920bbda401db8f6cab2",
    "e105/misc/gbc.exe": "61e55893181c3095eea9e08fd87d973b968af3d1326e1ff5fa2b40a63574c546",
}


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("批次证据不完整或与样本角色不符")


def _hash(value) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _load(raw: str) -> dict:
    _check(len(raw) <= baseline._MAX_SIZE)
    data = json.loads(raw.lstrip("\ufeff"), object_pairs_hook=unique_fields)
    _check(isinstance(data, dict))
    return data


def _manifest(path: Path) -> dict:
    parent = deploy._root(path.parent)
    _check(path.name not in ("", "-"))
    return _load(baseline._read_manifest(str(parent / path.name)))


def _profiles(samples: list) -> None:
    _check(len(samples) == len(_PROFILES))
    fields = {name + "_sha256" for name in _DIGESTS}
    for sample, profile in zip(samples, _PROFILES.values()):
        _check(set(sample) == fields | {"format", "genesis_version", "options", "table_results_sha256",
                                        "tool_count", "operations", "slots", "drl_bytes"})
        _check(sample["format"] == baseline._FORMAT and sample["genesis_version"] == nc._VERSION)
        tables = sample["table_results_sha256"]
        _check(isinstance(tables, list) and len(tables) == 5 and all(map(_hash, tables)))
        _check(all(_hash(sample[k]) for k in fields))
        _check(sample["options"] == dict(_OPTIONS, xscale=profile[0], yscale=profile[1]))
        counts = [sample[k] for k in ("tool_count", "operations", "slots", "drl_bytes")]
        _check(_json(counts) == _json(profile[2:]))
    for key in ("selection_sha256", "revision_sha256", "drl_sha256"):
        _check(len({sample[key] for sample in samples}) == len(samples))
    _check(len({s["machine_source_sha256"] for s in samples}) == 1)


def _generic_run(site: Path, shared: dict, reference: bool) -> Tuple[str, str]:
    """通用机台没有专用 run.json。用模板复核完整探针及导出转录，不执行脚本或打开日志中的路径。"""
    trial = nc.Trial()
    session = deploy._json(site, "session.json")
    machine = deploy._file(site, f"{deploy._MACHINES}/{_GENERIC}")
    _check(session.get("machine") == _GENERIC and session.get("run_id") == site.parent.name
           and session.get("revision") == shared["revision_sha256"]
           and session.get("genesis_version") == shared["genesis_version"]
           and session.get("machine_source") == _digest(machine.read_bytes())
           and _digest([trial.job, "pnl", "f01_", "f01_"]) == shared["selection_sha256"])
    _check(not session.get("error") and session.get("client_remaining") is False)
    for key, value in (("units", 1), ("initial_sessions", 0), ("sessions", 1), ("who_after_close", 0)):
        _check(type(session.get(key)) is int and session[key] == value)
    for key in ("permissions_ok", "group_empty", "login_absent", "site_check", "share_restored", "unchanged",
                "temporary_layer_absent"):
        _check(session.get(key) is True)
    if not reference:  # 两份早期通用基准尚未留存以下字段。
        _check(session.get("job") == trial.job and (session.get("x"), session.get("y")) == (trial.x, trial.y)
               and session.get("detached") is True and session.get("markers_absent") is True)
    for phase in ("probe", "export"):
        body, commands = nc._script(site, phase, 1, _GENERIC, trial)
        _check(deploy._file(site, f"sys/scripts/lab_{phase}.csh").read_bytes() == body)
        result = nc._parse(deploy._file(site, f"tmp/lab_{phase}.txt").read_bytes(), commands, phase, trial)
        _check(result["ok"] and not result["warnings"]
               and _json(result) == _json(deploy._json(site, f"evidence/{phase}.json")))
        if phase == "export":
            trace = deploy._file(site, "evidence/trace.log").read_text("ascii").splitlines()
            _check(trace == [commands[k] + " status=0" for k in _TRACE])
    folder = site / "evidence"
    _check(not evidence_files(folder, ("run.json", "out_file.csh", "set_table.csh", "blocks")))
    _check(not any(p.name.isdigit() for p in folder.iterdir()))
    try:
        evidence_files(site / "captures", ())
    except FileNotFoundError:
        pass
    else:
        _check(not any(p.name.isdigit() for p in (site / "captures").iterdir()))
    data = {name: deploy._file(folder, name).read_bytes() for name in _PRODUCTS}
    _check(len(data["output.DRL"]) == 26870 and _digest(data["reports/tools-mm.txt"]) == shared["tool_report_sha256"])
    return _digest(session["run_id"]), _digest({k: _digest(v) for k, v in data.items()})


def _layout(site: Path, reference: bool, after: bool, machine: str) -> Tuple[str, dict]:
    """旧基准从原件提取通用代码。新站逐字核实原生脚本及仅插入专名分支后的脚本。"""
    common = {k: _digest(deploy._file(site, k).read_bytes()) for k in deploy._COMMON}
    dedicated = evidence_files(site / deploy._MACHINES, (deploy._NAME,))
    _check(bool(dedicated) == after)
    helpers = {}
    if after:
        _check(_digest(dedicated[deploy._NAME].read_bytes()) == machine)
        if not reference:
            files = deploy._inputs(site, True)
            location = site.as_posix().encode("ascii")
            _check(files["captures/trial.txt"] == location and deploy._SLOT not in files
                   and re.fullmatch(rb"[A-Za-z0-9_:./-]+", location) is not None)
            helpers = {n: _digest(files["captures/" + n]) for n in deploy._HELPERS if n.endswith(".py")}
    for hook in deploy._HOOKS:
        if reference:
            original = deploy._file(site, f"captures/{hook}.original").read_bytes()
            generic = original if after else deploy._generic(original, hook)
        elif after:
            generic = files[f"captures/{hook}.original"]
            branch = deploy._BRANCH % (location + b"/python/python.exe", location, hook.encode("ascii"))
            _check(generic.count(deploy._SOURCE) == 1
                   and files[f"{deploy._NCD}/{hook}"] == generic.replace(deploy._SOURCE, deploy._SOURCE + branch))
        else:
            generic = deploy._file(site, f"{deploy._NCD}/{hook}").read_bytes()
        common[hook] = _digest(generic)
    return _digest(common), helpers


def _contains(site: Path, directory: Path) -> bool:
    # _root 已逐级排除链接。Windows 尾点路径和 8.3 短名仍可能指向同一副本。
    return any(site.samefile(p) for p in (directory, *directory.parents))


def _batch(dedicated, generic, *, reference: bool) -> dict:
    _check(len(dedicated) == 3 and len(generic) == 2)
    folders = [deploy._root(path) for path in (list(generic) if reference else [*dedicated, *generic])]
    _check(all(p.name == "evidence" for p in folders))
    sites = [folder.parent for folder in folders]
    _check(all(not _contains(a, b) and not _contains(b, a)
               for i, a in enumerate(sites) for b in sites[i + 1:]))
    samples = ([_manifest(p) for p in dedicated] if reference else
               [baseline._snapshot(folder, deploy._NAME) for folder in folders[:3]])
    _profiles(samples)
    machine = samples[-1]["machine_source_sha256"]
    runs = [s["run_sha256"] for s in samples]
    result = {role: _digest({k: v for k, v in s.items() if k != "run_sha256"})
              for role, s in zip(_PROFILES, samples)}
    before, after = sites[-2:]
    for site in (before, after):
        run, product = _generic_run(site, samples[-1], reference)
        runs.append(run)
        _check(result.setdefault("generic", product) == product)
    _check(len(set(runs)) == 5)
    common, _ = _layout(before, reference, False, machine)
    paired, helpers = _layout(after, reference, True, machine)
    _check(paired == common)
    for site, run in zip(sites[:-2], runs):
        _check(run == _digest(site.parent.name) and _layout(site, False, True, machine) == (common, helpers))
    return dict(result, format=_FORMAT, runs=runs, common=common)


def export_suite(manifests, generic) -> str:
    """仅输出固定角色与摘要，不透传输入 JSON、路径、工单、脚本或逐孔内容。"""
    return _json(_batch(manifests, generic, reference=True))


def _external(path: Path, folders) -> None:
    parent = deploy._root(path.parent)
    for folder in folders:
        site = deploy._root(folder).parent
        _check(not _contains(site, parent))


def _programs_match(site: Path) -> bool:
    # 逐个读取固定清单内的文件，不使用进程日志里的路径。
    return all(_digest(deploy._file(site, name).read_bytes()) == expected
               for name, expected in _GENESIS_SHA256.items())


def verify_suite(raw: str, dedicated, generic, *, runtime_reference: Optional[Path] = None) -> Tuple[str, ...]:
    trusted = _load(raw)
    _check(set(trusted) == {"format", "runs", *_LABELS} and trusted["format"] == _FORMAT)
    ids = trusted["runs"]
    _check(isinstance(ids, list) and len(ids) == 5 and all(map(_hash, ids)) and len(set(ids)) == 5)
    _check(all(_hash(trusted[key]) for key in _LABELS))
    batch = _batch(dedicated, generic, reference=False)
    _check(set(ids).isdisjoint(batch["runs"]))
    issues = [label for key, label in _LABELS.items() if batch[key] != trusted[key]]
    if runtime_reference is not None:
        _external(runtime_reference, (*dedicated, *generic))
        for role, folder in zip(_PROFILES, dedicated):
            site = folder.absolute().parent
            report = deploy.check_station_runtime(site, runtime_reference)
            if report.issues or not _programs_match(site):
                issues.append(_LABELS[role] + "运行环境")
        for after, folder in enumerate(generic):
            site = folder.absolute().parent
            report = deploy.check_generic_runtime(site, runtime_reference, after=bool(after))
            if report.issues or not _programs_match(site):
                issues.append(("通用部署后" if after else "通用部署前") + "运行环境")
    return tuple(issues)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="mode", required=True)
    export = commands.add_parser("export", help="可信端合并三份 LT 清单与两轮独立通用基准，输出 JSON")
    export.add_argument("manifests", type=Path, nargs=3, help="五位、槽孔、共刀的 LT 基准 JSON，按此顺序")
    verify = commands.add_parser("verify", help="新站复核完整的三轮专用和两轮通用 evidence 目录")
    verify.add_argument("suite", help="可信批次 JSON，或 - 从标准输入读取")
    verify.add_argument("dedicated", type=Path, nargs=3, help="五位、槽孔、共刀的专用 evidence，按此顺序")
    verify.add_argument("--runtime-reference", type=Path, help="独立运行文件基准 JSON，核对三份专用和两份通用运行环境")
    for command in (export, verify):
        command.add_argument("generic", type=Path, nargs=2, help="通用机台部署前、后的 evidence，按此顺序")
    args = parser.parse_args(argv)
    try:
        if args.mode == "export":
            print(export_suite(args.manifests, args.generic))
            return 0
        if args.suite != "-":
            _external(Path(args.suite), (*args.dedicated, *args.generic))
        issues = verify_suite(baseline._read_manifest(args.suite), args.dedicated, args.generic,
                              runtime_reference=args.runtime_reference)
    except (OSError, ValueError, DecimalException, LookupError, TypeError, RecursionError):
        # 底层错误可能含工单、目录或原始指令，批次输出不回显这些值。
        print("无法核对批次，请检查样本顺序、轮次、实录、报告和机台分支。", file=sys.stderr)
        return 2
    if issues:
        print("与可信批次不符，" + "、".join(issues))
        return 1
    runtime = "三轮专用和两轮通用运行环境已核对。" if args.runtime_reference else "未核对运行环境。"
    print("三轮专用与两轮通用实录符合可信批次。" + runtime + "仍需独立核实站点、依赖及实录来源。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
