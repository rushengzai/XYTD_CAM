"""为新钻带批次生成单文件 phase.py。只替换已知盘库函数，不运行输入，不覆盖文件。"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

# 已核对两种旧版（首段、续段）共用的完整 catalog 函数，不含批次号或工单数据。
_LEGACY = "c1e56cd45eff0a3e3311dfc967af0218eed09ce79c6eee594a31a31df8194120"
_ENGINE = Path(__file__).with_name("drl_job_inventory.py")

# 每一段均由外部控制器单独授权、启动和封存。禁止传入上一进程的缓存。
_HOOK = '''
_job_scan = None

def catalog(suffix):
    import time
    global _job_scan
    check(rid in (APPLY, RUN, RESTORE) and suffix in ("before", "after"), "inventory phase")
    if suffix == "before":
        check(_job_scan is None, "duplicate inventory start")
        _job_scan = Inventory(db)
    check(_job_scan is not None and _job_scan.db == db.absolute(), "inventory order or root")
    completed = False
    try:
        started = time.perf_counter()
        full = suffix == "before" or rid == RESTORE
        result = _job_scan.snapshot(full=full)
        cost = round((time.perf_counter() - started) * 1000)
        counts = _job_scan.stats
        check(counts["hashed"] + counts["reused"] == counts["files"], "inventory count")
        check(not full or not counts["reused"], "inventory requires full read")
        dump(r / "records" / ("jobs_" + suffix + ".json"), result)
        dump(r / "records" / ("inventory_" + suffix + ".json"),
             dict(phase=rid, when=suffix, full=full, jobs=len(result), elapsed_ms=cost, **counts))
        print("INVENTORY", suffix, len(result), flush=True)
        completed = True
        return result
    finally:
        if suffix == "after" or not completed:
            _job_scan.close()
            _job_scan = None
'''


def _bindings(tree):
    names = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names[node.name] = None
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                key = item.asname or item.name.split(".")[0]
                names[key] = (getattr(node, "module", None), item.name, getattr(node, "level", 0))
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for n in ast.walk(node):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    names[n.id] = None
    return names


def instrument_phase(source: bytes) -> bytes:
    """在新介质签发及独立重建时各调用一次。旧代码有变化时拒绝变换。"""
    text = source.decode("utf-8")
    tree = ast.parse(text)
    entries = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "catalog"]
    if len(entries) != 1 or entries[0].decorator_list:
        raise ValueError("需要唯一、未装饰的旧版 catalog")
    catalog = entries[0]
    body = ast.get_source_segment(text, catalog).replace("\r\n", "\n")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != _LEGACY:
        raise ValueError("未知盘库版本，拒绝自动替换")
    required = ("proof=catalog(when)", "inventory(items,st,'before')",
                "inventory(items,after,'after')", "inventory(items,end,'after')")
    if any(text.count(call) != 1 for call in required):
        raise ValueError("缺少已核对的部署、运行或撤回检查点")
    engine = _ENGINE.read_text("utf-8").replace("from __future__ import annotations\n", "")
    injected = engine.rstrip() + "\n" + _HOOK
    original, added = _bindings(tree), _bindings(ast.parse(injected))
    shared = (original.keys() & added.keys()) - {"catalog"}
    if any(added[k] is None or original[k] != added[k] for k in shared):
        raise ValueError("盘库模块与阶段脚本名称冲突")
    lines = text.splitlines(keepends=True)
    result = "".join(lines[:catalog.lineno - 1]) + injected + "".join(lines[catalog.end_lineno:])
    compile(result, "phase.py", "exec")
    return result.encode("utf-8")


def create_phase(folder: Path, source: bytes) -> str:
    """新批次签发前使用，独占新建并回读，返回待锁定的脚本摘要。"""
    target = folder / "phase.py"
    payload = instrument_phase(source)
    with target.open("xb") as stream:
        stream.write(payload)
    if target.read_bytes() != payload:
        raise OSError("阶段脚本写后核验失败")
    return hashlib.sha256(payload).hexdigest()
