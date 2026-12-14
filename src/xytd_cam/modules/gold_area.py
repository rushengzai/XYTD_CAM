"""按阻焊开窗露铜口径统计整板金面积（沉金/化金受镀面积）。

口径与实机录制一一对应（`specs/gold_area.md`）：`gtl←ct` + `gbl←cb` 开窗露铜并集，
孔计入、不扣铣槽；与录制仅一处差异——`dist_map=no`（零残留）。

面积由命令 Response 直接带回（官方语法 `ccccc ppppp` = 面积 + 铜占比），
不需要 `area=yes`：该参数的语义是「只算指定矩形 x1/y1/x2/y2」，整板必须用 `area=no`，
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

PNL_STEP = "pnl"
REQUIRED_LAYERS = ("gtl", "ct", "gbl", "cb")
RAW_TEXT_LIMIT = 400

EXPOSED_AREA_PARAMS: Tuple[Tuple[str, str], ...] = (
    ("layer1", "gtl"), ("mask1", "ct"),
    ("layer2", "gbl"), ("mask2", "cb"),
    ("mask_mode", "or"),
    ("drills", "yes"), ("consider_rout", "no"), ("ignore_pth_no_pad", "no"),
    ("drills_source", "matrix"), ("thickness", "0"),
    ("resolution_value", "25.4"), ("x_boxes", "3"), ("y_boxes", "3"),
    ("area", "no"), ("dist_map", "no"),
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
            pnl_step = step_map.get(PNL_STEP)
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
            logger.exception("读取算金面积上下文失败")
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
                    message=f"缺少必需层：{'、'.join(missing)}。算金面积需要 gtl/ct/gbl/cb 四层齐备，"
                            "不回退 gts/gbs（阻焊油墨层语义不同）。",
                )
            before: Set[str] = {name.lower() for name in _layer_names(layers)}
            client.open_step(job, actual_step)
            try:
                with client.metric_units(unit_errors):
                    status, answer = client.com("exposed_area", **dict(EXPOSED_AREA_PARAMS))
                raw = (answer or "").strip()
            finally:
                notes.extend(self._remove_new_layers(job, before))
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("计算金面积失败")
            return GoldAreaResult(
                False, actual_step or step, raw_text=_clip(raw), cleanup_notes=tuple(notes + unit_errors),
                message=f"计算金面积失败：{exc}",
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
