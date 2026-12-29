"""只读复核选样来源和工艺。归档、历史成品及其几何关系不能替代独立的 LT 同轮实录。"""

from __future__ import annotations

import hashlib
import json
import tarfile
import zlib
from collections import Counter
from dataclasses import asdict
from decimal import Decimal, DecimalException
from pathlib import Path, PureWindowsPath
from typing import Iterable, Optional

from scripts.drl_hook_input import evidence_files
from scripts.drl_phase4_samples import _CONTROLS, _PART, _files, _history, _matrix, _plain, _stamp
from xytd_cam.modules.drl.delivery import DrillArchive
from xytd_cam.modules.drl.selection import parse_layer
from xytd_cam.modules.drl.compare import _parse_header, expand_panel
from xytd_cam.modules.drl.selection import compare_holes


def archive_revision(path: Path) -> str:
    """按 drl_geometry._revision 的 Windows 排序及字节规则计算解包前的工单摘要，不落盘。"""
    evidence_files(path.parent, ())
    if path.suffix.lower() != ".tgz" or not _plain(path).is_file():
        raise ValueError("须提供工单 TGZ")
    files = {}
    directories = set()
    root = None
    # 本批 Genesis 归档的旧式文件名按 GBK 保存。禁止替换无法解码的字符或忽略重名。
    try:
        with tarfile.open(path, "r:gz", encoding="gbk", errors="strict") as archive:
            for item in archive:
                if item.name == "." and item.isdir():
                    continue
                name = item.name[2:] if item.name.startswith("./") else item.name
                parts = name.split("/")
                if root is None:
                    root = parts[0]
                if (parts[0] != root or root.lower() != path.stem.lower() or not (item.isfile() or item.isdir())
                        or any(c in name for c in '\\:*?"<>|')
                        or any(not p or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
                               for p in parts)):
                    raise ValueError(f"工单根名、成员路径或类型不受支持 {name!r}")
                key = PureWindowsPath(name)
                if key in files or any(parent in files for parent in key.parents):
                    raise ValueError(f"工单文件重名或路径冲突 {name!r}")
                directories.update(key.parents)
                if item.isdir():
                    directories.add(key)
                    continue
                if len(parts) < 2 or key in directories:
                    raise ValueError(f"工单目录和文件冲突 {name!r}")
                content = hashlib.sha256()
                with archive.extractfile(item) as stream:
                    for block in iter(lambda: stream.read(65536), b""):
                        content.update(block)
                files[key] = content.digest()
    except (OSError, EOFError, tarfile.TarError, zlib.error) as exc:
        raise ValueError(f"无法复核工单归档 {path}，{exc}") from exc
    if not files:
        raise ValueError("空工单归档")
    digest = hashlib.sha256()
    for key in sorted(files):
        digest.update(("fw/jobs/" + key.as_posix()).encode("utf-8") + b"\0" + files[key])
    return digest.hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _check(actual, expected, label):
    if _json(actual) != _json(expected):
        raise ValueError(f"{label} 与选样清单不一致")


def _version(row, roots):
    # 仅从获准父目录和料号结构定位。不能把清单记录的 TGZ、DRL 或 DXF 路径直接交给读取器。
    version = Path(row["version"])
    part = _PART.fullmatch(version.parent.name)
    if (not part or not version.is_absolute() or version.parent.parent not in roots
            or version.name.upper() != part[2].upper()
            or part.group().upper().replace("~", "-") != row["job"]
            or part[1].upper().replace("~", "-") != row["family"]):
        raise ValueError("料号、版本或授权目录不符")
    evidence_files(version, ())
    return version


def _step_tables(src, step, layer):
    """连同没有本层孔的中间 Step 记录原始刀表和引用。NUM 只在所属层内解释。"""
    tables = {}
    pending = [step]
    while pending:
        name = pending.pop()
        if name in tables:
            continue
        header, tools, features = src.read_step(name, layer)
        parsed = parse_layer(tools, features)
        repeats = _parse_header(header)
        pending.extend(r.step for r in repeats)
        tables[name] = dict(
            header_sha256=hashlib.sha256(header.encode("ascii")).hexdigest(),
            tools_sha256=hashlib.sha256(tools.encode("ascii")).hexdigest(),
            features_sha256=hashlib.sha256(features.encode("ascii")).hexdigest(),
            size_unit=parsed.size_unit, coordinate_unit=parsed.coordinate_unit,
            repeats=[{k: str(v) if isinstance(v, Decimal) else v for k, v in asdict(r).items()} for r in repeats],
            tools=[dict(number=t.number, line=t.line, fields=t.fields) for t in parsed.tools.values()],
            feature_count=len(parsed.features),
        )
    return tables


def _key(diameter, op):
    # 有向槽不交换端点。固定单位为整数微米，同一位置的每次加工独立参与摘要。
    return (diameter, *op.start, *(op.end or ()))


def _digest(records):
    return hashlib.sha256(_json(records).encode("ascii")).hexdigest()


def _product(drl):
    ordered = []
    sections = []
    for section in drl.sections:
        cuts = [_key(section.tool.diameter_um, op) for op in section.operations]
        ordered.append((section.tool.number, cuts))
        sections.append(dict(number=section.tool.number, line=section.line, hits=len(cuts),
                             slots=sum(op.end is not None for op in section.operations),
                             last_line=section.operations[-1].line))
    return dict(tool_table=[asdict(t) for t in drl.tools], sections=sections, order_sha256=_digest(ordered),
                directed_sha256=_digest(sorted(cut for _, cuts in ordered for cut in cuts)))


def _trace_hits(holes, drl):
    """只记录位置、直径、方向唯一对应的文字和刀段末孔，不能用同径或同号猜测 NC 刀。"""
    source = Counter(_key(h.diameter_um, h) for h in holes)
    cuts = {}
    for section in drl.sections:
        for op in section.operations:
            key = _key(section.tool.diameter_um, op)
            if key in cuts:
                cuts[key] = None
            else:
                cuts[key] = section.tool.number, op is section.operations[-1]
    tails, text = Counter(), Counter()
    for h in holes:
        if not (h.feature.last or h.feature.text):
            continue
        key = _key(h.diameter_um, h)
        if source[key] == 1 and cuts.get(key):
            tool, last = cuts[key]
            if h.feature.last and last:
                tails[tool] += 1
            if h.feature.text:
                text[tool] += 1
    return dict(source_directed_sha256=_digest(sorted(source.elements())),
                unique_tail_tool_hits=dict(tails), unique_text_tool_hits=dict(text))


def _variant(src, path, item, original, font):
    actual, drl = _history(path, src.job.upper())
    _check(actual, {k: v for k, v in item.items() if k not in ("diagnostic", "unverified")}, str(path))
    if drl is None:
        raise ValueError(f"无法回读 {path}，{actual['error']}")
    kind = actual["kind"]
    step, layer = ("pnl", "f01") if kind in ("original", "scaled") else ("dwg", actual.get("layer_guess"))
    scale = actual.get("scale_from_name", ["1", "1"])
    record = dict(actual, **_product(drl), step=step, layer=layer, scale=scale, unverified=None,
                  source_hits=None, matched=None, tails=None, matched_tails=None, text_hits=None,
                  warnings=None, differences=None)
    if not layer:
        record.update(step=None, scale=None, unverified="未确认对应的 Step、层名或涨缩")
        return record
    try:
        holes = expand_panel(src, step, layer, Decimal(scale[0]), Decimal(scale[1]), font)
    except ValueError as exc:
        if kind == "original" or not item.get("unverified"):
            raise
        _check(str(exc), item["unverified"], "源数据未核原因")
        record["unverified"] = str(exc)
        return record
    result = compare_holes(drl, src.job, layer, holes)
    summary = dict(step=step, layer=layer, hits=result.source_count, matched=result.matched, tails=result.tails,
                   matched_tails=result.matched_tails, text_hits=result.text_count, steps=sorted({h.step for h in holes}),
                   warnings=dict(Counter(w.code for w in result.warnings)),
                   differences=dict(Counter(d.code for d in result.differences)))
    _check(summary, original if kind == "original" else item.get("diagnostic"), "源工单复算")
    summary["source_hits"] = summary.pop("hits")
    record.update(summary, **_trace_hits(holes, drl), source_steps=_step_tables(src, step, layer),
                  source_order_equal=result.source_order_equal,
                  warning_details=[asdict(w) for w in result.warnings],
                  difference_details=[asdict(d) for d in result.differences])
    return record


def audit_candidate(row: dict, font: Optional[dict], *, roots: Iterable[Path]) -> dict:
    """复核 catalog 中一件候选或反例。调用方须独立核实清单和字体授权，传入获准父目录。

    hits 是成品加工数，source_hits 是归档复算数。涨缩和补强按文件名试算，不能认定 NC 注册值。
    无法复算的专项保留 unverified，差异及告警为 None。清单漂移或基础证据损坏抛 ValueError。
    """
    try:
        version = _version(row, {Path(root).absolute() for root in roots})
        job = row["job"]
        _check(_CONTROLS.get(job), row["control"], "反例归属")
        font_path = None if font is None else Path(font["path"])
        if font_path is not None:
            evidence_files(font_path.parent, ())
            _check(_stamp(font_path), font, "字体")
        paths = [p for p in _files(version / "CAM", ".tgz") if p.stem.upper() == job]
        if len(paths) != 1:
            raise ValueError("没有唯一同名同版本 TGZ")
        archive = paths[0]
        stamp = _stamp(archive)
        _check(stamp, row["archive"], "工单 TGZ")
        revision = archive_revision(archive)
        matrix = _matrix(archive, job)
        for name, value in matrix.items():
            _check(value, row[name], "板层")
        history = list(_files(version / "DRL", ".drl", True))
        _check([p.as_posix() for p in history], [item["path"] for item in row["history"]], "历史 DRL 清单")
        if sum(item["kind"] == "original" for item in row["history"]) != 1:
            raise ValueError("须有唯一原大 F01")
        with DrillArchive(archive) as src:
            variants = [_variant(src, p, item, row["source"], font_path) for p, item in zip(history, row["history"])]
        dxfs = []
        if any(v["kind"] == "fr4" for v in variants):
            dxfs = [_stamp(p) for p in _files(version / "JG", ".dxf") if "FR4" in p.name.upper()]
        _check(dxfs, row.get("dxfs", []), "补强 DXF")
        _check([p.as_posix() for p in _files(version / "DRL", ".drl", True)],
               [p.as_posix() for p in history], "复核后的历史 DRL 清单")
        for path, item in zip(history, variants):
            _check(_stamp(path), {k: item[k] for k in ("path", "bytes", "sha256")}, "复核后的历史 DRL")
        _check(_stamp(archive), stamp, "复核后的工单 TGZ")
        if font_path is not None:
            _check(_stamp(font_path), font, "复核后的字体")
        return dict(job=job, family=row["family"], version=row["version"], control=row["control"],
                    issues=row["issues"], font=font, dxfs=dxfs, variants=variants,
                    archive=dict(stamp, revision_sha256=revision), **matrix)
    except (KeyError, TypeError, OSError, tarfile.TarError, EOFError, zlib.error, DecimalException) as exc:
        raise ValueError(f"无法复核选样来源，{exc}") from exc
