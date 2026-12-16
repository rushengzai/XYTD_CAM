"""在铜面对比之前核对自动构建 PAD 的图元变化。"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

_SIZE = r"\d+(?:\.\d+)?"
_ROUND = re.compile(rf"[rs]({_SIZE})")
_RECT = re.compile(rf"(?:rect|oval)({_SIZE})x({_SIZE})(?:xr{_SIZE})?")


def _radius(symbol, has_mask):
    single = _ROUND.fullmatch(symbol)
    pair = _RECT.fullmatch(symbol)
    if single:
        width = height = float(single[1])
    elif pair:
        width, height = map(float, pair.groups())
    else:
        raise ValueError(f"无法核对新增符号 {symbol}")
    small, large = sorted((width, height))
    if small < 100 or large > 5000 or large > small * (5 if has_mask else 3):
        raise ValueError(f"疑似长条或尺寸异常的焊盘 {symbol}")
    # 符号尺寸为微米，使用外接圆覆盖旋转焊盘。铜面仍须独立比较。
    return math.hypot(width, height) / 2000 + 0.0001


def _plain(signature):
    if any(len(row) > 1 and row[1].partition(";")[2].strip() for row in signature):
        raise ValueError("变化图元含附加属性")
    kind, *tail = signature[0]
    fields = tail[0].partition(";")[0].split() if tail else []
    index = 0 if kind == "S" else 1
    if len(fields) <= index or fields[index] != "P":
        raise ValueError("变化图元为负片或极性未知")
    return fields


def analyze_pads(before, after, has_mask):
    """每个新 PAD 都要能关联到消失的绘制图元，不接受一根直线直接变 PAD。"""
    old, new = Counter(before.geometry), Counter(after.geometry)
    added, removed = new - old, old - new
    cells = defaultdict(list)
    pads = []
    for signature, coords in added.elements():
        if signature[0][0] != "P":
            raise ValueError("出现新增或改动的非 PAD 图元")
        fields = _plain(signature)
        x, y = coords
        radius = _radius(fields[0], has_mask)
        cells[math.floor(x), math.floor(y)].append(len(pads))
        pads.append((x, y, radius))
    if not pads:
        raise ValueError("图形发生变化但没有新增 PAD")

    groups = [[] for _ in pads]
    for signature, coords in removed.elements():
        kind = signature[0][0]
        if kind not in ("L", "A", "S"):
            raise ValueError("已有 PAD、文字或其他受保护图元被修改")
        _plain(signature)
        points = list(zip(coords[::2], coords[1::2]))
        if kind == "A":
            points = points[:2]
        u, v = map(math.floor, points[0])
        candidates = []
        for i in range(u-4, u+5):
            for j in range(v-4, v+5):
                for index in cells.get((i, j), ()):
                    x, y, radius = pads[index]
                    if all(math.hypot(a-x, b-y) <= radius for a, b in points):
                        candidates.append(index)
        if len(candidates) != 1:
            raise ValueError("被替换的图元无法唯一对应新增 PAD")
        groups[candidates[0]].append(kind)
    for (x, y, _), group in zip(pads, groups):
        if not group or group == ["L"]:
            raise ValueError(f"疑似走线或缺少对应图形（{x:.4f}, {y:.4f} mm）")
    return len(pads)
