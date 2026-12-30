"""离线比对同事开发包，只编译和静态检查变更，不导入包内代码。"""

import argparse
import ast
from contextlib import contextmanager
from difflib import SequenceMatcher
import io
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys
import tempfile
import tokenize
from uuid import uuid4
import warnings
import zipfile
import zlib

if __package__:
    from .lint import MAX_LINES, SOFT_MAX_LINES, TEST_MAX_LINES, TEST_SOFT_MAX_LINES
else:
    from lint import MAX_LINES, SOFT_MAX_LINES, TEST_MAX_LINES, TEST_SOFT_MAX_LINES


ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = "src/xytd_cam/contracts/tools.py"
GROUPS = ("core", "modules", "ui", "specs", "tests", "scripts", "other")
TREES = {"src", "tests", "scripts", "specs"}
PYTHON = {".py", ".pyw", ".pyi"}
EXEMPT = {"tokens.py", "theme_palette.py", "liquid_theme.py", "vector_icons.py", "icon_paint.py"}
COLOR = re.compile(r"#(?:[\da-fA-F]{8}|[\da-fA-F]{6}|[\da-fA-F]{3,4})(?![a-zA-Z0-9_])")
CONFLICT = re.compile(r"^(?:<{7,}|>{7,}|\|{7,}|={7,})(?:[ \t]|$)")
GENESIS = re.compile(r"(?i)c:[\\/]+genesis[\\/]+e105(?:[\\/]|$|['\"])")
LOCAL = re.compile(r"(?i)c:[\\/]+users[\\/]+")


def ignored(name):
    name = name.lower()
    return name in {".git", "__pycache__", "dist", "build", ".gemini", "__macosx"} or name.startswith(".venv")


def validate_zip(archive):
    seen = set()
    for info in archive.infolist():
        name = info.orig_filename.replace("\\", "/")
        parts = name.removesuffix("/").split("/")
        if (any(part in {"", ".."} or ":" in part or part.endswith((" ", "."))
                or PureWindowsPath(part).is_reserved() for part in parts if part != ".")
                or "\0" in name or info.external_attr >> 28 == 10):
            raise ValueError("拒绝不安全的 ZIP 路径或符号链接")
        key = PureWindowsPath(name)
        if not key.parts or key in seen:
            raise ValueError("ZIP 条目路径为空或重复")
        seen.add(key)
        yield info, key.parts


@contextmanager
def unpack(source):
    if source.is_dir():
        yield source
        return
    if not source.is_file():
        raise ValueError("找不到同事开发包")
    root = Path(tempfile.gettempdir()) / f"xytd-audit-{uuid4().hex}"
    root.mkdir()
    try:
        with zipfile.ZipFile(source) as archive:
            for info, parts in list(validate_zip(archive)):
                if info.is_dir() or any(map(ignored, parts)):
                    continue
                target = root.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
        yield root
    finally:
        shutil.rmtree(root)


def entries(folder):
    for child in sorted(folder.iterdir()):
        if ignored(child.name):
            continue
        if child.is_symlink() or child.is_junction():
            raise ValueError("审计目录含符号链接或目录联接")
        yield child


def project_root(path):
    children = list(entries(path))
    folders = [p for p in children if p.is_dir()]
    if any(p.name in TREES for p in folders):
        return path
    if len(folders) == 1 and (len(children) == 1 or
                              any(p.name in TREES for p in entries(folders[0]))):
        return folders[0]
    return path


def inventory(root, exclude=None):
    files = {}
    pending = [root]
    while pending:
        for path in entries(pending.pop()):
            if path == exclude:
                continue
            rel = path.relative_to(root)
            if path.is_dir():
                if rel.parts[0] in TREES or rel.parts[0] in {"docs", ".githooks"}:
                    pending.append(path)
            elif (rel.parts[0] in TREES | {".githooks"} or path.suffix.lower() in
                  PYTHON | {".md", ".txt", ".ps1", ".bat", ".cmd", ".sh", ".js", ".toml"}):
                files[rel.as_posix()] = path
    return files


def version(files):
    # 旧开发包仍在 UI 令牌文件中声明版本。
    source = (files.get(VERSION_FILE) or files.get("src/xytd_cam/ui/theme/tokens.py")
              or files.get("src/xytd_cam/ui/tokens.py"))
    if source is not None:
        try:
            tree = ast.parse(source.read_bytes())
        except (SyntaxError, ValueError, RecursionError):
            return ""
        for stmt in tree.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and isinstance(stmt.value, ast.Constant):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                if any(isinstance(t, ast.Name) and t.id == "APP_VERSION" for t in targets):
                    return str(stmt.value.value)
    return ""


def group_of(path):
    parts = path.split("/")
    if parts[:2] == ["src", "xytd_cam"] and len(parts) > 3 and parts[2] in GROUPS[:3]:
        return parts[2]
    return parts[0] if parts[0] in GROUPS[3:6] else "other"


def color_lines(data):
    # 与 check_ui_layout 一致，仅认可同一行的真实注释豁免。
    found, exempt = set(), set()
    for token in tokenize.tokenize(io.BytesIO(data).readline):
        if token.type == tokenize.COMMENT and token.string.startswith("# token-exempt:"):
            exempt.add(token.start[0])
        if token.type in (tokenize.STRING, tokenize.FSTRING_MIDDLE):
            for number, line in enumerate(token.string.split("\n"), token.start[0]):
                if COLOR.search(line):
                    found.add(number)
    return found - exempt


def genesis_writes(tree):
    """识别直接路径、Path 拼接、局部路径常量和常见文件写入接口。"""
    bindings = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    bindings.setdefault(target.id, []).append((node.lineno, node.value))

    def literal_path(expr):
        """只拼接路径字面量，不执行同事包里的函数或表达式。"""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return expr.value
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Div, ast.Add)):
            separator = "/" if isinstance(expr.op, ast.Div) else ""
            return literal_path(expr.left) + separator + literal_path(expr.right)
        if isinstance(expr, ast.Call):
            name = getattr(expr.func, "attr", getattr(expr.func, "id", ""))
            if name in {"Path", "PureWindowsPath", "WindowsPath", "join", "joinpath"}:
                pieces = list(expr.args)
                if name == "joinpath" and isinstance(expr.func, ast.Attribute):
                    pieces.insert(0, expr.func.value)
                return "/".join(map(literal_path, pieces))
        return "?"

    def protected(expr, seen=None):
        if seen is None:
            seen = set()
        if isinstance(expr, ast.Name) and expr.id in bindings:
            earlier = [(line, value) for line, value in bindings[expr.id] if line <= expr.lineno]
            if not earlier:
                return False
            _, value = max(earlier, key=lambda pair: pair[0])
            if value in seen:
                return False
            seen.add(value)
            return protected(value, seen)
        if isinstance(expr, (ast.Call, ast.BinOp, ast.Constant)) and GENESIS.search(literal_path(expr)):
            return True
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            if expr.func.attr in {"read_text", "read_bytes", "read"}:
                return False
        if isinstance(expr, ast.AST):
            return any(protected(child, seen) for child in ast.iter_child_nodes(expr))
        return False

    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        method = isinstance(call.func, ast.Attribute)
        name = call.func.attr if method else getattr(call.func, "id", "")
        receiver = call.func.value if method else None
        args = call.args
        keywords = {k.arg: k.value for k in call.keywords}
        first = args[0] if args else keywords.get("file", keywords.get("path"))
        if name == "open":
            bound = protected(receiver)
            index = 0 if bound else 1
            mode = args[index] if len(args) > index else keywords.get("mode")
            if not (isinstance(mode, ast.Constant) and re.search(r"[wax+]", str(mode.value))):
                continue
            write = bound or protected(first)
        elif name in {"copy", "copy2", "copyfile", "copytree"}:
            write = protected(args[1] if len(args) > 1 else keywords.get("dst"))
        elif name in {"move", "rename", "replace"}:
            if name == "replace" and len(args) >= 2 and not (
                    isinstance(receiver, ast.Name) and receiver.id == "os"):
                continue  # str.replace 不会改动文件。
            write = protected(receiver) or any(map(protected, [*args, *keywords.values()]))
        elif name in {"write_text", "write_bytes", "touch", "unlink", "mkdir", "rmdir",
                      "remove", "rmtree", "makedirs", "chmod", "truncate"}:
            write = protected(receiver)
            if name not in {"write_text", "write_bytes", "touch"}:
                write = write or protected(first)
        else:
            continue
        if write:
            yield call.lineno


def inspect_file(item, data, lines, added, report, tests_changed):
    path = item["path"]
    group = group_of(path)
    target = Path(path)
    python = target.suffix.lower() in PYTHON
    issues = []

    def add(line, code, message, *, block=False):
        issue = dict(path=path, line=line, code=code, message=message)
        report["blockers" if block else "warnings"].append(issue)
        issues.append(issue)

    is_test = path.replace("\\", "/").startswith("tests/")
    soft, hard = (TEST_SOFT_MAX_LINES, TEST_MAX_LINES) if is_test else (SOFT_MAX_LINES, MAX_LINES)
    if len(lines) > hard:
        add(hard + 1, "too_many_lines", f"L{hard} 文件共 {len(lines)} 行，最多 {hard} 行", block=True)
    elif len(lines) > soft:
        add(soft + 1, "too_many_lines", f"W{soft} 文件共 {len(lines)} 行，建议不超过 {soft} 行")
    if group in {"core", "modules"} and not tests_changed:
        add(1, "missing_tests", "核心或模块代码变更未伴随测试变更")
    for number, line in enumerate(lines, 1):
        if CONFLICT.match(line):
            add(number, "conflict_marker", "存在 Git 冲突标记", block=True)
        if "\u9632\u710a" in line:
            add(number, "forbidden_word", "出现禁用工艺术语", block=True)
        if line.endswith((" ", "\t")):
            add(number, "trailing_whitespace", "行尾有空格或制表符")
        if LOCAL.search(line):
            add(number, "local_path", "硬编码本机用户路径")
        if not python and GENESIS.search(line) and re.search(
                r"(?i)\b(?:set-content|add-content|out-file|copy|move|del|remove-item|copy-item|mkdir)\b|>", line):
            add(number, "genesis_write", "疑似写入受保护的 Genesis 目录", block=True)
    if python:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                compile(data, path, "exec", dont_inherit=True)
                tree = ast.parse(data, filename=path)
            for node in ast.walk(tree):
                if (isinstance(node, ast.ExceptHandler) and node.type is None
                        and len(node.body) == 1 and isinstance(node.body[0], ast.Pass)):
                    add(node.lineno, "bare_except_pass", "裸 except 静默吞噬异常", block=True)
            for number in sorted(set(genesis_writes(tree))):
                add(number, "genesis_write", "疑似写入受保护的 Genesis 目录", block=True)
            if group == "ui" and target.name not in EXEMPT:
                for number in sorted(color_lines(data) & added):
                    add(number, "hardcoded_color", "新增硬编码颜色，建议使用设计变量")
        except (SyntaxError, ValueError, TypeError, OverflowError, RecursionError, tokenize.TokenError) as exc:
            detail = f"（{exc.msg}）" if isinstance(exc, SyntaxError) else ""
            add(getattr(exc, "lineno", None) or 1, "syntax_error", f"Python 编译或解析失败{detail}", block=True)
    if not issues:
        report["safe_items"].append(path)


def counts():
    return dict(added=0, modified=0, deleted=0, lines_added=0, lines_deleted=0)


def audit(baseline, source):
    if not baseline.is_dir():
        raise ValueError("找不到基线目录")
    old = inventory(baseline.resolve(), source.resolve())
    new = inventory(project_root(source))
    if not new:
        raise ValueError("同事开发包中没有可比对文件")
    summary = counts()
    groups = {group: dict(**counts(), files=[]) for group in GROUPS}
    report = dict(ok=True, baseline_version=version(old), source_version=version(new),
                  summary=summary, changes_by_group=groups, blockers=[], warnings=[], safe_items=[],
                  proven=["已逐文件比对开发包与基线，仅静态检查新增和修改的文件"],
                  skipped=["未运行同事代码、测试或 Genesis，未核实工艺正确性",
                           "写操作检测基于常见接口和静态路径，无法排除动态构造的写入"])
    if not report["baseline_version"] or not report["source_version"]:
        report["skipped"].append("未能从双方开发包读取完整版本信息")
    else:
        same = report["baseline_version"] == report["source_version"]
        report["proven"].append("工作台版本一致" if same else "同事包与基线的工作台版本不同")
    changed = []
    for path in sorted(old.keys() | new.keys()):
        before = old[path].read_bytes() if path in old else None
        after = new[path].read_bytes() if path in new else None
        if before != after:
            changed.append((path, before, after))
    tests_changed = any(group_of(path) == "tests" for path, _, _ in changed)
    for path, before, after in changed:
        status = "added" if before is None else "deleted" if after is None else "modified"
        group = groups[group_of(path)]
        left, right = (before or b"").splitlines(), (after or b"").splitlines()
        added, removed = set(), 0
        for tag, i, j, k, end in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
            if tag != "equal":
                added.update(range(k + 1, end + 1))
                removed += j - i
        item = dict(path=path, status=status, lines_added=len(added), lines_deleted=removed)
        group["files"].append(item)
        for counter in (summary, group):
            counter[status] += 1
            counter["lines_added"] += len(added)
            counter["lines_deleted"] += removed
        if after is not None:
            lines = [line.decode("utf-8", "replace") for line in right]
            inspect_file(item, after, lines, added, report, tests_changed)
    report["ok"] = not report["blockers"]
    return report


def markdown(report):
    lines = ["# 同事分支开发包体检", "",
             f"基线版本 {report['baseline_version'] or '未知'} → 同事版本 {report['source_version'] or '未知'}",
             "", "| 分组 | 新增 | 修改 | 删除 | 增行 | 删行 |", "|---|---:|---:|---:|---:|---:|"]
    for group, counts_ in [*report["changes_by_group"].items(), ("合计", report["summary"])]:
        lines.append(f"| {group} | {counts_['added']} | {counts_['modified']} | {counts_['deleted']} "
                     f"| {counts_['lines_added']} | {counts_['lines_deleted']} |")
    for label, key in (("🔴阻断", "blockers"), ("🟡风险", "warnings"), ("🟢可采纳", "safe_items")):
        lines.extend(["", f"## {label}（{len(report[key])}）", ""])
        for issue in report[key]:
            lines.append(f"- `{issue}`" if isinstance(issue, str) else
                         f"- `{issue['path']}:{issue['line']}` {issue['message']}")
        if not report[key]:
            lines.append("无")
    deleted = [f["path"] for g in report["changes_by_group"].values()
               for f in g["files"] if f["status"] == "deleted"]
    if deleted:
        lines.extend(["", "## 删除文件（未体检）", "", *("- " + path for path in deleted)])
    return "\n".join([*lines, "", *report["proven"], *report["skipped"]]) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="同事开发包 ZIP 或目录")
    parser.add_argument("--baseline", type=Path, default=ROOT, help="基线仓库根目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出体检结果")
    parser.add_argument("--out-md", type=Path, help="另存 Markdown 体检表，不覆盖已有文件")
    parser.add_argument("--report-only", action="store_true", help="存在阻断项时仍返回 0")
    args = parser.parse_args(argv)
    try:
        with unpack(args.source) as source:
            report = audit(args.baseline, source)
        body = markdown(report)
        if args.out_md:
            with args.out_md.open("x", encoding="utf-8") as output:
                output.write(body)
        code = int(not report["ok"] and not args.report_only)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, EOFError) as exc:
        body = f"审计失败，{exc}"
        report = dict(ok=False, error=body, baseline_version="", source_version="", summary=counts(),
                      changes_by_group={}, blockers=[], warnings=[], safe_items=[], proven=[], skipped=[body])
        code = 1
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else body.rstrip())
    return code


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
