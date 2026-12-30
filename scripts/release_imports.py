"""发布检查共用的导入解析及 Runner 可达依赖检查，不执行待检查源码。"""

import ast
from collections import deque
from importlib.util import resolve_name
from pathlib import Path


DEV_ONLY_PREVIEW_UI = frozenset({
    "previews.preview", "previews.preview_artwork", "previews.preview_checks",
    "previews.preview_tools", "previews.preview_exports",
})
RUNNER_UI = frozenset({
    "theme.tokens", "theme.theme_palette", "theme.stylesheet_inputs", "theme.stylesheet_actions",
})
_RUNNER_UI_PACKAGES = frozenset({"xytd_cam.ui", "xytd_cam.ui.theme"})
_ENTRIES = ("xytd_cam.app_runner", "xytd_cam.core.rpc_codec", "xytd_cam.core.rpc_bridge")
_QT_BINDINGS = frozenset({"PyQt5", "PyQt6", "PySide2", "PySide6"})


def preview_exclusion_failures(tree, assignments):
    """核对套件与独立构建的静态排除清单，不执行构建脚本。"""
    required = {f"xytd_cam.ui.{name}" for name in DEV_ONLY_PREVIEW_UI}
    required.add("xytd_cam.ui.previews")
    lists = {"_SUITE_SPEC": assignments.get("excludes")}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_standalone":
            lists["_standalone"] = next((
                stmt.value for stmt in node.body if isinstance(stmt, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "excludes" for t in stmt.targets)
            ), None)
    failures = []
    for label, value in lists.items():
        excluded = set(ast.literal_eval(value)) if isinstance(value, (ast.List, ast.Tuple)) else set()
        if missing := required - excluded:
            failures.append(f"{label} excludes 缺失项：{', '.join(sorted(missing))}")
    return failures


def check_runner_analysis(tree, assignments):
    """核对套件 Analysis 实际拼入的模块，避免正确的元组被替换、过滤或额外追加窗体。"""
    runner = assignments.get("a_runner")
    if runner is None and "a_dock" not in assignments:
        return  # 单独核对清单片段时没有 Analysis。
    if not (isinstance(runner, ast.Call) and isinstance(runner.func, ast.Name) and runner.func.id == "Analysis"):
        raise ValueError("a_runner 须单独调用 Analysis")
    for key in ("ui", "runner_ui", "contracts", "a_runner"):
        writes = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == key
                  and isinstance(n.ctx, (ast.Store, ast.Del))]
        if len(writes) != 1:
            raise ValueError(f"{key} 须唯一赋值，不能在打包时改写")

    def parts(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            yield from parts(node.left)
            yield from parts(node.right)
        else:
            yield node

    prefixes = {"runner_ui": "xytd_cam.ui.", "contracts": "xytd_cam.contracts.",
                "modules": "xytd_cam.modules.", "core": "xytd_cam.core."}
    hidden = next((kw.value for kw in runner.keywords if kw.arg == "hiddenimports"), None)
    for part in parts(hidden):
        if isinstance(part, (ast.List, ast.Tuple)):
            for item in part.elts:
                if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                    raise ValueError(f"a_runner 无法核对动态追加项 {ast.unparse(item)}")
                name = item.value
                if (name.partition(".")[0] in _QT_BINDINGS or name == "xytd_cam.ui"
                        or name.startswith("xytd_cam.ui.")):
                    raise ValueError(f"a_runner 不能在 runner_ui 外追加 {name!r}")
            continue
        if isinstance(part, ast.ListComp) and len(part.generators) == 1:
            loop, value = part.generators[0], part.elt
            if (not loop.ifs and not loop.is_async and isinstance(loop.iter, ast.Name)
                    and isinstance(loop.target, ast.Name) and isinstance(value, ast.BinOp)
                    and isinstance(value.op, ast.Add) and isinstance(value.left, ast.Constant)
                    and isinstance(value.right, ast.Name) and value.right.id == loop.target.id
                    and loop.iter.id in prefixes and value.left.value == prefixes[loop.iter.id]):
                prefixes.pop(loop.iter.id)
                continue
        expr = ast.unparse(part) if part else "缺少 hiddenimports"
        raise ValueError(f"a_runner 应按对应包名直接展开 runner_ui、contracts、modules 和 core，无法核对 {expr}")
    if prefixes:
        raise ValueError(f"a_runner 的 hiddenimports 未引用 {', '.join(prefixes)}")


def import_names(node, package):
    """返回导入源及候选子模块。from 包 import 名称 还可能只是转出符号。"""
    if isinstance(node, ast.Import):
        yield from (item.name for item in node.names)
    elif isinstance(node, ast.ImportFrom):
        parent = resolve_name("." * node.level + (node.module or ""), package)
        yield parent
        yield from (f"{parent}.{item.name}" for item in node.names)


def _production_imports(tree, entry):
    """仅排除确定的类型提示和被导入模块的独立预览分支，未知条件两边都查。"""
    typing = set()
    hints = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            typing.update(item.asname or item.name for item in node.names if item.name == "typing")
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == "typing":
            hints.update(item.asname or item.name for item in node.names if item.name == "TYPE_CHECKING")

    def guard(test):
        if isinstance(test, ast.Name) and test.id in hints:
            return False
        if (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
                and isinstance(test.value, ast.Name) and test.value.id in typing):
            return False
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            value = guard(test.operand)
            return None if value is None else not value
        if isinstance(test, ast.BoolOp):
            # and 遇到假、or 遇到真即可确定分支，其他未知条件仍检查两侧。
            decisive = isinstance(test.op, ast.Or)
            values = {guard(item) for item in test.values}
            if decisive in values:
                return decisive
            return None if None in values else not decisive
        if not entry and isinstance(test, ast.Compare) and len(test.ops) == 1:
            left, right = test.left, test.comparators[0]
            if isinstance(left, ast.Constant):
                left, right = right, left
            if (isinstance(left, ast.Name) and left.id == "__name__" and isinstance(right, ast.Constant)
                    and right.value == "__main__" and isinstance(test.ops[0], (ast.Eq, ast.NotEq))):
                return isinstance(test.ops[0], ast.NotEq)
        return None

    def walk(node):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
            return
        if isinstance(node, ast.If) and (value := guard(node.test)) is not None:
            children = node.body if value else node.orelse
        else:
            children = ast.iter_child_nodes(node)
        for child in children:
            yield from walk(child)

    yield from walk(tree)


def registered_services(tree):
    """解析 TOOL_SPECS 中的 ToolSpec，包括按工具别名展开的字典推导式。"""
    definitions = {}
    for stmt in tree.body:
        if not isinstance(stmt, (ast.Assign, ast.AnnAssign)) or stmt.value is None:
            continue
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        definitions.update((target.id, stmt.value) for target in targets if isinstance(target, ast.Name))
    pending = ["TOOL_SPECS"]
    while pending:
        value = definitions.pop(pending.pop(), None)
        if value is None:
            continue
        for node in ast.walk(value):
            if isinstance(node, ast.Name) and node.id in definitions:
                pending.append(node.id)
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ToolSpec"):
                continue
            module = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "module"), None)
            if not isinstance(module, ast.Constant) or not isinstance(module.value, str):
                raise ValueError(f"TOOL_SPECS:{node.lineno} 服务模块必须是字符串字面量")
            yield module.value


def _targets(node, package, files):
    names = import_names(node, package)
    if isinstance(node, ast.Import):
        yield from names
        return
    parent = next(names)
    if parent in ("xytd_cam", "xytd_cam.ui") or (parent.startswith("xytd_cam.ui.") and parent.count(".") == 2):
        # 包入口不转出符号，按子模块检查，即使源码尚未落盘。
        yield from names
    else:
        yield parent
        yield from (name for name in names if name in files)


def runner_import_failures(root: Path):
    src = root / "src"
    files = {}
    for path in (src / "xytd_cam").rglob("*.py"):
        module = path.parent if path.name == "__init__.py" else path.with_suffix("")
        files[".".join(module.relative_to(src).parts)] = path

    def parse(path):
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path.relative_to(root)))

    roots = list(_ENTRIES)
    roots.extend(sorted({
        service for name, path in files.items()
        if name == "xytd_cam.contracts" or name.startswith("xytd_cam.contracts.")
        for service in registered_services(parse(path))
    }))

    # 多源广度优先，首次访问即为到该模块的最短导入路径。
    queue = deque()
    seen = set()
    failures = []

    def enqueue(name, path):
        while name:
            if name in files and name not in seen:
                seen.add(name)
                queue.append((name, path))
            name = name.rpartition(".")[0]

    for name in roots:
        if name not in files:
            failures.append(f"找不到 Runner 入口或已注册服务源码：{name}")
        if name.startswith("xytd_cam.ui."):
            failures.append(f"TOOL_SPECS 不能将界面模块注册为服务：{name}")
        enqueue(name, ())
    while queue:
        name, path = queue.popleft()
        source = files[name]
        package = name if source.name == "__init__.py" else name.rpartition(".")[0]
        allowed = () if name in _ENTRIES else RUNNER_UI
        for node in _production_imports(parse(source), name == "xytd_cam.app_runner"):
            for target in _targets(node, package, files):
                package_root = target.partition(".")[0]
                if package_root != "xytd_cam" and package_root not in _QT_BINDINGS:
                    continue
                edge = f"{source.relative_to(root).as_posix()}:{node.lineno} 导入 {target}"
                chain = (*path, edge)
                # 中间包仍由 enqueue 追踪，检查其 __init__.py 的实际依赖。
                ui = target.startswith("xytd_cam.ui.") and target not in _RUNNER_UI_PACKAGES
                if (package_root in _QT_BINDINGS
                        or (ui and target.removeprefix("xytd_cam.ui.") not in allowed)):
                    failures.append(" -> ".join(chain))
                else:
                    enqueue(target, chain)
    return failures
