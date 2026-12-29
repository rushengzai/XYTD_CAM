"""Line measurements."""

from __future__ import annotations

import logging
from functools import lru_cache
import math
import re
from dataclasses import dataclass, field
from typing import Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from xytd_cam.core.chklist_utils import parse_category_catalog
from xytd_cam.modules.origin_common import copper_layers
from xytd_cam.ui.contracts import LayerMeta


logger = logging.getLogger("xytd_cam.modules.line_check")

CHECKLIST = "valor_analysis_signal"
ERF = "Outer (Mils)"
DEFAULT_SPACING_UM = "254"
# Genesis signal.erf 的 pp_spacing 上限为 20 mil = 508 µm。
EXPANDED_SPACING_UM = "508"
# 录制原样（pp_layer 由所选层替换）。**必须整体再套一层外层括号**：
# `chklist_cupd` 的 params 是一个「参数组」，少这层会返回 58010（见 genesis_pitfalls 第 14 条）。
PARAM_TEMPLATE = (
    "((pp_layer={layers})(pp_spacing={spacing})(pp_r2c=635)(pp_d2c=355.6)(pp_sliver=130)"
    "(pp_min_pad_overlap=127)"
    "(pp_tests=Spacing;Drill;Rout;Size;Sliver;Stubs;Center;SMD;Bottleneck;Pad Connection Check)"
    "(pp_selected=All)(pp_check_missing_pads_for_drills=Yes)"
    "(pp_use_compensated_rout=No)(pp_sm_spacing=No))"
)
# 结果窗口的间距类分类（截图红框那 5 项）：内部名 → 屏幕名。
# `chklist_report_cat` 会列出 60+ 个分类，只有这几个属于「线距」。
# `self_spacing` 不参与五类异网快照核对。同网间距另由几何测量，仅在设置线距门禁时判定超限。
SPACING_CATEGORY_KEYS: Tuple[Tuple[str, str], ...] = (
    ("p2p", "Pad to pad"),
    ("p2c", "Pad to circuit"),
    ("c2c", "Circuit to circuit"),
    ("l2l", "Line to Line"),
    ("c2l", "Circuit to Line"),
)
WIDTH_CATEGORY_KEY: Tuple[str, str] = ("conductor_width", "Conductor width")
ANNULAR_CATEGORY_KEY: Tuple[str, str] = ("pth_ar", "PTH (Comp) Annular ring")
PTH2C_CATEGORY_KEY: Tuple[str, str] = ("pth2c", "PTH to Copper")
_MAX_MEASURES = 128
RAW_TEXT_LIMIT = 2000

MIL_TO_MM = 0.0254


def mil_to_mm_text(mil: float) -> str:
    """mil 换算成 mm 文本（三位小数，现场口径统一用 mm 显示）。"""
    return f"{mil * MIL_TO_MM:.3f}"


def width_locate_half_span(size_mm: float, span_mm: float) -> float:
    return min(max(size_mm * 4.0, span_mm * 0.8, 1.5), 15.0)


def spacing_locate_half_span(size_mm: float) -> float:
    return min(max(size_mm * 20.0, 1.5), 8.0)


def _measurement_mm(value: str) -> float:
    try:
        mm = float(value)
    except (TypeError, ValueError):
        return 0.0
    return mm if math.isfinite(mm) and mm > 0 else 0.0


def _location(item):
    return item.layer, item.x, item.y, item.value


def catalog_category(text: str, category_key: str) -> Tuple[str, str, int]:
    for key, screen, total in parse_category_catalog(text):
        if key == category_key and total > 0:
            return key, screen, total
    return "", "", 0


def result_categories(text: str) -> Tuple[List[Tuple[str, str, int]], Tuple[str, str, int]]:
    """从分类清单里挑出 (间距类列表, 线宽类项)，都只保留真有测量的。

    空分类必须跳过：结果窗口对 0 处的分类不会切换视图，快照会导出上一次的分类数据。
    """
    wanted = dict(SPACING_CATEGORY_KEYS)
    spacing: List[Tuple[str, str, int]] = []
    width: Tuple[str, str, int] = ("", "", 0)
    for key, screen, total in parse_category_catalog(text):
        if total <= 0:
            continue
        if key in wanted:
            spacing.append((key, screen, total))
        elif key == WIDTH_CATEGORY_KEY[0]:
            width = (key, screen, total)
    return spacing, width


def line_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(layer.name for layer in copper_layers(layers))


def build_params(layers: Sequence[str], spacing_um: str = DEFAULT_SPACING_UM) -> str:
    return PARAM_TEMPLATE.format(
        layers=";".join(name.strip() for name in layers if name.strip()), spacing=spacing_um,
    )


def _clip(text: str, limit: int = RAW_TEXT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


_SYMBOL_SIZE = re.compile(r"^(?:r|s|round|square|oval|rect|line)([\d.]+)(?:x([\d.]+))?", re.IGNORECASE)


@lru_cache(maxsize=2048)
def symbol_size_mil(name: str) -> Optional[float]:
    """把 ODB++ 符号名换算成线宽（mil）：圆取直径、矩形取短边；认不出的返回 None。"""
    match = _SYMBOL_SIZE.match((name or "").strip())
    if not match:
        return None
    try:
        first = float(match.group(1))
        second = float(match.group(2)) if match.group(2) else first
    except (TypeError, ValueError):
        return None
    if first <= 0 or second <= 0:
        return None
    return min(first, second)


class _LayerFeatures(NamedTuple):
    total_features: int
    line_count: int
    min_mm_text: str
    min_symbol: str
    min_count: int
    x_mm: str
    y_mm: str
    span_mm: str = ""


def _histogram(client, entity: str, *, count_only=False) -> _LayerFeatures:
    args = f"-t layer -e {entity} -d "
    info = client.do_info(args + "FEAT_HIST", units="inch")
    total, lines, arcs = (int(info["gFEAT_HIST" + key]) for key in ("total", "line", "arc"))
    if min(lines, arcs) < 0 or total < lines + arcs:
        raise ValueError("图元统计不一致")
    if count_only or not lines:
        return _LayerFeatures(total, lines, "", "", 0, "", "")
    hist = client.do_info(args + "SYMS_HIST", units="inch")
    names, straight, curved = (hist["gSYMS_HIST" + key] for key in ("symbol", "line", "arc"))
    if not all(isinstance(col, list) and len(col) == len(names) for col in (names, straight, curved)):
        raise ValueError("符号统计列长度不一致")
    counts = [(int(n), int(a)) for n, a in zip(straight, curved)]
    if tuple(map(sum, zip(*counts))) != (lines, arcs) or any(min(pair) < 0 for pair in counts):
        raise ValueError("符号与图元统计不一致")
    sizes = [(size, name, n) for name, (n, _) in zip(names, counts)
             if n and (size := symbol_size_mil(name)) is not None]
    if not sizes:
        raise ValueError("非标准符号")
    size, name, count = min(sizes)
    return _LayerFeatures(total, lines, mil_to_mm_text(size), name, count, "", "")


def _record_kind(fields):
    if fields and fields[0].startswith("#") and fields[0][1:].isdigit():
        del fields[0]
    if fields:
        token = fields[0].upper()
        kind = token[1:] if token.startswith("#") else token
        if kind in ("L", "A", "P", "S", "T"):
            return kind
    return None


def _feature_records(text: str) -> Iterator[Tuple[str, List[str]]]:
    for raw in text.splitlines():
        fields = raw.split()
        if kind := _record_kind(fields):
            yield kind, fields


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Set[LayerMeta] = field(default_factory=set)
