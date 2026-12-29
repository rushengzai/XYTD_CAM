"""只读选样。原大 pnl/f01 严格对照，其他历史文件作为专项线索，不判定生产合格。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import tarfile
from collections import Counter
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from xytd_cam.modules.drl.delivery import DrillArchive
from xytd_cam.modules.drl.compare import duplicate_warnings
from xytd_cam.modules.drl.compare import expand_panel
from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.selection import compare_holes


_PART = re.compile(r"(\d{1,2}S\d+(?:[-~]\d+)*)([A-Z]\d+)(-S)?", re.I | re.ASCII)
_F01 = re.compile(r"F01_?(?:\s*X([+-]\d+(?:\.\d+)?)Y([+-]\d+(?:\.\d+)?))?", re.I)
# 交接风险和已有工艺反例按整个料号隔离，即使该料号另有可对照的文件。
_CONTROLS = {
    "2S42969A0": "重复加工", "2S43494A0": "刀径冲突", "2S43492A0": "原大和涨缩对象不同",
    "2S43446A0": "ADM 排序告警", "2S43600A0": "FR4-3 与历史成品不一致",
    "2S42794A0": "FR4 补强层涨缩差异",
}
_PRIORITY = ("2S42931A0-S", "2S42918A0-S", "2S43456A0", "2S43637A0", "2S42763A0",
             "2S43022-23A0", "2S43658A0", "2S43064A0", "2S43168A0")


def _plain(p: Path):
    meta = p.lstat()
    if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"不读取链接或重解析点 {p}")
    if not stat.S_ISDIR(meta.st_mode) and (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1):
        raise ValueError(f"不是独立普通文件 {p}")
    return p


def _files(folder: Path, suffix: str, recursive=False):
    try:
        _plain(folder)
    except FileNotFoundError:
        return
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() == suffix and _plain(path).is_file():
            yield path
        elif recursive and _plain(path).is_dir():
            yield from _files(path, suffix, True)


def _stamp(path, data=None):
    if data is None:
        data = _plain(path).read_bytes()
    return {"path": path.as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _matrix(path: Path, job: str):
    """只统计 BOARD 电气层，并单列 edit 实际图元。空白占位层不证明实物层数。"""
    copper, features = [], {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            name = member.name.lower()
            if name.startswith("./"):
                name = name[2:]
            match = re.fullmatch(re.escape(job.lower()) + r"/steps/edit/layers/(gtl|gbl)/features", name)
            if name != job.lower() + "/matrix/matrix" and not match:
                continue
            if member.size > 32 * 1024 * 1024:
                raise ValueError("矩阵或铜层图元过大")
            with archive.extractfile(member) as stream:
                raw = stream.read()
            if match:
                features[match[1]] = len(re.findall(rb"(?m)^[PLASTB] ", raw))
                continue
            for body in re.findall(rb"(?m)^\s*LAYER\s*\{([^{}]*)\}", raw):
                fields = dict(re.findall(rb"(?m)^\s*(\w+)[ \t]*=[ \t]*([^\s]+)", body))
                if fields.get(b"CONTEXT") == b"BOARD" and fields.get(b"TYPE") in (
                        b"SIGNAL", b"MIXED", b"POWER_GROUND"):
                    if not fields.get(b"NAME"):
                        raise ValueError("矩阵电气层无名称")
                    copper.append(fields[b"NAME"].decode("ascii"))
    return {"board_copper_layers": copper, "edit_feature_counts": features}


def _history(path, job):
    data = path.read_bytes()
    entry = _stamp(path, data)
    token = path.stem.upper()
    label = token[len(job):].strip() if token.startswith(job + " ") else ""
    f01 = _F01.fullmatch(label)
    if f01:
        entry["kind"] = "scaled" if f01[1] else "original"
        if f01[1]:
            entry["scale_from_name"] = [str(1 + Decimal(x) / 10000) for x in f01.groups()]
    else:
        entry["kind"] = "fr4" if label.startswith("FR4") else "unknown"
        if entry["kind"] == "fr4" and re.fullmatch(r"FR4[-A-Z0-9]*", label.rstrip("_")):
            entry["layer_guess"] = label.rstrip("_").lower()
    try:
        drl = parse_drl(data)
    except ValueError as exc:
        entry["error"] = str(exc)
        return entry, None
    ops = [op for section in drl.sections for op in section.operations]
    slots = [op for op in ops if op.end]
    entry.update(tools=len(drl.tools), hits=len(ops), slots=len(slots),
                 diagonal=sum(all(a != b for a, b in zip(op.start, op.end)) for op in slots),
                 negative=sum(min(op.start + (op.end or ())) < 0 for op in ops),
                 mixed_tools=[s.tool.number for s in drl.sections if len({bool(o.end) for o in s.operations}) > 1],
                 single_hit_tools=[s.tool.number for s in drl.sections if len(s.operations) == 1],
                 duplicate_hits=len(duplicate_warnings(drl)),
                 repeated_diameters=len(drl.tools) - len({t.diameter_um for t in drl.tools}))
    return entry, drl


def _check(archive, drl, font, step="pnl", layer="f01", scale=("1", "1")):
    with DrillArchive(archive) as src:
        if src.job.lower() != archive.stem.lower():
            raise ValueError("归档工单根与文件名不一致")
        holes = expand_panel(src, step, layer, Decimal(scale[0]), Decimal(scale[1]), font)
        result = compare_holes(drl, src.job, layer, holes)
    return dict(step=step, layer=layer, hits=result.source_count, matched=result.matched, tails=result.tails,
                matched_tails=result.matched_tails, text_hits=result.text_count,
                steps=sorted({h.step for h in holes}), warnings=dict(Counter(i.code for i in result.warnings)),
                differences=dict(Counter(i.code for i in result.differences)))


def _inspect(version: Path, part, font):
    job = part.group().upper().replace("~", "-")
    row = dict(job=job, family=part[1].upper().replace("~", "-"), version=version.as_posix(),
               history=[], control=_CONTROLS.get(job), issues=[])
    problems = row["issues"]
    originals, extras = [], []
    for path in _files(version / "DRL", ".drl", True):
        item, drl = _history(path, job)
        row["history"].append(item)
        if item["kind"] == "original":
            originals.append(drl)
        elif drl and (item.get("layer_guess") or item.get("scale_from_name")):
            extras.append((item, drl))
        if item.get("duplicate_hits") or item.get("error"):
            problems.append("历史文件重复加工或不可读取")
    if any(f["kind"] == "fr4" for f in row["history"]):
        row["dxfs"] = [_stamp(f) for f in _files(version / "JG", ".dxf") if "FR4" in f.name.upper()]
    if len(originals) != 1 or originals[0] is None:
        problems.append("缺少唯一可读原大 F01")
    archives = [p for p in _files(version / "CAM", ".tgz") if p.stem.upper() == job]
    if len(archives) != 1 or version.name.upper() != part[2].upper():
        problems.append("没有唯一同名同版本 TGZ")
        return row
    path, = archives
    row["archive"] = _stamp(path)
    try:
        row.update(_matrix(path, job))
        if len(row["board_copper_layers"]) != int(job.split("S")[0]):
            problems.append("板层前缀与矩阵不符")
        for item, drl in extras:
            try:
                if item["kind"] == "fr4":
                    item["diagnostic"] = _check(path, drl, font, "dwg", item["layer_guess"])
                    if item["diagnostic"]["differences"]:
                        problems.append("补强件与同名 dwg 层几何不符")
                else:
                    item["diagnostic"] = _check(path, drl, font, scale=item["scale_from_name"])
            except ValueError as exc:
                item["unverified"] = str(exc)
        if len(originals) == 1 and originals[0] is not None:
            src = row["source"] = _check(path, originals[0], font)
            if src["differences"] or src["warnings"].keys() - {"source_tool", "text_fit"}:
                problems.append("源图元与历史 F01 有待核实的差异")
    except (ValueError, tarfile.TarError, EOFError) as exc:
        problems.append(str(exc))
    if _stamp(path) != row["archive"]:
        raise ValueError(f"归档在核对时发生变化 {path}")
    return row


def _choose(rows, count):
    def rank(row):
        job = row["job"]
        src = row["source"]
        return (_PRIORITY.index(job) if job in _PRIORITY else len(_PRIORITY),
                src["warnings"].get("source_tool", 0), -src["hits"], job)

    pool = sorted((r for r in rows if not r["issues"] and not r["control"]), key=rank)
    selected, families, outputs = [], set(), set()
    for row in pool:
        original = next(d for d in row["history"] if d["kind"] == "original")
        if row["family"] in families or original["sha256"] in outputs:
            continue
        families.add(row["family"])
        outputs.add(original["sha256"])
        selected.append(row)
        if len(selected) == count:
            break
    return selected


def catalog(roots, font=None, count=30):
    if count < 1:
        raise ValueError("目标数量必须为正")
    font_meta = _stamp(font) if font else None
    rows = []
    for folder in sorted(set(roots)):
        for part in sorted(_plain(folder).iterdir()):
            match = _PART.fullmatch(part.name)
            if not match or not _plain(part).is_dir():
                continue
            for v in sorted(part.iterdir()):
                if re.fullmatch("[a-zA-Z][0-9]+", v.name) and _plain(v).is_dir():
                    if (v / "DRL").is_dir():
                        rows.append(_inspect(v, match, font))
    if font and _stamp(font) != font_meta:
        raise ValueError("字体在核对时发生变化")
    selected = _choose(rows, count)
    return dict(scope="原大 pnl/f01 几何选样，保留刀号关联与字形告警。涨缩系数和 FR4 层名按文件名试算，未实导或验收。",
                font=font_meta, target=count, shortfall=count - len(selected), candidates=selected,
                controls=[r for r in rows if r["control"]],
                review=[r for r in rows if not r["control"] and r["issues"]],
                reserve=[r for r in rows if not r["control"] and not r["issues"] and r not in selected])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path, help="仅提供获准只读的料号父目录")
    parser.add_argument("--font", type=Path, help="经核实的 canned_57")
    parser.add_argument("--count", type=int, default=30)
    args = parser.parse_args()
    report = catalog(args.roots, args.font, args.count)
    sys.stdout.buffer.write(json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
    return int(bool(report["shortfall"]))


if __name__ == "__main__":
    raise SystemExit(main())
