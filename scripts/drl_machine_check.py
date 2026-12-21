"""静态对照 Genesis 钻带机台文件。不加载 Hook，也不推定未声明的默认值。"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Dict, Tuple


# 即使两份都缺少这些设置，也需要现场核对。其余字段按实际声明比较。
_CHECK = {
    "": "hook_units no_touch_cpr",
    "reg.": "angle mirror xoff yoff xorigin yorigin xscale yscale xscale_o yscale_o",
    "format.": ("format zeroes units tool_units nf1 nf2 decimal modal_coords incremental "
                "repetitions single_sr sr_start_code sr_zero_set"),
    "optimize.": "optimize break_sr xspeed yspeed iterations reduction_percent diag_mode",
    "nibble.": "custom",
    "slot.": "custom overlap total_overlap",
    "tools_assign.": "mode use_hole_tol choice_method",
    "start_end.split[1].": "start end",
    "out_hook.": "exists header eof tool_change tool_finish full_sr_start full_sr_end",
}
_REQUIRED = tuple(prefix + key for prefix, keys in _CHECK.items() for key in keys.split())
_REPEATED = {
    "tools_assign": ("tool_entry", "tool size"),
    "start_end": ("split", "start end"),
    "nibble": ("val", "min_size max_size num_holes"),
    "z_axis": ("zone", "x_min x_max y_min y_max z_head"),
    "": ("panel", "xsize ysize"),
}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


def _read_machine(path: Path) -> Dict[str, str]:
    try:
        # 兼容旧机台的本地编码注释，配置项本身只接受 ASCII。
        lines = path.read_text(encoding="utf-8-sig", errors="surrogateescape").splitlines()
    except OSError as exc:
        raise ValueError(f"无法读取机台文件 {path}，{exc}") from exc

    settings = {}
    blocks = Counter()
    stack = []
    for number, raw in enumerate(lines, 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        where = f"{path.name} 第 {number} 行"
        if line == "}":
            if not stack:
                raise ValueError(f"{where} 多余的结束括号")
            stack.pop()
            continue

        block = re.fullmatch(r"([a-z][a-z0-9_]*)\s*\{", line)
        if block:
            name = block[1]
            parent = stack[-1] if stack else ""
            key = ".".join(stack + [name])
            blocks[key] += 1
            repeat, fields = _REPEATED.get(parent, (None, ""))
            if name == repeat:
                name = f"{name}[{blocks[key]}]"
                for field in fields.split():
                    settings[f"{key}[{blocks[key]}].{field}"] = ""
            elif blocks[key] > 1:
                raise ValueError(f"{where} 重复配置块 {key}")
            stack.append(name)
            continue

        entry = re.fullmatch(r"([a-z][a-z0-9_]*)\s*=\s*([-+.a-zA-Z0-9_]+)", line)
        if not entry:
            raise ValueError(f"{where} 无法解析机台设置")
        key = ".".join(stack + [entry[1]])
        if settings.get(key):
            raise ValueError(f"{where} 重复配置项 {key}")
        settings[key] = entry[2]

    if stack:
        raise ValueError(f"{path.name} 未闭合的配置块 {'.'.join(stack)}")
    if not any(settings.get(key) for key in _REQUIRED):
        raise ValueError(f"{path.name} 没有可识别的机台设置")
    return settings


def compare_machines(reference: Path, candidate: Path) -> Tuple[str, ...]:
    """保留固定刀项、分拆及拼板覆盖块的顺序。空结果仅表示静态设置未发现差异。"""
    left = _read_machine(reference)
    right = _read_machine(candidate)
    differences = []
    for key in dict.fromkeys((*left, *right, *_REQUIRED)):
        a, b = left.get(key), right.get(key)
        if a and b:
            if a == b or (_NUMBER.fullmatch(a) and _NUMBER.fullmatch(b) and Decimal(a) == Decimal(b)):
                continue
        differences.append(f"{key}  基准={a or '缺失'}  对照={b or '缺失'}")
    panels = ["有" if "panel[1].xsize" in settings else "无" for settings in (left, right)]
    if "有" in panels:
        differences.append(f"panel  基准={panels[0]}  对照={panels[1]}  需按拼板尺寸人工核对实际生效值")
    return tuple(differences)
