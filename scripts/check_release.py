#!/usr/bin/env python3
"""一键发版体检脚本（零第三方依赖，兼容 Python 3.12 x64）。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ast
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from uuid import uuid4
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Set, Tuple
if __package__:
    from . import release_evidence, sync_docs
    from .release_imports import RUNNER_UI, check_runner_analysis, import_names, runner_import_failures
    from .release_carchive import (
        CArchiveEntry, _EXCLUDED_SUITE_DLLS, _find_pyz_entry,
        _FORBIDDEN_RUNNER_SCRIPTS, inspect_suite_carchive_and_dlls, read_carchive_toc, verify_payload,
    )
    from .release_guardrails import (
        _call_guardrail_failures, _E105_FIELDS, _info_args_text, _is_layer_scope, _ISOLATED_WRITE_COMMANDS,
        _ORIGIN_SOURCES, _protocol_failures, _walk_guardrail_nodes,
    )
else:
    import release_evidence, sync_docs
    from release_imports import RUNNER_UI, check_runner_analysis, import_names, runner_import_failures
    from release_carchive import (
        CArchiveEntry, _EXCLUDED_SUITE_DLLS, _find_pyz_entry,
        _FORBIDDEN_RUNNER_SCRIPTS, inspect_suite_carchive_and_dlls, read_carchive_toc, verify_payload,
    )
    from release_guardrails import (
        _call_guardrail_failures, _E105_FIELDS, _info_args_text, _is_layer_scope, _ISOLATED_WRITE_COMMANDS,
        _ORIGIN_SOURCES, _protocol_failures, _walk_guardrail_nodes,
    )


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FORBIDDEN = "\u9632\u710a"  # "防焊"（转义常量，避免命中自身扫描）


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def read_pe_subsystem(path: Path, *, require_x64: bool = False) -> int:
    """读取 Windows PE 的 Subsystem 字段（2=GUI，3=Console）。"""
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError(f"{path.name}：文件过小或缺少 MZ 签名，非有效 PE。")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 4 + 20 + 68 + 2 > len(data):
        raise ValueError(f"{path.name}：PE 头越界。")
    if data[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
        raise ValueError(f"{path.name}：缺少 PE 签名。")
    if require_x64:
        machine, magic = struct.unpack_from("<H18xH", data, e_lfanew + 4)
        if (machine, magic) != (0x8664, 0x20B):
            raise ValueError(f"{path.name}：需要 Windows x64 PE32+ 产物。")
    return struct.unpack_from("<H", data, e_lfanew + 4 + 20 + 68)[0]


def _assignments(tree):
    return {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)}


def _read_tokens(root: Path) -> Tuple[str, str, Dict[str, str]]:
    return sync_docs.read_tokens((root / sync_docs.TOKENS).read_bytes())


def check_forbidden_terms(root: Path) -> CheckResult:
    sources = [*(root / "src").rglob("*.py"), root / "design.md"]
    offenders = [str(p.relative_to(root)) for p in sources if p.exists() and FORBIDDEN in p.read_text("utf-8")]
    if offenders:
        return CheckResult("forbidden_terms", False, "发现禁用词：" + "、".join(offenders))
    return CheckResult("forbidden_terms", True, "src/**/*.py 与 design.md 无禁用词")


def check_version_sync(root: Path) -> CheckResult:
    try:
        plan = sync_docs.preview(root)
    except (OSError, ValueError, SyntaxError) as exc:
        return CheckResult("version_sync", False, str(exc))
    detail = "\n".join(plan.changes) or f"套件、采集器产物和 {len(plan.tools)} 项工具登记一致"
    return CheckResult("version_sync", not plan.changes, detail)


@contextmanager
def scratch_dir(root: Path):
    # 继承工作目录权限，兼容无法访问私有 ACL 目录的 Windows 沙箱。
    folder = root.resolve() / f"xytd-check-{uuid4().hex}"
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def _run(cmd, root: Path, timeout: int) -> subprocess.CompletedProcess:
    # 父进程的 -X utf8 不会自动传给 Python 子进程，统一管道编码以保留中文诊断。
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "QT_QPA_PLATFORM": "offscreen",
           "PYTHONIOENCODING": "utf-8"}
    # 在子进程导入测试或初始化 Qt 之前隔离偏好，避免并行组共享父进程的路径。
    with scratch_dir(root) as scratch:
        env["XYTD_THEME_PREFS_PATH"] = str(scratch / "dock_prefs.json")
        return subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, encoding="utf-8", timeout=timeout)


def discover_import_pairs(root: Path) -> Tuple[Tuple[str, str], ...]:
    package = root / "src" / "xytd_cam"
    suffix = "_window"
    pairs = []
    for path in (package / "ui").glob(f"*{suffix}.py"):
        stem = path.stem[:-len(suffix)]
        if path.is_file() and (package / "modules" / f"{stem}.py").is_file():
            pairs.append((f"xytd_cam.ui.{path.stem}", f"xytd_cam.modules.{stem}"))
    return tuple(sorted(pairs))


def check_import_cycles(root: Path) -> CheckResult:
    pairs = discover_import_pairs(root)
    graph = {}
    src = root / "src"
    for path in (src / "xytd_cam").rglob("*.py"):
        name = ".".join(path.relative_to(src).with_suffix("").parts)
        edges = graph[name] = set()
        for node in ast.parse(path.read_text("utf-8")).body:
            edges.update(import_names(node, name.rpartition(".")[0]))
    visited, active = set(), []

    def visit(name):
        if name in active:
            raise ValueError(" -> ".join(active[active.index(name):] + [name]))
        if name in visited:
            return
        active.append(name)
        for dependency in graph[name].intersection(graph):
            visit(dependency)
        active.pop()
        visited.add(name)

    code = """
import importlib, sys
pairs = %r
for order in (pairs, [pair[::-1] for pair in pairs]):
    for pair in order:
        for name in pair:
            sys.modules.pop(name, None)
        for name in pair:
            importlib.import_module(name)
""" % (pairs,)
    try:
        for name in graph:
            visit(name)
        proc = _run([sys.executable, "-c", code], root, timeout=60)
        if proc.returncode:
            return CheckResult("import_cycles", False, proc.stderr[-500:])
    except (ValueError, subprocess.TimeoutExpired) as exc:
        return CheckResult("import_cycles", False, str(exc))
    return CheckResult("import_cycles", True, f"{len(pairs)} 对前后端模块正反导入无循环依赖")


def _suite_spec_text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        # _SHARED 等引用只提供公共配置，清单从字面量提取。
        return ""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _suite_spec_text(node.left) + _suite_spec_text(node.right)
    raise ValueError("_SUITE_SPEC 须使用字符串字面量或其拼接")


def _read_hiddenimports(path: Path) -> Dict[str, Set[str]]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    spec = _assignments(tree).get("_SUITE_SPEC")
    if spec is None:
        raise ValueError("缺少 _SUITE_SPEC 赋值")
    suite = ast.parse(_suite_spec_text(spec))
    assignments = _assignments(suite)
    check_runner_analysis(suite, assignments)
    hiddenimports = {}
    for group in ("ui", "modules", "core", "runner_ui"):
        value = assignments.get(group)
        if not isinstance(value, ast.Tuple):
            raise ValueError(f"{group} 须赋值为字符串元组字面量")
        names = ast.literal_eval(value)
        if not all(isinstance(name, str) for name in names):
            raise ValueError(f"{group} 须赋值为字符串元组字面量")
        if group == "runner_ui" and len(names) != len(set(names)):
            duplicates = sorted({name for name in names if names.count(name) > 1})
            raise ValueError(f"runner_ui 重复项：{', '.join(duplicates)}")
        hiddenimports[group] = set(names)
    return hiddenimports


def check_hiddenimports_sync(root: Path) -> CheckResult:
    installer = "scripts/build_installer.py"
    target = f"{installer} 的 _SUITE_SPEC"
    try:
        hiddenimports = _read_hiddenimports(root / installer)
    except (OSError, ValueError, SyntaxError) as exc:
        return CheckResult("hiddenimports_sync", False, f"{target} 解析失败：{exc}")

    package = root / "src" / "xytd_cam"
    exclusions = {
        "ui": {"__init__", "contracts", "preview", "installer_window", "recorder_window"},
        # 安装权限模块由 installer 静态导入，仅随 Setup 打包。
        "modules": {"__init__", "installer", "installer_permissions", "recorder"},
        "core": {"__init__", "genesis_client", "gateway_client", "logging_utils"},
    }
    failures = []
    runner = hiddenimports.pop("runner_ui")
    for group, listed in hiddenimports.items():
        existing = {path.stem for path in (package / group).glob("*.py") if path.is_file()}
        if group == "ui":
            for label, names in (("缺失项", RUNNER_UI - runner), ("未允许项", runner - RUNNER_UI),
                                 ("无对应源码", runner - existing)):
                if names:
                    failures.append(f"runner_ui {label}：{', '.join(sorted(names))}")
        for label, names in (("缺失项", existing - exclusions[group] - listed),
                             ("多余项（无对应源码）", listed - existing)):
            if names:
                failures.append(f"{group} {label}：{', '.join(sorted(names))}")
    if failures:
        return CheckResult("hiddenimports_sync", False, f"请修正 {target}\n" + "\n".join(failures))
    return CheckResult("hiddenimports_sync", True, "套件 hiddenimports 清单与源码一致")


def check_readme_links(root: Path) -> CheckResult:
    try:
        missing = {}
        errors = sync_docs.link_errors(root, missing)
    except (OSError, ValueError) as exc:
        return CheckResult("readme_links", False, str(exc))
    # 保留原有逐行列出缺失路径的输出，诊断行补充引用位置及锚点错误。
    if errors:
        detail = "\n".join(["；".join(errors), *sorted(missing)]) if missing else "\n".join(errors)
        return CheckResult("readme_links", False, detail)
    return CheckResult("readme_links", True, "项目文档的本地路径和标题锚点均有效")


def check_rpc_contracts_sync(root: Path) -> CheckResult:
    code = """
import sys
from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.modules.dock import TOOLS
from xytd_cam.ui.contracts import TOOL_SPECS

failures = []
ids = {item.tool_id for item in TOOLS}
for name in sorted(ids ^ TOOL_SPECS.keys()):
    failures.append(f"{name} 侧栏与执行器登记不一致")
for name, spec in TOOL_SPECS.items():
    proxy = create_rpc_service(name, None)
    service = spec.service
    public = {key for key in vars(service) if not key.startswith("_") and callable(getattr(service, key))}
    for action in sorted(public ^ set(spec.actions)):
        failures.append(f"{name} 服务与白名单不一致 {action}")
    for action in spec.actions:
        if not callable(getattr(proxy, action, None)):
            failures.append(f"{name} 代理缺少方法 {action}")

if failures:
    sys.exit("\\n".join(failures))
"""
    try:
        proc = _run([sys.executable, "-c", code], root.resolve(), timeout=60)
    except subprocess.TimeoutExpired:
        return CheckResult("rpc_contracts_sync", False, "RPC 契约校验超时")
    except OSError as exc:
        return CheckResult("rpc_contracts_sync", False, f"RPC 契约校验子进程启动失败：{exc}")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return CheckResult(
            "rpc_contracts_sync", False,
            f"请核对 Runner、RPC 代理与服务契约（退出码 {proc.returncode}）\n{detail}",
        )
    return CheckResult("rpc_contracts_sync", True, "Runner、RPC 代理与服务契约一致")


def check_code_guardrails(root: Path) -> CheckResult:
    failures = []
    for path in sorted((root / "src").rglob("*.py")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=relative)
        except (OSError, ValueError, SyntaxError) as exc:
            failures.append(f"{relative}:{getattr(exc, 'lineno', None) or 1} 无法检查：{exc}")
            continue

        violations = []
        for node, isolated in _walk_guardrail_nodes(tree):
            if ((isinstance(node, ast.Attribute) and node.attr == "WA_TranslucentBackground")
                    or (isinstance(node, ast.Name) and node.id == "WA_TranslucentBackground")):
                violations.append((
                    node.lineno, "界面禁用 WA_TranslucentBackground，请改用不透明窗体或 QPainterPath 裁剪",
                ))
            if isinstance(node, ast.Call):
                violations.extend((node.lineno, reason) for reason in _call_guardrail_failures(node, isolated))
                violations.extend((node.lineno, reason) for reason in
                                  _protocol_failures(node, path.name in _ORIGIN_SOURCES))
        failures.extend(f"{relative}:{line} {reason}" for line, reason in sorted(violations))
    if failures:
        return CheckResult("code_guardrails", False, "\n".join(failures))
    return CheckResult("code_guardrails", True, "源码符合窗体约束与 Genesis 协议要求")


def check_runner_no_qt(root: Path) -> CheckResult:
    try:
        failures = runner_import_failures(root)
    except (OSError, ValueError, SyntaxError, ImportError) as exc:
        return CheckResult("runner_no_qt", False, f"无法检查 Runner 依赖：{exc}")
    if failures:
        return CheckResult("runner_no_qt", False, "\n".join(failures))
    return CheckResult("runner_no_qt", True, "Runner、RPC 与注册服务的可达导入无 Qt 或窗体依赖")


def check_ui_layout(root: Path) -> CheckResult:
    script = root.resolve() / "scripts/check_ui_layout.py"
    try:
        if not script.is_file():
            raise FileNotFoundError(f"缺少 UI 巡检脚本：{script}")
        proc = _run([sys.executable, str(script), "--json"], root, timeout=120)
        report = json.loads(proc.stdout) if proc.stdout else {"ok": False, "violations": []}
        errors = report["violations"]
        if proc.returncode or report["ok"] is not True or errors != []:
            detail = "\n".join(map(str, errors)) or (proc.stderr or "").strip()[-500:]
            return CheckResult("ui_layout", False, f"UI 巡检失败（退出码 {proc.returncode}）{detail}")
        if not isinstance(report["checked_windows"], list) or not report["checked_windows"]:
            raise ValueError("没有有效的窗口巡检记录")
        return CheckResult("ui_layout", True, f"{len(report['checked_windows'])} 个窗口组合通过布局巡检")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        return CheckResult("ui_layout", False, f"UI 巡检异常：{exc}")


def check_unit_tests(root: Path) -> CheckResult:
    parallel = ("backend", "test_ui_smoke", "test_liquid_theme", "test_check_release")
    serial = ("test_drl_verify_perf", "test_line_perf_phase2")
    groups = parallel + serial
    # 同一份模块列表决定分组和发现范围，性能模块不进入并发的 backend。
    code = """
import sys, unittest
group = sys.argv[-1]
special = set(sys.argv[1:-1])
class Loader(unittest.TestLoader):
    def _match_path(self, path, full_path, pattern):
        name = path[:-3]
        selected = name if name in special else "backend"
        return selected == group and super()._match_path(path, full_path, pattern)
suite = Loader().discover("tests")
result = unittest.TextTestRunner().run(suite)
sys.exit(not result.wasSuccessful() or not result.testsRun)
"""

    def run(group):
        return _run([sys.executable, "-c", code, *groups[1:], group], root, timeout=600)

    try:
        with ThreadPoolExecutor(max_workers=len(parallel)) as pool:
            processes = list(pool.map(run, parallel))
        # 等所有普通组退出后再逐个运行，各模块必须独立发现到用例。
        processes.extend(run(group) for group in serial)
    except subprocess.TimeoutExpired:
        return CheckResult("unit_tests", False, "单元测试超时")
    failures, total = [], 0
    for group, proc in zip(groups, processes):
        counts = re.findall(r"^Ran (\d+) tests?\b", proc.stderr, re.MULTILINE)
        if proc.returncode or not counts or not int(counts[-1]):
            failures.append(f"{group} 退出码 {proc.returncode}\n{proc.stderr[-1200:]}")
        else:
            total += int(counts[-1])
    return CheckResult("unit_tests", not failures, "\n".join(failures) or f"{total} 项单元测试通过")


def check_dist_artifacts(root: Path, app_version: str, build_record: Path | None = None) -> CheckResult:
    dist = root / "dist"
    suite_dir = dist / "XYTD_CAM_Suite"
    dock_exe = suite_dir / "XYTD_Dock.exe"
    runner_exe = suite_dir / "XYTD_Runner.exe"
    setup = dist / f"XYTD_CAM_Setup_{app_version}.exe"
    failures = []
    try:
        current, recorder_version, _ = _read_tokens(root)
        if current != app_version:
            failures.append(f"app_version 与当前源码 {current} 不一致")
    except (OSError, ValueError, SyntaxError) as exc:
        recorder_version = "unknown"
        failures.append(f"无法确定 XYTD_Recorder 版本：{exc}")
    recorder = dist / f"XYTD_Recorder_{recorder_version}.exe"
    targets = ((setup, 2), (dock_exe, 2), (runner_exe, 3), (recorder, 2))
    for path, expected in targets:
        if not path.is_file():
            failures.append(f"{path.name} 缺失")
            continue
        try:
            actual = read_pe_subsystem(path, require_x64=True)
        except (OSError, ValueError) as exc:
            failures.append(f"{path.name} PE 解析失败：{exc}")
            continue
        if actual != expected:
            failures.append(f"{path.name} Subsystem={actual}（期望 {expected}）")

    bundle_failures, dock_pyz, runner_pyz = inspect_suite_carchive_and_dlls(
        suite_dir, dock_exe, runner_exe, read_toc=lambda path: read_carchive_toc(path, require_py312=True),
    )
    failures.extend(bundle_failures)
    if recorder.is_file():
        try:
            read_carchive_toc(recorder, require_py312=True, expected_entry="app_recorder")
        except (OSError, ValueError) as exc:
            failures.append(f"{recorder.name} CArchive 解析失败：{exc}")
    if setup.is_file():
        failures.extend(verify_payload(setup, suite_dir))
    failures.extend(release_evidence.verify_record(
        root, build_record, app_version, recorder_version, tuple(path for path, _ in targets), run=_run,
    ))

    if failures:
        return CheckResult("dist_artifacts", False, "；".join(failures))
    return CheckResult(
        "dist_artifacts", True,
        f"构建记录与源码、四件产物 SHA256、套件载荷和运行库一致，PE 子系统正确，Runner {runner_pyz.name}（{runner_pyz.length} B）"
        f"< Dock {dock_pyz.name}（{dock_pyz.length} B），无禁用脚本与已排除 DLL",
    )


def check_git_clean(root: Path) -> CheckResult:
    try:
        proc = subprocess.run(
            ["git", "status", "--short", "--untracked-files=normal"], cwd=root, capture_output=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult("git_clean", False, f"git status 失败：{exc}")
    if proc.returncode != 0:
        return CheckResult("git_clean", False, f"git status 失败：{(proc.stderr or '').strip()}")
    dirty = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if dirty:
        return CheckResult("git_clean", False, "存在未提交改动：" + "；".join(dirty[:10]))
    return CheckResult("git_clean", True, "工作区干净")


def run_checks(root: Path, *, check_dist: bool = False, strict_git: bool = False,
               skip_tests: bool = False, skip_ui: bool = False, build_record: Path | None = None) -> Tuple[CheckResult, ...]:
    results = [check_forbidden_terms(root), check_version_sync(root), check_import_cycles(root),
               check_runner_no_qt(root), check_hiddenimports_sync(root), check_readme_links(root),
               check_rpc_contracts_sync(root), check_code_guardrails(root)]
    if not skip_tests:
        results.append(check_unit_tests(root))
        if not skip_ui:
            results.append(check_ui_layout(root))
    if check_dist:
        try:
            app_version, _, _ = _read_tokens(root)
        except (OSError, ValueError, SyntaxError) as exc:
            results.append(CheckResult("dist_artifacts", False, f"读取版本失败：{exc}"))
        else:
            results.append(check_dist_artifacts(root, app_version, build_record=build_record))
    if strict_git:
        results.append(check_git_clean(root))
    return tuple(results)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="XYTD_CAM 一键发版体检")
    parser.add_argument("--check-dist", action="store_true", help="核对构建记录、候选提交、四件产物、运行库及安装包载荷")
    parser.add_argument("--build-record", type=Path, help="完整构建输出的单行构建记录或 JSON 文件（UTF-8）")
    parser.add_argument("--strict-git", action="store_true", help="校验工作区无未提交改动")
    parser.add_argument("--skip-tests", action="store_true", help="跳过单元测试和 UI 布局巡检")
    parser.add_argument("--skip-ui", action="store_true", help="仅跳过独立的 UI 布局巡检")
    args = parser.parse_args(argv)
    if args.build_record is not None and not args.check_dist:
        parser.error("--build-record 仅与 --check-dist 一起使用")
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        print("发布检查需要 64 位 Python 3.12，请用 .venv312\\Scripts\\python.exe 或 py -3.12。", file=sys.stderr)
        return 1
    results = run_checks(ROOT, check_dist=args.check_dist, strict_git=args.strict_git,
                         skip_tests=args.skip_tests, skip_ui=args.skip_ui, build_record=args.build_record)
    for result in results:
        print(f"{'[PASS]' if result.ok else '[FAIL]'} {result.name}: {result.detail}")
    return 0 if all(result.ok for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
