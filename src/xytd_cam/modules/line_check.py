"""线宽线距检查（单只处理 · 对标录制 `valor_analysis_signal` 检查表）。

口径与实机录制逐条对齐（`specs/line_check.md`）：

`DO_INFO -d FEATURES` 逐层读内存图元 → `chklist_single(action=valor_analysis_signal)` →
`chklist_erf(erf=Outer (Mils))` →
`chklist_cupd(pp_layer=<所选层>;…)` → `chklist_run(area=profile)` →
`chklist_res_show`（先打开结果窗口）→
`chklist_report_cat` + `chklist_res_snapshot` 逐分类取数 → `chklist_res_close` → `chklist_close`。

取数口径（现场定稿）：
- 最小线距：结果窗口 5 个间距分类的第一处测量取最小值，同网络间距不计入。
- 最小线宽：**全部线路层**（GTL/GBL/L2~L11）特征直方图 Lines List 的最小 D 码，
  跨层取最小；与窗口显示值一致（features 里的符号名已是补偿后的值）。

**只读检查**：不修改任何图元。检出线距时隐藏窗口并保留测量结果，供定位时重新显示。

层范围：只处理 `GTL`、`GBL`、`L2`~`L11` 这类线路层（现场口径），
`pp_layer` 用分号列表直接写层名（Genesis 层过滤器语法 `comp;sold;il1;il2`）。
"""

from __future__ import annotations

import logging
import math
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from uuid import uuid4

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    LayerMeta, LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckPlace, LineCheckRequest, LineCheckResult, LineCheckServiceProtocol,
)

logger = logging.getLogger(__name__)

CHECKLIST = "valor_analysis_signal"
ERF = "Outer (Mils)"
DEFAULT_SPACING_UM = "254"
# Genesis signal.erf 的 pp_spacing 上限为 20 mil = 508 µm。
EXPANDED_SPACING_UM = "508"
# 现场口径：只显示这些线路层，其他层不出现在可选列表里
LINE_LAYER_WHITELIST: Tuple[str, ...] = (
    "GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11",
)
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
# `self_spacing`（Same Net Spacing）是同网络内部间距（实测 3.43 micron），不是制程线距，不取。
SPACING_CATEGORY_KEYS: Tuple[Tuple[str, str], ...] = (
    ("p2p", "Pad to pad"),
    ("p2c", "Pad to circuit"),
    ("c2c", "Circuit to circuit"),
    ("l2l", "Line to Line"),
    ("c2l", "Circuit to Line"),
)
# 线宽：DFM 的导体宽度分类，第一处即最小线宽。
# 口径与「特征直方图 → Lines List」的最小值一致（都是补偿后的实际线宽，
# features 文件里的原始 D 码还差一个 construct 增量，不能直接用）。
WIDTH_CATEGORY_KEY: Tuple[str, str] = ("conductor_width", "Conductor width")
# 结果快照/分类清单的落盘目录（Genesis 现场可写目录）
_DEFAULT_PROBE_DIR = Path("C:/genesis/share/tmp")
PROBE_DIR = _DEFAULT_PROBE_DIR
RAW_TEXT_LIMIT = 2000

INCH_TO_MM = 25.4
MIL_TO_MM = 0.0254
# features 图元行里「符号索引」所在的列（0 基）
_SYMBOL_FIELD = {"L": 5, "A": 7}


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


_CATEGORY_LINE = re.compile(r"^\.category\s+['\"]([^'\"]*)['\"]\s+['\"]([^'\"]*)['\"]\s+(.+)$", re.I)
_SIZE_FIELD = re.compile(r"([-+]?\d+(?:\.\d+)?)")


def parse_category_catalog(text: str) -> List[Tuple[str, str, int]]:
    """解析 `chklist_report_cat` 导出的分类清单，返回 [(内部名, 屏幕名, 测量总数)]。

    格式（见 `e105/all/helps/line/editor` 第 454 条）：
    `.category '<int_name>' '<screen_name>' <n1> <n2> <n3> <n4> <n5>`
    实测分隔符是**单引号**，n1..n5 是各严重度范围的测量数。
    """
    items: List[Tuple[str, str, int]] = []
    for raw_line in (text or "").splitlines():
        match = _CATEGORY_LINE.match(raw_line.strip())
        if not match:
            continue
        key = match.group(1).strip()
        screen = match.group(2).strip()
        if not key or not screen:
            continue
        counts = [int(number) for number in re.findall(r"\d+", match.group(3))]
        items.append((key, screen, sum(counts)))
    return items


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


def size_from_snapshot(text: str) -> Tuple[str, str]:
    """从快照首行取 (分类内部名, mm 文本)。

    实测格式是**空格分隔**（帮助文档写的逗号与 `x/y` 合并字段都不准）：
    `valor_analysis_signal 1 valor_analysis_signal c2c gtl 3.1466 199.1445 149.89 R 200`
    → 0 chklist / 1 act# / 2 act name / 3 **category** / 4 layer / 5 x / 6 y /
      7 **size** / 8 sev / 9 ERF value

    size 实测是 **micron**（149.89 → 0.150 mm）；若值本身已小于 1 则视为 mm。
    x/y 是 **mm**（检查表期间单位切到 mm；现场 features 坐标是 inch，量级正好差 25.4 倍）。
    """
    lines = (text or "").strip().splitlines()
    if not lines:
        return "", ""
    fields = lines[0].split()
    if len(fields) < 8:
        return "", ""
    match = _SIZE_FIELD.search(fields[7])
    if not match:
        return fields[3], ""
    value = float(match.group(1))
    millimetres = value if value < 1.0 else value / 1000.0
    return fields[3], f"{millimetres:.3f}"


def place_from_snapshot(text: str, category: str = "", index: int = 1) -> LineCheckPlace:
    """从快照首行取位置（层 + mm 坐标），供「查看栏」显示与定位。"""
    lines = (text or "").strip().splitlines()
    if not lines:
        return LineCheckPlace()
    fields = lines[0].split()
    if len(fields) < 8:
        return LineCheckPlace()
    try:
        x, y = float(fields[5]), float(fields[6])
    except (TypeError, ValueError):
        return LineCheckPlace()
    return LineCheckPlace(
        category=category or fields[3], layer=fields[4],
        x=f"{x:.4f}", y=f"{y:.4f}", index=index,
    )


def line_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    """按白名单筛出可检查的线路层，顺序固定为 GTL、GBL、L2…L11。"""
    by_name: Dict[str, LayerMeta] = {}
    for layer in layers:
        name = layer.name.strip()
        if name:
            by_name.setdefault(name.upper(), layer)
    picked: List[str] = []
    for candidate in LINE_LAYER_WHITELIST:
        layer = by_name.get(candidate.upper())
        if layer is not None and layer.layer_type.strip().lower() in ("signal", "mixed"):
            picked.append(layer.name.strip())
    return tuple(picked)


def build_params(layers: Sequence[str], spacing_um: str = DEFAULT_SPACING_UM) -> str:
    return PARAM_TEMPLATE.format(
        layers=";".join(name.strip() for name in layers if name.strip()), spacing=spacing_um,
    )


def _clip(text: str, limit: int = RAW_TEXT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


_SYMBOL_SIZE = re.compile(r"^(?:r|s|round|square|oval|rect|line)([\d.]+)(?:x([\d.]+))?", re.IGNORECASE)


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


def parse_features(text: str) -> Tuple[Dict[int, str], Dict[int, int], Dict[int, int]]:
    """解析 ODB++ features 文件。

    返回（符号表 {索引: 符号名}, 线段+圆弧 {索引: 条数}, 仅线段 {索引: 条数}）。

    图元行的字段位置（实测 `C:/genesis/fw/jobs/.../layers/gtl/features`）：
    - 线段 `L x1 y1 x2 y2 <sym> P <dcode>` → 符号在第 6 列（0 基下标 5）
    - 圆弧 `A x1 y1 x2 y2 xc yc <sym> P <dcode>` → 符号在第 8 列（下标 7）
    行尾的 `dcode` 是**孔径 D 码编号**，不是符号索引，取错会得到别的线宽。
    """
    symbols: Dict[int, str] = {}
    used: Dict[int, int] = {}
    lines: Dict[int, int] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("$"):
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0][1:].isdigit():
                symbols[int(parts[0][1:])] = parts[1].strip()
            continue
        # pad / text 等其它类型不参与线宽统计
        kind = line[0].upper()
        index = _SYMBOL_FIELD.get(kind)
        if index is None:
            continue
        fields = line.split()
        if len(fields) <= index:
            continue
        token = fields[index].lstrip("-")
        if token.isdigit():
            used[int(token)] = used.get(int(token), 0) + 1
            if kind == "L":
                lines[int(token)] = lines.get(int(token), 0) + 1
    return symbols, used, lines


def min_width_from_features(text: str) -> Tuple[str, str, int]:
    """从 features 文本里取最小线宽：返回（mm 文本, 符号名, 出现条数）。

    条数优先报**线段**条数（与特征直方图 Lines List 的计数一致）；该符号只有圆弧时
    才退回圆弧条数。
    """
    symbols, used, lines = parse_features(text)
    best: Optional[Tuple[float, str, int]] = None
    for index, count in used.items():
        name = symbols.get(index)
        if not name:
            continue
        size = symbol_size_mil(name)
        if size is None:
            continue
        if best is None or size < best[0]:
            best = (size, name, lines.get(index, 0) or count)
    if best is None:
        return "", "", 0
    size, name, count = best
    return mil_to_mm_text(size), name, count


def _feature_position(kind: str, coordinates: Sequence[str]) -> Tuple[str, str, str]:
    """线段定位到中点，圆弧定位到起点，统一换算为 mm。"""
    has_end = len(coordinates) >= 4
    span = 0.0
    try:
        xs, ys = map(float, coordinates[:2])
        if has_end:
            xe, ye = map(float, coordinates[2:4])
            span = math.hypot(xe - xs, ye - ys)
            if kind == "L":
                xs, ys = (xs + xe) / 2, (ys + ye) / 2
            elif len(coordinates) >= 6:
                xc, yc = map(float, coordinates[4:6])
                diameter = 2 * math.hypot(xc - xs, yc - ys)
                if not math.isfinite(diameter):
                    return "", "", ""
                span = max(span, diameter)
    except ValueError:
        return "", "", ""
    values_mm = (xs * INCH_TO_MM, ys * INCH_TO_MM, span * INCH_TO_MM)
    if not all(map(math.isfinite, values_mm)):
        return "", "", ""
    x_mm, y_mm, span_mm = values_mm
    return f"{x_mm:.4f}", f"{y_mm:.4f}", f"{span_mm:.4f}" if has_end else ""


def min_width_place(text: str) -> Tuple[str, str, int, str, str, str]:
    """取最小线宽、符号名、条数及一处图元的坐标和跨度（mm）。"""
    size, name, count = min_width_from_features(text)
    if not name:
        return "", "", 0, "", "", ""
    symbols, _, _ = parse_features(text)
    for raw_line in (text or "").splitlines():
        fields = raw_line.strip().split()
        if not fields:
            continue
        kind = fields[0].upper()
        symbol_at = _SYMBOL_FIELD.get(kind)
        if symbol_at is None or len(fields) <= symbol_at:
            continue
        token = fields[symbol_at].lstrip("-")
        if not token.isdigit() or symbols.get(int(token)) != name:
            continue
        x_mm, y_mm, span_mm = _feature_position(kind, fields[1:symbol_at])
        if x_mm and y_mm:
            return size, name, count, x_mm, y_mm, span_mm
    return size, name, count, "", "", ""


class _LayerFeatures(NamedTuple):
    total_features: int
    line_or_arc_count: int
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
    if count_only or not (lines or arcs):
        return _LayerFeatures(total, lines + arcs, "", "", 0, "", "")
    hist = client.do_info(args + "SYMS_HIST", units="inch")
    names, straight, curved = (hist["gSYMS_HIST" + key] for key in ("symbol", "line", "arc"))
    if not all(isinstance(col, list) and len(col) == len(names) for col in (names, straight, curved)):
        raise ValueError("符号统计列长度不一致")
    counts = [(int(n), int(a)) for n, a in zip(straight, curved)]
    if tuple(map(sum, zip(*counts))) != (lines, arcs) or any(min(pair) < 0 for pair in counts):
        raise ValueError("符号与图元统计不一致")
    sizes = [(symbol_size_mil(name), name, n or a) for name, (n, a) in zip(names, counts) if n or a]
    if not sizes or any(not size for size, _, _ in sizes):
        raise ValueError("非标准符号")
    size, name, count = min(sizes)
    if sum(value == size for value, _, _ in sizes) > 1:
        raise ValueError("同宽符号需按实际图元顺序取值")
    return _LayerFeatures(total, lines + arcs, mil_to_mm_text(size), name, count, "", "")


def _feature_records(text: str) -> Iterator[Tuple[str, List[str]]]:
    for raw_line in text.splitlines():
        fields = raw_line.split()
        if fields and fields[0].startswith("#") and fields[0][1:].isdigit():
            fields = fields[1:]
        if not fields:
            continue
        token = fields[0].upper()
        kind = token[1:] if token.startswith("#") else token
        if kind in ("L", "A", "P", "S", "T"):
            yield kind, fields


def _parse_live_features(text: str) -> _LayerFeatures:
    total = traces = lines = arcs = 0
    best_size: Optional[float] = None
    best_symbol = x_mm = y_mm = span_mm = ""
    for kind, fields in _feature_records(text):
        total += 1
        symbol_at = _SYMBOL_FIELD.get(kind)
        if symbol_at is None:
            continue
        traces += 1
        symbol = fields[symbol_at] if len(fields) > symbol_at else ""
        size = symbol_size_mil(symbol)
        if size is None:
            # 部分导出记录省略终点（线段）或圆心（圆弧），符号列相应提前。
            symbol_at -= 2
            symbol = fields[symbol_at] if len(fields) > symbol_at else ""
            size = symbol_size_mil(symbol)
        if size is None:
            continue
        if best_size is None or size < best_size:
            best_size, best_symbol = size, symbol
            lines = arcs = 0
            x_mm = y_mm = span_mm = ""
        if symbol == best_symbol:
            if not x_mm:
                x_mm, y_mm, span_mm = _feature_position(kind, fields[1:symbol_at])
            if kind == "L":
                lines += 1
            else:
                arcs += 1
    width = mil_to_mm_text(best_size) if best_size is not None else ""
    return _LayerFeatures(total, traces, width, best_symbol, lines or arcs, x_mm, y_mm, span_mm)


def _result_warning(spacing: str, width: str, spacing_zero: bool, threshold: str,
                    no_traces: bool, empty_layers: Sequence[str]) -> Tuple[str, str]:
    empty_note = f"；空层：{'、'.join(empty_layers)}" if empty_layers else ""
    if not spacing and not width:
        if no_traces and spacing_zero:
            return "warn", f"所选层无走线图元（仅焊盘/铜皮），且 {threshold} mm 阈值内无间距检出{empty_note}"
        return "danger", "本轮未取到线距与线宽数据，请在 Genesis 中人工核对检查表与结果窗口"
    if not spacing:
        if spacing_zero:
            return "warn", f"未检出 ≤ {threshold} mm 的不同网络间距（实际间距大于 {threshold} mm 或仅单网络）{empty_note}"
        return "danger", "未能取到最小线距，请在 Genesis 结果窗口人工核对"
    if not width:
        if no_traces:
            return "warn", f"所选线路层无走线图元（仅焊盘/铜皮），无最小线宽{empty_note}"
        return "danger", "未能取到最小线宽，请在 Genesis 中核对特征直方图"
    if empty_layers:
        return "warn", f"空层无图元（{'、'.join(empty_layers)}），结果仅基于非空线路层"
    return "", ""


def genesis_roots() -> Tuple[Path, ...]:
    """猜 Genesis 的**数据根**（`fw/jobs` 所在目录）。

    现场 `GENESIS_EDIR` 指的是程序目录（`C:/genesis/e105`），数据其实在上一级
    `C:/genesis`，直接用它会拼出 `e105/fw/jobs/...` 这种不存在的路径。
    """
    roots: List[Path] = []
    for value in (os.environ.get("GENESIS_DIR"), os.environ.get("GENESIS_EDIR")):
        text = (value or "").strip()
        if not text:
            continue
        base = Path(text)
        for candidate in (base, base.parent):
            if candidate not in roots:
                roots.append(candidate)
    for candidate in (Path("C:/genesis"), Path("D:/genesis"), Path("E:/genesis")):
        if candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def _resolve_probe_dir() -> Path:
    if PROBE_DIR != _DEFAULT_PROBE_DIR:
        return PROBE_DIR
    for root in genesis_roots():
        for candidate in (root / "share" / "tmp", root / "tmp"):
            if candidate.is_dir():
                return candidate
    return PROBE_DIR


def layer_features_path(job: str, step: str, layer: str) -> Optional[Path]:
    """定位层 features 文件：`<数据根>/fw/jobs/<job>/steps/<step>/layers/<layer>/features`。

    层目录有两种形态：`gtl`（直接以层名命名，与特征直方图同源）与 `1.gtl`
    （`<矩阵行>.<层名>`）。优先取直接命名的目录；只有带前缀的目录时取**最新修改**的
    那个，避免读到旧版本留下的 features。
    """
    for root in genesis_roots():
        layers_dir = root / "fw" / "jobs" / job.lower() / "steps" / step / "layers"
        if not layers_dir.is_dir():
            continue
        exact = layers_dir / layer / "features"
        if exact.is_file():
            return exact
        prefixed = [candidate / "features" for candidate in layers_dir.iterdir()
                    if candidate.is_dir()
                    and candidate.name.lower().endswith(f".{layer.lower()}")
                    and (candidate / "features").is_file()]
        if prefixed:
            return max(prefixed, key=lambda path: path.stat().st_mtime)
    return None


class LineCheckService(LineCheckServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
        self._job = job
        self._step = step

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job, self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            steps = self._client.list_steps(job) or (active_step,)
            step_map = {name.lower(): name for name in steps}
            requested = (step or "").strip()
            if requested and requested.lower() not in step_map:
                return LineCheckContext(job, requested, steps,
                                        error_message=f"工单 {job} 中不存在 Step {requested}。")
            target = step_map.get((requested or active_step).lower(), active_step)
            step_hint = target
            layers = line_layers(self._client.list_layers(job))
            if not layers:
                return LineCheckContext(
                    job, target, steps, layers,
                    error_message="当前料号没有可检查的线路层（GTL / GBL / L2~L11）。",
                )
            try:
                empty_layers = tuple(
                    layer for layer in layers
                    if self._empty_layer(job, target, layer)
                )
            except Exception:
                logger.debug("无法实时探测空层", exc_info=True)
                empty_layers = ()
            return LineCheckContext(job, target, steps, layers, empty_layers=empty_layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckContext(job, step_hint, error_message=str(exc))

    def _target_context(self, job: str, step: str) -> Tuple[str, str]:
        if job and step:
            return job, step
        try:
            active_job, active_step = self._client.get_active_context()
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法补齐工单与 Step", exc_info=True)
            return job, step
        return job or active_job.strip(), step or active_step.strip()

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        """在请求指定的 Step 读取图元并执行检查表。"""
        client = self._client
        job, step = self._target_context(request.job.strip(), request.step.strip())
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return LineCheckResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return LineCheckResult(False, step, message="请至少勾选一个要检查的线路层。")

        notes: List[str] = []
        unit_errors: List[str] = []
        raw = ""
        before: Optional[Set[str]] = None
        stamp = uuid4().hex
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return LineCheckResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            matrix_layers = client.list_layers(job)
            all_layers = line_layers(matrix_layers)
            known = set(all_layers)
            unknown = [name for name in layers if name not in known]
            if unknown:
                return LineCheckResult(
                    False, step, message=f"Step {step} 中不存在可检查的线路层：{'、'.join(unknown)}。",
                )

            features = self._measure_layers(job, step, all_layers)
            selected = [(layer, features[layer]) for layer in layers if layer in features]
            empty_layers = tuple(layer for layer, data in selected if data.total_features == 0)
            if len(empty_layers) == len(layers):
                banner = f"所选线路层均为空层（{'、'.join(layers)}），无图元可检查"
                notes.append("已跳过 Genesis DFM 检查表")
                return LineCheckResult(
                    True, step, layers, notes=tuple(notes), message=f"{step}：{banner}",
                    empty_layers=layers, warning_banner=banner, warning_level="danger",
                )
            no_trace_layers = tuple(
                layer for layer, data in selected if data.total_features and data.line_or_arc_count == 0
            )
            has_features = len(selected) > len(empty_layers)
            width_info = self._min_width_by_dcode(features)
            client.open_step(job, step)
            before = {layer.name.lower() for layer in matrix_layers}
            raw, threshold, spacing_zero, spacing_info, result_width = self._run_checklist(
                layers, has_features, notes, unit_errors, stamp,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("线宽线距检查失败")
            if before is not None:
                notes.extend(self._cleanup(job, before, stamp))
            notes.extend(unit_errors)
            return LineCheckResult(
                False, step, layers=layers, raw_text=_clip(raw), notes=tuple(notes),
                message=f"线宽线距检查失败：{exc}",
            )

        spacing, spacing_count, spacing_category, spacing_details, spacing_place = spacing_info
        notes.extend(self._cleanup(job, before, stamp, keep_results=bool(spacing)))
        notes.extend(unit_errors)
        spacing_place = replace(spacing_place, job=job, step=step, size_mm=spacing, span_mm=spacing)
        if spacing:
            notes.append(f"最小线距取自结果窗口分类「{spacing_category}」")
        if spacing_details:
            notes.append("各分类最小间距（mm）：" + "、".join(spacing_details))
        dcode_width, dcode, dcode_count, dcode_layer, dcode_x, dcode_y, dcode_span_mm = width_info
        width, width_count, width_place = result_width
        if dcode_width:
            # 现场口径：最小线宽 = **全部线路层** Lines List 的最小 D 码（与特征直方图显示一致），
            # 勾选与否都参与，保证跨层取到全局最小值。
            width, width_count = dcode_width, dcode_count
            width_place = LineCheckPlace(dcode, dcode_layer, dcode_x, dcode_y)
            scope = "、".join(all_layers)
            notes.append(f"最小线宽取自全部线路层（{scope}）的 D 码最小值：{dcode}（{dcode_layer}）")
        elif width:
            notes.append("未读到 features 的 D 码，退回结果窗口分类「Conductor width」")
        width_place = replace(width_place, job=job, step=step, size_mm=width,
                              span_mm=dcode_span_mm if dcode_width else width)
        if spacing_place.ready or width_place.ready:
            notes.append("位置查看栏已就绪：点「查看」即可在 Genesis 对应线路层显示该处")

        no_traces = len(no_trace_layers) == len(layers) - len(empty_layers)
        warning_level, banner = _result_warning(
            spacing, width, spacing_zero, threshold, no_traces, empty_layers,
        )
        message = f"{step}：已检查 {'、'.join(layers)}"
        if spacing:
            message += f"\n最小线距 {spacing} mm，出现 {spacing_count} 处"
        if width:
            suffix = f"（D 码 {dcode}，{dcode_layer}）" if dcode_width else ""
            message += f"\n最小线宽 {width} mm{suffix}，出现 {width_count} 处"
        if banner:
            message += f"\n{banner}"
        if raw:
            message += f"\nGenesis 回显：{_clip(raw)}"
        if notes:
            message += "\n" + "\n".join(notes)

        return LineCheckResult(
            True, step, layers, spacing, spacing_count, width, width_count,
            notes=tuple(notes), message=message, spacing_place=spacing_place, width_place=width_place,
            empty_layers=empty_layers, no_trace_layers=no_trace_layers, spacing_threshold_mm=threshold,
            warning_banner=banner, warning_level=warning_level,
        )

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        """绑定结果所属 Step，隔离目标线路层并高亮测量位置。"""
        place = request.place
        label = {"spacing": "最小线距", "width": "最小线宽"}.get(request.kind, "")
        if not label:
            return LineCheckLocateResult(False, f"未知的查看类型：{request.kind}")
        if not place.ready:
            return LineCheckLocateResult(False, f"没有可用的{label}位置，请重新跑一次检查。")
        try:
            x, y = float(place.x), float(place.y)
        except (TypeError, ValueError):
            return LineCheckLocateResult(False, f"{label}位置坐标无效，请重新跑一次检查。")
        if not (math.isfinite(x) and math.isfinite(y)):
            return LineCheckLocateResult(False, f"{label}位置坐标无效，请重新跑一次检查。")

        job, step = self._target_context((request.job or place.job).strip(), (request.step or place.step).strip())
        if not job or not step:
            return LineCheckLocateResult(False, "无法确定定位所需的工单与 Step，请重新跑一次检查。")
        size_mm = _measurement_mm(place.size_mm)
        unit_errors: List[str] = []
        client = self._client
        com = client.checked_com
        try:
            client.open_step(job, step)
            with client.metric_units(unit_errors):
                com("affected_layer", mode="all", affected="no")
                com("clear_layers")
                com("display_layer", name=place.layer, display="yes", number="1")
                com("work_layer", name=place.layer)
                with self._vof_scope():
                    self._clear_markers()

                if request.kind == "width":
                    span = width_locate_half_span(size_mm, _measurement_mm(place.span_mm))
                    marker = self._mark_width(place, x, y, size_mm)
                else:
                    span = spacing_locate_half_span(size_mm)
                    marker = self._mark_spacing(request, x, y, size_mm)
                com("zoom_area", x1=f"{x - span:.4f}", y1=f"{y - span:.4f}",
                    x2=f"{x + span:.4f}", y2=f"{y + span:.4f}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("在 Genesis 线路层显示位置失败")
            return LineCheckLocateResult(False, f"Genesis 定位失败：{exc}")
        view = f"{span * 2:.1f}"
        message = f"已在 {step} / {place.layer} {marker}并缩放到 {view} × {view} mm 视野"
        if unit_errors:
            message += "；" + "；".join(unit_errors)
        return LineCheckLocateResult(True, message)

    def _mark_width(self, place: LineCheckPlace, x: float, y: float, size_mm: float) -> str:
        com = self._client.checked_com
        highlighted = False
        try:
            com("affected_layer", mode="single", name=place.layer, affected="yes")
            with self._vof_scope():
                if symbol_size_mil(place.category) is not None:
                    try:
                        highlighted = (
                            self._try_com("filter_reset", filter_name="popup")
                            and self._try_com("filter_set", filter_name="popup", update_popup="no", active="yes",
                                              feat_types="line;arc", include_syms=place.category)
                            and self._try_com("filter_highlight", layer=place.layer, filter_name="popup")
                        )
                    finally:
                        self._try_com("filter_reset", filter_name="popup")
                tol = max(size_mm * 0.6, 0.05)
                selected = self._try_com("sel_single_feat", operation="select", x=f"{x:.4f}", y=f"{y:.4f}",
                                         tol=f"{tol:.4f}", cyclic="no")
        finally:
            com("affected_layer", mode="all", affected="no")
        if highlighted:
            return f"高亮最小线宽（{place.category}）"
        return "选中最小线宽图元" if selected else "定位到最小线宽位置"

    def _mark_spacing(self, request: LineCheckLocateRequest, x: float, y: float, size_mm: float) -> str:
        place = request.place
        with self._vof_scope():
            index = str(max(1, request.index or place.index or 1))
            if (self._try_com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)
                    and place.category
                    and self._try_com("chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=place.category)
                    and self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=index)):
                return "用 DFM 原生箭标高亮最小线距"

            com = self._client.checked_com
            box = max(size_mm * 2.5, 0.35)
            try:
                com("affected_layer", mode="single", name=place.layer, affected="yes")
                selected = (
                    self._try_com("filter_reset", filter_name="popup")
                    and self._try_com("filter_area_strt")
                    and self._try_com("filter_area_xy", x=f"{x - box:.4f}", y=f"{y - box:.4f}")
                    and self._try_com("filter_area_xy", x=f"{x + box:.4f}", y=f"{y + box:.4f}")
                    and self._try_com("filter_area_end", layer="", filter_name="popup", operation="select",
                                      area_type="rectangle", inside_area="no", intersect_area="yes")
                )
            finally:
                com("affected_layer", mode="all", affected="no")
        return "选中最小线距附近图元作局部高亮" if selected else "定位到最小线距位置"

    def close_results(self, job: str = "", step: str = "") -> None:
        try:
            job, step = job.strip(), step.strip()
            if job and step:
                self._client.open_step(job, step)
            with self._vof_scope():
                self._close_checklist_results("close")
                self._clear_markers()
        except Exception:
            logger.warning("卸载线宽线距结果失败", exc_info=True)

    @contextmanager
    def _vof_scope(self) -> Iterator[None]:
        try:
            self._client.vof()
            yield
        finally:
            try:
                self._client.von()
            except Exception:
                logger.warning("恢复 Genesis VON 失败", exc_info=True)

    def _try_com(self, command: str, **params: object) -> bool:
        try:
            status, _ = self._client.com(command, **params)
        except Exception:
            logger.debug("Genesis 命令 %s 通信失败", command, exc_info=True)
            return False
        if status != "0":
            logger.debug("Genesis 命令 %s 失败，状态码 %s", command, status)
        return status == "0"

    def _close_checklist_results(self, mode: str) -> None:
        self._try_com("chklist_res_close", chklist=CHECKLIST, nact="1", mode=mode)
        self._try_com("chklist_close", mode="hide", chklist=CHECKLIST)

    def _clear_markers(self) -> None:
        self._try_com("clear_highlight")
        self._try_com("sel_clear_feat")

    def _run_checklist(self, layers: Sequence[str], has_features: bool, notes: List[str],
                       unit_errors: List[str], stamp: str
                       ) -> Tuple[str, str, bool,
                                  Tuple[str, int, str, List[str], LineCheckPlace],
                                  Tuple[str, int, LineCheckPlace]]:
        com = self._client.checked_com
        with self._client.metric_units(unit_errors):
            com("chklist_single", show="no", action=CHECKLIST)
            com("chklist_erf", chklist=CHECKLIST, nact="1", erf=ERF)
            spacing_um = DEFAULT_SPACING_UM
            com("chklist_cupd", params=build_params(layers, spacing_um), mode="regular", nact="1", chklist=CHECKLIST)
            answer, catalog = self._run_spacing_check(stamp)
            spacing_zero = self._spacing_counts_are_zero(catalog)
            if has_features and spacing_zero:
                self._client.vof()
                try:
                    status, _ = self._client.com(
                        "chklist_cupd", params=build_params(layers, EXPANDED_SPACING_UM),
                        mode="regular", nact="1", chklist=CHECKLIST,
                    )
                finally:
                    try:
                        self._client.von()
                    except (OSError, RuntimeError, ValueError):
                        logger.warning("复测参数更新后恢复 Genesis VON 失败", exc_info=True)
                if status != "0":
                    notes.append(f"自动放大至 0.508 mm 复测被 Genesis 拒绝（状态码 {status}），保留 0.254 mm 阈值结果")
                else:
                    spacing_um = EXPANDED_SPACING_UM
                    notes.append("默认 0.254 mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测")
                    answer, catalog = self._run_spacing_check(f"{stamp}_expanded")
                    spacing_zero = self._spacing_counts_are_zero(catalog)
            spacing_info, result_width = self._read_results(notes, stamp, catalog)
        return answer, f"{int(spacing_um) / 1000:.3f}", spacing_zero, spacing_info, result_width

    def _run_spacing_check(self, stamp: str) -> Tuple[str, str]:
        status, answer = self._client.com("chklist_run", chklist=CHECKLIST, nact="1", area="profile")
        if status != "0":
            detail = f"：{_clip(answer)}" if (answer or "").strip() else ""
            raise RuntimeError(f"Genesis chklist_run 返回非零状态码 {status}{detail}")
        self._client.checked_com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)
        return (answer or "").strip(), self._category_catalog(stamp)

    @staticmethod
    def _spacing_counts_are_zero(catalog: str) -> bool:
        counts = {key: total for key, _, total in parse_category_catalog(catalog)}
        return all(counts.get(key) == 0 for key, _ in SPACING_CATEGORY_KEYS)

    def _read_results(self, notes: List[str], stamp: str, catalog: str
                      ) -> Tuple[Tuple[str, int, str, List[str], LineCheckPlace],
                                 Tuple[str, int, LineCheckPlace]]:
        """一次读完结果窗口：间距类最小值 + 导体线宽最小值，各自带上具体位置。

        返回 ((线距 mm, 处数, 分类名, 明细, 位置), (线宽 mm, 处数, 位置))；取不到的项为空。
        每个分类都 `chklist_res_sel_category` + `chklist_res_goto_measure(ind=1)`
        （列表按严重度排序，第一处即该分类最严重/最小值）→ `chklist_res_snapshot`。
        """
        com = self._client.com
        directory = _resolve_probe_dir()
        best: Tuple[str, int, str] = ("", 0, "")
        best_place = LineCheckPlace()
        width: Tuple[str, int] = ("", 0)
        width_place = LineCheckPlace()
        details: List[str] = []
        for order, (key, screen, total) in enumerate(self._result_targets(catalog), 1):
            status, _ = com("chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)
            logger.info("选择结果分类 %r(%s) status=%s", screen, key, status)
            if status != "0":
                notes.append(f"结果分类「{screen}」选择失败（状态码 {status}）")
                break
            status, _ = com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind="1")
            if status != "0":
                logger.info("跳转 %s 第一处测量失败 status=%s", screen, status)
                continue
            stem = directory / f"xytd_snap_{stamp}_{order}"
            status, _ = com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                            mode="txt", note="xytd", dir_path=stem.as_posix())
            if status != "0":
                # 快照失败通常意味着管道已被 Genesis 关闭，继续发命令只会连环失败
                logger.info("导出 %s 测量快照失败 status=%s", screen, status)
                notes.append(f"测量快照导出失败（状态码 {status}）")
                break
            got_key, value, place = self._read_snapshot(stem, screen)
            if got_key and got_key != key:
                # 空分类会残留上一次的选择，快照里是别的分类——必须丢弃，否则张冠李戴
                logger.warning("快照分类 %s 与目标 %s 不符，丢弃该值", got_key, key)
                continue
            if not value:
                continue
            logger.info("分类 %s(%s) 最小 %s mm，共 %s 处，位置 %s",
                        screen, key, value, total, place.text)
            if key == WIDTH_CATEGORY_KEY[0]:
                width = (value, total)
                width_place = place
                continue
            details.append(f"{screen} {value}")
            if not best[0] or float(value) < float(best[0]):
                best = (value, total, screen)
                best_place = place
        return (best[0], best[1], best[2], details, best_place), (width[0], width[1], width_place)

    @staticmethod
    def _result_targets(catalog: str) -> List[Tuple[str, str, int]]:
        """本次要读的分类：5 个间距类 + 导体宽度类，只保留清单里真有测量的。"""
        spacing, width = result_categories(catalog)
        if not catalog:
            spacing = [(key, screen, 0) for key, screen in SPACING_CATEGORY_KEYS]
            width = (*WIDTH_CATEGORY_KEY, 0)
        if width[0]:
            spacing.append(width)
        return spacing

    def _category_catalog(self, stamp: str) -> str:
        """用 `chklist_report_cat` 导出分类清单文本；失败返回空串。"""
        path = _resolve_probe_dir() / f"xytd_cat_{stamp}.txt"
        try:
            status, _ = self._client.com("chklist_report_cat", chklist=CHECKLIST, out_file=path.as_posix())
            logger.info("导出分类清单 status=%s path=%s", status, path)
            if status != "0":
                return ""
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, RuntimeError, ValueError):
            logger.debug("读取分类清单失败 %s", path, exc_info=True)
            return ""
        logger.info("分类清单内容:\n%s", text[:3000])
        return text

    @staticmethod
    def _read_snapshot(stem: Path, screen: str = "") -> Tuple[str, str, LineCheckPlace]:
        """读快照（Genesis 会建同名目录，文件在目录里）。

        返回 (分类内部名, mm 文本, 具体位置)，取不到时位置为空。
        """
        path = stem / f"{stem.name}.txt"
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return "", "", LineCheckPlace()
        if not text:
            return "", "", LineCheckPlace()
        logger.info("快照内容 %s: %s", path.name, text[:300])
        got_key, value = size_from_snapshot(text)
        return got_key, value, place_from_snapshot(text, screen)

    def _empty_layer(self, job, step, layer):
        try:
            return not _histogram(self._client, f"{job}/{step}/{layer}", count_only=True).total_features
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return not any(_feature_records(self._query_layer_features(job, step, layer)))

    def _measure_layers(self, job, step, layers):
        results = {}
        pending = set()
        for layer in layers:
            try:
                results[layer] = _histogram(self._client, f"{job}/{step}/{layer}")
                pending.add(layer)
            except (KeyError, TypeError, ValueError, RuntimeError, OSError):
                data = self._inspect_layer_features(job, step, layer)
                if data is not None:
                    results[layer] = data
        while pending:
            best = self._min_width_by_dcode(results)[3]
            if best not in pending:
                break
            pending.remove(best)
            try:
                results[best] = _parse_live_features(self._query_layer_features(job, step, best))
            except (OSError, RuntimeError, ValueError):
                logger.warning("未取得 %s 的最小线宽位置", best, exc_info=True)
        return results

    def _query_layer_features(self, job: str, step: str, layer: str) -> str:
        return self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="inch")

    def _inspect_layer_features(self, job: str, step: str, layer: str) -> Optional[_LayerFeatures]:
        try:
            text = self._query_layer_features(job, step, layer)
        except Exception:
            logger.debug("实时图元查询失败，尝试读取 %s 的 features 文件", layer, exc_info=True)
        else:
            return _parse_live_features(text)

        try:
            path = layer_features_path(job, step, layer)
            if path is None:
                return None
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            logger.warning("读取 %s features 失败", layer, exc_info=True)
            return None
        total = traces = 0
        for kind, _ in _feature_records(text):
            total += 1
            if kind in _SYMBOL_FIELD:
                traces += 1
        return _LayerFeatures(total, traces, *min_width_place(text))

    @staticmethod
    def _min_width_by_dcode(features: Dict[str, _LayerFeatures]) -> Tuple[str, str, int, str, str, str, str]:
        """从已读取的全部线路层图元中取最小 D 码及其位置。"""
        widths = ((layer, data) for layer, data in features.items() if data.min_mm_text)
        best = min(widths, key=lambda candidate: float(candidate[1].min_mm_text), default=None)
        if best is None:
            return "", "", 0, "", "", "", ""
        layer, data = best
        return data.min_mm_text, data.min_symbol, data.min_count, layer, data.x_mm, data.y_mm, data.span_mm

    def _cleanup(self, job: str, before: Set[str], stamp: str, keep_results: bool = False) -> List[str]:
        """收起检查表与结果窗口，清理本轮新增的临时层和探针文件。"""
        client = self._client
        self._cleanup_probe_files(stamp)
        self._close_checklist_results("hide" if keep_results else "close")
        return GenesisClient.cleanup_new_layers(client, job, before)

    @staticmethod
    def _cleanup_probe_files(stamp: Optional[str] = None) -> None:
        """按运行标识清理探针文件，省略标识时清理目录中的全部 xytd_*。"""
        try:
            directory = _resolve_probe_dir()
            if stamp is None:
                entries = list(directory.glob("xytd_*"))
            else:
                entries = [directory / f"xytd_cat_{stamp}.txt", directory / f"xytd_cat_{stamp}_expanded.txt"]
                entries.extend(directory.glob(f"xytd_snap_{stamp}_*"))
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                logger.warning("清理临时文件失败：%s", entry, exc_info=True)
