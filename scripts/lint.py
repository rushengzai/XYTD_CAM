"""使用项目解释器检查工作区文件或 Git 暂存区的完整内容。"""

import argparse
import ast
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SOFT_MAX_LINES = 800
MAX_LINES = 1000
TEST_SOFT_MAX_LINES = 1000
TEST_MAX_LINES = 1500
SOFT_MAX_FUNC_LINES = 90
MAX_FUNC_LINES = 180
_STYLE_FUNC_EXEMPT = {
    ("src/xytd_cam/ui/stylesheet_actions.py", "action_styles"),
    ("src/xytd_cam/ui/stylesheet_inputs.py", "input_styles"),
}
# P4 拆分后逐项移除，存量函数仍报告 W901。
_LEGACY_LONG_FUNCS = {
    ("src/xytd_cam/modules/drl/verify.py", "verify_drl"),
    ("src/xytd_cam/modules/char_edit.py", "run"),
    ("src/xytd_cam/ui/align_frame_diagram.py", "paintEvent"),
    ("src/xytd_cam/ui/align_frame_layout.py", "_build_summary_card"),
    ("src/xytd_cam/ui/liquid_geometry.py", "compute_state"),
    ("src/xytd_cam/ui/preview_artwork.py", "load_context"),
}
PYTHON = {".py", ".pyi", ".pyw"}
CODE = PYTHON | {
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".cmd", ".bat", ".ps1",
    ".psm1", ".sh", ".bash", ".c", ".cpp", ".h", ".hpp", ".cs", ".java",
    ".go", ".rs", ".sql", ".css", ".html", ".vue", ".vbs",
}
CONFLICT = re.compile(rb"^(?:<{7,}|>{7,}|\|{7,}|={7,})(?:[ \t]|$)")


def is_code(path):
    return Path(path).suffix.lower() in CODE or path.startswith(".githooks/")


def check(path, data, *, warnings=None):
    """Count physical lines, including comments, blanks and an unterminated last line."""
    path = path.replace("\\", "/")
    is_test = path.startswith("tests/")
    soft, hard = (TEST_SOFT_MAX_LINES, TEST_MAX_LINES) if is_test else (SOFT_MAX_LINES, MAX_LINES)
    lines = data.splitlines()
    if len(lines) > hard:
        yield f"{path}:{hard + 1}: L{hard} 文件共 {len(lines)} 行，最多 {hard} 行"
    elif warnings is not None and len(lines) > soft:
        warnings.append(f"{path}:{soft + 1}: W{soft} 文件共 {len(lines)} 行，建议不超过 {soft} 行")
    for number, line in enumerate(lines, 1):
        if line.endswith((b" ", b"\t")):
            yield f"{path}:{number}: W291 行尾有空格或制表符"
        if CONFLICT.match(line):
            yield f"{path}:{number}: G001 疑似未解决的 Git 冲突标记"
    if data and not data.endswith((b"\n", b"\r")):
        yield f"{path}:{len(lines)}: W292 文件末尾缺少换行"
    if Path(path).suffix.lower() in PYTHON:
        try:
            tree = ast.parse(data, filename=path)
            # parse 不检查函数外 return 等作用域错误，保留完整编译检查。
            compile(tree, path, "exec", dont_inherit=True)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                size = node.end_lineno - node.lineno + 1
                key = (path, node.name)
                if size <= SOFT_MAX_FUNC_LINES or key in _STYLE_FUNC_EXEMPT:
                    continue
                if size > MAX_FUNC_LINES and not is_test and key not in _LEGACY_LONG_FUNCS:
                    yield (f"{path}:{node.lineno}: L{MAX_FUNC_LINES} 函数 {node.name} 共 {size} 行，"
                           f"最多 {MAX_FUNC_LINES} 行")
                elif warnings is not None:
                    warnings.append(f"{path}:{node.lineno}: W901 函数 {node.name} 共 {size} 行，"
                                    f"建议不超过 {SOFT_MAX_FUNC_LINES} 行")
        except SyntaxError as exc:
            yield f"{path}:{exc.lineno or 1}: E999 {exc.msg}"
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            yield f"{path}:1: E999 {exc}"


def git(root, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", *args], cwd=root, capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        raise OSError(result.stderr.decode("utf-8", "replace").strip() or "Git 查询失败")
    return result.stdout


def code_paths(root, staged=False):
    if staged:
        # Treat a rename as deletion + addition, including a change of file type.
        raw = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames",
                  "--no-ext-diff", "--diff-filter=ACMT")
    else:
        raw = git(root, "ls-files", "-co", "--exclude-standard", "-z")
    return sorted({p for p in raw.decode("utf-8").split("\0") if p and is_code(p)})


def check_paths(root, paths, staged=False, *, warnings=None):
    for path in paths:
        try:
            if staged:
                data = git(root, "cat-file", "blob", ":" + path)
            else:
                file = root / path
                if file.is_symlink():
                    raise OSError("不读取符号链接")
                data = file.read_bytes()
            yield from check(path, data, warnings=warnings)
        except OSError as exc:
            yield f"{path}:1: IO01 {exc}"


def main():
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="检查项目代码，阻断错误返回 1，软告警仅提示")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="仅检查本次暂存的完整文件")
    mode.add_argument("--all", action="store_true", help="检查所有未忽略的工作区代码")
    args = parser.parse_args()
    try:
        paths = code_paths(ROOT, args.staged)
        if args.all:
            paths = [p for p in paths if (ROOT / p).exists()]
        warnings = []
        errors = list(check_paths(ROOT, paths, args.staged, warnings=warnings))
    except (OSError, UnicodeError) as exc:
        print(f"lint: {exc}", file=sys.stderr)
        return 1
    if warnings:
        print(*warnings, sep="\n", file=sys.stderr)
    if errors:
        print(*errors, sep="\n", file=sys.stderr)
        print(f"lint 检查失败，共 {len(errors)} 个错误（软告警 {len(warnings)} 条）。", file=sys.stderr)
        return 1
    print(f"lint 通过，检查了 {len(paths)} 个代码文件（软告警 {len(warnings)} 条）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
