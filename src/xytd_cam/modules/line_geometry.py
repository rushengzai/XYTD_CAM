"""以 mm 还原 Genesis FEATURES。铜面决定测量边界，图元只保留来源与身份。"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

# 开发版由冻结的 Runner 通过 --dev-src 加载这里的源码，同样需要项目内依赖目录。
_local = Path(__file__).resolve().parents[3] / ".line_deps"
if _local.is_dir() and str(_local) not in sys.path:
    sys.path.append(str(_local))

from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize_full, unary_union


MIL = 0.0254
# 每条圆弧的弦高预算（mm）。接近制程线时用更小预算局部复算。
TOL = 0.00002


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


def _resolution(r, tol):
    return max(8, min(4096, math.ceil(math.pi / 4 * math.sqrt(r / (2 * tol)))))


def _arc(a, b, center, cw, tol):
    r = math.dist(a, center)
    if not r or abs(math.dist(b, center) - r) > 0.0001:
        raise ValueError("圆弧半径不一致")
    cx, cy = center
    start, end = (math.atan2(y - cy, x - cx) for x, y in (a, b))
    sign = -1 if cw else 1
    sweep = (sign * (end - start)) % math.tau or math.tau
    n = max(2, math.ceil(sweep * _resolution(r, tol) * 2 / math.pi))
    def point(i):
        t = start + sign * sweep * i / n
        return cx + r * math.cos(t), cy + r * math.sin(t)
    return [a] + [point(i) for i in range(1, n)] + [b]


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


def aperture(symbol):
    match = re.fullmatch(r"(r|s|rect|oval)(\d+(?:\.\d+)?)(?:x(\d+(?:\.\d+)?))?", symbol.lower())
    if not match:
        raise ValueError(f"不支持的符号 {symbol}")
    shape, w, h = match.groups()
    if bool(h) != (shape in ("rect", "oval")):
        raise ValueError(f"符号尺寸缺失 {symbol}")
    width, height = float(w) * MIL, float(h or w) * MIL
    if not (0 < min(width, height) <= max(width, height) < 10000):
        raise ValueError(f"无效尺寸 {symbol}")
    return shape, width, height


def _pad(x, y, shape, w, h, angle, tol):
    r = min(w, h) / 2
    if shape in ("rect", "s"):
        geom = box(-w/2, -h/2, w/2, h/2)
    elif w == h:
        geom = Point(0, 0).buffer(r, resolution=_resolution(r, tol))
    else:
        dx, dy = w/2 - r, h/2 - r
        geom = LineString([(-dx, -dy), (dx, dy)]).buffer(r, resolution=_resolution(r, tol))
    return translate(rotate(geom, -angle, origin=(0, 0)), x, y)


def _sweep(path, shape, w, h, tol):
    if shape == "r":
        return path.buffer(w / 2, resolution=_resolution(w/2, tol))
    # 固定方向光圈沿每段平移的扫掠区域。
    stamps = [_pad(x, y, shape, w, h, 0, tol) for x, y in path.coords]
    return unary_union([a.union(b).convex_hull for a, b in zip(stamps, stamps[1:])])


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


def _surface(rows, tol):
    area, ring = Polygon(), []
    closed = False
    for kind, row in rows:
        if kind == "OB" and not ring:
            ring = [_xy(row)]
            mode = row[3]
        elif kind == "OS" and ring:
            ring.append(_xy(row))
        elif kind == "OC" and ring and row[5] in ("Y", "N"):
            ring.extend(_arc(ring[-1], _xy(row), _xy(row, 3), row[5] == "Y", tol)[1:])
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


def _read_features(text, tol):
    rows = iter(_rows(text))
    for i, (kind, row) in enumerate(rows):
        path = None
        if kind == "S":
            yield row[1], Feature(kind, _surface(rows, tol), None, 0., "Surface", i)
            continue
        if kind not in ("P", "L", "A"):
            raise ValueError(f"暂不支持图元 {kind}")
        col = {"P": 3, "L": 5, "A": 7}[kind]
        symbol, polarity = row[col], row[col+1]
        shape, w, h = aperture(symbol)
        a = _xy(row)
        if kind == "P":
            args = row[5:]
            if args and args[-1] in ("Y", "N"):
                args = args[:-1]
            angle = float(args[-1]) if args else 0.
            if not math.isfinite(angle):
                raise ValueError("焊盘角度无效")
            geom = _pad(*a, shape, w, h, angle, tol)
        else:
            b = _xy(row, 3)
            if kind == "A" and row[-1] not in ("Y", "N"):
                raise ValueError("圆弧缺少方向")
            coords = [a, b] if kind == "L" else _arc(a, b, _xy(row, 5), row[-1] == "Y", tol)
            path = LineString(coords)
            geom = _sweep(path, shape, w, h, tol)
        yield polarity, Feature(kind, geom, path, min(w, h), symbol, i)


def build_layer(name, text, profile=None, negative=False, tol=TOL):
    """反向累计后续擦除区，避免早期负片误删后绘制的正片。"""
    features = []
    erased = Polygon()
    records = list(_read_features(text, tol))
    names = []
    for raw in text.splitlines():
        if re.match(r"^(?:#\d+\s+)?#?[PLAS]\s", raw.strip(), re.I):
            net = re.search(r"(?:[;,\s])\.net_name=([^;,\s]+)", raw)
            names.append(net.group(1) if net else "")
    if len(names) == len(records):
        records = [(polarity, replace(f, net=net)) for (polarity, f), net in zip(records, names)]
    if not records and text.strip() and not all(r.startswith(("# ", "##")) or r == "#" or not r.strip() for r in text.strip().splitlines()):
        raise ValueError("无法解析图元")
    for polarity, f in reversed(records):
        if polarity not in ("P", "N"):
            raise ValueError("图元极性未知")
        if (polarity == "N") != negative:
            erased = erased.union(f.geom)
        else:
            geom = f.geom if erased.is_empty else f.geom.difference(erased)
            if not geom.is_empty:
                features.append(replace(f, geom=geom))
    if negative:
        if profile is None:
            raise ValueError("负片层缺少 Profile")
        features.append(Feature("S", profile.difference(erased), None, 0., "Surface", -1))
    copper = unary_union([f.geom for f in features]) if features else Polygon()
    if not copper.is_valid:
        raise ValueError("铜面拓扑无效")
    return BoardLayer(name, copper, tuple(reversed(features)), profile)
