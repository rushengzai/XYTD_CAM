"""以 mm 还原 Genesis FEATURES。铜面决定测量边界，图元只保留来源与身份。"""
from __future__ import annotations

import math
import re
import zlib
from dataclasses import dataclass, replace
from functools import lru_cache

from shapely import STRtree, box as boxes, union_all
from shapely.affinity import rotate, scale, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize_full


MIL = 0.0254
# 每条圆弧的弦高预算（mm）。接近制程线时用更小预算局部复算。
TOL = 0.00002
_COARSE_MAX_RES = 256
_FINE_MAX_RES = 4096
WINDOW_SOURCE_LIMIT = 8192


@dataclass(frozen=True)
class Feature:
    kind: str
    geom: object
    path: object
    width: float
    symbol: str
    index: int
    net: str = ""


@dataclass(frozen=True)
class BoardLayer:
    name: str
    copper: object
    features: tuple
    profile: object = None
    arc_tol: float = TOL


@dataclass(frozen=True)
class Finding:
    kind: str
    category: str
    layer: str
    value: float
    x: float
    y: float
    span: float = 0.
    source: str = "自主几何"
    note: str = ""
    index: int = 0
    axis: tuple = ()
    p1: tuple = ()
    p2: tuple = ()


def _resolution(r, tol):
    cap = _COARSE_MAX_RES if tol >= TOL else _FINE_MAX_RES
    return max(8, min(cap, math.ceil(math.pi / 4 * math.sqrt(r / (2 * tol)))))


def _sagitta(r, tol):
    n = _resolution(r, tol)
    if tol >= TOL and n == _COARSE_MAX_RES:
        return r * (1.0 - math.cos(math.pi / (4 * n)))
    return tol


def _arc(a, b, center, cw, tol, track=None):
    r = math.dist(a, center)
    if not r or abs(math.dist(b, center) - r) > 0.0001:
        raise ValueError("圆弧半径不一致")
    if track is not None and r > 4.25:
        track[0] = max(track[0], _sagitta(r, tol))
    cx, cy = center
    start, end = (math.atan2(y - cy, x - cx) for x, y in (a, b))
    sign = -1 if cw else 1
    sweep = (sign * (end - start)) % math.tau or math.tau
    n = max(2, math.ceil(sweep * _resolution(r, tol) * 2 / math.pi))
    step = sign * sweep / n
    return [a] + [(cx + r * math.cos(start + step * i),
                   cy + r * math.sin(start + step * i)) for i in range(1, n)] + [b]


def profile_polygon(edges):
    paths = [LineString(_arc(e.a, e.b, e.center, e.cw, TOL) if e.center else [e.a, e.b])
             for e in edges]
    rings, cuts, dangling, invalid = polygonize_full(paths)
    if rings.is_empty or any(not g.is_empty for g in (cuts, dangling, invalid)):
        raise ValueError("Profile 未闭合")
    result = Polygon()
    for ring in rings.geoms:
        result = result.symmetric_difference(Polygon(ring.exterior))
    return result


class _UnknownSymbol(ValueError):
    pass


def _aperture_dimensions(symbol):
    # FEATURES 按 inch 读取，标准符号的外形尺寸和 xr 圆角半径均为 mil。
    match = re.fullmatch(r"(r|s|rect|oval)(\d+(?:\.\d+)?)(?:x(\d+(?:\.\d+)?))?"
                         r"(?:xr(\d+(?:\.\d+)?))?", symbol.lower())
    if not match:
        raise _UnknownSymbol(f"不支持的符号 {symbol}")
    shape, w, h, radius = match.groups()
    if bool(h) != (shape in ("rect", "oval")):
        raise ValueError(f"符号尺寸缺失 {symbol}")
    width, height = float(w) * MIL, float(h or w) * MIL
    if not (0 < min(width, height) <= max(width, height) < 10000):
        raise ValueError(f"无效尺寸 {symbol}")
    if radius is not None:
        r = float(radius) * MIL
        if shape != "rect" or not 0 < 2*r <= min(width, height):
            raise ValueError(f"无效圆角 {symbol}")
        return "roundrect", width, height, r
    return shape, width, height, None


def aperture(symbol):
    return _aperture_dimensions(symbol)[:3]


def _pad_angle(row):
    args = row[5:]
    mirror = row[-1] == "Y"
    if args and args[-1] in ("Y", "N"):
        args = args[:-1]
    angle = float(args[-1]) if args else 0.
    if not math.isfinite(angle):
        raise ValueError("焊盘角度无效")
    # Genesis 先顺时针旋转再将 X 取反，等价于先镜像本地轮廓再反向旋转。
    return -angle if mirror else angle


def _pad(x, y, shape, w, h, angle, tol, radius=None, track=None):
    if shape in ("rect", "s"):
        geom = box(-w/2, -h/2, w/2, h/2)
    else:
        # 圆角矩形用内缩矩形外扩；半径达到短边一半时退化为长圆或圆。
        r = radius if shape == "roundrect" else min(w, h) / 2
        if track is not None and r > 4.25:
            track[0] = max(track[0], _sagitta(r, tol))
        dx, dy = w/2 - r, h/2 - r
        if dx and dy:
            core = box(-dx, -dy, dx, dy)
        elif dx or dy:
            core = LineString([(-dx, -dy), (dx, dy)])
        else:
            core = Point(0, 0)
        geom = core.buffer(r, quad_segs=_resolution(r, tol))
    return translate(rotate(geom, -angle, origin=(0, 0)), x, y)


def _sweep(path, shape, w, h, tol, radius=None, track=None):
    if shape == "r":
        r = w / 2
        if track is not None and r > 4.25:
            track[0] = max(track[0], _sagitta(r, tol))
        return path.buffer(r, quad_segs=_resolution(r, tol))
    # 固定方向光圈沿每段平移的扫掠区域。
    stamps = [_pad(x, y, shape, w, h, 0, tol, radius, track) for x, y in path.coords]
    return union_all([a.union(b).convex_hull for a, b in zip(stamps, stamps[1:])])


def _rows(text):
    # E105 也可能省略 SE，此时 OE 后的新图元或文件末尾结束该面。
    surface = False
    for raw in text.splitlines():
        row = re.sub(r"^#\d+\s+", "", raw.partition(";")[0].strip()).split()
        if row:
            kind = row[0].lstrip("#").upper()
            if kind in ("P", "L", "A", "S", "SE", "OB", "OS", "OC", "OE", "T", "B"):
                if surface and kind in ("P", "L", "A", "S", "T", "B"):
                    yield "SE", ["SE"]
                surface = kind == "S" or (surface and kind in ("OB", "OS", "OC", "OE"))
                yield kind, row
    if surface:
        yield "SE", ["SE"]


def _xy(row, start=1):
    point = tuple(float(row[i]) * 25.4 for i in (start, start + 1))
    if not all(math.isfinite(v) for v in point):
        raise ValueError("非有限坐标")
    return point


def _surface(rows, tol, track=None):
    area, ring = Polygon(), []
    closed = False
    for kind, row in rows:
        if kind == "OB" and not ring:
            ring = [_xy(row)]
            mode = row[3]
        elif kind == "OS" and ring:
            ring.append(_xy(row))
        elif kind == "OC" and ring and row[5] in ("Y", "N"):
            ring.extend(_arc(ring[-1], _xy(row), _xy(row, 3), row[5] == "Y", tol, track)[1:])
        elif kind == "OE" and len(ring) >= 3 and mode in ("I", "H"):
            part = Polygon(ring)
            if not part.is_valid:
                raise ValueError("Surface 轮廓自交")
            area = area.union(part) if mode == "I" else area.difference(part)
            ring = []
        elif kind == "SE":
            closed = True
            break
        else:
            raise ValueError("Surface 边界不完整")
    if ring or area.is_empty or not closed:
        raise ValueError("缺少完整 Surface 轮廓")
    return area


def symbol_outline(symbol, text, tol):
    return _symbol_layer(symbol, text, tol).copper


def _symbol_layer(symbol, text, tol):
    """只接受指定符号的实时 FEATURES，避免把残留的图层或其他符号当作轮廓。"""
    lines = text.strip().splitlines() if isinstance(text, str) else []
    if not lines or lines[0].strip() != f"### Symbol - {symbol} features data ###":
        raise ValueError(f"自定义焊盘 {symbol} 的轮廓来源未确认")
    # 符号内不允许静默忽略未知记录，也不递归展开其他私有符号。
    for line in lines[1:]:
        if line.strip() and not re.match(r"^#(?:P|L|A|S|OB|OS|OC|OE|SE)(?:\s|$)", line.strip()):
            raise ValueError(f"自定义焊盘 {symbol} 含未识别的轮廓记录")
    layer = build_layer(symbol, text, tol=tol)
    if layer.copper.is_empty or not layer.copper.area:
        raise ValueError(f"自定义焊盘 {symbol} 缺少有效轮廓")
    return layer


def _arc_points(cx, cy, r, start, sweep, sign, tol, track=None):
    if track is not None and r > 4.25:
        track[0] = max(track[0], _sagitta(r, tol))
    n = max(2, math.ceil(sweep * _resolution(r, tol) * 2 / math.pi))
    step = sign * sweep / n
    return [(cx + r * math.cos(start + step * i),
             cy + r * math.sin(start + step * i)) for i in range(n + 1)]


def _arc_round_sweep(a, b, center, cw, hw, tol, track=None):
    """圆形光圈沿圆弧扫掠直接生成光滑圆环扇区，避免折线 buffer 产生微米级伪碎边。"""
    r = math.dist(a, center)
    cx, cy = center
    start, end = (math.atan2(y - cy, x - cx) for x, y in (a, b))
    sign = -1 if cw else 1
    sweep = (sign * (end - start)) % math.tau or math.tau
    r_out = r + hw
    if track is not None and r_out > 4.25:
        track[0] = max(track[0], _sagitta(r_out, tol))
    if sweep >= math.tau - 1e-9:
        outer = Point(cx, cy).buffer(r_out, quad_segs=_resolution(r_out, tol))
        if r <= hw + 1e-6:
            return outer
        inner = Point(cx, cy).buffer(r - hw, quad_segs=_resolution(r - hw, tol))
        return outer.difference(inner)
    if r <= hw + 1e-6 or sweep >= math.tau - 2.0 * math.asin(min(1.0, hw / r)) - 0.05:
        return None
    t_end = start + sign * sweep
    outer = _arc_points(cx, cy, r_out, start, sweep, sign, tol, track)
    cap_end = _arc_points(b[0], b[1], hw, t_end, math.pi, sign, tol, track)[1:-1]
    inner = _arc_points(cx, cy, r - hw, t_end, sweep, -sign, tol, track)
    cap_start = _arc_points(a[0], a[1], hw, start + sign * math.pi, math.pi, sign, tol, track)[1:-1]
    poly = Polygon(outer + cap_end + inner + cap_start)
    return poly if poly.is_valid and not poly.is_empty else None


def _read_features(text, tol, outline=None, track=None):
    rows = iter(_rows(text))
    for i, (kind, row) in enumerate(rows):
        path = None
        if kind == "S":
            yield row[1], Feature(kind, _surface(rows, tol, track), None, 0., "Surface", i)
            continue
        if kind not in ("P", "L", "A"):
            raise ValueError(f"暂不支持图元 {kind}")
        col = {"P": 3, "L": 5, "A": 7}[kind]
        symbol, polarity = row[col], row[col+1]
        a = _xy(row)
        try:
            shape, w, h, radius = _aperture_dimensions(symbol)
        except _UnknownSymbol:
            if kind != "P" or outline is None:
                raise
            geom = outline(symbol)
            if row[-1] == "Y":
                geom = scale(geom, xfact=-1, origin=(0, 0))
            geom = translate(rotate(geom, -_pad_angle(row), origin=(0, 0)), *a)
            yield polarity, Feature(kind, geom, None, 0., symbol, i)
            continue
        if kind == "P":
            geom = _pad(*a, shape, w, h, _pad_angle(row), tol, radius, track)
        else:
            b = _xy(row, 3)
            if kind == "A" and row[-1] not in ("Y", "N"):
                raise ValueError("圆弧缺少方向")
            if kind == "A":
                center, cw = _xy(row, 5), row[-1] == "Y"
                coords = _arc(a, b, center, cw, tol, track)
                path = LineString(coords)
                geom = _arc_round_sweep(a, b, center, cw, w / 2, tol, track) if shape == "r" else None
                if geom is None:
                    geom = _sweep(path, shape, w, h, tol, radius, track)
            else:
                path = LineString([a, b])
                geom = _sweep(path, shape, w, h, tol, radius, track)
        yield polarity, Feature(kind, geom, path, min(w, h), symbol, i)


def compress_feature_source(text):
    """剥离属性后缀并压缩几何行，供临界局部高精复算按需解压。"""
    lines = []
    for raw in text.splitlines():
        head = raw.partition(";")[0].strip()
        if head and head != "#" and not head.startswith(("# ", "##")):
            lines.append(head)
    return zlib.compress("\n".join(lines).encode("ascii", errors="replace"), level=1)


def decompress_feature_source(data):
    return zlib.decompress(data).decode("ascii")


def _feature_blocks(text):
    """按绘制顺序生成完整图元和保守包围盒。未知符号等不能安全排除的记录始终保留。"""
    surf = surf_box = None
    # 同层焊盘和走线常复用少量标准符号。仅在这次扫描内缓存其尺寸。
    dimensions = lru_cache(maxsize=128)(_aperture_dimensions)

    def expand_box(bx, px, py, pad=0.0):
        lx, ly, hx, hy = px - pad, py - pad, px + pad, py + pad
        return (lx, ly, hx, hy) if bx is None else (min(bx[0], lx), min(bx[1], ly), max(bx[2], hx), max(bx[3], hy))

    for raw in text.splitlines():
        head = raw.partition(";")[0].strip()
        parts = re.sub(r"^#\d+\s+", "", head).split() if head else []
        if not parts:
            continue
        kind = parts[0].lstrip("#").upper()
        if surf is not None:
            if kind in ("OB", "OS", "OC", "OE", "SE"):
                surf.append(head)
                try:
                    if kind in ("OB", "OS"):
                        px, py = _xy(parts)
                        surf_box = expand_box(surf_box, px, py)
                    elif kind == "OC":
                        px, py = _xy(parts)
                        ox, oy = _xy(parts, 3)
                        surf_box = expand_box(surf_box, ox, oy, math.hypot(px - ox, py - oy))
                except (ValueError, IndexError):
                    surf_box = None
                if kind == "SE":
                    yield "\n".join(surf), surf_box
                    surf = surf_box = None
                continue
            yield "\n".join(surf), surf_box
            surf = surf_box = None
        if kind == "S":
            surf, surf_box = [head], None
            continue
        if kind not in ("P", "L", "A"):
            yield head, None
            continue
        try:
            col = {"P": 3, "L": 5, "A": 7}[kind]
            _, w, h, _ = dimensions(parts[col])
            pad = max(w, h) * 0.75 + 0.05
            ax, ay = _xy(parts)
            if kind == "P":
                bx = (ax - pad, ay - pad, ax + pad, ay + pad)
            elif kind == "L":
                bx2, by2 = _xy(parts, 3)
                bx = (min(ax, bx2) - pad, min(ay, by2) - pad, max(ax, bx2) + pad, max(ay, by2) + pad)
            else:
                ox, oy = _xy(parts, 5)
                r = math.hypot(ax - ox, ay - oy) + pad
                bx = (ox - r, oy - r, ox + r, oy + r)
        except (ValueError, IndexError):
            bx = None
        yield head, bx
    if surf is not None:
        yield "\n".join(surf), surf_box


def filter_features_in_window(text, cx, cy, radius):
    """少量临界点直接筛选，避免为整层构建索引。"""
    if len(text) <= WINDOW_SOURCE_LIMIT:
        return text
    x1, y1, x2, y2 = cx - radius, cy - radius, cx + radius, cy + radius
    return "\n".join(block for block, b in _feature_blocks(text)
                     if b is None or not (b[2] < x1 or b[0] > x2 or b[3] < y1 or b[1] > y2))


class FeatureWindows:
    """一次核对内复用同一层的窗口筛选，连续查询时再建立空间索引。"""

    def __init__(self, text):
        self._text = text
        self._first = True

    def _build_index(self):
        self._blocks, self._always = [], []
        bounds = []
        for block, rect in _feature_blocks(self._text):
            if rect is None:
                self._always.append(len(self._blocks))
                # 批量 box 对 NaN 返回 None，STRtree 跳过该项但保留原始序号。
                rect = (math.nan,) * 4
            self._blocks.append(block)
            bounds.append(rect)
        self._tree = STRtree(boxes(*zip(*bounds)) if bounds else [])
        self._text = None

    def select(self, cx, cy, radius):
        if self._first:
            self._first = False
            return filter_features_in_window(self._text, cx, cy, radius)
        if self._text is not None:
            self._build_index()
        hits = self._tree.query(box(cx - radius, cy - radius, cx + radius, cy + radius))
        # 正负片顺序决定实铜，空间查询结果必须按原始行序还原。
        return "\n".join(self._blocks[i] for i in sorted([*hits, *self._always]))


def valid_net(name):
    return name.strip().lower() not in ("", "none", "n/a", "unknown", "$none$", "no_net", "n/c")


def feature_nets(text):
    found = False
    for raw in text.splitlines():
        if re.match(r"^(?:#\d+\s+)?#?[PLAS]\s", raw.strip(), re.I):
            found = True
            net = re.search(r"(?:[;,\s])\.net_name=([^;,\s]+)", raw)
            yield net.group(1) if net else ""
    if not found and not _empty_features(text):
        raise ValueError("无法解析图元")


def _empty_features(text):
    return all(r.startswith(("# ", "##")) or r == "#" or not r.strip() for r in text.strip().splitlines())


def build_layer(name, text, profile=None, negative=False, tol=TOL, *, outline=None):
    """反向累计后续擦除区，避免早期负片误删后绘制的正片。"""
    features = []
    erased = Polygon()
    pending_erased = []
    erased_bounds = None
    track = [tol]
    records = list(_read_features(text, tol, outline, track))
    names = list(feature_nets(text))
    if len(names) == len(records):
        records = [(polarity, replace(f, net=net)) for (polarity, f), net in zip(records, names)]
    if not records and not _empty_features(text):
        raise ValueError("无法解析图元")
    for polarity, f in reversed(records):
        if polarity not in ("P", "N"):
            raise ValueError("图元极性未知")
        if (polarity == "N") != negative:
            pending_erased.append(f.geom)
        else:
            if pending_erased:
                erased = union_all(pending_erased if erased.is_empty else [erased, *pending_erased])
                pending_erased.clear()
                erased_bounds = None if erased.is_empty else erased.bounds
            if erased_bounds is None:
                geom = f.geom
            else:
                gx1, gy1, gx2, gy2 = f.geom.bounds
                ex1, ey1, ex2, ey2 = erased_bounds
                if gx2 < ex1 or gx1 > ex2 or gy2 < ey1 or gy1 > ey2:
                    geom = f.geom
                else:
                    geom = f.geom.difference(erased)
            if not geom.is_empty:
                features.append(replace(f, geom=geom))
    if pending_erased:
        erased = union_all(pending_erased if erased.is_empty else [erased, *pending_erased])
    if negative:
        if profile is None:
            raise ValueError("负片层缺少 Profile")
        features.append(Feature("S", profile.difference(erased), None, 0., "Surface", -1))
    copper = union_all([f.geom for f in features]) if features else Polygon()
    if not copper.is_valid:
        raise ValueError("铜面拓扑无效")
    return BoardLayer(name, copper, tuple(reversed(features)), profile, arc_tol=max(TOL, track[0]))
