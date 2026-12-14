#!/usr/bin/env python3
"""一键发版体检脚本（零第三方依赖，兼容 Python 3.8 x64）。"""

from __future__ import annotations

import argparse
import ast
import os
import struct
import subprocess
import sys
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path
from typing import Dict, Tuple

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FORBIDDEN = "\u9632\u710a"  # "防焊"（转义常量，避免命中自身扫描）

_IMPORT_PAIRS = (
    ("xytd_cam.ui.makedwg_window", "xytd_cam.modules.makedwg"),
    ("xytd_cam.ui.align_frame_window", "xytd_cam.modules.align_frame"),
    ("xytd_cam.ui.add_mark_smt_window", "xytd_cam.modules.add_mark_smt"),
    ("xytd_cam.ui.endhole_window", "xytd_cam.modules.endhole"),
    ("xytd_cam.ui.dock_window", "xytd_cam.modules.dock"),
    ("xytd_cam.ui.gold_area_window", "xytd_cam.modules.gold_area"),
    ("xytd_cam.ui.slot_add_one_window", "xytd_cam.modules.slot_add_one"),
    ("xytd_cam.ui.delete_dup_hole_window", "xytd_cam.modules.delete_dup_hole"),
    ("xytd_cam.ui.line_check_window", "xytd_cam.modules.line_check"),
    ("xytd_cam.ui.netlist_compare_window", "xytd_cam.modules.netlist_compare"),
)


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


def check_import_cycles(root: Path) -> CheckResult:
    failures = []
    for ui_mod, biz_mod in _IMPORT_PAIRS:
        for first, second in ((ui_mod, biz_mod), (biz_mod, ui_mod)):
            try:
                proc = _run([sys.executable, "-c", f"import {first}, {second}"], root, timeout=60)
            except subprocess.TimeoutExpired:
                failures.append(f"{first},{second} 导入超时")
                continue
            if proc.returncode != 0:
                failures.append(f"{first},{second}：{(proc.stderr or '').strip()[-200:]}")
    if failures:
        return CheckResult("import_cycles", False, "；".join(failures))
    return CheckResult("import_cycles", True, f"{len(_IMPORT_PAIRS)} 对前后端模块正反导入无循环依赖")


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
    try:
        proc = _run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], root, timeout=600)
    except subprocess.TimeoutExpired:
        return CheckResult("unit_tests", False, "单元测试超时")
    if proc.returncode != 0:
        tail = (proc.stdout or "").strip().splitlines()[-5:] or (proc.stderr or "").strip().splitlines()[-5:]
        return CheckResult("unit_tests", False, "单元测试未通过：" + " | ".join(tail))
    return CheckResult("unit_tests", True, "全量单元测试通过")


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
    results = [check_forbidden_terms(root), check_version_sync(root), check_import_cycles(root),
               check_runner_no_qt(root)]
    if not skip_tests:
        results.append(check_unit_tests(root))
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
