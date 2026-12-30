#!/usr/bin/env python3
"""一键发版体检脚本（零第三方依赖，兼容 Python 3.12 x64）。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ast
from importlib.util import find_spec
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
    from . import release_evidence, release_ui_guardrails, sync_docs
    from .release_imports import (
        DEV_ONLY_PREVIEW_UI, RUNNER_UI, check_runner_analysis, import_names,
        preview_exclusion_failures, runner_import_failures,
    )
    from .release_carchive import (
        CArchiveEntry as CArchiveEntry, inspect_suite_carchive_and_dlls, read_carchive_toc, verify_payload,
    )
    from .release_guardrails import (
        _call_guardrail_failures,
        _ORIGIN_SOURCES, _protocol_failures, _walk_guardrail_nodes,
        contracts_dataclass_failures, core_allowlist_failures, layer_boundary_failures,
        core_no_tool_hardcode_failures, no_private_reexports_failures,
    )
else:
    import release_evidence, release_ui_guardrails, sync_docs
    from release_imports import (
        DEV_ONLY_PREVIEW_UI, RUNNER_UI, check_runner_analysis, import_names,
        preview_exclusion_failures, runner_import_failures,
    )
    from release_carchive import (
        CArchiveEntry as CArchiveEntry, inspect_suite_carchive_and_dlls, read_carchive_toc, verify_payload,
    )
    from release_guardrails import (
        _call_guardrail_failures,
        _ORIGIN_SOURCES, _protocol_failures, _walk_guardrail_nodes,
        contracts_dataclass_failures, core_allowlist_failures, layer_boundary_failures,
        core_no_tool_hardcode_failures, no_private_reexports_failures,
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
    base = root.resolve() / "build" / "test_tmp"
    base.mkdir(parents=True, exist_ok=True)
    folder = base / f"xytd-check-{uuid4().hex}"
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
        env.update(dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(scratch.parent)))
        env["XYTD_THEME_PREFS_PATH"] = str(scratch / "dock_prefs.json")
        env["XYTD_ICON_CACHE_DIR"] = str(scratch / "icons")
        return subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, encoding="utf-8", timeout=timeout)


def check_static_analysis(root: Path, *, fast: bool = False) -> CheckResult:
    name = "static_analysis"
    if not (root / "pyproject.toml").is_file():
        return CheckResult(name, True, "无 pyproject.toml，跳过静态分析")
    commands = [["ruff", "check", "src", "scripts"]]
    if not fast:
        commands.append(["mypy", "src/xytd_cam/contracts", "src/xytd_cam/core"])
    failures = []
    for command in commands:
        tool = command[0]
        if find_spec(tool) is None:
            failures.append(f"缺少 {tool}，请运行 " + r"uv pip install --python .venv312\Scripts\python.exe ruff mypy")
            continue
        try:
            proc = _run([sys.executable, "-m", *command], root, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(f"{tool} 执行失败：{exc}")
            continue
        if proc.returncode:
            detail = "\n".join(filter(None, (proc.stdout.strip(), proc.stderr.strip())))
            failures.append(f"{tool} 退出码 {proc.returncode}\n{detail}")
    if failures:
        return CheckResult(name, False, "\n".join(failures))
    return CheckResult(name, True, "、".join(cmd[0] for cmd in commands) + " 检查通过")


def discover_import_pairs(root: Path) -> Tuple[Tuple[str, str], ...]:
    package = root / "src" / "xytd_cam"
    suffix = "_window"
    services = {
        "line_check": "line_check.service", "origin": "origin.geometry",
        "drill_resize": "drill.resize", "copper_script": "copper.dfm",
        "output_drl": "drl.service", "makedwg": "makedwg.service",
    }
    pairs = []
    for path in (package / "ui").rglob(f"*{suffix}.py"):
        stem = path.stem[:-len(suffix)]
        stem = services.get(stem, stem)
        if not (package / "modules" / f"{stem.replace('.', '/')}.py").is_file():
            stem += "_service"
        if path.is_file() and (package / "modules" / f"{stem.replace('.', '/')}.py").is_file():
            rel_mod = ".".join(path.relative_to(package / "ui").with_suffix("").parts)
            pairs.append((f"xytd_cam.ui.{rel_mod}", f"xytd_cam.modules.{stem}"))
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


def _suite_spec_text(node: ast.AST, shared: ast.AST | None = None) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id == "_SHARED" and shared is not None:
        return _suite_spec_text(shared)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _suite_spec_text(node.left, shared) + _suite_spec_text(node.right, shared)
    raise ValueError("_SUITE_SPEC 须使用字符串字面量或其拼接")


def _read_hiddenimports(path: Path) -> tuple[Dict[str, Set[str]], list[str]]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    build = _assignments(tree)
    spec = build.get("_SUITE_SPEC")
    if spec is None:
        raise ValueError("缺少 _SUITE_SPEC 赋值")
    suite = ast.parse(_suite_spec_text(spec, build.get("_SHARED")))
    assignments = _assignments(suite)
    check_runner_analysis(suite, assignments)
    hiddenimports = {}
    for group in ("contracts", "ui", "modules", "core", "runner_ui"):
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
    return hiddenimports, preview_exclusion_failures(tree, assignments)


def check_hiddenimports_sync(root: Path) -> CheckResult:
    installer = "scripts/build_installer.py"
    target = f"{installer} 的 _SUITE_SPEC"
    try:
        hiddenimports, failures = _read_hiddenimports(root / installer)
    except (OSError, ValueError, SyntaxError) as exc:
        return CheckResult("hiddenimports_sync", False, f"{target} 解析失败：{exc}")

    package = root / "src" / "xytd_cam"
    exclusions = {
        "contracts": set(),
        "ui": {*DEV_ONLY_PREVIEW_UI, "apps.installer_window", "apps.recorder_window"},
        # 安装器及其权限检查仅随 Setup 打包。
        "modules": {"installer", "recorder"},
        "core": {"genesis_client", "gateway_client", "logging_utils"},
    }
    runner = hiddenimports.pop("runner_ui")
    for group, listed in hiddenimports.items():
        directory = package / group
        existing = {
            ".".join(path.relative_to(directory).with_suffix("").parts)
            for path in directory.rglob("*.py") if path.is_file() and path.name != "__init__.py"
        }
        if group == "ui":
            if forbidden := listed & DEV_ONLY_PREVIEW_UI:
                failures.append(f"ui 禁止包含离线预览模块：{', '.join(sorted(forbidden))}")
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
from xytd_cam.contracts import TOOL_SPECS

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


def check_core_allowlist(root: Path) -> CheckResult:
    failures = core_allowlist_failures(root)
    return CheckResult("core_allowlist", not failures, "\n".join(failures) or "core 目录与基础设施清单一致")


def check_core_no_tool_hardcode(root: Path) -> CheckResult:
    failures = core_no_tool_hardcode_failures(root)
    return CheckResult("core_no_tool_hardcode", not failures, "\n".join(failures) or "core 无工具 ID 硬编码和业务 DTO 导入")


def check_layer_boundaries(root: Path) -> CheckResult:
    failures = layer_boundary_failures(root)
    return CheckResult("layer_boundaries", not failures, "\n".join(failures) or "核心、业务与契约层依赖方向正确")


def check_contracts_dataclass(root: Path) -> CheckResult:
    failures = contracts_dataclass_failures(root)
    return CheckResult("contracts_dataclass", not failures, "\n".join(failures) or "共享 DTO 均为显式冻结数据类")


def check_no_private_reexports(root: Path) -> CheckResult:
    failures = no_private_reexports_failures(root)
    return CheckResult("no_private_reexports", not failures, "\n".join(failures) or "未发现显式私有符号透传")


def check_ui_structure(root: Path) -> CheckResult:
    failures = release_ui_guardrails.ui_structure_failures(root, enforce_subpackages=True)
    return CheckResult("ui_structure", not failures, "\n".join(failures) or "UI 目录结构和子包依赖方向正确")


def check_ui_inline_qss(root: Path) -> CheckResult:
    failures = release_ui_guardrails.ui_inline_qss_failures(root)
    return CheckResult("ui_inline_qss", not failures, "\n".join(failures) or "内联 QSS 均符合豁免规则和数量上限")


def check_ui_hardcoded_colors(root: Path) -> CheckResult:
    failures = release_ui_guardrails.ui_hardcoded_colors_failures(root)
    return CheckResult("ui_hardcoded_colors", not failures, "\n".join(failures) or "UI 无未豁免的硬编码色值")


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

        protocol_source = relative.removeprefix("src/xytd_cam/modules/") in _ORIGIN_SOURCES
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
                                  _protocol_failures(node, protocol_source))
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


SERIAL = ("test_drl_verify_perf", "test_line_perf_phase2", "test_logging_utils")
FAST_CORE = {
    "test_e105_log_replay",
    "test_active_editor", "test_step_switch_context", "test_runner_job", "test_rpc_bridge",
    "test_rpc_window_change", "test_gateway_client", "test_genesis_client", "test_lint", "test_release_groups",
}
# 相对耗时权重，长测先分配，普通模块每个计 1。
WEIGHTS = {
    "test_ui_smoke": 45, "test_drl_station_suite": 28,
    "test_check_ui_layout": 21, "test_drl_machine_check": 17, "test_copper_window": 16,
    "test_output_drl": 15, "test_standalone_layout": 14, "test_tool_display": 13,
    "test_check_release_dist": 12, "test_drl_machine_install": 12, "test_check_release": 11,
    "test_dock_status": 10, "test_check_drl": 10, "test_runner": 13, "test_triage_diag": 13,
    "test_drl_machine_kit": 8, "test_drl_delivery": 8, "test_line_check": 8,
    "test_dock_display": 7, "test_dock_wakeup": 7, "test_phase4_virtual_list": 10,
    "test_theme_custom": 6, "test_makedwg_rules_ui": 6, "test_compact_tool_windows": 6,
    "test_liquid_theme": 5, "test_dock_ux": 4, "test_phase4_skeleton_launch": 3,
    "test_drl_review_dialog": 6, "test_drl_deployment": 4, "test_drl_machine_hook": 4,
    "test_drl_phase4_pair": 4, "test_drl_geometry": 3, "test_diagnostics": 4,
    "test_output_drl_preflight": 3, "test_output_drl_retry_ui": 3, "test_ui_imports": 4,
    "test_drill_tools": 4, "test_runner_geometry": 3, "test_step_switch_context": 3,
    "test_line_check_cleanup": 4, "test_output_drl_xytd": 3, "test_drl_station_baseline": 3,
    "test_motion_dock_liquid": 3, "test_dock_prefs_debounce": 3, "test_dock_ball": 2,
}


def _fast_modules(root, available):
    paths = set()
    for args in (("diff", "--name-only", "-z", "HEAD"), ("ls-files", "--others", "--exclude-standard", "-z")):
        proc = subprocess.run(["git", *args, "--", "src", "tests", "scripts"], cwd=root,
                              capture_output=True, encoding="utf-8", timeout=15, check=True)
        paths.update(Path(name) for name in proc.stdout.split("\0") if name.endswith(".py"))
    wanted = set(FAST_CORE)
    for path in paths:
        stem = path.stem
        if path.parts[0] == "tests":
            wanted.add(stem)
        else:
            wanted.update(name for name in available if name == f"test_{stem}" or
                          (name.startswith(f"test_{stem}_") and name not in SERIAL))
    return wanted & available


def _shards(modules):
    count = min(len(modules), 12, max(4, os.cpu_count() or 4))
    buckets, loads = [[] for _ in range(count)], [0] * count
    for name in sorted(modules, key=lambda n: (-WEIGHTS.get(n, 1), n)):
        index = loads.index(min(loads))
        buckets[index].append(name)
        loads[index] += WEIGHTS.get(name, 1)
    # 先验证初始焦点和主题，避免已隐藏的窗口影响鼠标事件或反复刷新样式。
    first = ("test_ui_ux_batch1", "test_ui_scroll_perf", "test_theme_custom")
    return [tuple(sorted(bucket, key=lambda name: first.index(name) if name in first else len(first)))
            for bucket in buckets]


def check_unit_tests(root: Path, *, fast=False, static_checks=None) -> CheckResult:
    available = {p.stem for p in (root / "tests").glob("test_*.py") if p.is_file()}
    missing = (FAST_CORE if fast else set(SERIAL)) - available
    if missing:
        return CheckResult("unit_tests", False, "缺少测试模块：" + ", ".join(sorted(missing)))
    code = """
import sys, unittest
sys.path.insert(0, "tests")
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
# 保持应用与主题管理器同寿命，避免单个用例的局部引用释放整个 Qt 应用。
if "xytd_cam.ui.widgets.window_utils" in sys.modules:
    app = sys.modules["xytd_cam.ui.widgets.window_utils"].ensure_qt_app()
result = unittest.TextTestRunner().run(suite)
sys.exit(not result.wasSuccessful() or not result.testsRun)
"""

    def run(group):
        return _run([sys.executable, "-c", code, *group], root, timeout=600)

    try:
        selected = _fast_modules(root, available) if fast else available
        parallel = _shards(selected.difference(SERIAL))
        serial = [(name,) for name in SERIAL if name in selected]
        with ThreadPoolExecutor(max_workers=max(1, len(parallel))) as pool:
            processes = list(pool.map(run, parallel))
        if serial and static_checks is not None:
            static_checks.result()
        processes.extend(run(group) for group in serial)
    except subprocess.TimeoutExpired as exc:
        return CheckResult("unit_tests", False, f"检查超时：{exc.cmd[-1]}")
    except (OSError, subprocess.CalledProcessError) as exc:
        return CheckResult("unit_tests", False, str(exc))
    failures, total = [], 0
    for group, proc in zip(parallel + serial, processes, strict=True):
        counts = re.findall(r"^Ran (\d+) tests?\b", proc.stderr, re.MULTILINE)
        if counts:
            total += int(counts[-1])
        if proc.returncode or not counts or not int(counts[-1]):
            failures.append(f"{', '.join(group)} 退出码 {proc.returncode}\n{proc.stderr[-4000:]}")
    if failures:
        return CheckResult("unit_tests", False, f"共执行 {total} 项单元测试，失败分组如下\n" + "\n".join(failures))
    return CheckResult("unit_tests", True, f"{total} 项单元测试通过")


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
               fast: bool = False, skip_tests: bool = False, skip_ui: bool = False,
               skip_static: bool = False, build_record: Path | None = None) -> Tuple[CheckResult, ...]:
    def static_checks():
        checks = [check_forbidden_terms(root), check_version_sync(root), check_import_cycles(root),
                check_runner_no_qt(root), check_hiddenimports_sync(root), check_readme_links(root),
                check_rpc_contracts_sync(root), check_code_guardrails(root),
                check_core_allowlist(root), check_core_no_tool_hardcode(root),
                check_layer_boundaries(root), check_contracts_dataclass(root),
                check_no_private_reexports(root), check_ui_structure(root),
                check_ui_inline_qss(root), check_ui_hardcoded_colors(root)]
        if not skip_static and (root / "pyproject.toml").is_file():
            checks.append(check_static_analysis(root, fast=fast))
        return checks

    if fast and not skip_tests:
        # 日常检查允许只读静态扫描与普通单测重叠，结果仍按原顺序展示。
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(static_checks)
            unit = check_unit_tests(root, fast=True, static_checks=pending)
            results = [*pending.result(), unit]
    else:
        results = static_checks()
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
    parser.add_argument("--skip-static", action="store_true", help="离线缺工具时仅跳过 Ruff 和 mypy")
    parser.add_argument("--fast", action="store_true", help="静态检查及核心和变更相关单测，省略独立 UI 巡检")
    args = parser.parse_args(argv)
    if args.fast and (args.skip_tests or args.check_dist):
        parser.error("--fast 不能与 --skip-tests 或 --check-dist 同用")
    if args.build_record is not None and not args.check_dist:
        parser.error("--build-record 仅与 --check-dist 一起使用")
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        print("发布检查需要 64 位 Python 3.12，请用 .venv312\\Scripts\\python.exe 或 py -3.12。", file=sys.stderr)
        return 1
    results = run_checks(ROOT, check_dist=args.check_dist, strict_git=args.strict_git,
                         fast=args.fast, skip_tests=args.skip_tests, skip_ui=args.skip_ui,
                         skip_static=args.skip_static, build_record=args.build_record)
    for result in results:
        print(f"{'[PASS]' if result.ok else '[FAIL]'} {result.name}: {result.detail}")
    return 0 if all(result.ok for result in results) else 1


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
