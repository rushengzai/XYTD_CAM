"""Release guardrails."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Iterator, Optional, Tuple

if __package__:
    from .release_imports import _QT_BINDINGS, import_names
else:
    from release_imports import _QT_BINDINGS, import_names


_CORE_FILES = frozenset({
    "__init__.py", "genesis_transport.py", "genesis_log.py", "genesis_editor.py", "genesis_client.py",
    "genesis_session.py", "gateway_client.py", "job_scope.py", "rpc_bridge.py", "rpc_codec.py",
    "diagnostics.py", "diagnostic_trace.py", "logging_utils.py", "step_naming.py", "export_sorter.py",
    "access_code.py", "chklist_utils.py",
})


def core_allowlist_failures(root: Path) -> list[str]:
    directory = root / "src/xytd_cam/core"
    files = set()
    extra = []
    try:
        for path in directory.iterdir():
            if path.is_symlink() or path.is_junction():
                extra.append(path.name)
            elif path.is_file() and path.name in _CORE_FILES:
                files.add(path.name)
            elif path.name == "__pycache__" and path.is_dir():
                # 仅忽略解释器生成的字节码，禁止借缓存目录放入源码或子包。
                extra.extend(f"__pycache__/{item.name}" for item in path.iterdir()
                             if item.is_symlink() or not item.is_file() or item.suffix != ".pyc")
            else:
                extra.append(path.name)
    except OSError as exc:
        return [f"无法核对 src/xytd_cam/core/：{exc}"]
    failures = []
    if extra:
        failures.append("禁止向 src/xytd_cam/core/ 放入业务模块，请归入 src/xytd_cam/modules/ 或对应领域子包"
                        f"。清单外项目：{', '.join(sorted(extra))}")
    if missing := _CORE_FILES - files:
        failures.append(f"src/xytd_cam/core/ 缺少基础设施文件：{', '.join(sorted(missing))}")
    return failures


def _scan_layers(root: Path, layers, inspect_file) -> list[str]:
    failures = []
    for layer in layers:
        for path in sorted((root / "src" / "xytd_cam" / layer).rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            package = ".".join(path.parent.relative_to(root / "src").parts)
            try:
                tree = ast.parse(path.read_bytes(), filename=relative)
                for line, reason in sorted(inspect_file(tree, layer, package)):
                    failures.append(f"{relative}:{line} {reason}")
            except (OSError, ValueError, SyntaxError) as exc:
                failures.append(f"{relative} 解析失败：{exc}")
    return failures


def core_no_tool_hardcode_failures(root: Path) -> list[str]:
    """按实际注册表检查，覆盖推导式生成的工具及函数内、相对导入。"""
    sys.path.insert(0, str(root / "src"))
    try:
        from xytd_cam.contracts import TOOL_SPECS
    except (ImportError, OSError, SyntaxError) as exc:
        return [f"无法读取 TOOL_SPECS：{exc}"]
    finally:
        sys.path.pop(0)

    def violations(tree, _layer, package):
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in TOOL_SPECS:
                yield node.lineno, f"core 禁止硬编码工具 ID {node.value!r}，请使用 get_rpc_policy"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                try:
                    for name in import_names(node, package):
                        if name.startswith("xytd_cam.contracts.") and name.endswith(("Context", "Request", "Result", ".*")):
                            yield node.lineno, f"core 禁止导入具体业务 DTO {name}"
                except ImportError as exc:
                    yield node.lineno, f"无法解析相对导入 {ast.unparse(node)}：{exc}"

    return _scan_layers(root, ("core",), violations)


def _layer_violations(tree, layer, package):
    forbidden = {*_QT_BINDINGS, "xytd_cam.ui"}
    if layer in ("core", "contracts"):
        forbidden.add("xytd_cam.modules")
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        try:
            for index, name in enumerate(import_names(node, package)):
                if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden):
                    yield node.lineno, (f"{layer} 禁止导入 {name}，界面依赖请放 src/xytd_cam/ui/，"
                                        "共享 DTO 请放 src/xytd_cam/contracts/")
                    if index == 0 and isinstance(node, ast.ImportFrom):
                        break  # 已报告来源包，无需重复列举包内符号。
        except ImportError as exc:
            yield node.lineno, f"无法解析相对导入 {ast.unparse(node)}：{exc}"


def layer_boundary_failures(root: Path) -> list[str]:
    """包括函数内部及 TYPE_CHECKING 分支，不允许借条件导入跨层。"""
    return _scan_layers(root, ("core", "modules", "contracts"), _layer_violations)


def _contract_violations(tree, _layer, _package):
    aliases = {item.asname: item.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
               for item in node.names if item.asname}

    def symbol(node):
        if isinstance(node, ast.Name):
            return aliases.get(node.id, node.id)
        return getattr(node, "attr", "")

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "_record":
            yield node.lineno, "禁止定义 _record，请显式声明 @dataclass(frozen=True)"
        elif isinstance(node, ast.Call) and symbol(node.func) in ("make_dataclass", "_record"):
            yield node.lineno, f"禁止调用 {symbol(node.func)}，请显式声明 @dataclass(frozen=True)"
        elif isinstance(node, ast.ClassDef):
            # 工具注册项保留 NamedTuple 的解包接口。
            if node.name == "ToolSpec" and any(symbol(base) == "NamedTuple" for base in node.bases):
                continue
            if not any(isinstance(dec, ast.Call) and symbol(dec.func) == "dataclass"
                       and any(kw.arg == "frozen" and isinstance(kw.value, ast.Constant)
                               and kw.value.value is True for kw in dec.keywords)
                       for dec in node.decorator_list):
                yield node.lineno, f"{node.name} 须显式声明 @dataclass(frozen=True)"


def contracts_dataclass_failures(root: Path) -> list[str]:
    return _scan_layers(root, ("contracts",), _contract_violations)


def _private_reexports(tree, _layer, _package):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name.startswith("_") and alias.asname == alias.name:
                    yield alias.lineno, f"禁止显式透传私有符号 {alias.name}，请从定义模块直接导入"


def no_private_reexports_failures(root: Path) -> list[str]:
    """扫描整个 xytd_cam 包，包含包根目录及各层的嵌套导入。"""
    return _scan_layers(root, (".",), _private_reexports)


def _info_args_text(node: Optional[ast.AST]) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    return ""


# E105 all/helps/line/editor、get 中原稿处理所用的 COM 字段。新增调用须先核对手册。
_ORIGIN_SOURCES = {
    "origin/common.py", "origin/geometry.py", "origin/translation.py", "origin/operations.py", "origin/pads.py",
    "line_check/analysis.py", "line_check/service.py", "line_check/actions.py",
}
_E105_FIELDS = {
    "add_arc": "attributes direction polarity symbol xc xe xs yc ye ys",
    "add_line": "attributes polarity symbol xe xs ye ys",
    "add_text": "angle attributes fontname mirror polarity text type ver w_factor x x_size y y_size",
    "affected_layer": "affected mode name",
    "chklist_close": "chklist mode",
    "chklist_cupd": "chklist mode nact params",
    "chklist_erf": "chklist erf nact",
    "chklist_next_meas": "",
    "chklist_report_cat": "chklist out_file",
    "chklist_res_close": "chklist mode nact",
    "chklist_res_goto_measure": "chklist ind nact",
    "chklist_res_sel_category": "category chklist nact",
    "chklist_res_set_severity": "chklist nact severity",
    "chklist_res_show": "chklist h nact w x y",
    "chklist_res_snapshot": "chklist dir_path measurement mode nact note",
    "chklist_run": "area chklist nact",
    "chklist_single": "action show",
    "clear_highlight": "",
    "clear_layers": "",
    "compare_layers": "area consider_sr ignore_attr job2 layer1 layer2 layer2_ext map_layer map_layer_res step2 tol",
    "copy_entity": "dest_database dest_job dest_name remove_from_sr source_job source_name type",
    "create_layer": "context ins_layer layer location polarity type",
    "cur_atr_reset": "",
    "delete_layer": "layer",
    "display_get_conf": "file",
    "display_layer": "display name number",
    "filter_area_end": "area_type filter_name inside_area intersect_area layer lines_only max_angle max_len min_angle min_len operation ovals_only",
    "filter_area_strt": "",
    "filter_area_xy": "x y",
    "filter_highlight": "filter_name layer lines_only max_angle max_len min_angle min_len ovals_only",
    "filter_reset": "filter_name",
    "filter_set": "active dcode exclude_syms feat_types filter_name include_syms len_by_edges max_angle max_len min_angle min_len polarity profile slot slot_by text update_popup",
    "get_affect_layer": "",
    "get_disp_layers": "",
    "get_select_count": "",
    "get_units": "",
    "get_work_layer": "",
    "info": "angle_direction args out_file units write_mode",
    "matrix_move_col": "col ins_col job matrix",
    "open_entity": "iconic job name type",
    "profile_to_rout": "layer width",
    "sel_change_sym": "reset_angle symbol",
    "sel_clear_feat": "",
    "sel_copy_other": "dest dx dy invert mirror rotation size target_layer x_anchor y_anchor",
    "sel_create_profile": "",
    "sel_delete": "",
    "sel_move": "dx dy",
    "sel_reverse": "",
    "sel_single_feat": "cyclic operation tol x y",
    "sel_surf2outline": "width",
    "units": "type",
    "work_layer": "name",
    "zoom_area": "x1 x2 y1 y2",
    "zoom_home": "",
}


def _protocol_failures(node: ast.Call, origin: bool) -> Iterator[str]:
    name = getattr(node.func, "attr", getattr(node.func, "id", ""))
    if name not in ("com", "checked_com", "_try_com", "_write") or not node.args:
        return
    first = node.args[0]
    if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
        return
    command = first.value.lower()
    if not origin and command != "add_arc":
        return
    if command not in _E105_FIELDS:
        yield f"请先核对 E105 手册并登记 COM {command} 的字段"
        return
    params = {kw.arg: kw.value for kw in node.keywords}
    allowed = set(_E105_FIELDS[command].split())
    bad = set(params) - allowed
    if bad:
        fields = ", ".join(sorted(k or "**" for k in bad))
        yield f"E105 COM {command} 未知或未展开字段 {fields}"
        return
    if command == "add_arc":
        direction = params.get("direction")
        values = (direction.body, direction.orelse) if isinstance(direction, ast.IfExp) else (direction,)
        if set(params) != allowed or any(_info_args_text(v) not in ("cw", "ccw") for v in values):
            yield "E105 add_arc 需要完整起点、终点、圆心和 direction=cw/ccw"
    if command == "compare_layers":
        tol = params.get("tol")
        if not isinstance(tol, ast.Constant) or tol.value != 0.03:
            yield "原稿铜面比较必须使用 E105 最小容差 0.03 mil"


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
