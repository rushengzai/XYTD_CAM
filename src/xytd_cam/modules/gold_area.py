"""按 PNL 阻焊开窗统计沉镀金面积。整层 exposed_area 用 area=no，GTL/GBL 只读。"""

from __future__ import annotations

import logging
import re
from math import isfinite
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.core.genesis_transport import GenesisCommunicationError
from xytd_cam.modules.origin.common import load_step_context
from xytd_cam.contracts import (
    GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta,
)

logger = logging.getLogger(__name__)

# 现场口径：只能在 PNL 里填铜后算面积（实机确认 EDIT 结果不对）。
PREFERRED_STEP = "pnl"
MASK_SUFFIX = "-"
CUT_BACKUP_SUFFIX = "+++"
DISTANCE_MAP = "dist_map"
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


# 仅处理 E105 填铜时同步新增的空信号备份，绝不登记到通用清理清单。
class CutBackupGuard:
    def __init__(self, client: GenesisClient, job: str, step: str, sources):
        self.client = client
        self.job = job
        self.step = step
        self.sources = sources
        self.tracked = ""
        self.stopped = False

    def guard(self):
        if self.stopped or self.client.communication_failed:
            raise RuntimeError("通信或页面核验中断，停止清理。")
        try:
            if self.client.get_active_context(live=True) != (self.job, self.step):
                raise RuntimeError("活动工单或 Step 已变化。")
        except (RuntimeError, ValueError, OSError, EOFError) as exc:
            self.stopped = True
            reason = str(exc).strip() or type(exc).__name__
            raise RuntimeError(f"{self.tracked} 无法确认填铜编辑页：{reason}") from exc

    def require_target(self, target):
        self.guard()
        try:
            if self.client.get_editor_layer_state(strict=True) != (target, (target,)):
                raise RuntimeError(f"工作层或影响层未锁定到 {target}，禁止填铜。")
        except (RuntimeError, ValueError, OSError, EOFError):
            self.stopped = True
            raise

    def read_matrix(self):
        try:
            rows = self.client.list_layers(self.job, strict_metadata=True, fresh=True)
        except (OSError, EOFError, GenesisCommunicationError):
            self.stopped = True
            raise
        for source in self.sources:
            if source not in rows:
                raise RuntimeError(f"线路层或阻焊层 {source.name} 已缺失或属性变化，停止计算。")
        return rows

    def _matrix(self, expected):
        if self.read_matrix() != expected:
            raise ValueError("矩阵行、顺序或属性已变化")

    def _verify_empty(self, name, snapshot):
        steps = self.client.list_steps(self.job, fresh=True)
        if self.step not in steps or len({s.casefold() for s in steps}) != len(steps):
            raise ValueError("无法确认完整、唯一的 Step 列表")
        if not all(re.fullmatch(r"[A-Za-z0-9_.+-]+", s) and s not in (".", "..") for s in (self.job, *steps)):
            raise ValueError("工单或 Step 名称无法安全查询")
        for _ in range(2):
            for step in steps:
                path = f"-t layer -e {self.job}/{step}/{name} -d "
                hist = self.client.do_info(path + "FEAT_HIST", units="mm")
                if any(hist.get("gFEAT_HIST" + k) != "0" for k in ("line", "pad", "surf", "arc", "text", "total")):
                    raise ValueError(f"{step} 有图元或统计不完整")
                data = self.client.do_info_text(path + "FEATURES", units="mm")
                if data.strip() != f"### Layer - {name} features data ###":
                    raise ValueError(f"{step} 的图元报告无法确认为空")
            if self.client.list_steps(self.job, fresh=True) != steps:
                raise ValueError("Step 列表已变化")
            self.guard()
            self._matrix(snapshot)
        return steps

    def _check_polarity(self, name, snapshot):
        rows = self.client.do_info(f"-t matrix -e {self.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = rows.get("gROWname"), rows.get("gROWpolarity")
        if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
                or [s for s in names if s] != [row.name for row in snapshot]
                or signs[names.index(name)] != "positive"):
            raise ValueError("未确认正片备份属性")

    def cleanup(self, candidate: LayerMeta, before, after, notes):
        name = candidate.name
        attempted = False
        try:
            self.guard()
            if (self.tracked != name or candidate != LayerMeta(name, "misc", "signal", "none")
                    or candidate not in after or tuple(row for row in after if row != candidate) != before
                    or any(row.name.casefold() == name.casefold() for row in before)):
                raise ValueError("填铜前后无法确认仅新增本层")
            self._matrix(after)
            self._check_polarity(name, after)
            steps = self._verify_empty(name, after)
            with self.client.command_scope(notes):
                self._check_polarity(name, after)
                if self.client.list_steps(self.job, fresh=True) != steps:
                    raise ValueError("删除前 Step 列表已变化")
                self.guard()
                self._matrix(after)
                attempted = True
                self.client.checked_com("delete_layer", layer=name)
                self._matrix(before)
            notes.append(f"已清理本次全工单确认为空的填铜备份：{name}")
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            reason = str(exc).strip() or type(exc).__name__
            state = "删除未确认，不重试" if attempted else "已保留"
            notes.append(f"填铜备份 {name} {state}，请核对：{reason}")
            if self.stopped or self.client.communication_failed or isinstance(exc, (GenesisCommunicationError, EOFError, OSError)):
                self.stopped = True
                raise RuntimeError(notes[-1]) from exc


def format_area_pair(area_mm2: float) -> Tuple[str, str]:
    """返回 (mm² 文本, dm² 文本)，千分位、mm² 两位小数、dm² 四位小数。"""
    value = max(0.0, float(area_mm2))
    return f"{value:,.2f}", f"{value / 10000.0:,.4f}"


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

_NUMBER = r"[-+]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?"
_UNIT = r"(?:(?:[cdm]?m|inch|in)(?:\^?2|²)|sq\.?\s*(?:mm|in)|squin)"
_AREA_RESPONSE = re.compile(
    rf"(?:(?P<label>(?:total\s+|exposed\s+)?area\b)\s*"
    rf"(?:\(\s*(?P<paren>{_UNIT})\s*\)|(?P<header>{_UNIT}))?\s*(?:[:=]|is\b)?\s*)?"
    rf"(?:(?P<prefix>{_UNIT})\s*[:=]?\s*)?(?P<area>{_NUMBER})"
    rf"(?:\s+(?P<percent>{_NUMBER}))?(?:\s*(?P<suffix>{_UNIT}))?",
    re.IGNORECASE,
)


def _normalise_unit(token: str) -> str:
    key = re.sub(r"[\s.^]", "", token.lower().replace("²", "2"))
    return _UNIT_ALIASES.get(key, key)


def parse_area_answer(text: str) -> Tuple[Optional[float], str]:
    """解析 Genesis 回显面积（统一换算为 mm²），无法唯一判定时返回 (None, "")。

    官方响应语法为 `ccccc ppppp`（面积 + 铜占比），也兼容 `Area = 1234.56` 这类带标签写法。
    """
    # 整条匹配，禁止截取千分位之前的数字、拼接多个回显或把命令参数当作结果。
    match = _AREA_RESPONSE.fullmatch(" ".join((text or "").split()))
    if not match:
        return None, ""
    units = {_normalise_unit(token) for token in match.group("paren", "header", "prefix", "suffix") if token}
    if len(units) > 1 or units.difference(_UNIT_SCALE):
        return None, ""
    unit = next(iter(units), "")
    percent = match.group("percent")
    if percent and (match.group("label") or "," in percent or not 0 <= float(percent) <= 100):
        return None, ""
    value = float(match.group("area").replace(",", "")) * _UNIT_SCALE.get(unit, 1.0)
    if not isfinite(value) or value < 0 or (match.group("label") and not value):
        return None, ""
    return round(value, 6), unit


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


def _layer_name_map(layers: Sequence[LayerMeta]) -> Dict[str, str]:
    return {name.lower(): name for name in (layer.name.strip() for layer in layers) if name}


def _is_safe_addition(layer: LayerMeta, before: Tuple[LayerMeta, ...], after: Tuple[LayerMeta, ...]) -> bool:
    """仅认领元数据完整、原有矩阵逐行不变的唯一新增辅助层。"""
    if not layer.context or not layer.layer_type or not layer.side:
        return False
    if layer.context == "board" and layer.layer_type in ("signal", "power_ground", "mixed", "drill", "rout"):
        return False
    return len(after) == len(before) + 1 and tuple(row for row in after if row != layer) == before


def _require_unused(existing: Dict[str, str], names: Sequence[str]) -> None:
    conflicts = [existing[name.lower()] for name in names if name.lower() in existing]
    if conflicts:
        raise RuntimeError(f"辅助层名称已占用：{'、'.join(conflicts)}。请核对图层归属，已停止计算。")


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
        def read(job, target, steps, pnl_available):
            layers = self._client.list_layers(job)
            active_sides, missing = _resolve_side_pairs(job, _layer_name_map(layers))
            return GoldAreaContext(
                job, target, steps, layers, pnl_available, missing_layers=missing, active_sides=active_sides,
            )

        return load_step_context(
            self, step, GoldAreaContext, read, logger, "沉镀金面积计算",
            preferred_pnl=PREFERRED_STEP,
        )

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
            actual_step = _step_name_map(client.list_steps(job, fresh=True)).get(step.lower())
            if actual_step is None:
                return GoldAreaResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            initial = client.list_layers(job, strict_metadata=True, fresh=True)
            before = _layer_name_map(initial)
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
            targets = [mask + MASK_SUFFIX for _, mask in active_sides]
            backups = [target + CUT_BACKUP_SUFFIX for target in targets]
            _require_unused(before, targets + backups + [DISTANCE_MAP])
            owned: List[LayerMeta] = []
            client.open_step(job, actual_step)
            source_names = {name for pair in active_sides for name in pair}
            guard = CutBackupGuard(client, job, actual_step, tuple(row for row in initial if row.name in source_names))
            guard.guard()
            with client.preserve_editor_state(unit_errors, guard=guard.guard):
                try:
                    with client.metric_units(unit_errors):
                        self._prepare_masks(job, active_sides, owned, notes, unit_errors, guard)
                        guard.guard()
                        status, answer = self._expose(job, active_sides, owned, notes, guard)
                        raw = (answer or "").strip()
                except EOFError:
                    guard.stopped = True
                    raise
                finally:
                    if guard.stopped or client.communication_failed:
                        names = "、".join(row.name for row in owned)
                        notes.append(f"填铜页面或通信未确认，跳过辅助层清理：{names}")
                    else:
                        guard.guard()
                        self._cleanup_owned(job, owned, notes, guard)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("计算沉镀金面积失败")
            return GoldAreaResult(
                False, actual_step or step, raw_text=_clip(raw), cleanup_notes=tuple(notes + unit_errors),
                message=f"计算沉镀金面积失败：{str(exc).strip() or type(exc).__name__}",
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

    def _expose(
        self, job: str, side_pairs: Sequence[Tuple[str, str]], owned: List[LayerMeta], notes: List[str],
        guard: CutBackupGuard,
    ) -> Tuple[str, str]:
        before = guard.read_matrix()
        _require_unused(_layer_name_map(before), [DISTANCE_MAP])
        # 填铜备份不参与面积计算，属性变化时仅跳过该备份的清理。
        masks = [layer for layer in owned if layer.name.endswith(MASK_SUFFIX)]
        if any(mask not in before for mask in masks):
            raise RuntimeError("拍平层缺失或已变化，已停止计算，请核对矩阵。")
        guard.guard()
        status, answer = self._client.com("exposed_area", **dict(build_exposed_area_params(side_pairs)))
        if status == "0":
            after = guard.read_matrix()
            if any(mask not in after for mask in masks):
                raise RuntimeError("计算期间拍平层缺失或已变化，无法确认面积，请核对矩阵。")
            # dist_map=yes 允许生成距离图，不以整张矩阵的差集认领图层。
            distance = next((layer for layer in after if layer.name.lower() == DISTANCE_MAP), None)
            if distance == LayerMeta(DISTANCE_MAP, "misc", "document", "none"):
                owned.append(distance)
            elif distance is not None:
                notes.append(f"无法确认距离图层 {distance.name} 的归属，已保留，请核对。")
        return status, answer

    def _cleanup_owned(self, job: str, owned: Sequence[LayerMeta], notes: List[str], guard: CutBackupGuard) -> None:
        if not owned:
            return
        try:
            names = []
            for layer in owned:
                guard.guard()
                current = guard.read_matrix()
                if layer not in current:
                    notes.append(f"辅助层缺失或已变化，跳过清理，请核对：{layer.name}")
                    continue
                guard.guard()
                errors = self._client.delete_layers_quietly((layer.name,))
                if errors:
                    notes.extend(errors)
                    if self._client.communication_failed:
                        raise RuntimeError(errors[0])
                    return
                guard.guard()
                if layer.name.lower() in _layer_name_map(guard.read_matrix()):
                    notes.append(f"删除后仍有同名辅助层，请核对：{layer.name}")
                    return
                names.append(layer.name)
            if names:
                notes.append("已清理本次新增图层：" + "、".join(names))
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.warning("无法清理金面积辅助层", exc_info=True)
            notes.append("辅助层清理未确认，请核对 " + "、".join(layer.name for layer in owned) + f"：{exc}")
            if guard.stopped or self._client.communication_failed or isinstance(exc, (OSError, EOFError)):
                guard.stopped = True
                raise

    def _prepare_masks(
        self, job: str, side_pairs: Sequence[Tuple[str, str]], owned: List[LayerMeta],
        notes: List[str], unit_errors: List[str], guard: CutBackupGuard,
    ) -> None:
        """仅在隔离的 ct-、cb- 拍平层上分别填铜，防止 sel_cut_data 改动线路层。"""
        com = self._client.com
        for _, source in side_pairs:
            guard.guard()
            target = source + MASK_SUFFIX
            backup = target + CUT_BACKUP_SUFFIX
            # 先把源层设为工作层；flatten 只读源层、新建目标层，不改源层图元
            com("display_layer", name=source, display="yes", number="1")
            com("work_layer", name=source)
            # flatten 生成拍平层；失败必须中止，否则面积口径错
            before_rows = guard.read_matrix()
            before = _layer_name_map(before_rows)
            _require_unused(before, [target, backup])
            if before.get(source.lower()) != source:
                raise RuntimeError(f"拍平前未确认源层 {source}，请核对矩阵。")
            guard.guard()
            self._client.checked_com(
                "flatten_layer", source_layer=source, target_layer=target, selective="no")
            layers = guard.read_matrix()
            created = next((layer for layer in layers if layer.name == target), None)
            if created is None or not _is_safe_addition(created, before_rows, layers):
                raise RuntimeError(f"拍平后未确认目标层 {target}，停止填铜，请核对矩阵。")
            owned.append(created)
            _require_unused(_layer_name_map(layers), [backup])
            com("display_layer", name=source, display="no", number="1")
            com("display_layer", name=target, display="yes", number="1")
            # ---- 填铜：先把选中/影响集严格锁死到 target，绝不碰 GTL/GBL ----
            with self._client.isolated_layer_scope(
                target, work_layer=target, clear_selection=True, restore_state=False, errors=unit_errors,
            ):
                guard.require_target(target)
                self._client.checked_com("sel_all_feat")
                # 选择后再读现场，最后读取矩阵以排除核验期间才出现的外部同名层。
                guard.require_target(target)
                prior = guard.read_matrix()
                _require_unused(_layer_name_map(prior), [backup])
                if prior != layers:
                    raise RuntimeError(f"{target} 填铜前矩阵发生变化，已停止。")
                status, _ = com("sel_cut_data", **dict(SEL_CUT_DATA_PARAMS))
                if status != "0":
                    raise RuntimeError(f"{target} 填铜（sel_cut_data）失败，状态码 {status}，已中止以免面积口径错误。"
                                       f"如有 {backup} 请核对，未清理。")
                cut = guard.read_matrix()
                signal = LayerMeta(backup, "misc", "signal", "none")
                if signal in cut:
                    guard.tracked = backup
            # 只登记本面 sel_cut_data 新增的备份，不能在计算结束后按 +++ 后缀批量删除。
            guard.guard()
            after = guard.read_matrix()
            if signal in cut and signal not in after:
                notes.append(f"填铜备份 {backup} 已消失或属性变化，未清理，请核对。")
            if created not in after:
                raise RuntimeError(f"填铜后拍平层 {target} 缺失或已变化，已停止计算，请核对矩阵。")
            candidate = next((layer for layer in after if layer.name.lower() == backup.lower()), None)
            if candidate is not None:
                if candidate == signal and after == cut and not unit_errors:
                    guard.cleanup(candidate, prior, cut, notes)
                elif (candidate != signal and candidate.name == backup and candidate in cut
                        and candidate.context in ("misc", "board") and _is_safe_addition(candidate, prior, cut)
                        and (candidate.layer_type in ("document", "solder_mask")
                             or candidate == LayerMeta(backup, created.context, created.layer_type, created.side))):
                    owned.append(candidate)
                else:
                    notes.append(f"无法确认填铜备份层 {candidate.name} 的归属，已保留，请核对。")
        masks = [mask for _, mask in side_pairs]
        flattened = "、".join(f"{mask}→{mask}{MASK_SUFFIX}" for mask in masks)
        openings = "/".join(mask + MASK_SUFFIX for mask in masks)
        copper_layers = "/".join(copper.upper() for copper, _ in side_pairs)
        cut_summary = "单面，sel_cut_data 1 次" if len(side_pairs) == 1 else "sel_cut_data 各一次"
        notes.append(f"已填铜：{flattened}（{cut_summary}，作用层锁定为目标层），"
                     f"面积按 {openings} 开窗计算；{copper_layers} 未选中、未改动")
