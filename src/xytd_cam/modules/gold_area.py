"""按阻焊开窗露铜口径统计沉镀金面积（沉金/化金受镀面积）。

口径：在 PNL 中把阻焊层 `ct`/`cb` 用 `flatten_layer` 拍平到 `ct-`/`cb-`，再对这两个
拍平层执行 `sel_cut_data`（现场叫「填实心铜」——把选中图元合并成实心多边形/contour），
最后以 `ct-`/`cb-` 作 mask 跑 `exposed_area`。**只拍平不填铜算出的面积不对**
（现场 2026-12-13 22:44 采集包确认 CT/CB 都要各跑一次 `sel_cut_data`）。
计算完成（面积回报）后删除本次新增的辅助层，零残留。

**只读红线（最高优先级，不得违反）**：GTL/GBL 线路层绝不可改动。
`sel_cut_data` 帮助明确写「Transforms selected features to polygones / contours」，
作用于**当前选中集**——V1.45 事故正是因为它照抄录制、没隔离选中集，把界面上残留的
GTL/GBL 选中项也转成了多边形。V1.47 的解法不是禁用命令，而是**在发命令前把作用集
严格锁定到目标拍平层**：`affected_layer(affected=no,mode=all)` →
`affected_layer(affected=yes,mode=single,name=<ct-/cb->)` → `sel_clear_feat` →
`sel_all_feat`（只选目标层全部图元）→ `sel_cut_data` → `sel_clear_feat` +
`affected_layer(affected=no,mode=all)` 复位。这样 CT/CB 各填一次铜，GTL/GBL 全程
既不是影响层、也不在选中集里，绝无可能被改。禁止 `sel_delete`/`matrix_delete_row`
及一切未隔离的 transform 命令。

面积由命令 Response 直接带回（官方语法 `ccccc ppppp` = 面积 + 铜占比），
不需要 `area=yes`：该参数的语义是「只算指定矩形 x1/y1/x2/y2」，整层必须用 `area=no`，
否则 Genesis 判参数非法并返回 214001（2026-12-13 实机复现）。
"""

from __future__ import annotations

import logging
import re
from math import isfinite
from typing import Dict, List, Optional, Sequence, Set, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import (
    GoldAreaContext, GoldAreaRequest, GoldAreaResult, GoldAreaServiceProtocol, LayerMeta,
)

logger = logging.getLogger(__name__)

# 现场口径：只能在 PNL 里填铜后算面积（实机确认 EDIT 结果不对）。
PREFERRED_STEP = "pnl"
MASK_SUFFIX = "-"
REQUIRED_LAYERS = ("gtl", "ct", "gbl", "cb")
RAW_TEXT_LIMIT = 400

# 「填实心铜」参数逐字照现场采集包 需求采集_未命名需求_20261213_224406.zip / raw_genesis.log
# sel_cut_data,det_tol=25.4,con_tol=25.4,rad_tol=2.54,filter_overlaps=no,delete_doubles=no,
#   use_order=yes,ignore_width=yes,ignore_holes=none,start_positive=yes,polarity_of_touching=same
SEL_CUT_DATA_PARAMS: Tuple[Tuple[str, str], ...] = (
    ("det_tol", "25.4"), ("con_tol", "25.4"), ("rad_tol", "2.54"),
    ("filter_overlaps", "no"), ("delete_doubles", "no"), ("use_order", "yes"),
    ("ignore_width", "yes"), ("ignore_holes", "none"), ("start_positive", "yes"),
    ("polarity_of_touching", "same"),
)

# mask 必须用 flatten 出来的 ct-/cb-，不是原始 ct/cb
EXPOSED_AREA_PARAMS: Tuple[Tuple[str, str], ...] = (
    ("layer1", "gtl"), ("mask1", "ct" + MASK_SUFFIX),
    ("layer2", "gbl"), ("mask2", "cb" + MASK_SUFFIX),
    ("mask_mode", "or"),
    ("drills", "yes"), ("consider_rout", "no"), ("ignore_pth_no_pad", "no"),
    ("drills_source", "matrix"), ("thickness", "0"),
    ("resolution_value", "25.4"), ("x_boxes", "3"), ("y_boxes", "3"),
    ("area", "no"), ("dist_map", "yes"),
)

_UNIT_SCALE = {
    "mm2": 1.0, "cm2": 100.0, "dm2": 10000.0, "m2": 1000000.0, "in2": 645.16,
}
_UNIT_ALIASES = {"sqmm": "mm2", "squin": "in2", "inch2": "in2", "sqin": "in2"}

_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
# 参数回显片段（`layer1=gtl` / `x_boxes=3`）在数值扫描前剔除，避免把参数值当面积
_ECHO_ASSIGN = re.compile(r"[a-z_][a-z0-9_]*\s*=\s*[^\s,;]+", re.IGNORECASE)
_UNIT_ANY = re.compile(
    r"(?:sq\.?\s*mm|sqmm|mm2|cm2|dm2|m2|sq\.?\s*in|in2|inch2)", re.IGNORECASE
)
# 带标签优先：`Area = 1234.56` / `Exposed area (mm2): 1234.56`
_AREA_LABELED = re.compile(
    r"(?:total\s+|exposed\s+)?area\s*(?:\([^)]{0,16}\))?\s*[:=]\s*"
    r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)",
    re.IGNORECASE,
)
# 次选：`Area 1234.56` / `Area is 1234.56`（不含逗号，避免把参数回显里的 layer1 当面积）
_AREA_LOOSE = re.compile(
    r"(?:total\s+|exposed\s+)?area\b\s+(?:is\s+)?([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)",
    re.IGNORECASE,
)
_UNIT_TOKEN = re.compile(
    r"^\s*(sq\.?\s*mm|sqmm|mm2|cm2|dm2|m2|sq\.?\s*in|in2|inch2)", re.IGNORECASE
)
# 统计"全文只有一个数值"前，先把紧跟数字的单位后缀抹掉（`mm2` 的 2 不是面积）
_UNIT_MASK = re.compile(
    r"(?<=\d)\s*(?:sq\.?\s*mm|sqmm|mm2|cm2|dm2|m2|sq\.?\s*in|in2|inch2)", re.IGNORECASE
)


def _positive(value: str) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def _normalise_unit(token: str) -> str:
    key = token.lower().replace("²", "2").replace(" ", "").replace(".", "")
    return _UNIT_ALIASES.get(key, key)


def _unit_after(text: str, position: int) -> str:
    match = _UNIT_TOKEN.match(text[position:])
    return _normalise_unit(match.group(1)) if match else ""


def _to_mm2(value: float, unit: str) -> float:
    return round(value * _UNIT_SCALE.get(unit, 1.0), 6)


def _unit_in(text: str) -> str:
    match = _UNIT_ANY.search(text)
    return _normalise_unit(match.group(0)) if match else ""


def _numbers(text: str) -> List[float]:
    values: List[float] = []
    for match in _NUMBER.finditer(text):
        try:
            number = float(match.group(0))
        except ValueError:
            continue
        if isfinite(number):
            values.append(number)
    return values


def parse_area_answer(text: str) -> Tuple[Optional[float], str]:
    """解析 Genesis 回显面积（统一换算为 mm²），无法唯一判定时返回 (None, "")。

    官方响应语法为 `ccccc ppppp`（面积 + 铜占比），也兼容 `Area = 1234.56` 这类带标签写法。
    """
    cleaned = (text or "").replace("²", "2")
    for pattern in (_AREA_LABELED, _AREA_LOOSE):
        for match in pattern.finditer(cleaned):
            value = _positive(match.group(1))
            if value is None:
                continue
            unit = _unit_after(cleaned, match.end(1))
            return _to_mm2(value, unit), unit
    payload = _ECHO_ASSIGN.sub(" ", _UNIT_MASK.sub(" ", cleaned))
    values = _numbers(payload)
    unit = _unit_in(cleaned)
    # 官方二元响应：面积 + 铜占比（0-100）
    if len(values) == 2 and values[0] >= 0 and 0 <= values[1] <= 100:
        return _to_mm2(values[0], unit), unit
    if len(values) == 1 and values[0] >= 0:
        return _to_mm2(values[0], unit), unit
    return None, ""


def format_area_pair(area_mm2: float) -> Tuple[str, str]:
    """返回 (mm² 文本, dm² 文本)，千分位、mm² 两位小数、dm² 四位小数。"""
    value = max(0.0, float(area_mm2))
    return f"{value:,.2f}", f"{value / 10000.0:,.4f}"


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


def _layer_names(layers: Sequence[LayerMeta]) -> List[str]:
    return [layer.name.strip() for layer in layers if layer.name.strip()]


def _step_name_map(steps: Sequence[str]) -> Dict[str, str]:
    return {name.lower(): name for name in map(str.strip, steps) if name}


class GoldAreaService(GoldAreaServiceProtocol):
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None) -> None:
        self._client = client
        self._job = job
        self._step = step

    def _missing_layers(self, layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
        names = {name.lower() for name in _layer_names(layers)}
        return tuple(name for name in REQUIRED_LAYERS if name not in names)

    def load_context(self, step: Optional[str] = None) -> GoldAreaContext:
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job, self._step, error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。"
            )
            steps = self._client.list_steps(job) or (active_step,)
            step_map = _step_name_map(steps)
            pnl_step = step_map.get(PREFERRED_STEP)
            pnl_available = pnl_step is not None
            requested = (step or "").strip()
            if requested:
                target = step_map.get(requested.lower())
                if target is None:
                    return GoldAreaContext(job, requested, steps, (), pnl_available,
                                           error_message=f"工单 {job} 中不存在 Step {requested}。")
            else:
                target = pnl_step or step_map.get(active_step.lower(), active_step)
            step_hint = target
            layers = self._client.list_layers(job)
            return GoldAreaContext(job, target, steps, layers, pnl_available, self._missing_layers(layers))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取沉镀金面积计算上下文失败")
            return GoldAreaContext(job, step_hint, error_message=str(exc))

    def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        if not job or not step:
            return GoldAreaResult(False, step, message="请提供有效的工单与 Step。")

        client = self._client
        notes: List[str] = []
        unit_errors: List[str] = []
        raw = ""
        status = "0"
        actual_step = None
        try:
            actual_step = _step_name_map(client.list_steps(job)).get(step.lower())
            if actual_step is None:
                return GoldAreaResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            layers = client.list_layers(job)
            missing = self._missing_layers(layers)
            if missing:
                return GoldAreaResult(
                    False, actual_step,
                    message=f"缺少必需层：{'、'.join(missing)}。沉镀金面积计算需要 gtl/ct/gbl/cb 四层齐备，"
                            "不回退 gts/gbs（阻焊油墨层语义不同）。",
                )
            before: Set[str] = {name.lower() for name in _layer_names(layers)}
            client.open_step(job, actual_step)
            try:
                with client.metric_units(unit_errors):
                    self._prepare_masks(before, notes)
                    status, answer = client.com("exposed_area", **dict(EXPOSED_AREA_PARAMS))
                raw = (answer or "").strip()
            finally:
                # 面积拿到后立刻删掉本次新增的辅助层（ct-/cb-、选铜临时层、dist_map 层）
                notes.extend(self._remove_new_layers(job, before))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("计算沉镀金面积失败")
            return GoldAreaResult(
                False, actual_step or step, raw_text=_clip(raw), cleanup_notes=tuple(notes + unit_errors),
                message=f"计算沉镀金面积失败：{exc}",
            )

        notes.extend(unit_errors)
        if status != "0":
            if raw:
                detail = f"：{_clip(raw)}"
            else:
                detail = ("（回显为空，多为参数不被接受；整板计算须 area=no，"
                          "area=yes 仅用于指定矩形并需同时给出 x1/y1/x2/y2）")
            return GoldAreaResult(
                False, actual_step, raw_text=_clip(raw), cleanup_notes=tuple(notes),
                message=f"Genesis exposed_area 返回非零状态码 {status}{detail}",
            )

        area_mm2, unit = parse_area_answer(raw)
        if area_mm2 is None:
            detail = f"\n回显：{_clip(raw)}" if raw else "\n（Genesis 未返回任何文本）"
            return GoldAreaResult(
                False, actual_step, raw_text=_clip(raw), cleanup_notes=tuple(notes),
                message="未从 Genesis 回显解析到面积数值，请核对 exposed_area 参数。" + detail,
            )

        mm_text, dm_text = format_area_pair(area_mm2)
        message = f"{actual_step} 裸露铜面积 {dm_text} dm²（{mm_text} mm²）"
        if unit and unit != "mm2":
            message += f"，回显单位 {unit} 已换算"
        if notes:
            message += "\n" + "\n".join(notes)
        return GoldAreaResult(
            True, actual_step, area_mm2, round(area_mm2 / 10000.0, 6), unit or "mm2", _clip(raw),
            tuple(notes), message,
        )

    def _prepare_masks(self, existing: Set[str], notes: List[str]) -> None:
        """填铜并准备 mask：ct→ct-、cb→cb- 拍平后各填一次实心铜，最后切回 gtl。

        `exposed_area` 的 mask 必须用拍平并填铜后的 `ct-`/`cb-`，用原始 `ct`/`cb`
        或只拍平不填铜算出的面积都不对（现场 22:44 采集包确认 CT/CB 都要填铜）。
        上次手工跑残留的 `ct-`/`cb-` 先删掉，保证本次 flatten 生成的是新数据。

        **只读红线（GTL/GBL 绝不可改）**：`sel_cut_data` 作用于当前选中集，
        必须在发命令前把作用集严格锁定到目标拍平层：
          1. `affected_layer(affected=no, mode=all)` 先清空所有影响层；
          2. `affected_layer(affected=yes, mode=single, name=<target>)` 只锁定目标层；
          3. `sel_clear_feat` 清空选中（配合 1/2，只清目标层）；
          4. `sel_all_feat` 只选中目标层全部图元；
          5. `sel_cut_data` 填铜——此时选中集只可能是 <target> 的图元；
          6. `sel_clear_feat` + `affected_layer(affected=no, mode=all)` 收尾复位。
        Genesis 的 `sel_clear_feat`/`sel_all_feat` 帮助明确写「in all the affected layers」，
        因此只要影响层锁死为 target，GTL/GBL 既不会被选中也不会被转多边形。
        """
        com = self._client.com
        for source in ("ct", "cb"):
            target = source + MASK_SUFFIX
            if target.lower() in existing:
                errors = self._client.delete_layers_quietly([target], known_existing=existing)
                if errors:
                    raise RuntimeError(f"清理残留辅助层 {target} 失败：" + "；".join(errors))
                # 从基线移除，保证本次新生成的同名层会被 finally 的零残留清理掉
                existing.discard(target.lower())
                notes.append(f"已清理上次残留的辅助层 {target}")
            # 先把源层设为工作层；flatten 只读源层、新建目标层，不改源层图元
            com("display_layer", name=source, display="yes", number="1")
            com("work_layer", name=source)
            # flatten 生成拍平层；失败必须中止，否则面积口径错
            self._client.checked_com(
                "flatten_layer", source_layer=source, target_layer=target, selective="no")
            com("display_layer", name=source, display="no", number="1")
            com("display_layer", name=target, display="yes", number="1")
            com("work_layer", name=target)
            # ---- 填铜：先把选中/影响集严格锁死到 target，绝不碰 GTL/GBL ----
            com("affected_layer", affected="no", mode="all")
            try:
                com("affected_layer", affected="yes", mode="single", name=target)
                com("sel_clear_feat")
                com("sel_all_feat")
                status, _ = com("sel_cut_data", **dict(SEL_CUT_DATA_PARAMS))
            finally:
                for cleanup_cmd, cleanup_params in (
                    ("sel_clear_feat", {}),
                    ("affected_layer", {"affected": "no", "mode": "all"}),
                ):
                    try:
                        com(cleanup_cmd, **cleanup_params)
                    except (OSError, RuntimeError, ValueError):
                        logger.warning("复位 %s 选中/影响层失败：%s", target, cleanup_cmd, exc_info=True)
            if status != "0":
                raise RuntimeError(f"{target} 填铜（sel_cut_data）失败，状态码 {status}，已中止以免面积口径错误")
        # 录制最后切回 gtl 作为工作层（此时无任何影响层、无选中项）
        com("display_layer", name="gtl", display="yes", number="1")
        com("work_layer", name="gtl")
        notes.append("已填铜：ct→ct-、cb→cb-（sel_cut_data 各一次，作用层锁定为目标层），"
                     "面积按 ct-/cb- 开窗计算；GTL/GBL 未选中、未改动")

    def _remove_new_layers(self, job: str, before: Set[str]) -> List[str]:
        """删除本次执行在矩阵中新出现的图层（如 Genesis 自行生成的 dist_map），保证零残留。"""
        try:
            after = _layer_names(self._client.list_layers(job))
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法复核矩阵图层，跳过零残留清理", exc_info=True)
            return []
        new_layers = [name for name in after if name.lower() not in before and name.lower() != "matrix"]
        if not new_layers:
            return []
        errors = self._client.delete_layers_quietly(new_layers, known_existing=after)
        note = f"已清理本次新增图层：{'、'.join(new_layers)}"
        if errors:
            note += "（部分失败：" + "；".join(errors) + "）"
        logger.info("%s", note)
        return [note]
