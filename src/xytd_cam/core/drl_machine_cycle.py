"""普通入口独占一次 NC 导出，核对本次 Hook 与实际交付的头尾。"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import os
import sys

from .drl_machine import MACHINE, Source, hundredths, ordered_sizes, proven_size
from .drl_machine_hook import FILENAME, LOCK, _plain, _source, temporary
from .drl_measured import measure, measured_table_digest
from .drl_registration import _lines
from .drl_split import needs_split, split_groups
from .drl_types import TOOL_TYPE_TO_NC
from .drl_verify import _TEXT_FEATURE, _feature_structure
from .drl_verify_tools import _LT_HOLE_PAIRS, _LT_HOLE_ROUNDING_UM, _source_rows, _table_rows
from .drl_via import needs_via, via_groups

_BOUND_PROOF = ContextVar("xytd_drl_bound_proof", default=None)
_LIVE_PAIR = ContextVar("xytd_drl_live_pair", default=None)


def precise_groups(source: str, features: str, layer: str) -> Source:
    """只认本次 TOOL 和图元共同证明的原径。四列凭据中的单位是百分之一微米。"""
    rows = list(_source_rows(source))
    if not features or not any(size != int(size) for size, *_ in rows):
        return ()
    groups, expected = [], Counter()
    for value, shape, plating, subtype, hits, lo, hi in rows:
        if (not 0 < value <= 6000 or value * 100 != int(value * 100) or subtype != "standard"
                or lo or hi or hits <= 0 or plating not in ("plated", "non_plated")):
            return ()
        size = int(value * 100)
        kind = "Plate" if plating == "plated" else "Nplate"
        if not proven_size(size, kind, shape):
            return ()
        groups.append((size, kind, hits, shape))
        expected[value, shape] += hits
    if not {20100, 201000} <= {r[0] for r in groups}:
        return ()
    ordered_sizes(tuple(groups))
    actual = Counter()
    for line in _lines(features, layer):
        if not line.strip() or _TEXT_FEATURE.match(line):
            continue
        body, _, attrs = line.partition(";")
        _, slot, raw, _, oval = _feature_structure(body, attrs, True)
        value = min(oval[:2]) if oval else raw
        if value != int(value):
            actual[value, "slot" if slot or oval else "hole"] += 1
    if actual != Counter({k: n for k, n in expected.items() if k[0] != int(k[0])}):
        return ()
    return tuple(groups)


def check_precise_order(groups: Source, table: str, sizes: list[int]) -> None:
    """两把不同原径可能有相同三位声明，仍须分别验证 NC 刀号和原径。"""
    order = ordered_sizes(groups)
    ranks = {size: i for i, size in enumerate(order, 1)}
    if sizes != [(size + 50) // 100 for size in order]:
        raise ValueError("独立机台原径分刀、刀序或成品声明不一致。")
    remaining = {(n, kind, shape): count for n, kind, count, shape in groups}
    for tool, raw, hits, shape, step, kind in _table_rows(table):
        n = hundredths(raw)
        if not re.fullmatch("[0-9]{1,9}", tool) or ranks.get(n) != int(tool):
            raise ValueError("独立机台原径与 NC 刀号不对应，禁止按成品声明合刀。")
        if shape == "text":
            if n != 40000 or kind != "Nplate":
                raise ValueError("独立机台钻字原径或镀别不符。")
            shape = "hole"
        if (step != ".overlay" or not re.fullmatch("[0-9]{1,10}", hits)
                or remaining.pop((n, kind, shape), None) != int(hits)):
            raise ValueError("独立机台 NC 原径分组重复或孔型、镀别、加工数不符。")
    if remaining:
        raise ValueError("独立机台 NC 原径分组缺失。")


def verify_groups(source: str, features: str, table: str, *, inch_features=None, numbered_tools=None) -> None:
    """逐孔核验通过后核对同批展平原径、分组和加工数，不以成品径代替钻径。"""
    if needs_via(source):
        via_groups(source, features, inch_features, "f01_", numbered_tools, table=table)
    if needs_split(source):
        split_groups(source, features, inch_features, "f01_", numbered_tools, table=table)
    measured = measure(source, features, inch_features, "f01_", numbered_tools, table=table)
    nc, text_count = Counter(), 0
    for _, diameter, hits, shape, _, plating in _table_rows(table):
        if shape == "text":
            text_count = int(hits)
            shape = "hole"  # 展平 TOOL 中钻字为已展开的非镀圆孔。
        nc[Decimal(diameter), shape, plating] += int(hits)

    tools, mapped = Counter(), Counter()
    for raw, shape, plating, _, hits, *_ in _source_rows(source):
        kind = TOOL_TYPE_TO_NC[plating]
        tools[raw, shape] += hits
        size = raw
        # 只复用 verify_drl 已逐图元证明的换算，不让取整掩盖 TOOL 与图元原径冲突。
        if (raw, shape, kind) not in nc:
            if measured and raw == measured.raw and shape == "hole" and kind == "Plate":
                size = measured.nc
            elif shape == "slot" and raw == Decimal("1299.97"):
                size = 1300
            elif shape == "hole" and raw in _LT_HOLE_PAIRS:
                size = _LT_HOLE_PAIRS[raw][1]
            elif shape == "hole" and abs(raw - round(raw)) <= _LT_HOLE_ROUNDING_UM:
                size = round(raw)
        if (size, shape, kind) in mapped:
            raise ValueError(f"展平 TOOL 同径同镀别重复分组，无法确认 {size} µm {shape} 分刀。")
        mapped[size, shape, kind] = hits
    if mapped != nc:
        raise ValueError(f"展平 TOOL 与 NC 刀径、孔型、镀别或加工数不一致：{(mapped - nc).most_common(1)}。")

    actual = Counter()
    for line in _lines(features, "f01_"):
        if not line.strip():
            continue
        if _TEXT_FEATURE.match(line):
            actual[400, "hole"] += text_count
            continue
        body, _, attrs = line.partition(";")
        _, slot, raw, _, oval = _feature_structure(body, attrs, True)
        actual[min(oval[:2]) if oval else raw, "slot" if slot or oval else "hole"] += 1
    if actual != tools:
        raise ValueError(f"展平 TOOL 与同批图元原始钻径、孔型或加工数不一致：{(tools - actual).most_common(1)}。")


def bind_rounds(tools: str, *, precise: Source = ()) -> None:
    """按同次展平 TOOL 建立圆孔刀组。槽孔及非整数微米仍按各自独立的已验边界检查。"""
    groups = list(precise)
    for size, shape, kind, subtype, hits, lo, hi in (() if precise else _source_rows(tools)):
        if (shape != "hole" or kind not in ("plated", "non_plated") or subtype != "standard"
                or lo or hi or hits <= 0 or size != size.to_integral_value()):
            return
        groups.append((int(size), "Plate" if kind == "plated" else "Nplate", hits))
    if not groups:
        return
    base = temporary()
    token = (base / LOCK).read_text("ascii")
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise RuntimeError("独立机台批次锁已变化")
    folder = base / ("xytd_excellon_" + token)
    _plain(folder, True)
    raw = json.dumps(groups).encode("ascii")
    with (folder / "rounds.txt").open("xb") as stream:
        stream.write(raw)
    if _BOUND_PROOF.get() is not None:
        if _BOUND_PROOF.get() != "":
            raise ValueError("独立机台禁止在同批重建 TOOL 凭据")
        _BOUND_PROOF.set(sha256(raw).hexdigest())
        if len(groups[0]) == 5:
            _LIVE_PAIR.set((folder, {}))


def check_optimization(client, directory: Path) -> None:
    """仅查安装回显。席位是否空闲仍由本次实际 NC 生成确认。"""
    report = directory / "xytd_drlopti.txt"
    if os.path.lexists(report):
        raise RuntimeError("drlopti 预检文件已被占用")
    client.checked_com("license", op="installed", name="drlopti", out_file=report.as_posix())
    try:
        ok = (_plain(report, False).st_size < 256
              and re.fullmatch(rb"drlopti[ \t]+[1-9][0-9]*", report.read_bytes().strip()))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"无法核实 drlopti 许可回显：{exc}") from exc
    if not ok:
        raise RuntimeError("未确认 drlopti 许可已安装，已在清孔前停止")
    report.unlink()


def _record(path: Path) -> dict:
    if _plain(path, False).st_size > 4096:
        raise ValueError("Hook 回执过大")
    item = json.loads(path.read_bytes())
    if not isinstance(item, dict):
        raise ValueError("Hook 回执结构异常")
    return item


def pin_measured_receipts(expected: int) -> None:
    """在当前会话的三条 NC 命令分别返回时留存回执，后续不接受整批替换。"""
    live = _LIVE_PAIR.get()
    if live is None:
        return
    folder, prior = live
    _plain(folder, True)
    current = {}
    for path in folder.glob("*.json"):
        if not FILENAME.fullmatch(path.stem):
            raise ValueError("实测配刀回执目录含未识别的文件")
        record = _record(path)
        if record.get("source") != path.stem or record.get("tools") != _BOUND_PROOF.get():
            raise ValueError("实测配刀回执与本次会话或 TOOL 不符")
        current[path.stem] = record
    if (expected != len(prior) + 2 or len(current) != expected
            or any(current.get(k) != v for k, v in prior.items())
            or any(type(r.get("index")) is not int for r in current.values())
            or {r["index"] for r in current.values()} != set(range(1, expected + 1))
            or len({k.split(".")[-1] for k in current}) != 1):
        raise ValueError("实测配刀回执的会话、批次或命令次序发生变化")
    _LIVE_PAIR.set((folder, current))


def _verify(folder: Path, path: Path) -> None:
    # NC 会交替选择展平层与 +1。以调用时写入的序号核对，不依赖目录枚举次序。
    expected = ("f01_", "f01_+1", "f01_", "f01_+1", "f01_", "f01_")
    records, sessions = {}, set()
    source, proof = _source(folder)
    if _BOUND_PROOF.get() is not None and proof != _BOUND_PROOF.get():
        raise ValueError("独立机台配刀凭据与首次写入的 TOOL 不符")
    exact = ordered_sizes(source) if source and len(source[0]) in (4, 5) else []
    live = _LIVE_PAIR.get()
    if source and len(source[0]) == 5 and (not live or live[0] != folder or len(live[1]) != 6):
        raise ValueError("实测圆孔配刀缺少同一批次的分段回执")
    for file in folder.iterdir():
        if file.name == "rounds.txt":
            continue
        if file.name == "failure.json":
            raise ValueError("独立机台收到失败回执")
        name = FILENAME.fullmatch(file.stem)
        if not name or file.suffix != ".json":
            raise ValueError("独立机台回执有未识别的文件")
        sessions.add(name[1])
        data = _record(file)
        if live and live[1].get(file.stem) != data:
            raise ValueError("实测配刀回执与 NC 命令返回时的记录不符")
        if data.get("tools") != proof:
            raise ValueError("独立机台配刀凭据与同次展平 TOOL 不符")
        if exact and (data.get("exact") != exact or any(type(n) is not int for n in data["exact"])
                      or data.get("sizes") != [(n + 50) // 100 for n in exact]):
            raise ValueError("独立机台配刀或输出回执与 TOOL 原径不符")
        index = data.get("index")
        if type(index) is not int or not 1 <= index <= len(expected) or index in records:
            raise ValueError("独立机台回执序号无效或重复")
        hook = data.get("hook")
        if hook != ("out_file" if index == len(expected) else "set_table") or data.get("ncset") != expected[index - 1]:
            raise ValueError(f"独立机台第 {index} 次回执的 Hook 或 NC Set 顺序不符")
        blocks = data.get("blocks")
        sizes = data.get("sizes")
        if (data.get("source") != file.stem
                or not isinstance(sizes, list) or not sizes or any(type(v) is not int or v <= 0 for v in sizes)
                or not isinstance(blocks, list) or len(blocks) != (1 if hook == "set_table" else 2)
                or not all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v)
                           for v in (data.get("input"), *blocks))):
            raise ValueError("独立机台回执内容异常")
        records[index] = data
    if len(sessions) != 1 or len(records) != len(expected):
        raise ValueError("须取得同一 Genesis 会话的五次配刀和唯一输出回执")
    tables = [records[i] for i in range(1, len(expected))]
    if live and tables[0]["blocks"] != [measured_table_digest(source)]:
        raise ValueError("实测配刀表与同批 TOOL 独立复算结果不一致")
    result = records[len(expected)]
    sizes = result["sizes"]
    if (any(t["sizes"] != sizes for t in tables)
            or len({t["blocks"][0] for t in tables}) != 1):
        raise ValueError("独立机台多次配刀或输出刀组不一致")
    inputs = [t["input"] for t in tables]
    if inputs[0] == inputs[1] or inputs != inputs[:2] * 2 + inputs[:1]:
        raise ValueError("独立机台配刀回执的 NC Set 输入摘要不一致")
    raw = path.read_bytes()
    end = raw.index(b"G93X0Y0\r\n") + len(b"G93X0Y0\r\n")
    if [int(a) * 1000 + int(b) for a, b in re.findall(rb"T\d{2}C(\d+)\.(\d{3})\r\n", raw[:end])] != sizes:
        raise ValueError("独立机台回执与成品刀径不一致")
    if [sha256(b).hexdigest() for b in (raw[:end], raw[-5:])] != result["blocks"]:
        raise ValueError("独立机台分块与成品不一致")


def _cleanup(folder: Path, lock: Path, token: str) -> None:
    if _plain(lock, False).st_size != 32 or lock.read_text("ascii") != token:
        raise RuntimeError("独立机台批次锁已变化，保留现场")
    _plain(folder, True)
    files = list(folder.iterdir())
    for file in files:
        if file.name not in ("failure.json", "rounds.txt") and not (file.suffix == ".json" and FILENAME.fullmatch(file.stem)):
            raise ValueError(f"回执目录有未知文件，保留现场 {folder}")
        _plain(file, False)
    for file in files:
        file.unlink()
    folder.rmdir()
    lock.unlink()


@contextmanager
def machine_cycle(machine: str, export_dir: Path, filenames: tuple[str, ...]):
    if machine != MACHINE:
        yield
        return
    # 必须在清孔前锁定。崩溃遗留锁或另一编辑页占用均不能自动接管。
    token = os.urandom(16).hex()
    try:
        base = temporary()
        lock = base / LOCK
        folder = base / ("xytd_excellon_" + token)
        folder.mkdir()
        try:
            with lock.open("x", encoding="ascii") as stream:
                stream.write(token)
        except OSError:
            folder.rmdir()
            raise
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"独立机台临时目录或批次锁不可用，先核实在途导出与残留：{exc}") from exc
    failure = folder / "failure.json"
    binding = _BOUND_PROOF.set("")
    live = _LIVE_PAIR.set(None)
    try:
        yield
        _plain(folder, True)
        _verify(folder, export_dir / filenames[0])
    except (OSError, ValueError, RuntimeError, EOFError) as exc:
        if failure.exists():
            try:
                _plain(folder, True)
                reason = _record(failure).get("error", "未知错误")
            except (OSError, ValueError) as detail:
                reason = f"回执读取异常 {detail}"
            raise RuntimeError(f"{exc}。独立机台 Hook 拒绝输出：{reason}") from exc
        raise
    finally:
        _LIVE_PAIR.reset(live)
        _BOUND_PROOF.reset(binding)
        original = sys.exception()
        try:
            _cleanup(folder, lock, token)
        except (OSError, ValueError, RuntimeError) as exc:
            prefix = f"{original}。" if original is not None else ""
            raise RuntimeError(f"{prefix}独立机台收尾失败，核实 {folder} 与 {lock}：{exc}") from exc
