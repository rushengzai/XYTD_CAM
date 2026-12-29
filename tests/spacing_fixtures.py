"""Spacing fixtures."""

from xytd_cam.modules.line_check.geometry import BoardLayer, Feature
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.modules.line_check.width import analyze_width
from shapely.geometry import LineString
from shapely.ops import unary_union


def board(*items, name="gtl", profile=None):
    feats = tuple(Feature(k, g, None, 0., "", i) for i, (k, g) in enumerate(items))
    return BoardLayer(name, unary_union([f.geom for f in feats]), feats, profile)


def mesh_paths(x, y, rows, split):
    paths = []
    for i in range(3):
        u, v = x+i*.09, y+i*.09
        paths.append([(u, y), (u, y+.18)])
        a, b = rows.get(i, (x, x+.18))
        stations = sorted({a, x, x+.18, b}) if split else [a, b]
        paths.extend([(left, v), (right, v)] for left, right in zip(stations, stations[1:]))
    return paths


def mesh_scan(paths, same=False, profile=None):
    features = tuple(Feature("L", p.buffer(.0254), p, .0508, "r2", i, "GND" if same else "")
                     for i, p in enumerate(map(LineString, paths)))
    layer = BoardLayer("gtl", unary_union([f.geom for f in features]), features, profile)
    _, grids, errors = analyze_width(layer)
    assert not errors, errors
    gaps, errors = analyze_spacing({"gtl": layer}, ("gtl",), {"gtl": grids}, [])
    assert not errors, errors
    return gaps


def scan(layer, grids=()):
    findings, errors = analyze_spacing({"gtl": layer}, ("gtl",), {"gtl": set(grids)}, [])
    assert not errors, errors
    return findings
