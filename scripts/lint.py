"""使用项目解释器检查工作区文件或 Git 暂存区的完整内容。"""

import argparse
import ast
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SOFT_MAX_LINES = 500
MAX_LINES = 650
SOFT_MAX_FUNC_LINES = 90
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
    lines = data.splitlines()
    if len(lines) > MAX_LINES:
        yield f"{path}:{MAX_LINES + 1}: L650 文件共 {len(lines)} 行，最多 {MAX_LINES} 行"
    elif warnings is not None and len(lines) > SOFT_MAX_LINES:
        warnings.append(f"{path}:{SOFT_MAX_LINES + 1}: W500 文件共 {len(lines)} 行，建议不超过 {SOFT_MAX_LINES} 行")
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
            if warnings is not None:
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        size = node.end_lineno - node.lineno + 1
                        if size > SOFT_MAX_FUNC_LINES:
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
