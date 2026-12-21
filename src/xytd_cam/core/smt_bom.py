"""贴片图 BOM 选区和 A0 模板坐标下的表格排版。"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Tuple

from .smt_excel import address, column
from xytd_cam.ui.contracts import SmtBom

_HEADERS = (
    ("位号", "位號", "designator", "reference", "refdes", "ref"),
    ("规格", "規格", "物料名称", "品名", "型号", "comment", "description", "value", "partvalue"),
    ("用量", "数量", "數量", "qty", "quantity", "count"),
    ("封装", "封裝", "footprint", "package"),
    ("料号", "物料编码", "嘉立创编号", "partnumber", "mpn"),
)
_NOTE = re.compile(r"^[*#※]*(?:note[s\d]*\b|备注|備註|注意事项|工艺要求|说明)", re.I)
_END = re.compile(r"^(?:发行|發行|修订记录|变更记录|签核|revisionhistory|合计|总计|total)$", re.I)


def _key(value):
    return re.sub(r"\s+", "", value).casefold()


def _rows(sheet):
    data = {}
    for (r, c), text in sorted(sheet.cells.items()):
        data.setdefault(r, {})[c] = text
    return data


def _note(row):
    first = _key(next(iter(row.values())))
    return bool(_NOTE.match(first)) and (len(row) > 1 or first.rstrip(":：") not in ("备注", "備註", "说明"))


def detect(sheet):
    """表头必须匹配至少两类字段。空位号和替代料都属于物料区。"""
    rows = _rows(sheet)
    for r, row in rows.items():
        names = [_key(text) for text in row.values()]
        score = sum(any(word == name or len(word) >= 4 and word in name
                        for word in group for name in names) for group in _HEADERS)
        if score < 2 or len(row) < 2:
            continue
        last, left, right = r, min(row), max(row)
        for i, values in rows.items():
            if i <= r:
                continue
            first = _key(next(iter(values.values())))
            if _END.fullmatch(first) or _NOTE.match(first):
                break
            if i > last + 1:
                break
            last, left, right = i, min(left, min(values)), max(right, max(values))
        if last > r:
            return r, left, last, right
    return None


def notes_after(sheet, rect):
    result = []
    for i, row in _rows(sheet).items():
        if i > rect[2] and _note(row):
            result.append((i, "  ".join(row.values())))
    return result


def select_bom(sheet, rect, include_notes=True):
    top, left, bottom, right = rect
    nr, nc = sheet.size
    if not (0 <= top <= bottom < nr and 0 <= left <= right < nc):
        raise ValueError("请在工作表中框选连续的矩形区域。")
    merges = []
    for a, b, c, d in sheet.merges:
        if a > bottom or b > right or c < top or d < left:
            continue
        if a < top or b < left or c > bottom or d > right:
            raise ValueError(f"选区切开了合并单元格 {address((a,b,c,d))}，请完整框选。")
        merges.append((a - top, b - left, c - top, d - left))
    rows = [tuple(sheet.cells.get((i, j), "") for j in range(left, right + 1)) for i in range(top, bottom + 1)]
    if not any(any(row) for row in rows):
        raise ValueError("选区为空，请重新框选。")
    notes = notes_after(sheet, rect) if include_notes else []
    for r, c in sheet.errors:
        if (top <= r <= bottom and left <= c <= right) or any(r == n for n, _ in notes):
            raise ValueError(f"{column(c)}{r+1} 有错误或公式无缓存，请在 Excel 中重算并保存。")
    for _, text in notes:
        if right > left:
            merges.append((len(rows), 0, len(rows), right - left))
        rows.append((text,) + ("",) * (right - left))
    label = f"{sheet.name}!{address(rect)}"
    if notes:
        label += f" + {len(notes)} 条备注"
    return SmtBom(tuple(rows), tuple(merges), label)


@dataclass(frozen=True)
class TablePlan:
    bottom: float
    lines: Tuple[Tuple[float, float, float, float], ...] = ()
    text: Tuple[Tuple[float, float, float, float, str], ...] = ()
    height: float = 0


def _units(ch):
    return 2 if unicodedata.east_asian_width(ch) in "WFA" else 1


def _wrap(text, capacity):
    for paragraph in text.split("\n"):
        line, width = "", 0
        for ch in paragraph:
            if width + _units(ch) > capacity:
                # 优先在位号分隔处折行，所有字符按原顺序保留。
                split = max(line.rfind(mark) for mark in ",，;； ") + 1 or len(line)
                yield line[:split]
                line = line[split:]
                width = sum(map(_units, line))
            line += ch
            width += _units(ch)
        yield line


def _spans(bom, nr, nc):
    spans = {}
    for a, b, c, d in bom.merges:
        if not (0 <= a <= c < nr and 0 <= b <= d < nc):
            raise ValueError("BOM 合并区域超出表格。")
        for i in range(a, c + 1):
            for j in range(b, d + 1):
                if (i, j) in spans or ((i, j) != (a, b) and bom.rows[i][j]):
                    raise ValueError("BOM 合并区域重叠或覆盖有效数据。")
                spans[i, j] = (a, b, c, d)
    for i, row in enumerate(bom.rows):
        for j, value in enumerate(row):
            span = spans.get((i, j), (i, j, i, j))
            if span[:2] == (i, j):
                yield span, value


def plan_table(bom, box):
    """按字宽分配栏宽，跨行单元格只补足所跨行的总高度。"""
    left, bottom, right, top = box
    if bom.reserve_pct:
        if bom.rows or bom.merges or not 30 <= bom.reserve_pct <= 70:
            raise ValueError("手动预留高度应为 30%～70%，不能同时导入表格。")
        return TablePlan(top - (top - bottom) * bom.reserve_pct / 100)
    nr = len(bom.rows)
    nc = len(bom.rows[0]) if nr else 0
    if not nc or not any(any(row) for row in bom.rows) or any(len(row) != nc for row in bom.rows):
        raise ValueError("BOM 不能为空或缺列。")
    if nr > 64 or nc > 32 or sum(len(v) for row in bom.rows for v in row) > 30000:
        raise ValueError("BOM 超出单页容量，请缩小选区或分表。")
    cells = list(_spans(bom, nr, nc))
    natural = [4] * nc
    for (_, b, _, d), value in cells:
        if b == d:
            natural[b] = max(natural[b], min(44, max(sum(map(_units, s)) for s in value.split("\n"))))
    width = right - left
    for font in range(14, 4, -1):
        # 宋体拉丁字宽约为大写字高的 0.7，中文双宽，最终由 GDI 逐行核对。
        unit = .8 * font
        minimum = 6 + 4 * unit
        if width < nc * minimum:
            continue
        extra = [n - 4 for n in natural]
        factor = min(unit, (width - nc * minimum) / max(1, sum(extra)))
        widths = [minimum + n * factor for n in extra]
        # 短表至少占净空宽度的 85%，均分留白后再换行，长表仍可用满整行。
        slack = max(0.0, width * .85 - sum(widths)) / nc
        widths = [w + slack for w in widths]
        x = [(left + right - sum(widths)) / 2]
        for w in widths:
            x.append(x[-1] + w)
        padding = 4 if font >= 7 else 2
        heights = [2 * font + padding] * nr
        wrapped = {}
        for span, value in sorted(cells, key=lambda item: item[0][2] - item[0][0]):
            a, b, c, d = span
            lines = list(_wrap(value, int((x[d+1] - x[b] - 6) / unit + 1e-6)))
            wrapped[span] = lines
            heights[c] += max(0, len(lines) * 2 * font + padding - sum(heights[a:c+1]))
        if sum(heights) <= 400:
            break
    else:
        raise ValueError("BOM 排版过高，无法在一页内清晰显示，请缩小选区或分表。")
    y = [top]
    for h in heights:
        y.append(y[-1] - h)
    grid = [(x[0], y[0], x[-1], y[0]), (x[0], y[0], x[0], y[-1])]
    texts = []
    for (a, b, c, d), lines in wrapped.items():
        x0, x1, y0, y1 = x[b], x[d+1], y[c+1], y[a]
        grid.extend(((x0, y0, x1, y0), (x1, y0, x1, y1)))
        centre = (y0 + y1) / 2
        for i, line in enumerate(lines):
            if line.strip():
                mid = centre + (len(lines) - 1 - i * 2) * font
                texts.append((x0, mid - font - 2, x1, mid + font + 2, line))
    return TablePlan(y[-1], tuple(grid), tuple(texts), font)
