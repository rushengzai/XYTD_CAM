"""单体图的 A0 工程图框、矢量文字与偏好。"""

from __future__ import annotations

import ctypes
import json
import math
import struct
import tempfile
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass
from datetime import date
from functools import lru_cache, partial
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from xytd_cam.core.step_naming import _read_dock_prefs, dock_prefs_path
from xytd_cam.ui.contracts import MakeDwgFrameConfig

Bounds = Tuple[float, float, float, float]
Segment = Tuple[float, float, float, float]
DEFAULT_FRAME_CONFIG = MakeDwgFrameConfig()
_PREFS_KEY = "makedwg_frame"

_OUTER = (0.0, 0.0, 1189.0, 841.0)
_INNER = (28.0, 26.0, 1161.0, 815.0)
_BADGE_HEIGHT = 40.0
_CONTROL_HEIGHT = 43.0
_CHANGE_HEIGHT = 55.0
_TITLE_HEIGHT = 122.0
_TOLERANCE_ROW = 17.0
_TOLERANCE_TEXT = (
    "● 一般公差:", "0--80:+/-0.10mm", "80--120:+/-0.15mm", "120以上:+/-0.2mm",
    "● 覆盖膜贴合偏位公差: ±0.2mm", "● 丝印位置公差: +/-0.2mm",
    "● 补强板、胶纸位置公差: +/-0.2mm", "● 钢片补强毛刺<=0.2mm",
)
_CLEAR_INSET = 8.0
CLEAR_BOX_BASE: Bounds = (
    _INNER[0] + _CLEAR_INSET,
    _INNER[1] + max(_TITLE_HEIGHT, _TOLERANCE_ROW * len(_TOLERANCE_TEXT)) + _CLEAR_INSET,
    _INNER[2] - _CLEAR_INSET,
    _INNER[3] - max(_BADGE_HEIGHT, _CONTROL_HEIGHT, _CHANGE_HEIGHT) - _CLEAR_INSET,
)
CLEAR_BOX_ASPECT = (CLEAR_BOX_BASE[2] - CLEAR_BOX_BASE[0]) / (CLEAR_BOX_BASE[3] - CLEAR_BOX_BASE[1])


def _clean_config(raw: object) -> MakeDwgFrameConfig:
    if not isinstance(raw, dict):
        return DEFAULT_FRAME_CONFIG
    values = asdict(DEFAULT_FRAME_CONFIG)
    for name, default in values.items():
        value = raw.get(name)
        if type(value) is not type(default):
            continue
        if isinstance(value, str):
            value = " ".join(value.split())
            if not value or not value.isprintable():
                continue
        values[name] = value
    return MakeDwgFrameConfig(**values)


def load_makedwg_frame_config() -> MakeDwgFrameConfig:
    try:
        return _clean_config(_read_dock_prefs(dock_prefs_path()).get(_PREFS_KEY))
    except (OSError, ValueError):
        return DEFAULT_FRAME_CONFIG


def save_makedwg_frame_config(config: MakeDwgFrameConfig) -> MakeDwgFrameConfig:
    config = _clean_config(asdict(config))
    path = dock_prefs_path()
    try:
        prefs = _read_dock_prefs(path)
    except (FileNotFoundError, ValueError):
        prefs = {}
    prefs[_PREFS_KEY] = asdict(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    temp_path = Path(stream.name)
    try:
        with stream:
            json.dump(prefs, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    return config


@dataclass(frozen=True)
class FramePlacement:
    scale: float
    origin_x: float
    origin_y: float
    outer_bounds: Bounds
    clear_bounds: Bounds


def frame_symbol_width_mil(scale: float) -> int:
    return max(4, min(20, round(scale * 6)))


def compute_frame_placement(
    content_bounds: Bounds, *, max_fill_ratio: float = 0.86, min_scale: float = 0.20,
) -> FramePlacement:
    x0, y0, x1, y1 = content_bounds
    if not all(map(math.isfinite, content_bounds)) or x1 < x0 or y1 < y0:
        raise ValueError("单体图内容边界无效。")
    if not 0 < max_fill_ratio <= 1 or not math.isfinite(min_scale) or min_scale <= 0:
        raise ValueError("图框填充率或最小缩放系数无效。")
    left, bottom, right, top = CLEAR_BOX_BASE
    scale = max(min_scale, (x1 - x0) / ((right - left) * max_fill_ratio),
                (y1 - y0) / ((top - bottom) * max_fill_ratio))
    ox = (x0 + x1 - (left + right) * scale) / 2
    oy = (y0 + y1 - (bottom + top) * scale) / 2
    return FramePlacement(
        scale, ox, oy,
        (ox, oy, ox + _OUTER[2] * scale, oy + _OUTER[3] * scale),
        (ox + left * scale, oy + bottom * scale, ox + right * scale, oy + top * scale),
    )


class _Fixed(ctypes.Structure):
    _fields_ = [("fract", wintypes.WORD), ("value", wintypes.SHORT)]


class _Mat2(ctypes.Structure):
    _fields_ = [(name, _Fixed) for name in ("eM11", "eM12", "eM21", "eM22")]


class _GlyphMetrics(ctypes.Structure):
    _fields_ = [
        ("gmBlackBoxX", wintypes.UINT), ("gmBlackBoxY", wintypes.UINT),
        ("gmptGlyphOrigin", wintypes.POINT), ("gmCellIncX", wintypes.SHORT),
        ("gmCellIncY", wintypes.SHORT),
    ]


_FONT_FACES = (
    ("SimHei", "黑体"), ("Microsoft YaHei", "微软雅黑"), ("SimSun", "宋体"),
)
_GDI_ERROR = 0xFFFFFFFF
_GGO_NATIVE = 0x0002
_GGO_GLYPH_INDEX = 0x0080
_GGI_MARK_NONEXISTING_GLYPHS = 1
_TT_POLYGON_TYPE = 24
_TT_PRIM_LINE = 1
_TT_PRIM_QSPLINE = 2


@lru_cache(maxsize=1)
def _gdi():
    if not hasattr(ctypes, "WinDLL"):
        raise RuntimeError("单体图文字矢量化需要 Windows GDI。")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    hdc, font, obj = wintypes.HDC, wintypes.HFONT, wintypes.HGDIOBJ
    signatures = (
        ("CreateCompatibleDC", (hdc,), hdc),
        ("DeleteDC", (hdc,), wintypes.BOOL),
        ("CreateFontW", (ctypes.c_int,) * 5 + (wintypes.DWORD,) * 8 + (wintypes.LPCWSTR,), font),
        ("SelectObject", (hdc, obj), obj),
        ("DeleteObject", (obj,), wintypes.BOOL),
        ("GetTextFaceW", (hdc, ctypes.c_int, wintypes.LPWSTR), ctypes.c_int),
        ("GetGlyphIndicesW", (hdc, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.WORD),
                              wintypes.DWORD), wintypes.DWORD),
        ("GetGlyphOutlineW", (hdc, wintypes.UINT, wintypes.UINT, ctypes.POINTER(_GlyphMetrics),
                              wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(_Mat2)), wintypes.DWORD),
    )
    for name, argtypes, restype in signatures:
        function = getattr(gdi, name)
        function.argtypes = argtypes
        function.restype = restype
    return gdi


@contextmanager
def _selected_font(gdi, dc, face):
    # 负高度指定字符高度，使用 TrueType 精度。
    handle = gdi.CreateFontW(-1024, 0, 0, 0, 400, 0, 0, 0, 1, 7, 0, 0, 0, face)
    if not handle:
        yield False
        return
    try:
        previous = gdi.SelectObject(dc, handle)
        if not previous or previous == ctypes.c_void_p(-1).value:
            yield False
            return
        try:
            yield True
        finally:
            gdi.SelectObject(dc, previous)
    finally:
        gdi.DeleteObject(handle)


def _curve_segments(data: bytes) -> Tuple[Segment, ...]:
    segments = []
    offset = 0
    while offset < len(data):
        size, kind, x, y = struct.unpack_from("<IIii", data, offset)
        end = offset + size
        if kind != _TT_POLYGON_TYPE or size < 16 or end > len(data):
            raise RuntimeError("Windows GDI 返回了无效的文字轮廓。")
        start = current = (x / 65536, y / 65536)
        offset += 16
        while offset < end:
            kind, count = struct.unpack_from("<HH", data, offset)
            offset += 4
            if not count or offset + count * 8 > end:
                raise RuntimeError("Windows GDI 返回了无效的文字曲线。")
            points = [(x / 65536, y / 65536) for x, y in
                      struct.iter_unpack("<ii", data[offset:offset + count * 8])]
            offset += count * 8
            if kind == _TT_PRIM_LINE:
                for point in points:
                    if current != point:
                        segments.append((*current, *point))
                    current = point
            elif kind == _TT_PRIM_QSPLINE and count >= 2:
                for index, control in enumerate(points[:-1]):
                    following = points[index + 1]
                    target = following if index == count - 2 else (
                        (control[0] + following[0]) / 2, (control[1] + following[1]) / 2,
                    )
                    previous = current
                    for t in (0.25, 0.5, 0.75, 1.0):
                        u = 1.0 - t
                        point = tuple(u * u * a + 2 * u * t * b + t * t * c
                                      for a, b, c in zip(current, control, target))
                        if previous != point:
                            segments.append((*previous, *point))
                        previous = point
                    current = target
            else:
                raise RuntimeError(f"无法处理 Windows GDI 文字曲线类型 {kind}。")
        if current != start:
            segments.append((*current, *start))
    return tuple(segments)


@lru_cache(maxsize=1024)
def _glyph(character: str) -> Tuple[Tuple[Segment, ...], float]:
    gdi = _gdi()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        raise RuntimeError("无法创建 Windows GDI 文字设备上下文。")
    try:
        for face, localized in _FONT_FACES:
            with _selected_font(gdi, dc, face) as selected:
                actual_face = ctypes.create_unicode_buffer(32)
                if (not selected or not gdi.GetTextFaceW(dc, len(actual_face), actual_face)
                        or actual_face.value.casefold() not in (face.casefold(), localized)):
                    continue
                glyph_index = wintypes.WORD()
                if (ord(character) > 0xFFFF or
                        gdi.GetGlyphIndicesW(dc, character, 1, ctypes.byref(glyph_index),
                                             _GGI_MARK_NONEXISTING_GLYPHS) == _GDI_ERROR or
                        glyph_index.value == 0xFFFF):
                    continue
                metrics = _GlyphMetrics()
                transform = _Mat2(_Fixed(0, 1), _Fixed(), _Fixed(), _Fixed(0, 1))
                args = (dc, glyph_index.value, _GGO_NATIVE | _GGO_GLYPH_INDEX, ctypes.byref(metrics))
                size = gdi.GetGlyphOutlineW(*args, 0, None, ctypes.byref(transform))
                if size == 0:
                    return (), metrics.gmCellIncX
                if size != _GDI_ERROR:
                    buffer = ctypes.create_string_buffer(size)
                    written = gdi.GetGlyphOutlineW(*args, size, buffer, ctypes.byref(transform))
                    if written == size:
                        return _curve_segments(buffer.raw), metrics.gmCellIncX
    finally:
        gdi.DeleteDC(dc)
    if character != "?":
        return _glyph("?")
    raise RuntimeError("无法从 SimHei、Microsoft YaHei 或 SimSun 提取文字轮廓。")


def _scanline_spans(outline: Sequence[Segment], pitch: float) -> Tuple[Tuple[float, float, float], ...]:
    """返回字形坐标中的水平区间 (左端, 右端, 高度)。"""
    edges = []
    for x0, y0, x1, y1 in outline:
        if y0 == y1:
            continue
        if y1 < y0:
            x0, y0, x1, y1 = x1, y1, x0, y0
        edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0)))
    if not edges:
        return ()

    edges.sort()
    start = edges[0][0] + pitch * 0.5
    top = max(edge[1] for edge in edges)
    active = []
    spans = []
    next_edge = 0
    for index in range(math.ceil((top - start) / pitch)):
        y = start + index * pitch
        if y >= top:
            break
        while next_edge < len(edges) and edges[next_edge][0] <= y:
            active.append(edges[next_edge])
            next_edge += 1
        active = [edge for edge in active if y < edge[1]]
        hits = sorted(x + (y - lower) * slope for lower, _, x, slope in active)
        pairs = iter(hits)
        spans.extend((a, b, y) for a, b in zip(pairs, pairs) if b > a)
    return tuple(spans)


@lru_cache(maxsize=1024)
def _glyph_scanlines(character: str, pitch: float) -> Tuple[Tuple[float, float, float], ...]:
    return _scanline_spans(_glyph(character)[0], pitch)


def _fit_text(
    value: str, box: Bounds, height: float, *, pad_x: float = 3.0, pad_y: float = 2.0,
    left_align: bool = False, base_stroke: float = 0.0,
) -> Tuple[Segment, ...]:
    x0, y0, x1, y1 = box
    width, available_height = x1 - x0 - 2 * pad_x, y1 - y0 - 2 * pad_y
    if min(width, available_height, height) <= 0:
        return ()
    advance = 0.0
    glyphs = []
    lines = []
    for character in value:
        glyph, step = _glyph(character)
        if glyph:
            glyphs.append((character, advance))
            lines.extend((a + advance, b, c + advance, d) for a, b, c, d in glyph)
        advance += step
    if not lines:
        return ()
    left = min(min(a, c) for a, _, c, _ in lines)
    right = max(max(a, c) for a, _, c, _ in lines)
    bottom = min(min(b, d) for _, b, _, d in lines)
    top = max(max(b, d) for _, b, _, d in lines)
    scale = min(width / (right - left), min(height, available_height) / (top - bottom))
    x = x0 + pad_x - left * scale if left_align else (x0 + x1 - (left + right) * scale) / 2
    y = (y0 + y1 - (bottom + top) * scale) / 2
    result = [(x + a * scale, y + b * scale, x + c * scale, y + d * scale) for a, b, c, d in lines]
    if base_stroke > 0:
        pitch = max(base_stroke * 0.70, 1e-4) / scale
        # 向下量化到 GDI 字形单位的 1/1024，便于复用缓存并保留笔刷重叠。
        pitch = max(1e-4 / scale, math.floor(pitch * 1024) / 1024 or pitch)
        inset = base_stroke * 0.42
        for character, offset in glyphs:
            offset_x = x + offset * scale
            for left, right, row in _glyph_scanlines(character, pitch):
                lx = offset_x + left * scale + inset
                rx = offset_x + right * scale - inset
                if rx > lx:
                    line_y = y + row * scale
                    result.append((lx, line_y, rx, line_y))
    return tuple(result)


def _rectangle(box: Bounds) -> Tuple[Segment, ...]:
    x0, y0, x1, y1 = box
    return ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0))


def _draw_row(
    lines: list[Segment], fit_text: Callable[..., Tuple[Segment, ...]], values: Sequence[str],
    xs: Sequence[float], top: float, bottom: float, height: float,
) -> None:
    for value, left, right in zip(values, xs, xs[1:]):
        lines.extend(fit_text(value, (left, bottom, right, top), height))


def build_frame_segments(
    job: str, config: MakeDwgFrameConfig, placement: FramePlacement, *, date_text: Optional[str] = None,
) -> Tuple[Segment, ...]:
    scale, ox, oy = placement.scale, placement.origin_x, placement.origin_y
    base_stroke = frame_symbol_width_mil(scale) * 0.0254 / scale
    fit_text = partial(_fit_text, base_stroke=base_stroke)
    left, bottom, right, top = _INNER
    x_max, y_max = _OUTER[2:]
    lines = list(_rectangle(_OUTER) + _rectangle(_INNER))
    for index, (number, letter) in enumerate(zip("1234", "ABCD")):
        x0 = left + index * (right - left) / 4
        x1 = left + (index + 1) * (right - left) / 4
        y1 = top - index * (top - bottom) / 4
        y0 = top - (index + 1) * (top - bottom) / 4
        for box in ((x0, top, x1, y_max), (x0, 0, x1, bottom)):
            lines.extend(fit_text(number, box, 15))
        for box in ((0, y0, left, y1), (right, y0, x_max, y1)):
            lines.extend(fit_text(letter, box, 15))
        if index < 3:
            lines.extend(((x1, top, x1, y_max), (x1, 0, x1, bottom),
                          (0, y0, left, y0), (right, y0, x_max, y0)))

    change_x = (716.0, 788.0, 1032.0, 1096.0, right)
    badges = (
        ("RoHS2.0", (left, top - _BADGE_HEIGHT, left + 114, top), 23),
        ("HF无卤", (left + 114, top - _BADGE_HEIGHT, left + 230, top), 27),
        ("受控文件", (change_x[0] - 133, top - _CONTROL_HEIGHT, change_x[0], top), 28),
    )
    for label, box, height in badges:
        x0, y0, x1, y1 = box
        lines.append((x0, y0, x1, y0))
        if x0 != left:
            lines.append((x0, y0, x0, y1))
        lines.extend(fit_text(label, box, height))
    lines.append((left + 230, top - _BADGE_HEIGHT, left + 230, top))
    change_y = tuple(top - row * _CHANGE_HEIGHT / 3 for row in range(4))
    lines.extend((x, change_y[-1], x, top) for x in change_x[:-1])
    lines.extend((change_x[0], y, right, y) for y in change_y[1:])
    _draw_row(lines, fit_text, ("更改标记", "更改说明", "日期", "审批"), change_x, *change_y[:2], 12)
    stamp = date.today().strftime("%Y.%m.%d") if date_text is None else date_text
    _draw_row(lines, fit_text, (config.revision, config.change_note, stamp, config.reviewer),
              change_x, *change_y[1:3], 10)

    tolerance_top = bottom + len(_TOLERANCE_TEXT) * _TOLERANCE_ROW
    for index, value in enumerate(_TOLERANCE_TEXT):
        upper = tolerance_top - index * _TOLERANCE_ROW
        lines.extend(fit_text(value, (left, upper - _TOLERANCE_ROW, 500.0, upper), 11, left_align=True))

    title_y = tuple(bottom + (5 - row) * _TITLE_HEIGHT / 5 for row in range(6))
    names_x = (508.0, 550.0, 701.0)
    labels_x = (701.0, 777.0, 1007.0)
    units_x = (1007.0, 1086.0, right)
    lines.append((names_x[0], title_y[0], right, title_y[0]))
    lines.extend((x, bottom, x, title_y[0]) for x in (*names_x, *units_x[:-1]))
    for y in title_y[1:-1]:
        lines.extend(((names_x[0], y, names_x[-1], y), (units_x[0], y, right, y)))
    lines.extend(((names_x[0], title_y[0], names_x[1], title_y[1]),
                  (units_x[1], title_y[1], right, title_y[2]),
                  (labels_x[1], bottom, labels_x[1], title_y[2])))
    lines.extend((labels_x[0], y, labels_x[-1], y) for y in title_y[2:4])

    for row, values in enumerate((
        ("", "姓  名"), ("绘图", config.drawer), ("审核", config.reviewer),
        ("QAE", config.qae), ("批准", config.approver),
    )):
        _draw_row(lines, fit_text, values, names_x, title_y[row], title_y[row + 1], 14)
    for row, values in enumerate((
        ("版本", config.revision), ("版次", ""), ("单位", "mm"), ("未注公差", "±0.1"), ("页次", "第1页 共1页"),
    )):
        _draw_row(lines, fit_text, values, units_x, title_y[row], title_y[row + 1], 13)
    lines.extend(fit_text("鑫盈通达电子科技有限公司", (labels_x[0], title_y[2], labels_x[-1], title_y[0]), 18))
    _draw_row(lines, fit_text, ("产品号", f"{job.upper()}-单体图"), labels_x, title_y[2], title_y[3], 15)
    lines.extend(fit_text("零件名称", (labels_x[0], bottom, labels_x[1], title_y[3]), 14))
    lines.extend(fit_text("单体图", (labels_x[1], bottom, labels_x[2], title_y[3]), 30))

    return tuple((ox + a * scale, oy + b * scale, ox + c * scale, oy + d * scale) for a, b, c, d in lines)


def write_r12_dxf(path: Path, segments: Sequence[Segment], layer_name: str) -> Path:
    if not layer_name or not layer_name.isascii() or not layer_name.isprintable():
        raise ValueError("DXF 层名须为可打印 ASCII 字符。")
    layers = ("0", layer_name) if layer_name != "0" else ("0",)
    with path.open("w", encoding="ascii", newline="\n") as stream:
        stream.write("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n")
        stream.write("0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n70\n1\n"
                     "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0\n0\nENDTAB\n")
        stream.write(f"0\nTABLE\n2\nLAYER\n70\n{len(layers)}\n")
        for name in layers:
            stream.write(f"0\nLAYER\n2\n{name}\n70\n0\n62\n7\n6\nCONTINUOUS\n")
        stream.write("0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nBLOCKS\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n")
        for x1, y1, x2, y2 in segments:
            stream.write(f"0\nLINE\n8\n{layer_name}\n10\n{x1:.9f}\n20\n{y1:.9f}\n30\n0.0\n"
                         f"11\n{x2:.9f}\n21\n{y2:.9f}\n31\n0.0\n")
        stream.write("0\nENDSEC\n0\nEOF\n")
    return path
