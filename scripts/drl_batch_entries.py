"""生成钻带新批、续测的独立离线入口。输入是本批的草稿，只生成脚本，不签发介质。"""

from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import re
from pathlib import Path
from textwrap import indent

if __package__:
    from . import drl_inventory_phase as phase
else:
    import drl_inventory_phase as phase

FIRST = ("station_build.py", "media_guard.py")
RESUME = ("resume_build.py", "resume_media.py")
FILES = FIRST + RESUME


def _need(condition, message):
    if not condition:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _one(seq, name):
    values = list(seq)
    _need(len(values) == 1, f"缺失或重复的入口锚点 {name}")
    return values[0]


def _constant(tree, name):
    return _one((node for node in tree.body if isinstance(node, ast.Assign) and len(node.targets) == 1
                 and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name), name)


def _function(tree, name):
    return _one((node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name), name)


def _catalog(station):
    check = ast.literal_eval(_constant(ast.parse(station), "DBCHECK").value)
    func = _function(ast.parse(check), "catalog")
    text = ast.get_source_segment(check, func).replace("\r\n", "\n")
    _need(not func.decorator_list and _sha(text.encode()) == phase._LEGACY, "未知的原版盘库代码")
    return text


# 包装函数由每个入口独立携带。生成后既不导入工作树，也不依赖后续版本的优化器。
_NORMALIZE = '''
    block = (_FROZEN.rstrip() + "\\n" + _HOOK).encode("utf-8")
    if block in raw:
        if raw.count(block) != 1:
            raise ValueError("重复内嵌盘库")
        # 已优化首批的续测只重建核对，不重复注入，也不信任版本字符串。
        original = raw.replace(block, _CATALOG + b"\\n")
        if instrument_phase(original) != raw:
            raise ValueError("盘库重建不一致")
        return raw
    if require:
        raise ValueError("缺少冻结的优化盘库")
    return instrument_phase(raw)
'''


def _frozen_helper(station):
    # 将实际生成器和经核验的原版函数一起冻结，支持普通账户 python -I -B -S。
    engine = phase._ENGINE.read_text("utf-8").replace("from __future__ import annotations\n", "")
    source = inspect.getsource(phase.instrument_phase)
    read_engine = '_ENGINE.read_text("utf-8").replace("from __future__ import annotations\\n", "")'
    _need(source.count(read_engine) == 1, "生成器变动，请重新核对冻结方式")
    source = source.replace(read_engine, "_FROZEN")
    code = ("def _inventory_output(raw, *, require=False):\n"
            "    import ast, hashlib\n"
            f"    _CATALOG = {_catalog(station).encode()!r}\n"
            f"    _LEGACY = {phase._LEGACY!r}\n"
            f"    _FROZEN = {engine!r}\n"
            f"    _HOOK = {phase._HOOK!r}\n"
            + indent(inspect.getsource(phase._bindings) + "\n" + source, "    ") + _NORMALIZE)
    compile(code, "<frozen inventory>", "exec")
    return code


_ADMIT = "    _inventory_output(phase, require=True)\n"
_BEFORE = "    _inventory_output(body, require=True)\n"
_AFTER = "    need((P/'phase.py').read_bytes()==body, 'phase readback')\n"


def _wire(name, raw, helper):
    text = raw.decode("utf-8")
    if "_inventory_output" not in text:
        return _insert(name, text, helper)
    # 允许把已接线模板用作下一批草稿。先恢复接线前的文本，再独立重建并逐字节核对。
    _need(text.count(helper + "\n") == 1, "已接入的盘库代码缺失、重复或不匹配")
    plain = text.replace(helper + "\n", "")
    for line in (_ADMIT, _BEFORE, _AFTER):
        plain = plain.replace(line, "")
    plain = re.sub(r"(?m)^    return _inventory_output\((.*)\)$", r"    return \1", plain)
    _need("_inventory_output" not in plain and _insert(name, plain, helper) == raw, "入口接线核验失败")
    return raw


def _insert(name, text, helper):
    tree = ast.parse(text)
    target = dict(zip(FILES, ("phase", "admission", "render_phase", "guest")))[name]
    func = _function(tree, target)
    _need(not func.decorator_list, "入口不允许装饰器")
    lines = text.splitlines(keepends=True)
    if name == "media_guard.py":
        read = _one((node for node in func.body if isinstance(node, ast.Assign) and
                     ast.unparse(node) == "phase = pinned(ROOT / FILES[0], phase_hash)"), "phase hash")
        lines.insert(read.end_lineno, _ADMIT)
    else:
        ret = _one((n for n in ast.walk(func) if isinstance(n, ast.Return)), target + " return")
        _need(ret is func.body[-1] and ret.lineno == ret.end_lineno, "阶段返回结构改变")
        expression = ast.get_source_segment(text, ret.value)
        if name == "resume_media.py":
            _need(isinstance(ret.value, ast.Call) and isinstance(ret.value.func, ast.Attribute)
                  and ret.value.func.attr == "encode", "续测重建返回结构改变")
            admit = ast.unparse(_function(tree, "admit"))
            _need("phase = guest(" in admit and "read_bytes() == phase" in admit, "缺少独立续测核验")
        else:
            _need(ast.unparse(ret.value) == "s.encode('utf8')", "阶段返回值改变")
            issue = _function(tree, "issue")
            make = _one((node for node in issue.body if isinstance(node, ast.Assign) and
                         ast.unparse(node).startswith(f"body = {target}(")), "阶段生成")
            save = _one((node for node in issue.body if isinstance(node, ast.Expr) and
                         ast.unparse(node) == "create(P / 'phase.py', body)"), "阶段写入")
            _need(func.end_lineno < make.lineno < save.lineno and save.lineno == save.end_lineno,
                  "阶段入口顺序不符")
            lines[save.lineno - 1] = _BEFORE + lines[save.lineno - 1] + _AFTER
        lines[ret.lineno - 1] = f"    return _inventory_output({expression})\n"
    lines.insert(func.lineno - 1, helper + "\n")
    result = "".join(lines).encode()
    compile(result, name, "exec")
    return result


def _pin(data, key):
    value = ast.literal_eval(_constant(ast.parse(data), key).value)
    _need(isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value),
          f"无效摘要 {key}")
    return value


def compile_entries(drafts: dict[str, bytes], *, mode="both") -> dict[str, bytes]:
    """返回完整的入口与对应签发校验器。保留批次自己的锁、白名单和核验顺序。"""
    _need(mode in ("new", "resume", "both"), "未知入口")
    wanted = {"new": FIRST, "resume": RESUME, "both": FILES}[mode]
    helper = _frozen_helper(drafts["station_build.py"])
    compiled = {name: _wire(name, drafts[name], helper) for name in wanted}
    if mode != "new":
        _need(_pin(drafts["resume_build.py"], "ISSUE") == _pin(drafts["resume_media.py"], "FIRST"),
              "续测生成和复核绑定的首批签发记录不同")
        original = drafts["media_guard.py"]
        expected = _pin(drafts["resume_media.py"], "GUARD")
        if expected != _sha(original):
            # 分开准备时，仅认可从原草稿确定性生成且与在用首批逐字节相同的校验器。
            prior = drafts.get("guard_draft", b"")
            _need(mode == "resume" and expected == _sha(prior)
                  and _wire("media_guard.py", prior, helper) == original, "续测未绑定实际首批校验器")
        text = compiled["resume_media.py"].decode()
        pin = _constant(ast.parse(text), "GUARD")
        lines = text.splitlines(keepends=True)
        bound = compiled.get("media_guard.py", original)
        lines[pin.lineno - 1:pin.end_lineno] = [f"GUARD={_sha(bound)!r}\n"]
        compiled["resume_media.py"] = "".join(lines).encode()
        compile(compiled["resume_media.py"], "resume_media.py", "exec")
    return compiled


def _directory(path):
    path = Path(path).absolute()
    _need(path.is_dir() and path.resolve(strict=True) == path, "入口目录不存在或为链接")
    return path


def _read(path):
    _need(path.is_file() and path.resolve(strict=True) == path and path.stat().st_nlink == 1,
          f"草稿文件无效 {path.name}")
    return path.read_bytes()


def _fresh(folder, inputs):
    _need(not any(folder.is_relative_to(path) for path in inputs), "入口输出须独立于现有批次和草稿")
    _need(not any(folder.iterdir()), "只向新建空目录写入入口")
    markers = ("*_issued.json", "*interrupted*.json", "sealed_results.json", "EVIDENCE.json", "SHA256.txt")
    for parent in folder.parents:
        if parent in (parent.parent, Path(__file__).resolve().parents[1]) or parent.name.casefold() == "xytd_drl_lab":
            break
        _need(not any(any(parent.glob(pattern)) for pattern in markers), "禁止在已签发或封存批次下写入")


def publish(drafts: Path, folder: Path, *, mode="both", first: Path | None = None):
    """仅以独占新建方式写入。先生成并检查全部脚本，避免覆盖原批次。"""
    drafts, folder = _directory(drafts), _directory(folder)
    _need((first is not None) == (mode == "resume"), "仅单独续测需要原首批入口")
    if first is not None:
        first = _directory(first)
    _fresh(folder, [drafts, first] if first else [drafts])
    inputs = {name: _read(drafts / name) for name in (FIRST if mode == "new" else RESUME if first else FILES)}
    if first is not None:
        inputs.update({name: _read(first / name) for name in FIRST})
        if (drafts / "media_guard.py").is_file():
            inputs["guard_draft"] = _read(drafts / "media_guard.py")
    result = compile_entries(inputs, mode=mode)
    for name, data in result.items():
        with (folder / name).open("xb") as stream:
            stream.write(data)
        _need(_read(folder / name) == data, f"入口写后核验失败 {name}")
    return {name: _sha(data) for name, data in result.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drafts", type=Path, help="本批次的入口和签发校验器草稿目录")
    parser.add_argument("output", type=Path, help="未签发的新目录")
    parser.add_argument("--mode", choices=("both", "new", "resume"), default="both")
    parser.add_argument("--first", type=Path, help="单独准备续测时只读使用的首批入口目录")
    opts = parser.parse_args()
    for name, digest in publish(opts.drafts, opts.output, mode=opts.mode, first=opts.first).items():
        print(name, digest)


if __name__ == "__main__":
    main()
