"""只在本机保留核验未通过的同批证据。隔离文件不使用生产扩展名，不参与分拣和诊断包。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .drl_findings import DrillFinding, ReviewFindings
from .drl_preflight import PROTOTYPE_MACHINE, _invalid_component
from .drl_registration import DrillRepeat
from .drl_machine import MACHINE
from .drl_selection import DUAL_UNIT_MACHINES, check_xytd_scope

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
