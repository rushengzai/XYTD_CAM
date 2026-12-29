"""钻带交付回执。清孔数量仅用同一次导出已有的两份展开数据计算。"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from xytd_cam.modules.drl.registration import _lines
from xytd_cam.modules.drl.review import ReviewLayer
from xytd_cam.modules.drl.verify import _split_feature_body


def _geometry(name: str, features: str) -> dict[str, tuple[str, int]]:
    """源层和临时层可重新编刀。除刀号和图元序号外，保留尺寸、位置、方向、极性和属性。"""
    rows: dict[str, tuple[str, int]] = {}
    try:
        for line in _lines(features, name):
            if not line.strip():
                continue
            body, sep, attrs = line.partition(";")
            parts, _ = _split_feature_body(body)
            kind = parts[0].lstrip("#") if parts else ""
            if kind in ("P", "L"):
                tool = 5 if kind == "P" else 7
                if len(parts) <= tool or not parts[tool].isdecimal() or parts[tool - 1] != "P":
                    return {}
                number = parts.pop(tool)
                parts[0] = kind
                key = " ".join(parts) + sep + attrs
            elif kind == "T":
                number = ""
                key = line
            else:
                return {}
            previous, count = rows.get(key, (number, 0))
            # 跨层允许重编刀。同层同位不同刀可能有不同镀别或公差，不能据此判为重孔。
            if previous != number:
                return {}
            rows[key] = number, count + 1
    except ValueError:
        return {}
    return rows


class DrillCleanupStats:
    def __init__(self):
        self._before: dict[str, dict[str, tuple[str, int]]] = {}

    def capture(self, name: str, features: str) -> None:
        self._before[name] = _geometry(name, features)

    def summary(self, step: str, layers: Sequence[str], records: Sequence[ReviewLayer]) -> str:
        unknown = f"清孔结果　{step} 已执行清孔，实际减少数量未核实"
        found = {row.name: row for row in records if row.stage == "verify" and not row.normalized}
        removed = 0
        positions = set()
        for name in layers:
            before = self._before.pop(name, None)
            if not before or name not in found:
                return unknown
            after = _geometry(name + "_", found[name].features)
            # 同一孔位保留一次才计为消重。新增、整孔消失、属性变化或未清尽均不能据此报数。
            if before.keys() != after.keys() or any(n != 1 for _, n in after.values()):
                return unknown
            for key, (_, count) in before.items():
                if count == 1:
                    continue
                fields = key.split()
                if fields[0] != "P" or not fields[3].startswith("r"):
                    return unknown
                removed += count - 1
                positions.add((name, fields[1], fields[2]))
        if removed:
            return f"清孔结果　{step} 毫米展开少了 {removed} 条重复圆孔记录，涉及 {len(positions)} 个孔位"
        return f"清孔结果　{step} 毫米展开孔位和记录数未变"


def success_message(records: Sequence[ReviewLayer], notes: Sequence[str], summary: str) -> str:
    equivalent = [r.name for r in records if r.normalized or any(f.level == "equivalent" for f in r.findings)]
    title = "钻带导出完成"
    if equivalent:
        title = "【核验通过】" + title + "，已记录等效处理的图层 " + "、".join(equivalent)
    lines = [title, *notes]
    if summary:
        lines.append(summary)
    for row in records:
        lines.extend(f"{row.name}　{f.message}" for f in row.findings if f.level == "equivalent")
    return "\n".join(lines)


def same_name_warning(targets: Sequence[Path]) -> str:
    try:
        if any(path.is_file() for path in targets):
            return "\n输出目录仍有同名钻带，请勿作为本次成品使用。"
    except OSError:
        return "\n未能核对输出目录内的同名钻带，请先核对文件。"
    return ""
