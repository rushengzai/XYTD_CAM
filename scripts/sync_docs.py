"""预览文档影响及 README 确定性差异，仅 --write 允许修改 README。"""

import argparse
import ast
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

if __package__:
    from .doc_links import link_errors, prose_lines
else:
    from doc_links import link_errors, prose_lines

ROOT = Path(__file__).resolve().parents[1]
TOKENS = "src/xytd_cam/contracts/tools.py"
DOCK = "src/xytd_cam/modules/dock.py"
README = "README.md"
COMPONENTS = ("组件", "版本", "构建产物")
TOOL_COLUMNS = ("分组", "模块", "tool_id", "模块版本", "核心能力与交互约定", "行为规格")
VERSION = r"V[0-9]+(?:\.[0-9]+)+"


def _constant(tree, path, key):
    # 仅接受单一静态定义，避免把后续覆盖前的值写入文档。
    assignments = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for node in ast.walk(stmt):
            if not isinstance(node, ast.Name) or node.id != key:
                continue
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                    and stmt.targets[0] is node):
                assignments.append(stmt.value)
            else:
                raise ValueError(f"{path}:{node.lineno} {key} 存在其他引用或赋值，须人工核对")
    if len(assignments) != 1:
        raise ValueError(f"{path} 期望唯一 {key} 定义，实际 {len(assignments)} 处")
    return assignments[0]


def _string(node, path):
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or not node.value.strip():
        raise ValueError(f"{path}:{getattr(node, 'lineno', '?')} 期望非空字符串常量")
    if re.search(r"[\r\n|`*]", node.value):
        raise ValueError(f"{path}:{node.lineno} 不支持的单元格内容 {node.value!r}")
    return node.value


def read_tokens(data: bytes) -> Tuple[str, str, Dict[str, str]]:
    def version(node):
        value = _string(node, TOKENS)
        if not re.fullmatch(VERSION, value):
            raise ValueError(f"{TOKENS}:{node.lineno} 非法版本 {value!r}")
        return value

    tree = ast.parse(data, filename=TOKENS)
    app = version(_constant(tree, TOKENS, "APP_VERSION"))
    recorder = version(_constant(tree, TOKENS, "RECORDER_VERSION"))
    mapping = _constant(tree, TOKENS, "MODULE_VERSIONS")
    if not isinstance(mapping, ast.Dict) or not mapping.keys:
        raise ValueError(f"{TOKENS} MODULE_VERSIONS 应为非空字典")
    versions = {}
    for key, value in zip(mapping.keys, mapping.values):
        tool = _string(key, TOKENS)
        if tool in versions:
            raise ValueError(f"{TOKENS}:{key.lineno} 重复 ID {tool}")
        versions[tool] = version(value)
    return app, recorder, versions


def _catalog(data, versions):
    nodes = _constant(ast.parse(data, filename=DOCK), DOCK, "TOOLS")
    if not isinstance(nodes, (ast.Tuple, ast.List)):
        raise ValueError(f"{DOCK} 无法识别 TOOLS")
    tools = {}
    fields = ("tool_id", "name", "group")
    for call in nodes.elts:
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and call.func.id == "DockToolItem"):
            raise ValueError(f"{DOCK}:{call.lineno} 期望 DockToolItem")
        values = dict(zip(fields, call.args))
        for arg in call.keywords:
            if arg.arg is None or arg.arg in values:
                raise ValueError(f"{DOCK}:{call.lineno} 参数不明确 {arg.arg}")
            values[arg.arg] = arg.value
        tool, name, group = (_string(values.get(field), DOCK) for field in fields)
        if tool in tools:
            raise ValueError(f"{DOCK}:{call.lineno} 重复 ID {tool}")
        tools[tool] = name, group, versions.get(tool)
    if tools.keys() != versions.keys():
        raise ValueError(f"{DOCK} 缺少 {sorted(versions.keys() - tools.keys())}，"
                         f"{TOKENS} 缺少 {sorted(tools.keys() - versions.keys())}")
    return tools


def _cells(line):
    # 保留分隔线外的所有字节，包括缩进、换行、转义竖线及单元格格式。
    return re.split(r"(?<!\\)\|", line)


def _table(content, columns):
    headers = []
    candidates = {}
    for number, line in prose_lines(content):
        # 从另一份带 BOM 的文件粘贴整表时，首列前可能还带有 U+FEFF。
        line = line.lstrip("\ufeff")
        if not line.lstrip().startswith("|"):
            continue
        parts = _cells(line)
        if len(parts) != len(columns) + 2:
            continue
        labels = [part.strip().strip("`") for part in parts[1:-1]]
        candidates[number] = labels
        if sorted(labels) == sorted(columns):
            if parts[-1].strip():
                raise ValueError(f"{README}:{number} 表头边界异常")
            headers.append((number, labels))
    if len(headers) != 1:
        raise ValueError(f"{README} 期望唯一表头 {columns}，实际 {len(headers)} 处")
    number, labels = headers[0]
    rows = {}
    positions = {label: i for i, label in enumerate(labels, 1)}
    key_column = positions["tool_id" if "tool_id" in labels else "组件"]
    lines = content.splitlines()
    for index in range(number, len(lines)):
        line = lines[index]
        if not line.lstrip().startswith("|"):
            break
        parts = _cells(line)
        if len(parts) != len(columns) + 2 or parts[-1].strip():
            raise ValueError(f"{README}:{index+1} {columns[0]} 表列数或边界异常")
        if index == number:
            if not all(re.fullmatch(r":?-{3,}:?", part.strip()) for part in parts[1:-1]):
                raise ValueError(f"{README}:{index+1} 表头分隔行异常")
            continue
        raw = parts[key_column].strip()
        key = raw[1:-1] if raw.startswith("`") and raw.endswith("`") else raw
        if key in rows:
            raise ValueError(f"{README}:{index+1} 重复 {key}，首次位于第 {rows[key][0]+1} 行")
        rows[key] = (index, positions)
    # 空行可能提前结束表格，防止遗漏粘贴在表外的同一条记录。
    for number, fields in candidates.items():
        key = fields[key_column - 1]
        if key in rows and rows[key][0] != number - 1:
            raise ValueError(f"{README}:{number} 表外重复 {key}，请核实第 {rows[key][0]+1} 行")
    return rows


@dataclass
class Plan:
    inputs: Dict[str, bytes]
    tools: Dict[str, Tuple[str, str, str]]
    changes: List[str]
    result: bytes


def preview(root: Path) -> Plan:
    inputs = {name: (root / name).read_bytes() for name in (TOKENS, README)}
    app, rec, versions = read_tokens(inputs[TOKENS])
    content = inputs[README].decode("utf-8-sig")
    try:
        components = _table(content, COMPONENTS)
        rows = _table(content, TOOL_COLUMNS)
    except ValueError as exc:
        raise ValueError(f"{exc}。应包含 {app}、{rec} 和工具 {', '.join(versions)}") from exc
    inputs[DOCK] = (root / DOCK).read_bytes()
    tools = _catalog(inputs[DOCK], versions)
    lines = content.splitlines(keepends=True)
    changes = []
    names = {name for name, _, _ in tools.values()}

    def update(table, expected):
        if table.keys() != expected.keys():
            raise ValueError(f"{README} 缺少 {sorted(expected.keys() - table.keys())}，"
                             f"多出 {sorted(table.keys() - expected.keys())}")
        for key, fields in expected.items():
            index, positions = table[key]
            parts = _cells(lines[index])
            for field, value in fields.items():
                column = positions[field]
                cell = parts[column]
                match = re.fullmatch(r"\s*(\*\*)?(`)?([^*`<>\[\]]+?)(?(2)`)(?(1)\*\*)\s*", cell)
                if not match:
                    raise ValueError(f"{README}:{index+1} {key} {field} 格式不明确 {cell!r}")
                actual = match[3]
                if actual != value:
                    changes.append(f"{README}:{index+1} {key} {field} 实际 {actual!r}，期望 {value!r}")
                    if field == "模块" and actual in names:
                        raise ValueError(changes[-1] + "。名称属于其他工具，先核对 ID 和说明")
                    if field in ("版本", "模块版本"):
                        pattern = VERSION
                    elif field == "构建产物":
                        pattern = rf"dist/XYTD_(?:CAM_Setup|Recorder)_{VERSION}\.exe"
                    else:
                        pattern = r"[\w +/\-]+"
                    if not re.fullmatch(pattern, actual):
                        raise ValueError(changes[-1] + "。内容超出字段格式，需人工核对")
                    parts[column] = cell[:match.start(3)] + value + cell[match.end(3):]
            lines[index] = "|".join(parts)

    update(components, {
        "CAM 套件": {"版本": app, "构建产物": f"dist/XYTD_CAM_Setup_{app}.exe"},
        "需求采集器": {"版本": rec, "构建产物": f"dist/XYTD_Recorder_{rec}.exe"},
    })
    update(rows, {key: {"模块": name, "分组": group, "模块版本": version}
                  for key, (name, group, version) in tools.items()})
    encoding = "utf-8-sig" if inputs[README].startswith(b"\xef\xbb\xbf") else "utf-8"
    return Plan(inputs, tools, changes, "".join(lines).encode(encoding))


def apply_plan(root: Path, plan: Plan) -> None:
    if not plan.changes:
        return
    target = root / README
    if target.is_symlink():
        raise ValueError(f"{README} 是符号链接，无法安全替换")
    stream = tempfile.NamedTemporaryFile(dir=root, prefix=".README.", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(plan.result)
        for path, original in plan.inputs.items():
            if (root / path).read_bytes() != original:
                raise ValueError(f"{path} 在预览后已变更，请重新核对")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def main(argv=None, root=ROOT) -> int:
    if __package__:
        from .doc_impact import impact_report
    else:
        from doc_impact import impact_report
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="仅写入当前 README 的确定性字段")
    parser.add_argument("--base", help="分析指定提交到 HEAD 的影响")
    parser.add_argument("--reason", help="记录本次无需改说明的人工判断，仅打印")
    args = parser.parse_args(argv)
    try:
        plan = preview(root)
        for change in plan.changes:
            print(change)
        errors = link_errors(root)
        for error in errors:
            print(error)
        print("人工核对项（不判断工艺一致性）")
        for line in impact_report(root, plan.tools, args.base):
            print(line)
        if args.reason:
            print("人工说明：" + args.reason)
        if errors:
            return 1
        if args.write and plan.changes:
            apply_plan(root, plan)
            print(f"已更新 {len(plan.changes)} 个字段")
            return 0
        print(f"README 确定性差异 {len(plan.changes)} 项，未写入")
        return int(bool(plan.changes))
    except (OSError, ValueError, SyntaxError) as exc:
        print(f"文档同步失败：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
