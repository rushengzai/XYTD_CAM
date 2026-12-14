"""线宽线距检查（单只处理 · 对标录制 `valor_analysis_signal` 检查表）。

口径与实机录制逐条对齐（`specs/line_check.md`）：

`chklist_single(action=valor_analysis_signal)` → `chklist_erf(erf=Outer (Mils))` →
`chklist_cupd(pp_layer=<所选层>;…)` → `chklist_run(area=profile)` →
`chklist_res_show`（先打开结果窗口）→ 逐层 `feat_hist_open/close` 读 D 码 →
`chklist_report_cat` + `chklist_res_snapshot` 逐分类取数 → `chklist_res_close` → `chklist_close`。

取数口径（现场定稿）：
- 最小线距：结果窗口 5 个间距分类的第一处测量取最小值，同网络间距不计入。
- 最小线宽：**全部线路层**（GTL/GBL/L2~L11）特征直方图 Lines List 的最小 D 码，
  跨层取最小；与窗口显示值一致（features 里的符号名已是补偿后的值）。

**只读检查**：不修改任何图元，检查表关闭后不留残留；报告文件解析成功后即删除。

层范围：只处理 `GTL`、`GBL`、`L2`~`L11` 这类线路层（现场口径），
`pp_layer` 用分号列表直接写层名（Genesis 层过滤器语法 `comp;sold;il1;il2`）。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple
from uuid import uuid4

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    LayerMeta, LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckPlace, LineCheckRequest, LineCheckResult, LineCheckServiceProtocol,
)

logger = logging.getLogger(__name__)

CHECKLIST = "valor_analysis_signal"
ERF = "Outer (Mils)"
# 现场口径：只显示这些线路层，其他层不出现在可选列表里
LINE_LAYER_WHITELIST: Tuple[str, ...] = (
    "GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11",
)
# 录制原样（pp_layer 由所选层替换）。**必须整体再套一层外层括号**：
# `chklist_cupd` 的 params 是一个「参数组」，少这层会返回 58010（见 genesis_pitfalls 第 14 条）。
PARAM_TEMPLATE = (
    "((pp_layer={layers})(pp_spacing=254)(pp_r2c=635)(pp_d2c=355.6)(pp_sliver=130)"
    "(pp_min_pad_overlap=127)"
    "(pp_tests=Spacing;Drill;Rout;Size;Sliver;Stubs;Center;SMD;Bottleneck;Pad Connection Check)"
    "(pp_selected=All)(pp_check_missing_pads_for_drills=Yes)"
    "(pp_use_compensated_rout=No)(pp_sm_spacing=No))"
)
# `chklist_res_exp` 的 fname 只给文件名（Genesis 落在自己的 /genesis/tmp 下）。
# 现场 Genesis 的临时文件实际都写 C:/genesis/share/tmp，两个目录都查一遍。
REPORT_DIRS: Tuple[Path, ...] = (Path("C:/genesis/tmp"), Path("C:/genesis/share/tmp"))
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
# 「查看」时 zoom_area 的半窗宽（mm）：以测量点为中心开 1mm × 1mm 窗口，
# 既能看清 0.045mm 间距 / 0.070mm 线宽，又保留一点周边走线作参照。
LOCATE_HALF_SPAN_MM = 0.5

_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")
MIL_TO_MM = 0.0254
# features 图元行里「符号索引」所在的列（0 基）
_SYMBOL_FIELD = {"L": 5, "A": 7}


def mil_to_mm_text(mil: float) -> str:
    """mil 换算成 mm 文本（三位小数，现场口径统一用 mm 显示）。"""
    return f"{mil * MIL_TO_MM:.3f}"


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


def build_params(layers: Sequence[str]) -> str:
    return PARAM_TEMPLATE.format(layers=";".join(name.strip() for name in layers if name.strip()))


def _clip(text: str, limit: int = RAW_TEXT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _first_number(line: str) -> Optional[float]:
    match = _NUMBER.search(line)
    return float(match.group()) if match else None


def parse_report(text: str) -> Dict[str, Tuple[str, int]]:
    """从 DFM 报告里取最小线距/最小线宽及其出现数量。

    报告格式随 Genesis 版本不同，这里按「关键字行 + 数字」宽松解析：
    同一类关键字（spacing / width）取行内最小数值，并把数值等于该值的行数作为数量。
    解析不到的项留空，由前端提示查看原始报告。
    """
    buckets: Dict[str, List[float]] = {"spacing": [], "width": []}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        target = ""
        if any(word in lowered for word in ("spacing", "间距", "线距")):
            target = "spacing"
        elif any(word in lowered for word in ("width", "线宽")):
            target = "width"
        if not target:
            continue
        value = _first_number(line)
        if value is None:
            continue
        # ERF 是 Outer (Mils)，报告未标单位时按 mil 折算；显式 mm 则原样
        if "mm" not in lowered:
            value *= MIL_TO_MM
        buckets[target].append(value)
    result: Dict[str, Tuple[str, int]] = {}
    for key, values in buckets.items():
        if not values:
            result[key] = ("", 0)
            continue
        smallest = min(values)
        count = sum(1 for value in values if abs(value - smallest) < 1e-9)
        result[key] = (f"{smallest:.3f}", count)
    return result


# ---------- D 码（特征符号）取最小线宽 ----------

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


def min_width_place(text: str) -> Tuple[str, str, int, str, str]:
    """在最小线宽基础上给出一处具体位置：返回（mm, 符号名, 条数, x mm, y mm）。

    features 坐标是 **inch**，乘 25.4 转成与结果快照一致的 mm 口径。
    """
    size, name, count = min_width_from_features(text)
    if not name:
        return "", "", 0, "", ""
    symbols, _, _ = parse_features(text)
    index = next((key for key, symbol in symbols.items() if symbol == name), None)
    if index is None:
        return size, name, count, "", ""
    for raw_line in (text or "").splitlines():
        fields = raw_line.strip().split()
        if not fields:
            continue
        symbol_at = _SYMBOL_FIELD.get(fields[0].upper())
        if symbol_at is None or len(fields) <= symbol_at:
            continue
        if not fields[symbol_at].lstrip("-").isdigit() or int(fields[symbol_at]) != index:
            continue
        try:
            x, y = float(fields[1]) * 25.4, float(fields[2]) * 25.4
        except (TypeError, ValueError):
            continue
        return size, name, count, f"{x:.4f}", f"{y:.4f}"
    return size, name, count, "", ""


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
            return LineCheckContext(job, target, steps, layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckContext(job, step_hint, error_message=str(exc))

    # ---------- 写入 ----------

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        """在当前打开的 Genesis 界面上执行，**不切换步骤**（现场要求）。"""
        client = self._client
        active_job, active_step = "", ""
        try:
            active_job, active_step = client.get_active_context()
        except (OSError, RuntimeError, ValueError):
            logger.warning("读取当前活动上下文失败，退回请求参数", exc_info=True)
        job = (active_job or request.job or "").strip()
        step = (active_step or request.step or "").strip()
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return LineCheckResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return LineCheckResult(False, step, message="请至少勾选一个要检查的线路层。")

        notes: List[str] = []
        unit_errors: List[str] = []
        raw = ""
        report_path = ""
        before: Optional[Set[str]] = None
        stamp = uuid4().hex
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return LineCheckResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            if request.step and request.step.strip().lower() != step.lower():
                notes.append(f"按 Genesis 当前界面执行，未切换到 {request.step}（当前 {step}）")
            matrix_layers = client.list_layers(job)
            all_layers = line_layers(matrix_layers)
            known = set(all_layers)
            unknown = [name for name in layers if name not in known]
            if unknown:
                return LineCheckResult(
                    False, step, message=f"Step {step} 中不存在可检查的线路层：{'、'.join(unknown)}。",
                )

            before = {layer.name.lower() for layer in matrix_layers}
            raw, report_path, width_info, spacing_info, result_width, export_notes = (
                self._run_checklist(job, step, layers, all_layers, unit_errors, stamp))
            notes.extend(export_notes)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("线宽线距检查失败")
            if before is not None:
                notes.extend(self._cleanup(job, before, stamp))
            notes.extend(unit_errors)
            return LineCheckResult(
                False, step, layers=layers, raw_text=_clip(raw), notes=tuple(notes),
                message=f"线宽线距检查失败：{exc}",
            )

        notes.extend(self._cleanup(job, before, stamp))
        notes.extend(unit_errors)

        report_text = ""
        if report_path:
            try:
                report_text = Path(report_path).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                notes.append(f"报告文件读取失败：{exc}")
        if not report_text and not export_notes:
            logger.info("未取到 DFM 报告文本（当前走结果窗口取数，属正常）")

        parsed = parse_report(report_text)
        # 线距优先取结果窗口分类里的值（截图口径）；报告解析只作兜底
        spacing, spacing_count, spacing_category, spacing_details, spacing_place = spacing_info
        if spacing:
            notes.append(f"最小线距取自结果窗口分类「{spacing_category}」")
        else:
            spacing, spacing_count = parsed["spacing"]
            spacing_place = LineCheckPlace()
        if spacing_details:
            notes.append("各分类最小间距（mm）：" + "、".join(spacing_details))
        width, width_count = parsed["width"]
        dcode_width, dcode, dcode_count, dcode_layer, dcode_x, dcode_y = width_info
        dfm_width, dfm_width_count, dfm_width_place = result_width
        width_place = LineCheckPlace()
        if dcode_width:
            # 现场口径：最小线宽 = **全部线路层** Lines List 的最小 D 码（与特征直方图显示一致），
            # 勾选与否都参与，保证跨层取到全局最小值。
            width, width_count = dcode_width, dcode_count
            width_place = LineCheckPlace(dcode, dcode_layer, dcode_x, dcode_y)
            scope = "、".join(all_layers) if all_layers else dcode_layer
            notes.append(f"最小线宽取自全部线路层（{scope}）的 D 码最小值：{dcode}（{dcode_layer}）")
        elif dfm_width:
            width, width_count = dfm_width, dfm_width_count
            width_place = dfm_width_place
            notes.append("未读到 features 的 D 码，退回结果窗口分类「Conductor width」")
        if spacing_place.ready or width_place.ready:
            notes.append("位置查看栏已就绪：点「查看」即可在 Genesis 对应线路层显示该处")
        if report_path:
            notes.append(f"报告文件：{report_path}")

        message = f"{step}：已检查 {'、'.join(layers)}"
        if spacing:
            message += f"\n最小线距 {spacing} mm，出现 {spacing_count} 处"
        if width:
            suffix = f"（D 码 {dcode}，{dcode_layer}）" if dcode_width else ""
            message += f"\n最小线宽 {width} mm{suffix}，出现 {width_count} 处"
        if not spacing:
            message += "\n未能取到最小线距，请查看结果窗口或原始报告"
        if not width:
            message += "\n未能取到最小线宽，请查看结果窗口或原始报告"
        if not spacing and not width:
            notes.append("本轮一个值都没取到，请在 Genesis 里人工确认检查表与结果窗口")
        if raw:
            message += f"\nGenesis 回显：{_clip(raw)}"
        if notes:
            message += "\n" + "\n".join(notes)

        return LineCheckResult(
            True, step, layers, spacing, spacing_count, width, width_count,
            report_path, _clip(report_text), tuple(notes), message,
            spacing_place, width_place,
        )

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        """在 Genesis 当前图形窗口里把该处线路层的具体位置显示出来（供「查看栏」手动核对）。

        做法：`display_layer` 把所在线路层显示到图形平面 1，再 `zoom_area` 把视图缩放到
        测量点周围 1mm × 1mm。坐标是 mm，所以整段命令放在 `metric_units` 里（退出恢复原单位）。
        **只读**：只改显示状态与视图，不新增/修改任何图元、不动检查表结果。
        """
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

        span = LOCATE_HALF_SPAN_MM
        unit_errors: List[str] = []
        com = self._client.checked_com
        try:
            with self._client.metric_units(unit_errors):
                com("display_layer", name=place.layer, display="yes", number="1")
                com("zoom_area", x1=f"{x - span:.4f}", y1=f"{y - span:.4f}",
                    x2=f"{x + span:.4f}", y2=f"{y + span:.4f}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("在 Genesis 线路层显示位置失败")
            return LineCheckLocateResult(False, f"Genesis 定位失败：{exc}")
        message = (f"已在 Genesis 图形窗口显示{label}位置：{place.layer} 层，"
                   f"缩放到该处 ±{span:g} mm（{place.category or '该分类'}）")
        if unit_errors:
            message += "；" + "；".join(unit_errors)
        return LineCheckLocateResult(True, message)

    def _run_checklist(self, job: str, step: str, layers: Sequence[str],
                       width_layers: Sequence[str],
                       unit_errors: List[str], stamp: str
                       ) -> Tuple[str, str, Tuple[str, str, int, str, str, str],
                                  Tuple[str, int, str, List[str], LineCheckPlace],
                                  Tuple[str, int, LineCheckPlace], List[str]]:
        """按录制顺序驱动信号层分析检查表。

        返回 (chklist_run 回显, 报告路径, 线宽信息, 线距信息, 结果窗口线宽, 告警)。
        线宽信息 = (mm 文本, D 码符号名, 线段条数, 来源层, x, y)；
        线距信息 = (mm 文本, 处数, 分类名, 各分类明细, 位置)。
        `layers` 是勾选参与 DFM 检查的层；`width_layers` 是取最小线宽用的全部线路层。
        """
        com = self._client.checked_com
        export_notes: List[str] = []
        with self._client.metric_units(unit_errors):
            com("chklist_single", show="no", action=CHECKLIST)
            com("chklist_erf", chklist=CHECKLIST, nact="1", erf=ERF)
            com("chklist_cupd", params=build_params(layers), mode="regular",
                nact="1", chklist=CHECKLIST)
            status, answer = self._client.com("chklist_run", chklist=CHECKLIST, nact="1", area="profile")
            if status != "0":
                detail = f"：{_clip(answer)}" if (answer or "").strip() else ""
                raise RuntimeError(f"Genesis chklist_run 返回非零状态码 {status}{detail}")
            # 录制顺序：run 之后必须先 res_show 把结果窗口打开，结果才处于可读状态。
            com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)
            width_info = self._min_width_by_dcode(job, step, width_layers)
            # 结果数据在结果窗口的分类（Categories）里，`chklist_res_exp` 现场一直 58001。
            # 改用 `chklist_report_cat` + `chklist_res_snapshot` 逐分类取「第一处测量」。
            spacing_info, result_width = self._read_results(export_notes, stamp)
        return (answer or "").strip(), "", width_info, spacing_info, result_width, export_notes

    def _read_results(self, notes: List[str], stamp: str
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
        for order, (key, screen, total) in enumerate(self._result_targets(stamp), 1):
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

    def _result_targets(self, stamp: str) -> List[Tuple[str, str, int]]:
        """本次要读的分类：5 个间距类 + 导体宽度类，只保留清单里真有测量的。"""
        text = self._category_catalog(stamp)
        spacing, width = result_categories(text)
        if not spacing and not width[0]:
            spacing = [(key, screen, 0) for key, screen in SPACING_CATEGORY_KEYS]
            width = (WIDTH_CATEGORY_KEY[0], WIDTH_CATEGORY_KEY[1], 0)
        targets = list(spacing)
        if width[0]:
            targets.append(width)
        return targets

    def _category_catalog(self, stamp: str) -> str:
        """用 `chklist_report_cat` 导出分类清单文本；失败返回空串。"""
        path = _resolve_probe_dir() / f"xytd_cat_{stamp}.txt"
        status, _ = self._client.com("chklist_report_cat", chklist=CHECKLIST,
                                     out_file=path.as_posix())
        logger.info("导出分类清单 status=%s path=%s", status, path)
        if status != "0":
            return ""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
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

    def _min_width_by_dcode(self, job: str, step: str,
                            layers: Sequence[str]) -> Tuple[str, str, int, str, str, str]:
        """逐层打开特征直方图并读该层 features 的 D 码表，跨层取最小线宽。

        返回 (mm 文本, D 码符号名, 线段条数, 来源层, x mm, y mm)。现场口径：**全部线路层**
        都跑，取跨层最小值（勾选只影响 DFM 检查范围，不影响线宽取数范围）。
        x/y 取该 D 码第一条线段的坐标，换算成与结果快照一致的 mm，供人工核对位置。
        """
        best: Tuple[str, str, int, str, str, str] = ("", "", 0, "", "", "")
        for layer in layers:
            try:
                self._client.com("feat_hist_open", layer=layer, type="features")
            except (OSError, RuntimeError, ValueError):
                logger.warning("打开 %s 特征直方图失败", layer, exc_info=True)
            try:
                path = layer_features_path(job, step, layer)
                if path is None:
                    logger.info("未找到 %s 的 features 文件，跳过 D 码线宽", layer)
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                size, dcode, count, x, y = min_width_place(text)
            except OSError:
                logger.warning("读取 %s features 失败", layer, exc_info=True)
                size, dcode, count, x, y = "", "", 0, "", ""
            finally:
                try:
                    self._client.com("feat_hist_close", layer=layer, type="features")
                except (OSError, RuntimeError, ValueError):
                    logger.warning("关闭 %s 特征直方图失败", layer, exc_info=True)
            if not size:
                continue
            logger.info("%s 最小 D 码 %s = %s mm，共 %s 条，位置 (%s, %s)",
                        layer, dcode, size, count, x, y)
            if not best[0] or float(size) < float(best[0]):
                best = (size, dcode, count, layer, x, y)
        return best

    def _cleanup(self, job: str, before: Set[str], stamp: str) -> List[str]:
        """关闭检查表、删除临时层、清掉本次导出的分类清单与快照（零残留）。"""
        client = self._client
        notes: List[str] = []
        self._cleanup_probe_files(stamp)
        # 先关结果窗口（mode=close 会从内存卸载），再关检查表；现场要求跑完不留窗口
        try:
            client.com("chklist_res_close", chklist=CHECKLIST, nact="1", mode="close")
        except (OSError, RuntimeError, ValueError):
            logger.warning("关闭结果窗口失败", exc_info=True)
        try:
            client.com("chklist_close", mode="hide", chklist=CHECKLIST)
        except (OSError, RuntimeError, ValueError):
            logger.warning("关闭检查表失败", exc_info=True)
        try:
            after = [layer.name.strip() for layer in client.list_layers(job)]
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法复核矩阵图层，跳过临时层清理", exc_info=True)
            return notes
        new_layers = [name for name in after if name and name.lower() not in before and name.lower() != "matrix"]
        if not new_layers:
            return notes
        errors = client.delete_layers_quietly(new_layers, known_existing=after)
        note = f"已清理本次新增临时层：{'、'.join(new_layers)}"
        if errors:
            note += "（部分失败：" + "；".join(errors) + "）"
        logger.info("%s", note)
        notes.append(note)
        return notes

    @staticmethod
    def _cleanup_probe_files(stamp: Optional[str] = None) -> None:
        """按运行标识清理探针文件，省略标识时清理目录中的全部 xytd_*。"""
        try:
            directory = _resolve_probe_dir()
            if stamp is None:
                entries = list(directory.glob("xytd_*"))
            else:
                entries = [directory / f"xytd_cat_{stamp}.txt"]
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
