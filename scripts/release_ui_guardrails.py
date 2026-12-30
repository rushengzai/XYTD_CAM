"""UI 目录、内联样式与色值的静态门禁。"""

import ast
from pathlib import Path
import re
import tokenize

if __package__:
    from .release_imports import _production_imports, import_names
else:
    from release_imports import _production_imports, import_names


_UI = Path("src/xytd_cam/ui")
UI_SUBPACKAGES = frozenset({"theme", "widgets", "dock", "tools", "apps", "previews"})
EXCLUDED_COLOR_FILES = frozenset({"tokens.py", "theme_palette.py", "liquid_theme.py", "vector_icons.py", "icon_paint.py"})
MAX_INLINE_QSS_EXEMPTIONS = 17
HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![a-zA-Z0-9_])")
_RESET = {("background", "transparent"), ("background-color", "transparent"),
          ("border", "none"), ("padding", "0"), ("padding", "0px")}


def token_warnings(directory: Path) -> list[dict]:
    """只统计字符串和 f-string 正文，豁免标记必须来自同一物理行的注释。"""
    warnings = []
    if not directory.is_dir():
        raise ValueError(f"找不到 UI 源码目录 {directory}")
    for path in sorted(directory.rglob("*.py")):
        if path.name in EXCLUDED_COLOR_FILES:
            continue
        relative = path.relative_to(directory).as_posix()
        with path.open("rb") as stream:
            tokens = list(tokenize.tokenize(stream.readline))
        exempt = {t.start[0] for t in tokens
                  if t.type == tokenize.COMMENT and t.string.startswith("# token-exempt:")}
        for token in tokens:
            if token.type not in (tokenize.STRING, tokenize.FSTRING_MIDDLE):
                continue
            for line, content in enumerate(token.string.split("\n"), token.start[0]):
                if line not in exempt:
                    warnings.extend({"file": relative, "line": line, "color": color}
                                    for color in HEX.findall(content))
    return warnings


def ui_hardcoded_colors_failures(root: Path) -> list[str]:
    try:
        warnings = token_warnings(root / _UI)
    except (OSError, SyntaxError, ValueError, tokenize.TokenError) as exc:
        return [f"无法检查 UI 色值：{exc}"]
    return [
        f"src/xytd_cam/ui/{item['file']}:{item['line']} 禁止硬编码色值 {item['color']}，"
        "请改用 theme Token 或同行标注 # token-exempt: <原因>"
        for item in warnings
    ]


def _is_reset(call: ast.Call) -> bool:
    if len(call.args) != 1 or call.keywords:
        return False
    arg = call.args[0]
    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        return False
    for declaration in arg.value.lower().split(";"):
        if declaration.strip():
            prop, _, value = declaration.partition(":")
            if (prop.strip(), value.strip()) not in _RESET:
                return False
    return True


def _visual_calls(tree, path):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "setStyleSheet":
            continue
        receiver = node.func.value
        if path.name == "window_presentation.py" and isinstance(receiver, ast.Name) and receiver.id == "app":
            continue
        if not _is_reset(node):
            yield node


def _qss_exemptions(path):
    prefix = "# qss-exempt:"
    with path.open("rb") as stream:
        return {t.start[0] for t in tokenize.tokenize(stream.readline)
                if t.type == tokenize.COMMENT and t.string.startswith(prefix) and t.string[len(prefix):].strip()}


def ui_inline_qss_failures(root: Path, *, max_exemptions: int | None = None) -> list[str]:
    failures = []
    exempt_count = 0
    limit = MAX_INLINE_QSS_EXEMPTIONS if max_exemptions is None else max_exemptions
    for path in sorted((root / _UI).rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=relative)
            calls = sorted(_visual_calls(tree, path), key=lambda call: call.lineno)
            if not calls:
                continue
            exempt = _qss_exemptions(path)
        except (OSError, SyntaxError, ValueError, tokenize.TokenError) as exc:
            failures.append(f"{relative} 无法检查内联样式：{exc}")
            continue
        for call in calls:
            line = call.lineno
            # 调用首行已进入跨行字符串时，行尾文字会成为 QSS 内容。
            string_open = any(isinstance(arg, (ast.JoinedStr, ast.Constant))
                              and arg.lineno == line and arg.end_lineno > line for arg in call.args)
            if line in exempt or (string_open and call.end_lineno in exempt):
                exempt_count += 1
            else:
                failures.append(f"{relative}:{line} 禁止新增内联 setStyleSheet，请收编到 stylesheet_*.py 动态属性；"
                                "如确需动态样式请同行标注 # qss-exempt: <原因>")
    if exempt_count > limit:
        failures.append(f"内联 setStyleSheet 豁免数量 {exempt_count} 超过上限 {limit}，请收编到全局 QSS")
    return failures


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _import_failures(root: Path, path: Path, group: str) -> list[str]:
    relative = path.relative_to(root).as_posix()
    package = ".".join(path.parent.relative_to(root / "src").parts)
    try:
        tree = ast.parse(path.read_bytes(), filename=relative)
    except (SyntaxError, ValueError) as exc:
        return [f"{relative} 无法解析 UI 源码：{exc}"]
    imports = (node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)))
    if path.name == "__init__.py":
        return [f"{relative}:{node.lineno} 子包入口禁止导入 {ast.unparse(node)}"
                for node in imports if not (isinstance(node, ast.ImportFrom)
                                            and not node.level and node.module == "__future__")]
    if group == "theme":
        forbidden = UI_SUBPACKAGES - {"theme"}
    elif group == "widgets":
        forbidden = UI_SUBPACKAGES - {"theme", "widgets"}
    elif group in {"dock", "tools", "apps"}:
        forbidden = {"previews"}
        imports = _production_imports(tree, entry=False)
    else:
        return []
    failures = []
    for node in imports:
        try:
            for name in import_names(node, package):
                if name.startswith("xytd_cam.ui.") and name.split(".")[2] in forbidden:
                    failures.append(f"{relative}:{node.lineno} {group} 禁止导入 {name}")
                    break
        except ImportError as exc:
            failures.append(f"{relative}:{node.lineno} 无法解析相对导入 {ast.unparse(node)}：{exc}")
    return failures


def _cache_failures(root: Path, directory: Path) -> list[str]:
    return [f"{item.relative_to(root).as_posix()} 缓存目录仅允许普通 .pyc 文件"
            for item in sorted(directory.iterdir())
            if _linked(item) or not item.is_file() or item.suffix != ".pyc"]


def ui_structure_failures(root: Path, *, enforce_subpackages: bool = False) -> list[str]:
    """检查子包依赖方向，严格模式还要求六个子包齐全且根目录仅保留包入口。"""
    directory = root / _UI
    failures = []
    found = set()
    try:
        if _linked(directory):
            return ["src/xytd_cam/ui 禁止使用 symlink 或 junction"]
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(root).as_posix()
            if _linked(path):
                failures.append(f"{relative} 禁止使用 symlink 或 junction")
            elif not path.is_dir():
                if enforce_subpackages and not (path.name == "__init__.py" and path.is_file()):
                    failures.append(f"{relative} UI 根目录禁止散落文件，请归入对应子包")
            elif path.name == "__pycache__":
                failures.extend(_cache_failures(root, path))
            elif path.name not in UI_SUBPACKAGES:
                failures.append(f"{relative} 未登记的 UI 子目录")
            else:
                found.add(path.name)
                failures.extend(_subpackage_failures(root, path))
    except OSError as exc:
        failures.append(f"无法核对 src/xytd_cam/ui/：{exc}")
    if enforce_subpackages and (missing := UI_SUBPACKAGES - found):
        failures.append(f"src/xytd_cam/ui/ 缺少子包：{', '.join(sorted(missing))}")
    return failures


def _subpackage_failures(root: Path, directory: Path) -> list[str]:
    failures = []
    init = directory / "__init__.py"
    if not _linked(init) and not init.is_file():
        failures.append(f"{directory.relative_to(root).as_posix()} 缺少 __init__.py")
    failures.extend(_scan_package(root, directory, directory.name))
    return failures


def _scan_package(root: Path, directory: Path, group: str) -> list[str]:
    failures = []
    for path in sorted(directory.iterdir()):
        relative = path.relative_to(root).as_posix()
        if _linked(path):
            failures.append(f"{relative} 禁止使用 symlink 或 junction")
        elif path.is_dir():
            if path.name == "__pycache__":
                failures.extend(_cache_failures(root, path))
            else:
                failures.append(f"{relative} 未登记的 UI 子目录")
                failures.extend(_scan_package(root, path, group))
        elif path.suffix == ".py":
            failures.extend(_import_failures(root, path, group))
    return failures
