"""按 PNL 阻焊开窗统计沉镀金面积。整层 exposed_area 用 area=no，GTL/GBL 只读。"""

from __future__ import annotations

import logging
import re
from math import isfinite
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.core.step_naming import ROLE_PNL, resolve_step_by_role
from xytd_cam.ui.contracts import (
    GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta,
)

logger = logging.getLogger(__name__)

# 现场口径：只能在 PNL 里填铜后算面积（实机确认 EDIT 结果不对）。
PREFERRED_STEP = "pnl"
MASK_SUFFIX = "-"
REQUIRED_LAYERS = ("gtl", "ct", "gbl", "cb")
SIDE_LAYER_PAIRS = (("gtl", "ct"), ("gbl", "cb"))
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


def build_exposed_area_params(side_pairs: Sequence[Tuple[str, str]]) -> Tuple[Tuple[str, str], ...]:
    params = dict(EXPOSED_AREA_PARAMS)
    params.update(layer2="", mask2="")
    for index, (copper, mask) in enumerate(side_pairs, start=1):
        params[f"layer{index}"] = copper
        params[f"mask{index}"] = mask + MASK_SUFFIX
    return tuple(params.items())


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


def _layer_name_map(layers: Sequence[LayerMeta]) -> Dict[str, str]:
    return {name.lower(): name for name in (layer.name.strip() for layer in layers) if name}


def _resolve_side_pairs(
    job: str, layer_names: Dict[str, str],
) -> Tuple[Tuple[Tuple[str, str], ...], Tuple[str, ...]]:
    # 1S 单面板的矩阵可能保留 GBL，顶面齐全时只统计顶面。
    if job.upper().startswith("1S") and "gtl" in layer_names and "ct" in layer_names:
        return ((layer_names["gtl"], layer_names["ct"]),), ()

    active_sides = []
    missing = []
    for copper, mask in SIDE_LAYER_PAIRS:
        actual_copper = layer_names.get(copper)
        actual_mask = layer_names.get(mask)
        if actual_copper and actual_mask:
            active_sides.append((actual_copper, actual_mask))
        elif actual_copper:
            missing.append(mask)
        elif actual_mask:
            missing.append(copper)
    if missing:
        return (), tuple(missing)
    if not active_sides:
        return (), REQUIRED_LAYERS
    return tuple(active_sides), ()


def _step_name_map(steps: Sequence[str]) -> Dict[str, str]:
    return {name.lower(): name for name in map(str.strip, steps) if name}


class GoldAreaService(StepService):
    def load_context(self, step: Optional[str] = None) -> GoldAreaContext:
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job, self._step, error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。"
            )
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested or PREFERRED_STEP, strict=True,
            )
            resolved_pnl = resolve_step_by_role(steps, ROLE_PNL)
            pnl_available = bool(resolved_pnl)
            if not requested:
                target = resolved_pnl or target
            if requested and target.casefold() != requested.casefold():
                return GoldAreaContext(job, requested, steps, (), pnl_available,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
            step_hint = target
            layers = self._client.list_layers(job)
            active_sides, missing = _resolve_side_pairs(job, _layer_name_map(layers))
            return GoldAreaContext(
                job, target, steps, layers, pnl_available, missing_layers=missing, active_sides=active_sides,
            )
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
            before = _layer_name_map(client.list_layers(job))
            active_sides, missing = _resolve_side_pairs(job, before)
            if missing:
                requirement = (
                    "需要 gtl/ct 或 gbl/cb 至少一面齐备"
                    if missing == REQUIRED_LAYERS else
                    "要求已存在面的线路与阻焊层成对齐备（gtl/ct、gbl/cb）"
                )
                return GoldAreaResult(
                    False, actual_step,
                    message=f"缺少必需层：{'、'.join(missing)}。沉镀金面积计算{requirement}，"
                            "不回退 gts/gbs（阻焊油墨层语义不同）。",
                )
            client.open_step(job, actual_step)
            with client.preserve_editor_state(unit_errors):
                with GenesisClient.cleanup_new_layers_scope(client, job, baseline=before, notes=notes):
                    with client.metric_units(unit_errors):
                        self._prepare_masks(active_sides, before, notes, unit_errors)
                        status, answer = client.com("exposed_area", **dict(build_exposed_area_params(active_sides)))
                    raw = (answer or "").strip()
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

    def _prepare_masks(
        self, side_pairs: Sequence[Tuple[str, str]], existing: Dict[str, str],
        notes: List[str], unit_errors: List[str],
    ) -> None:
        """仅在隔离的 ct-、cb- 拍平层上分别填铜，防止 sel_cut_data 改动线路层。"""
        com = self._client.com
        for _, source in side_pairs:
            target = source + MASK_SUFFIX
            stale = existing.get(target.lower())
            if stale:
                errors = self._client.delete_layers_quietly([stale], known_existing=existing.values())
                if errors:
                    raise RuntimeError(f"清理残留辅助层 {stale} 失败：" + "；".join(errors))
                # 从基线移除，保证本次新生成的同名层会被 finally 的零残留清理掉
                del existing[target.lower()]
                notes.append(f"已清理上次残留的辅助层 {stale}")
            # 先把源层设为工作层；flatten 只读源层、新建目标层，不改源层图元
            com("display_layer", name=source, display="yes", number="1")
            com("work_layer", name=source)
            # flatten 生成拍平层；失败必须中止，否则面积口径错
            self._client.checked_com(
                "flatten_layer", source_layer=source, target_layer=target, selective="no")
            com("display_layer", name=source, display="no", number="1")
            com("display_layer", name=target, display="yes", number="1")
            # ---- 填铜：先把选中/影响集严格锁死到 target，绝不碰 GTL/GBL ----
            with self._client.isolated_layer_scope(
                target, work_layer=target, clear_selection=True, restore_state=False, errors=unit_errors,
            ):
                self._client.checked_com("sel_all_feat")
                status, _ = com("sel_cut_data", **dict(SEL_CUT_DATA_PARAMS))
            if status != "0":
                raise RuntimeError(f"{target} 填铜（sel_cut_data）失败，状态码 {status}，已中止以免面积口径错误")
        masks = [mask for _, mask in side_pairs]
        flattened = "、".join(f"{mask}→{mask}{MASK_SUFFIX}" for mask in masks)
        openings = "/".join(mask + MASK_SUFFIX for mask in masks)
        copper_layers = "/".join(copper.upper() for copper, _ in side_pairs)
        cut_summary = "单面，sel_cut_data 1 次" if len(side_pairs) == 1 else "sel_cut_data 各一次"
        notes.append(f"已填铜：{flattened}（{cut_summary}，作用层锁定为目标层），"
                     f"面积按 {openings} 开窗计算；{copper_layers} 未选中、未改动")
