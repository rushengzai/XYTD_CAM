"""钻带核验的本地证据留存与离线只读复核。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from .basics import DrlFile, parse_drl
from .compare import DrillFinding, DrillReport, ReviewFindings, feature_context, feature_group
from .drl_machine import MACHINE, MEASURED_PAIRS, Source, ordered_sizes
from .machine_runtime import check_precise_order, precise_groups, verify_groups
from .measured import measure, needs_split, needs_via, split_groups, via_groups
from .registration import (
    DrillRegistration, DrillRepeat, _PER_MM, _axis_ticks, _is_canned_text_dot, _lines, _lt_um,
    _is_zero_length_tail_line, _non_plated_text,
)
from .selection import (
    DUAL_UNIT_MACHINES, PROTOTYPE_MACHINE, _invalid_component, check_xytd_scope, is_empty_drill_layer,
)
from .verify import (
    _canonical_layer_variable, _feature, _feature_structure, _split_feature_body, _text_points,
    has_drill_text, preflight_drill_features, verify_drl,
)
from .verify_tools import _LT_HOLE_ROUNDING_UM, _LT_PLATED_300, _source_rows


# 只在本机保留核验未通过的同批证据。隔离文件不使用生产扩展名，不参与分拣和诊断包。
_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{12}")
_LABEL = "复核编号 "
_MANIFEST = "manifest.json"
_REPORT = "report.txt"
_LEVELS = {"error", "review", "equivalent"}


@dataclass
class ReviewLayer:
    name: str
    stage: str
    features: str = ""
    inch_features: str | None = None
    source_tools: str = ""
    table: str = ""
    font: bytes = b""
    normalized: tuple[str, ...] = ()
    repeat: DrillRepeat | None = None
    data: bytes | None = None
    findings: list[DrillFinding] = field(default_factory=ReviewFindings)
    numbered_tools: tuple[str, str] | None = None

    def reject(self, reason: str) -> None:
        if not any(row.level != "equivalent" for row in self.findings):
            self.findings.append(DrillFinding("review", reason))

    def explain(self, reason: str) -> str:
        """短首错已有对应的详细定位时直接展开，避免在同一弹窗重复两次。"""
        return next((f.message for f in self.findings if f.level != "equivalent"
                     and f.message.startswith(reason) and len(f.message) <= 320), reason)


def _root() -> Path:
    # 成品 Runner 由 Genesis 启动，不能假定继承工作台的日志或偏好覆盖。
    parent = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "XYTD_CAM"
    if getattr(sys, "frozen", False):
        suite = Path(sys.executable).resolve().parent
        if (suite.parent.name.casefold() == "tools" and (suite.parent.parent / "XYTD_Dock.exe").is_file()):
            suite = suite.parent.parent
        elif suite.name.casefold() == "xytd_runner" and (suite.parent / "XYTD_Dock.exe").is_file():
            suite = suite.parent
        if sys.argv[1:2] != ["--dev-src"] and not (suite / "install_config.json").is_file():
            parent = suite  # 未安装的独立成品与试验副本各自留证。
    elif (prefs := os.environ.get("XYTD_THEME_PREFS_PATH")) and not os.environ.get("XYTD_DEV_SRC"):
        parent = Path(prefs).parent
    return parent.absolute() / "drl_reviews"


def check_review_destination(target: Path, files: tuple[Path, ...] = ()) -> None:
    """正式交付与本机复核必须双向隔离，分拣后的目录也可能指向已有留档。"""
    root = _root().resolve()
    for directory in {target, *(path.parent for path in files)}:
        resolved = directory.resolve()
        if root.is_relative_to(resolved) or resolved.is_relative_to(root):
            raise ValueError("隔离目录与本批交付目录重叠，请调整输出目录。")


def review_id(message: str) -> str:
    matches = [line[len(_LABEL):] for line in message.splitlines() if line.startswith(_LABEL)]
    return matches[0] if len(matches) == 1 and _ID.fullmatch(matches[0]) else ""


def _directory(path: Path) -> Path:
    if not path.is_dir() or path.resolve() != path or path.is_junction() or path.is_symlink():
        raise ValueError("隔离目录不存在或不是独立本地目录。")
    return path


def review_directory(identifier: str) -> Path:
    if not _ID.fullmatch(identifier):
        raise ValueError("钻带复核编号无效。")
    return _directory(_directory(_root()) / identifier)


def list_reviews() -> tuple[str, ...]:
    root = _root()
    if not root.exists():
        return ()
    return tuple(sorted((p.name for p in _directory(root).iterdir()
                         if _ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink() and not p.is_junction()),
                        reverse=True))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _read(path: Path, expected: str = "") -> bytes:
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"隔离文件不是独立普通文件，已停止复核。{path.name}")
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError("隔离文件在读取前已变化。")
        data = stream.read()
    after = path.lstat()
    if (not os.path.samestat(before, after) or before.st_size != len(data) or after.st_nlink != 1
            or before.st_mtime_ns != after.st_mtime_ns or (expected and _sha(data) != expected)):
        raise ValueError(f"隔离文件已变化，请核对原始记录。{path.name}")
    return data


def _files(inputs: list[ReviewLayer], report: str) -> Iterator[tuple[str, bytes]]:
    yield _REPORT, report.encode("utf-8")
    for i, row in enumerate(inputs, 1):
        if row.data is not None:
            yield f"{i:04d}.drl.bin", row.data
        if row.font:
            yield f"{i:04d}.font.bin", row.font
        yield f"{i:04d}.json", _json({
            "name": row.name, "stage": row.stage, "features": row.features, "inch_features": row.inch_features,
            "source_tools": row.source_tools, "table": row.table, "normalized": row.normalized,
            "repeat": asdict(row.repeat) if row.repeat is not None else None,
            **({"numbered_tools": row.numbered_tools} if row.numbered_tools is not None else {}),
        })


def store_review(metadata: dict, rows: list[ReviewLayer], report: str, target: Path) -> str:
    # 先按实际落盘类型核对，再创建目录，避免发布一条无法打开的记录。
    try:
        metadata = json.loads(_json(metadata))
        if not rows or metadata["level"] not in _LEVELS:
            raise ValueError("隔离图层或等级无效。")
        _check_batch(metadata, rows)
    except (KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError("隔离批次信息不完整。") from exc
    root = _root()
    check_review_destination(target)
    if root.resolve() != root:
        raise ValueError("隔离目录包含重定向，已停止保存。")
    root.mkdir(parents=True, exist_ok=True)
    _directory(root)
    # 私有新目录先逐件复读，最后一次改名才列入索引。保存中断会保留未完成目录供排查。
    folder = Path(tempfile.mkdtemp(prefix="pending_", dir=root))
    hashes = {}

    def store(name: str, data: bytes) -> str:
        path = folder / name
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        expected = _sha(data)
        _read(path, expected)
        return expected

    for name, data in _files(rows, report):
        hashes[name] = store(name, data)
    date = datetime.now().strftime("%Y%m%d-%H%M%S")
    manifest = _json(dict(schema=1, created=date, batch=metadata, files=hashes, count=len(rows), nonce=folder.name))
    identifier = date + "-" + store(_MANIFEST, manifest)[:12]
    destination = root / identifier
    if destination.exists():
        raise ValueError("隔离编号重复，已保留原记录。")
    folder.rename(destination)
    read_review(identifier)
    return identifier


def _layer(folder: Path, hashes: dict, i: int) -> ReviewLayer:
    name = f"{i:04d}"
    info = json.loads(_read(folder / (name + ".json"), hashes[name + ".json"]))
    for key in ("name", "stage", "features", "source_tools", "table"):
        if not isinstance(info[key], str):
            raise ValueError("隔离图层数据类型无效。")
    if info["inch_features"] is not None and not isinstance(info["inch_features"], str):
        raise ValueError("隔离图层英寸记录类型无效。")
    if info["stage"] not in ("preflight", "export", "verify"):
        raise ValueError("无法识别钻带隔离阶段。")
    if not isinstance(info["normalized"], list) or not all(isinstance(s, str) for s in info["normalized"]):
        raise ValueError("无法识别钻字孔规范记录。")
    info["normalized"] = tuple(info["normalized"])
    if "numbered_tools" in info:
        pair = info["numbered_tools"]
        if not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(v, str) for v in pair):
            raise ValueError("原编号 TOOL 双单位记录无效。")
        info["numbered_tools"] = tuple(pair)
    if (repeat := info["repeat"]) is not None:
        for key in ("normalized_canned_text", "converted_sources", "converted_pads"):
            values = repeat.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError("拼板钻字转换证据无效。")
            repeat[key] = tuple(values)
        info["repeat"] = DrillRepeat(**repeat)
    data = name + ".drl.bin"
    font = name + ".font.bin"
    return ReviewLayer(**info, data=_read(folder / data, hashes[data]) if data in hashes else None,
                       font=_read(folder / font, hashes[font]) if font in hashes else b"")


def _check_batch(batch: dict, rows: list[ReviewLayer]) -> None:
    # 不靠字符串的真假或错误的机台拼写决定是否需要同次英寸证据。
    machine = batch["machine"]
    layers, bounds = batch["layers"], batch["bounds"]
    if (not isinstance(layers, list) or not layers
            or not all(isinstance(v, str) and v.strip() and not re.search(r"[,=\r\n\0]", v)
                       for v in (batch["job"], batch["step"], machine, *layers))
            or machine != machine.strip() or _invalid_component(machine) or machine.casefold() == PROTOTYPE_MACHINE
            or (machine.casefold() in DUAL_UNIT_MACHINES and machine not in DUAL_UNIT_MACHINES)
            or len({v.strip().casefold() for v in layers}) != len(layers)
            or len({row.name for row in rows}) != len(rows) or any(row.name not in layers for row in rows)
            or not isinstance(bounds, list) or len(bounds) != 4
            or not all(isinstance(v, str) and v.strip() for v in (*bounds, batch["sx"], batch["sy"]))
            or type(batch["angle"]) is not int or batch["angle"] not in (0, 90, 180, 270)
            or type(batch.get("panel", False)) is not bool
            or not all(type(batch[k]) is bool for k in ("mirror", "complete", "dedup"))):
        raise ValueError("隔离件图层清单、机台或注册信息不符，无法确认本批加工内容。")
    if machine == MACHINE:
        check_xytd_scope(batch["job"], batch["step"], layers, batch["angle"], batch["mirror"],
                         float(batch["sx"]), float(batch["sy"]))


def read_review(identifier: str) -> tuple[Path, dict, list[ReviewLayer], str]:
    folder = review_directory(identifier)
    raw = _read(folder / _MANIFEST)
    if _sha(raw)[:12] != identifier[-12:]:
        raise ValueError("隔离清单与复核编号不符，不能使用这份数据。")
    try:
        manifest = json.loads(raw)
        count, hashes, batch = manifest["count"], manifest["files"], manifest["batch"]
        if (type(manifest["schema"]) is not int or manifest["schema"] != 1 or manifest["created"] != identifier[:15]
                or type(count) is not int or not isinstance(hashes, dict) or not 0 < count <= len(hashes)
                or batch["level"] not in _LEVELS):
            raise ValueError("隔离清单版本或内容无效。")
        expected = {_REPORT, *(f"{i:04d}.json" for i in range(1, count + 1))}
        optional = {f"{i:04d}.{suffix}.bin" for i in range(1, count + 1) for suffix in ("drl", "font")}
        if (not expected <= hashes.keys() <= expected | optional
                or not all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values())
                or {p.name for p in folder.iterdir()} != hashes.keys() | {_MANIFEST}):
            raise ValueError("隔离文件清单不完整或包含额外文件，不能据此确认加工结果。")
        report = _read(folder / _REPORT, hashes[_REPORT]).decode("utf-8")
        rows = [_layer(folder, hashes, i) for i in range(1, count + 1)]
        _check_batch(batch, rows)
        return folder, batch, rows, report
    except (KeyError, TypeError, AttributeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("隔离清单或图层证据损坏，已停止复核。") from exc


# 钻带的本地只读复核。与在线入口共用同一逐孔核验器，不依赖 Genesis、当前工单或输出目录。
__all__ = ["ReviewReport", "list_reviews", "load_review", "review_directory", "review_id"]

logger = logging.getLogger(__name__)
_LABELS = {"error": "确认异常", "review": "待人工复核", "equivalent": "核验通过"}


@dataclass(frozen=True)
class ReviewReport:
    level: str
    text: str
    directory: Path


def _level(rows: list[ReviewLayer]) -> str:
    levels = {finding.level for row in rows for finding in row.findings}
    if "error" in levels:
        return "error"
    if "review" in levels or not rows or any(row.stage != "verify" for row in rows):
        return "review"
    return "equivalent"


def registration_risk(registration: DrillRegistration, machine: str, *, fractional: bool = False,
                      panel: bool = False) -> str:
    """提前识别 LT 按原框定位与规格按涨缩后框定位的歧义。绝不用于补偿坐标。"""
    reg = registration
    if machine not in DUAL_UNIT_MACHINES:
        return ""
    x, y, width, height = reg.profile_bounds
    if not (reg.angle or reg.mirror):
        # 本轮拼板原生 LT 同版对照在涨缩后扣除了未涨缩左下角。只识别风险，不改注册。
        if not (panel or machine == MACHINE) or not (x or y) or (max(abs(x), abs(y)) * 1000 < 1 and not fractional):
            return ""
        dx, dy = (format((-v * 1000).normalize(), "f") if v else "0" for v in (x, y))
        label = "XYTD" if machine == MACHINE else "LT"
        return (f"{label} 拼板 Profile 左下角 X={x} Y={y} mm，0° 不镜像时基准可能相差 X={dx} Y={dy} µm。"
                f"请核对拼板原点和同版 {label} 注册依据，不要平移补偿。")
    original = reg._orient(x, y, width, height)
    scaled = reg._orient(x, y, reg.width, reg.height)
    delta = tuple((a - b) * 1000 for a, b in zip(original, scaled))
    # 原点平移相差至少一个完整输出单位时，清孔不能消除该风险。最终逐点比较仍零容差。
    if not any(delta) or (max(map(abs, delta)) < 1 and not fractional):
        return ""
    dx, dy = (format(value.normalize(), "f") for value in delta)
    return (f"LT 涨缩叠加 {reg.angle}°、{'镜像' if reg.mirror else '不镜像'}时，原框与涨缩后框的"
            f"定位基准相差 X={dx} Y={dy} µm（原框减涨缩后框）。请核对同版 LT 注册原点与变换顺序，"
            "不要平移补偿。")


class _OriginDifference(ValueError):
    """每个坐标的试算值不同，但属于同一个基准问题。"""


class _OriginCheck:
    """仅预警。将同一源点分别按既有规格和现场观察到的原框算法正算，不接触成品。"""

    def __init__(self, registration: DrillRegistration):
        self.reg = registration
        self.width, self.height = (v * _PER_MM for v in registration.profile_bounds[2:])

    def lt_point(self, x, y):
        reg = self.reg
        expected = reg.lt_point(x, y)
        x0, y0 = reg.profile_bounds[:2]
        raw = reg._orient(x * reg.x_scale - x0 * _PER_MM, y * reg.y_scale - y0 * _PER_MM,
                          self.width, self.height)
        trial = tuple(_lt_um(int(tick)) for tick in raw)
        if trial != expected:
            if x0 or y0:
                raise _OriginDifference(f"按源坐标试算 X={expected[0]} Y={expected[1]} µm，"
                                        f"按外框左下角试算 X={trial[0]} Y={trial[1]} µm。")
            raise _OriginDifference(f"涨缩后框试算 X={expected[0]} Y={expected[1]} µm，"
                                    f"原框试算 X={trial[0]} Y={trial[1]} µm。")
        return expected

    def _paired_xy(self, mx, my, ix, iy):
        points = {self.lt_point(x, y) for x in _axis_ticks(mx, ix) for y in _axis_ticks(my, iy)}
        if len(points) != 1:
            raise ValueError("双单位坐标存在多个加工位置。")
        return points.pop()


def _source_geometry(line):
    """仅供源层刀型统计和基准试算。保留线的两端和原槽刀，排除已确认的尾孔标记。"""
    if ".drill_first_last=last" in line:
        body, _, attrs = line.partition(";")
        if _is_zero_length_tail_line(_split_feature_body(body)[0], attrs):
            return body + ";" + attrs.replace(".drill_first_last=last", "")
    return line


def _preflight_text_sizes(features, layer, rows):
    """只有同径全部图元与刀表分组逐项吻合的钻字才可豁免原径配刀检查。"""
    expected, actual, other = Counter(), Counter(), set()
    for size, shape, plating, _, hits, *_ in rows:
        if size != int(size):
            if shape == "slot" or (shape, plating) == ("hole", "non_plated"):
                expected[size, shape] += hits
            else:
                other.add(size)
    if not expected or not features:
        return set()
    for line in _lines(features, layer):
        if not line.strip() or has_drill_text(line):
            continue
        body, _, attrs = line.partition(";")
        parts, slot, raw, _, oval = _feature_structure(body, attrs, True)
        if slot and _is_canned_text_dot(parts, attrs):
            actual[raw, "slot"] += 1
        elif not slot and not oval and _non_plated_text(attrs):
            actual[raw, "hole"] += 1
        else:
            other.add(min(oval[:2]) if oval else raw)
    other.update(key[0] for key in actual.keys() | expected.keys() if actual[key] != expected[key])
    return {size for size, _ in actual if size not in other}


def check_xytd_tools(source: str, features: str = "", layer: str = "f01_", *,
                     inch_features=None, numbered_tools=None, preflight=False) -> Source:
    """NC 可合并不同子类型，须在配刀前分别核实源层及实际展平层的 TOOL。"""
    if needs_via(source):
        return via_groups(source, features, inch_features, layer, numbered_tools, preflight=preflight)
    rows = list(_source_rows(source))
    geometry = features
    if preflight and ".drill_first_last=last" in features and any(size != int(size) for size, *_ in rows):
        geometry = "".join(map(_source_geometry, features.splitlines(keepends=True)))
    text_sizes = _preflight_text_sizes(geometry, layer, rows) if preflight else set()
    if needs_split(source) and Decimal("250.09") not in text_sizes:
        return split_groups(source, features, inch_features, layer, numbered_tools, preflight=preflight)
    if not text_sizes or any(size * 100 in MEASURED_PAIRS and size not in text_sizes for size, *_ in rows):
        measured = measure(source, features, inch_features, layer, numbered_tools, preflight=preflight)
        if measured:
            return measured.groups
    proof = precise_groups(source, geometry, layer) if geometry else ()
    for index, (size, shape, plating, kind, _, lo, hi) in enumerate(rows, 1):
        if not 0 < size <= 6000:
            raise ValueError(f"TOOL 第 {index} 行钻径 {size} µm 超出独立机台范围。")
        if kind != "standard" or shape not in ("hole", "slot", "text") or plating not in ("plated", "non_plated"):
            raise ValueError(f"TOOL 第 {index} 行，{MACHINE} 仅支持已确认的 standard 普通圆孔、直槽和钻字。")
        if lo or hi:
            raise ValueError(f"TOOL 第 {index} 行，{MACHINE} 暂不支持非零刀具公差。")
        # 已知无法进入整数配刀的源刀径在清孔前报告。这里只保留后续有独立核验证据
        # 的转换候选，绝不在此舍入或改写钻径。成品径不是实际刀径。
        if not proof and size != size.to_integral_value():
            if size in text_sizes:
                continue
            if shape == "slot" and size == Decimal("1299.97"):
                continue
            if shape == "hole" and (abs(size - round(size)) <= _LT_HOLE_ROUNDING_UM
                                    or (plating == "plated" and size == _LT_PLATED_300)
                                    or (plating == "non_plated" and 399 <= size <= 401)):
                continue
            raise ValueError(f"TOOL 第 {index} 行实际钻径 {size} µm 为未验证的小数刀径，"
                             "独立机台不能自动取整或合刀。")
    return proof


def check_xytd_output(drl: DrlFile, findings: list[DrillFinding] | None, *, source: str = "",
                      features: str = "", table: str = "", inch_features=None, numbered_tools=None) -> None:
    """在普通逐孔核验之外，独立检查专用头尾、选刀顺序和换行。"""
    def reject(reason: str) -> None:
        if findings is not None:
            findings.append(DrillFinding("error", reason))
        raise ValueError(reason)

    sizes = [tool.diameter_um for tool in drl.tools]
    priority = [size for size in (201, 2010) if size in sizes]
    try:
        measured = measure(source, features, inch_features, "f01_", numbered_tools, table=table)
        if measured:
            if sizes != [(n + 50) // 100 for n in ordered_sizes(measured.groups)]:
                raise ValueError("实测圆孔 NC 刀序或成品声明不一致。")
        elif needs_split(source):
            split = split_groups(source, features, inch_features, "f01_", numbered_tools, table=table)
            check_precise_order(split, table, sizes)
        elif source and features and (proof := precise_groups(source, features, "f01_")):
            check_precise_order(proof, table, sizes)
        elif sizes != priority + sorted(set(sizes).difference(priority)):
            raise ValueError("独立机台刀序异常，请核对特殊刀顺序、重复刀径和后续刀径次序。")
    except ValueError as exc:
        reject(str(exc))
    if tuple(section.tool for section in drl.sections) != drl.tools:
        reject("独立机台加工刀段与刀具声明顺序不符，请核对换刀和重复选刀。")
    # 子拼板自身的重孔可能与展平图元、TOOL 和成品完全一致。不能只比较三方次数，
    # 也不能擅自去掉成品中的加工或扩大源层清孔范围。
    positions = {}
    for section in drl.sections:
        for op in section.operations:
            path = (op.start,) if op.end is None else tuple(sorted((op.start, op.end)))
            previous = positions.setdefault(path, op.line)
            if previous != op.line:
                reject(f"独立机台清孔后仍有同位重孔或重槽，DRL 第 {previous}、{op.line} 行。"
                       "请核实各子拼板和展平层，勿重复清孔。")
    for index, tool in enumerate(drl.tools, 1):
        size = tool.diameter_um
        expected = f"T{index:02d}C{size // 1000}.{size % 1000:03d}"
        if index > 99 or drl.lines[tool.line - 1].text != expected:
            reject(f"DRL 第 {tool.line} 行独立机台刀号或声明格式异常，应为 {expected}。")
    for line in drl.lines:
        head_or_end = line.number < drl.sections[0].line or line.number == len(drl.lines)
        if line.ending != ("\r\n" if head_or_end else "\n"):
            reject(f"DRL 第 {line.number} 行换行不符，独立机台头尾须用 CRLF，主体须用 LF。")


def check_source_layer(row: ReviewLayer, *, lt: bool, xytd: bool = False) -> None:
    """空回显仍然停批。只在同批两份证据均能确认空层时合并原因。"""
    start = len(row.findings)
    try:
        preflight_drill_features(row.name, row.features, row.source_tools,
                                 allow_lt_features=lt, xytd=xytd, findings=row.findings)
        if xytd:
            check_xytd_tools(row.source_tools, row.features, row.name, inch_features=row.inch_features, preflight=True)
    except ValueError as exc:
        if not is_empty_drill_layer(row.name, row.features, row.source_tools):
            raise
        primary = row.name.casefold() == "f01"
        reason = ("主钻 F01 为空，请核对拼板、源层和展开范围。" if primary else
                  "所选钻孔层为空，请核对选层和展开范围。")
        row.findings[start:] = [DrillFinding("review", reason)]
        raise ValueError(reason) from exc


def check_fractional_origin(row: ReviewLayer, job: str, reg: DrillRegistration, risk: str, *, xytd=False) -> None:
    """基准相差不足 1 µm 时，仅按可比较的双单位源图元判断。无法取证仍须复核。"""
    if not row.inch_features:
        row.reject(risk + "缺少可用的双单位源图元。")
        return
    check = _OriginCheck(reg)
    report = DrillReport(row.findings)
    try:
        pairs = zip(_lines(row.features, row.name), _lines(row.inch_features, row.name), strict=True)
        for index, (mm, inch) in enumerate(pairs, 2):
            if not mm.strip() and not inch.strip():
                continue
            try:
                if has_drill_text(mm):
                    # 源层只核实模板、字体和双单位原点。实际孔位待打散后逐孔试算，勿套用 NC 旧字距。
                    metric, imperial = map(_canonical_layer_variable, (mm, inch))
                    for _ in _text_points(metric, imperial, job, row.name, row.font, reg, xytd=xytd):
                        pass
                else:
                    if row.stage == "preflight" and ".drill_first_last=last" in mm:
                        if mm.partition(";")[2] != inch.partition(";")[2]:
                            raise ValueError("双单位图元属性不一致。")
                        mm, inch = _source_geometry(mm), _source_geometry(inch)
                    _feature(mm, check, inch)
            except ValueError as exc:
                parts = _split_feature_body(mm.partition(";")[0])[0]
                context = feature_context(parts)
                cause = "注册基准试算差异" if isinstance(exc, _OriginDifference) else str(exc)
                report.add("review", f"FEATURES 第 {index} 行，{context}{exc}请核对注册基准和双单位坐标。",
                           group=feature_group(cause, parts), line=index,
                           example=f"FEATURES 第 {index} 行 {context}{exc}")
    except ValueError:
        row.findings.append(DrillFinding("review", "双单位源图元表头或行数不一致，请核对回显。"))
    report.finish()
    if row.findings:
        row.findings.append(DrillFinding("review", risk, shared=True))


def _issues(rows: list[ReviewLayer]):
    """只合并明确属于同一批的注册风险，不跨层合并孔位或配刀问题。"""
    shared = {}
    for row in rows:
        for issue in row.findings:
            if issue.shared:
                shared.setdefault(issue, []).append(row.name)
            else:
                yield row.name, issue
    for issue, names in shared.items():
        yield "、".join(names), issue


def _describe(batch: dict, rows: list[ReviewLayer], *, recheck: bool) -> str:
    bounds = batch["bounds"]
    lines = [
        f"工单 {batch['job']}　Step {batch['step']}　机台 {batch['machine']}",
        f"涨缩 X {batch['sx']}　Y {batch['sy']}　顺时针 {batch['angle']}°　"
        f"镜像 X {'是' if batch['mirror'] else '否'}",
        f"Profile (mm)　{', '.join(bounds)}　注册原点与偏移均为 0",
        "本批已尝试删除重孔，工单可能已修改，未回滚。请先核对现场，勿再次清孔。"
        if batch["dedup"] else "本批未执行删除重孔。",
        "仅核对留存的同次数据。复核不改工单，不重新导出，不交付文件。",
    ]
    shared = [(names, issue) for names, issue in _issues(rows) if issue.shared]
    if not recheck:
        # 原始回执完整保留在清单，报告正文不重复展开同一组提示。
        failure = batch["failure"]
        for row in rows:
            for issue in row.findings:
                if issue.message and issue.message in failure:
                    failure = failure.replace(issue.message, "（见下方明细）")
        lines.extend(("", "原始结果", failure))
    for names, issue in shared:
        lines.extend(("", f"【{_LABELS[issue.level]}】图层 {names} 共用注册基准。{issue.message}"))
    for i, row in enumerate(rows, 1):
        what = {"preflight": "导出前预检", "export": "导出取证", "verify": "逐孔核验"}[row.stage]
        lines.extend(("", f"图层 {row.name}　{what}"))
        if row.data is not None:
            lines.append(f"隔离件 {i:04d}.drl.bin　{len(row.data)} 字节　SHA-256 {hashlib.sha256(row.data).hexdigest()}")
        else:
            lines.append("未取得可用于逐孔核验的钻带。")
        if row.normalized:
            lines.append(f"临时层钻字圆孔 {', '.join(row.normalized)} 按已核规则规范为 r400。")
        if row.stage == "verify" and not row.findings:
            lines.append("【核验通过】刀表、孔位、槽端点、加工数和尾孔检查一致。")
        for issue in sorted(row.findings, key=lambda f: f.level != "error"):
            if issue.shared:
                continue
            lines.append(f"【{_LABELS[issue.level]}】{issue.message}")
            if issue.example:
                lines.append("    另一处示例 " + issue.example)
            if issue.locations:
                lines.append("    对应行号 " + issue.locations)
    unverified = [name for name in batch["layers"] if name not in {row.name for row in rows}]
    if unverified:
        lines.append("以下层无同批成品核验记录，不能推定通过。" + "、".join(unverified))
    return "\n".join(lines)


def _repeat(row: ReviewLayer):
    if row.repeat is None:
        raise ValueError("未留存消歧所需的同次拼版、子板和本层证据。")
    return row.repeat


def _recheck(row: ReviewLayer, batch: dict, registration: DrillRegistration) -> None:
    try:
        lt = batch["machine"] in DUAL_UNIT_MACHINES
        if row.stage == "preflight":
            panel = batch.get("panel", False)
            if risk := registration_risk(registration, batch["machine"], panel=panel):
                row.findings.append(DrillFinding("review", risk, shared=True))
            if row.features or row.source_tools:
                check_source_layer(row, lt=lt, xytd=batch["machine"] == MACHINE)
            elif not row.findings:
                raise ValueError("未留存可核对的源层数据。")
            if not row.findings and (risk := registration_risk(registration, batch["machine"], fractional=True, panel=panel)):
                check_fractional_origin(row, batch["job"], registration, risk, xytd=batch["machine"] == MACHINE)
            row.reject("源层预检已通过，但没有可供逐孔核对的原钻带。")
            return
        if row.stage != "verify" or row.data is None or not row.table or (lt and not row.inch_features):
            raise ValueError("缺少完整的同批钻带、刀表、图元或现场确认，不能判定通过。")
        drl = parse_drl(row.data, f"{row.name} 隔离件")
        if batch["machine"] == MACHINE:
            evidence = dict(inch_features=row.inch_features, numbered_tools=row.numbered_tools)
            check_xytd_tools(row.source_tools, row.features, row.name + "_", **evidence)
        verify_drl(drl, row.name + "_", row.features, row.table, registration, inch_features=row.inch_features,
                   source_tools=row.source_tools, numbered_tools=row.numbered_tools, job=batch["job"], font=row.font,
                   read_repeat=lambda: _repeat(row), findings=row.findings, xytd=batch["machine"] == MACHINE)
        if batch["machine"] == MACHINE:
            verify_groups(row.source_tools, row.features, row.table, **evidence)
            check_xytd_output(drl, row.findings, source=row.source_tools, features=row.features, table=row.table,
                              **evidence)
    except ValueError as exc:
        row.reject(f"{exc} 请核对原始文件及数据来源。")


def load_review(identifier: str, *, recheck: bool = False) -> ReviewReport:
    folder, batch, rows, text = read_review(identifier)
    level = batch["level"]
    if recheck:
        try:
            bounds = dict(zip(("gPROF_LIMITS" + key for key in ("xmin", "ymin", "xmax", "ymax")),
                              batch["bounds"], strict=True))
            reg = DrillRegistration.from_profile(bounds, batch["sx"], batch["sy"], batch["angle"], batch["mirror"])
            for row in rows:
                _recheck(row, batch, reg)
            level = _level(rows)
            if level == "equivalent" and ([row.name for row in rows] != batch["layers"] or not batch["complete"]):
                level = "review"
                rows[-1].reject("已留存图层的内容核对一致，但整批取证或收尾不完整，仍须人工复核。")
            text = _describe(batch, rows, recheck=True)
        except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as exc:
            raise ValueError("隔离证据不完整，不能确认加工结果。") from exc
    return ReviewReport(level, f"复核编号 {identifier}\n{text}", folder)


def report_failure(batch: dict, rows: list[ReviewLayer], target: Path) -> str:
    """不改原失败语义和已发生的工单操作，只在失败时将隔离件写入专用目录。"""
    level = _level(rows)
    if level == "equivalent":
        level = "review"
    batch["level"] = level
    message = batch["failure"]
    # 复杂批次优先展示最高等级的两处定位，逐层完整清单留在本机报告。
    issues = [(name, issue) for name, issue in _issues(rows) if issue.level != "equivalent"]
    details = ((name, issue.message) for name, issue in issues if issue.level == level)
    for _, (name, detail) in zip(range(2), details):
        if detail not in message:
            message += f"\n图层 {name}，" + (detail if len(detail) <= 240 else detail[:239] + "…")
    try:
        identifier = store_review(batch, rows, _describe(batch, rows, recheck=False), target)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        logger.exception("钻带隔离记录保存失败")
        return f"【{_LABELS[level]}】{message}\n隔离记录保存失败，请保留现场并核对磁盘与目录权限。{exc}"
    count = sum(issue.occurrences for _, issue in issues)
    groups = sum(not issue.omitted for _, issue in issues)
    bound = "至少 " if groups != len(issues) else ""
    tip = (f"{bound}{groups} 组问题，共发现 {count} 项定位记录。请在「钻带复核」查看明细。"
           if count > 1 else "请在「钻带复核」查看同批依据。")
    return f"【{_LABELS[level]}】{message}\n{tip}\n复核编号 {identifier}"
