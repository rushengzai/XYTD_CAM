#!/usr/bin/env python3
"""一键发版体检脚本（零第三方依赖，兼容 Python 3.8 x64）。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ast
import os
import re
import struct
import subprocess
import sys
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path
from typing import Dict, Iterator, Optional, Set, Tuple
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FORBIDDEN = "\u9632\u710a"  # "防焊"（转义常量，避免命中自身扫描）


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def read_pe_subsystem(path: Path) -> int:
    """读取 Windows PE 的 Subsystem 字段（2=GUI，3=Console）。"""
    data = path.read_bytes()
    if len(data) < 0x40:
        raise ValueError(f"{path.name}：文件过小，非有效 PE。")
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 4 + 20 + 68 + 2 > len(data):
        raise ValueError(f"{path.name}：PE 头越界。")
    if data[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
        raise ValueError(f"{path.name}：缺少 PE 签名。")
    return struct.unpack_from("<H", data, e_lfanew + 4 + 20 + 68)[0]


def _read_tokens(root: Path) -> Tuple[str, str, Dict[str, str]]:
    """用 ast 解析 tokens.py，零 GUI 导入，返回 (APP_VERSION, RECORDER_VERSION, MODULE_VERSIONS)。"""
    path = root / "src" / "xytd_cam" / "ui" / "tokens.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    app_version = rec_version = None
    module_versions: Dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id == "APP_VERSION":
                app_version = ast.literal_eval(node.value)
            elif target.id == "RECORDER_VERSION":
                rec_version = ast.literal_eval(node.value)
            elif target.id == "MODULE_VERSIONS":
                module_versions = ast.literal_eval(node.value)
    if app_version is None or rec_version is None:
        raise ValueError("tokens.py 缺少 APP_VERSION 或 RECORDER_VERSION。")
    return app_version, rec_version, module_versions


def check_forbidden_terms(root: Path) -> CheckResult:
    offenders = []
    for path in (root / "src").rglob("*.py"):
        if FORBIDDEN in path.read_text(encoding="utf-8"):
            offenders.append(str(path.relative_to(root)))
    design = root / "design.md"
    if design.exists() and FORBIDDEN in design.read_text(encoding="utf-8"):
        offenders.append("design.md")
    if offenders:
        return CheckResult("forbidden_terms", False, "发现禁用词：" + "、".join(offenders))
    return CheckResult("forbidden_terms", True, "src/**/*.py 与 design.md 无禁用词")


def check_version_sync(root: Path) -> CheckResult:
    try:
        app_version, rec_version, module_versions = _read_tokens(root)
    except (OSError, ValueError, SyntaxError) as exc:
        return CheckResult("version_sync", False, f"读取 tokens.py 失败：{exc}")
    readme = (root / "README.md").read_text(encoding="utf-8")
    missing = []
    if app_version not in readme:
        missing.append(f"套件版本 {app_version}")
    if f"XYTD_CAM_Setup_{app_version}.exe" not in readme:
        missing.append(f"XYTD_CAM_Setup_{app_version}.exe")
    if f"XYTD_Recorder_{rec_version}.exe" not in readme:
        missing.append(f"XYTD_Recorder_{rec_version}.exe")
    for tool_id, version in module_versions.items():
        if version not in readme:
            missing.append(f"{tool_id}={version}")
    if missing:
        return CheckResult("version_sync", False, "README.md 缺失：" + "、".join(missing))
    return CheckResult("version_sync", True, f"README.md 与 tokens.py 版本一致（{app_version}）")


def _run(cmd, root: Path, timeout: int) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "QT_QPA_PLATFORM": "offscreen"}
    return subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=timeout)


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
            if isinstance(node, ast.ImportFrom):
                parent = resolve_name("." * node.level + (node.module or ""), name.rpartition(".")[0])
                edges.add(parent)
                edges.update(parent + "." + item.name for item in node.names)
            elif isinstance(node, ast.Import):
                edges.update(item.name for item in node.names)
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
    spec_value = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "_SUITE_SPEC" for target in node.targets
        ):
            spec_value = node.value
    if spec_value is None:
        raise ValueError("缺少 _SUITE_SPEC 赋值")

    spec = ast.parse(_suite_spec_text(spec_value))
    assignments = {
        target.id: node.value
        for node in spec.body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name)
    }
    hiddenimports = {}
    for group in ("ui", "modules", "core"):
        value = assignments.get(group)
        if not isinstance(value, ast.Tuple):
            raise ValueError(f"{group} 须赋值为字符串元组字面量")
        names = ast.literal_eval(value)
        if not all(isinstance(name, str) for name in names):
            raise ValueError(f"{group} 须赋值为字符串元组字面量")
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
        "ui": {"__init__", "contracts", "installer_window", "recorder_window"},
        "modules": {"__init__", "installer", "recorder"},
        "core": {"__init__", "genesis_client", "gateway_client", "logging_utils"},
    }
    failures = []
    for group, listed in hiddenimports.items():
        existing = {path.stem for path in (package / group).glob("*.py") if path.is_file()}
        if group in exclusions:
            missing = existing - exclusions[group] - listed
            if missing:
                failures.append(f"{group} 缺失项：{', '.join(sorted(missing))}")
        stale = listed - existing
        if stale:
            failures.append(f"{group} 多余项（无对应源码）：{', '.join(sorted(stale))}")
    if failures:
        return CheckResult("hiddenimports_sync", False, f"请修正 {target}\n" + "\n".join(failures))
    return CheckResult("hiddenimports_sync", True, "套件 hiddenimports 清单与源码一致")


def check_readme_links(root: Path) -> CheckResult:
    try:
        readme = (root / "README.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return CheckResult("readme_links", False, f"读取 README.md 失败：{exc}")

    fence_pattern = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
    link_pattern = re.compile(
        r"""(?<!!)\[[^\]]*\]\(\s*((?:<[^<>]+>|\([^()]*\)|[^()<\s])+)"""
        r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)"""
    )
    missing = set()
    fence = ""
    for line in readme.splitlines():
        marker = fence_pattern.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
            continue

        for match in link_pattern.finditer(line):
            target = match[1]
            if (target.lower().startswith(("http://", "https://", "mailto:"))
                    or re.search(r"<[^<>]+>", target)):
                continue
            target = unquote(target.partition("#")[0])
            relative = Path(target)
            if target and not (relative.drive or relative.root) and not (root / relative).exists():
                missing.add(target)

    if missing:
        return CheckResult("readme_links", False, "请修正或移除 README.md 中的死链：\n" + "\n".join(sorted(missing)))
    return CheckResult("readme_links", True, "README.md 的本地链接均有效")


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


def _info_args_text(node: Optional[ast.AST]) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    return ""


_ISOLATED_WRITE_COMMANDS = frozenset({"sel_cut_data", "sel_delete", "sel_line2pad", "sel_transform"})


def _call_guardrail_failures(node: ast.Call, isolated: bool) -> Iterator[str]:
    keywords = {keyword.arg: keyword.value for keyword in node.keywords}
    first_arg = node.args[0] if node.args else None
    command = first_arg.value.lower() if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str) else ""
    if command == "add_line" and "dcode" in keywords:
        yield "COM add_line 请移除 dcode 参数，否则 Genesis 报 8007"
    if command in _ISOLATED_WRITE_COMMANDS and not isolated:
        yield (f"高危选区命令 {command} 必须置于 with client.isolated_layer_scope(...) 作用域内，"
               "防止影响层状态泄露")

    func = node.func
    if ((isinstance(func, ast.Attribute) and func.attr in ("do_info", "do_info_text"))
            or (isinstance(func, ast.Name) and func.id in ("do_info", "do_info_text"))):
        args = _info_args_text(first_arg if node.args else keywords.get("args"))
        if re.search(r"(?<!\S)-t\s+job(?!\S)", args, re.IGNORECASE) and not re.search(
            r"(?<!\S)-d\s+\S", args, re.IGNORECASE
        ):
            yield "DO_INFO -t job 必须显式指定 -d <FIELD>"

    symbol = keywords.get("symbol")
    if isinstance(symbol, ast.Constant) and isinstance(symbol.value, str):
        replacement = {"mjk": "donut_r3200x2900", "mk-1": "donut_r2000x1000"}.get(symbol.value.lower())
        if replacement:
            yield f"mb 私有符号 {symbol.value!r} 请改用内置标准符号 {replacement}"


def _is_layer_scope(expr: ast.AST) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    return ((isinstance(expr.func, ast.Attribute) and expr.func.attr == "isolated_layer_scope")
            or (isinstance(expr.func, ast.Name) and expr.func.id == "isolated_layer_scope"))


def _walk_guardrail_nodes(node: ast.AST, isolated: bool = False) -> Iterator[Tuple[ast.AST, bool]]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        isolated = False
    yield node, isolated
    if isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            yield from _walk_guardrail_nodes(item, isolated)
        body_isolated = isolated or any(_is_layer_scope(item.context_expr) for item in node.items)
        for statement in node.body:
            yield from _walk_guardrail_nodes(statement, body_isolated)
    else:
        for child in ast.iter_child_nodes(node):
            yield from _walk_guardrail_nodes(child, isolated)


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
                    node.lineno, "Win7 禁用 WA_TranslucentBackground，请改用不透明窗体或 QPainterPath 裁剪",
                ))
            if isinstance(node, ast.Call):
                violations.extend((node.lineno, reason) for reason in _call_guardrail_failures(node, isolated))
        failures.extend(f"{relative}:{line} {reason}" for line, reason in sorted(violations))
    if failures:
        return CheckResult("code_guardrails", False, "\n".join(failures))
    return CheckResult("code_guardrails", True, "源码符合 Win7 与 Genesis 协议红线")


def check_runner_no_qt(root: Path) -> CheckResult:
    sources = ("app_runner.py", "core/rpc_codec.py", "core/rpc_bridge.py")
    failures = []
    for source in sources:
        relative = Path("src/xytd_cam") / source
        package = ".".join(("xytd_cam", *Path(source).parent.parts))
        try:
            tree = ast.parse((root / relative).read_text(encoding="utf-8"), filename=str(relative))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    module = resolve_name("." * node.level + (node.module or ""), package)
                    names = (
                        [f"{module}.{alias.name}" for alias in node.names]
                        if module in ("xytd_cam", "xytd_cam.ui") else [module]
                    )
                else:
                    continue
                for name in names:
                    qt_import = name == "PyQt5" or name.startswith("PyQt5.")
                    ui_import = name == "xytd_cam.ui" or name.startswith("xytd_cam.ui.")
                    if qt_import or (ui_import and name != "xytd_cam.ui.contracts"):
                        failures.append(f"{relative}:{node.lineno} 导入 {name}")
        except (OSError, ValueError, SyntaxError, ImportError) as exc:
            failures.append(f"{relative} 无法检查：{exc}")
    if failures:
        return CheckResult("runner_no_qt", False, "；".join(failures))
    return CheckResult("runner_no_qt", True, "Runner 与 RPC 模块仅依赖零 GUI 契约")


def check_unit_tests(root: Path) -> CheckResult:
    # 分开 Qt 事件循环与协议测试，各进程独立发现并执行对应模块。
    code = """
import sys, unittest
group = sys.argv[1]
special = {"test_liquid_theme", "test_ui_smoke", "test_check_release"}
class Loader(unittest.TestLoader):
    def _match_path(self, path, full_path, pattern):
        name = path[:-3]
        selected = name if name in special else "backend"
        return selected == group and super()._match_path(path, full_path, pattern)
suite = Loader().discover("tests")
result = unittest.TextTestRunner().run(suite)
sys.exit(not result.wasSuccessful() or not result.testsRun)
"""
    groups = ("backend", "test_ui_smoke", "test_liquid_theme", "test_check_release")

    def run(group):
        return _run([sys.executable, "-c", code, group], root, timeout=600)

    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        try:
            processes = tuple(pool.map(run, groups))
        except subprocess.TimeoutExpired:
            return CheckResult("unit_tests", False, "单元测试超时")
    failures, total = [], 0
    for group, proc in zip(groups, processes):
        match = re.search(r"Ran (\d+) tests?", proc.stderr)
        if proc.returncode or not match:
            failures.append(f"{group} 退出码 {proc.returncode}\n{proc.stderr[-1200:]}")
        else:
            total += int(match[1])
    return CheckResult("unit_tests", not failures, "\n".join(failures) or f"{total} 项单元测试通过")


def check_dist_artifacts(root: Path, app_version: str) -> CheckResult:
    dist = root / "dist"
    targets = (
        (dist / f"XYTD_CAM_Setup_{app_version}.exe", 2),
        (dist / "XYTD_CAM_Suite" / "XYTD_Dock.exe", 2),
        (dist / "XYTD_CAM_Suite" / "XYTD_Runner.exe", 3),
    )
    failures = []
    for path, expected in targets:
        if not path.exists():
            failures.append(f"{path.name} 缺失")
            continue
        try:
            actual = read_pe_subsystem(path)
        except (OSError, ValueError) as exc:
            failures.append(f"{path.name} PE 解析失败：{exc}")
            continue
        if actual != expected:
            failures.append(f"{path.name} Subsystem={actual}（期望 {expected}）")
    if failures:
        return CheckResult("dist_artifacts", False, "；".join(failures))
    return CheckResult("dist_artifacts", True, "安装包与执行器 PE 子系统正确")


def check_git_clean(root: Path) -> CheckResult:
    proc = subprocess.run(["git", "status", "--short"], cwd=str(root), capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return CheckResult("git_clean", False, f"git status 失败：{(proc.stderr or '').strip()}")
    dirty = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if dirty:
        return CheckResult("git_clean", False, "存在未提交改动：" + "；".join(dirty[:10]))
    return CheckResult("git_clean", True, "工作区干净")


def run_checks(root: Path, *, check_dist: bool = False, strict_git: bool = False,
               skip_tests: bool = False) -> Tuple[CheckResult, ...]:
    with ThreadPoolExecutor(max_workers=1) as pool:
        tests = None if skip_tests else pool.submit(check_unit_tests, root)
        results = [check_forbidden_terms(root), check_version_sync(root), check_import_cycles(root),
               check_runner_no_qt(root), check_hiddenimports_sync(root), check_readme_links(root),
               check_rpc_contracts_sync(root), check_code_guardrails(root)]
        if tests is not None:
            results.append(tests.result())
    if check_dist:
        try:
            app_version, _, _ = _read_tokens(root)
        except (OSError, ValueError, SyntaxError) as exc:
            results.append(CheckResult("dist_artifacts", False, f"读取版本失败：{exc}"))
        else:
            results.append(check_dist_artifacts(root, app_version))
    if strict_git:
        results.append(check_git_clean(root))
    return tuple(results)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="XYTD_CAM 一键发版体检")
    parser.add_argument("--check-dist", action="store_true", help="校验 dist 产物存在与 PE 子系统")
    parser.add_argument("--strict-git", action="store_true", help="校验工作区无未提交改动")
    parser.add_argument("--skip-tests", action="store_true", help="跳过单元测试")
    args = parser.parse_args(argv)
    results = run_checks(ROOT, check_dist=args.check_dist, strict_git=args.strict_git, skip_tests=args.skip_tests)
    ok = True
    for result in results:
        print(f"{'[PASS]' if result.ok else '[FAIL]'} {result.name}: {result.detail}")
        ok = ok and result.ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
