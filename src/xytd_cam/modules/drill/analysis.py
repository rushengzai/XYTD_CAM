"""钻孔分析检查：驱动 Genesis 钻孔分析检查表 valor_analysis_brd_drill，报出两孔之间最小距离（mm）。"""

from __future__ import annotations

import logging
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from uuid import uuid4

from xytd_cam.contracts import (
    DrillAnalysisContext, DrillAnalysisRequest, DrillAnalysisResult, DrillSpacingFinding, LayerMeta,
)
from xytd_cam.core.chklist_utils import DEFAULT_PROBE_DIR, category_entries, cleanup_probe_entries, resolve_probe_dir
from xytd_cam.core.genesis_client import StepService
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.drill.table import format_mm
from xytd_cam.modules.line_check.service import clear_ruler_layer, draw_ruler, plan_ruler
from xytd_cam.modules.origin.common import load_step_context, require_active

# 严格纯十进制数字（拒绝未知单位后缀、百分号、NaN/Inf 等）
_STRICT_COORD = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_STRICT_NONNEG_NUMBER = re.compile(r"^\+?(?:\d+(?:\.\d+)?|\.\d+)$")


# 仅保留 9 项真实长度间距分类，排除百分比分类 npth2rout_p，避免百分比污染微米最小距离。
DRILL_CATEGORIES: Tuple[Tuple[str, str], ...] = (
    ("via2via", "Via to Via"),
    ("via2pth", "Via to PTH"),
    ("via2npth", "Via to NPTH"),
    ("via2rout", "Via to Rout"),
    ("pth2pth", "PTH to PTH"),
    ("pth2npth", "PTH to NPTH"),
    ("pth2rout", "PTH to Rout"),
    ("npth2npth", "NPTH to NPTH"),
    ("npth2rout", "NPTH to Rout"),
)
DRILL_CATEGORY_KEYS = dict(DRILL_CATEGORIES)


def parse_spacing_snapshot(
    text: str,
    key: str,
    screen: str,
    index: int,
) -> Optional[DrillSpacingFinding]:
    """解析钻孔分析检查的 txt 快照首行：`... <key> <layer> <x> <y> <micron> ...`。

    严格校验数值格式：拒绝带未知单位后缀、百分号、负数或 NaN/Inf 的值。
    """
    lines = (text or "").strip().splitlines()
    if not lines:
        return None
    fields = lines[0].split()
    if len(fields) < 8 or fields[3] != key:
        return None
    x_raw, y_raw, dist_raw = fields[5], fields[6], fields[7]
    if (
        not _STRICT_COORD.fullmatch(x_raw)
        or not _STRICT_COORD.fullmatch(y_raw)
        or not _STRICT_NONNEG_NUMBER.fullmatch(dist_raw)
    ):
        return None
    try:
        x, y, microns = float(x_raw), float(y_raw), float(dist_raw)
    except ValueError:
        return None
    if microns < 0 or not all(math.isfinite(value) for value in (x, y, microns)):
        return None
    return DrillSpacingFinding(
        category=key,
        screen=screen,
        layer=fields[4],
        x=f"{x:.4f}",
        y=f"{y:.4f}",
        distance_um=int(round(microns)),
        index=index,
    )


def spacing_category_bands(
    text: str, *, issues: Optional[List[str]] = None, holes_only: bool = False,
) -> Tuple[Tuple[str, str, Tuple[int, ...]], ...]:
    """只选择明确有测量的长度分类。重复或损坏的分类不参与最小值比较。"""
    problems = issues if issues is not None else []
    targets = {}
    for key, screen, counts in category_entries(text):
        if not key:
            problems.append("钻孔分析分类行缺少可识别的内部名。")
            continue
        if key not in DRILL_CATEGORY_KEYS or (holes_only and key.endswith("2rout")):
            continue
        if key in targets:
            problems.append(f"孔距分类 {key} 重复，无法确认测量数。")
            targets[key] = None
        elif not counts:
            problems.append(f"孔距分类 {key} 名称或计数损坏。")
            targets[key] = None
        else:
            targets[key] = (key, screen, counts)
    if not targets:
        problems.append("分类清单中没有可识别的孔距长度分类。")
    return tuple(item for item in targets.values() if item and sum(item[2]) > 0)


def select_spacing_severity(counts: Tuple[int, ...]) -> Tuple[str, int]:
    """同分类 ERF 区间递增，最严重的非空档包含最小孔距。"""
    if counts and counts[0] > 0:
        return "3", counts[0]
    if len(counts) >= 2 and counts[1] > 0:
        return "2", counts[1]
    return "0", sum(counts)


def _location_step(client, job: str, step: str) -> str:
    if not job or not step:
        raise ValueError("请提供有效的工单与 Step。")
    for name in client.list_steps(job):
        if name.casefold() == step.casefold():
            return name
    raise ValueError(f"工单 {job} 中不存在 Step {step}。")


def clear_spacing_ruler(client, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
    if not ruler_layer:
        return DrillAnalysisResult(True, step)
    try:
        job = (job or "").strip()
        step = _location_step(client, job, (step or "").strip())
        errors = clear_ruler_layer(client, job, step, ruler_layer)
    except (OSError, RuntimeError, ValueError, EOFError) as exc:
        errors = [str(exc)]
    return DrillAnalysisResult(not errors, step, message="；".join(errors),
                               ruler_layer=ruler_layer if errors else "")


def locate_spacing(client, request: DrillAnalysisRequest) -> DrillAnalysisResult:
    job, step = (request.job or "").strip(), (request.step or "").strip()
    ruler = request.ruler_layer or ""
    scope_errors, unit_errors, errors = [], [], []
    try:
        step = _location_step(client, job, step)
        available = {n.casefold(): n for n in drill_layers(client.list_layers(job))}
        names = re.split(r"[,;/]", f"{request.layer},{request.layer2}")
        layers = list(dict.fromkeys(available[n.strip().casefold()] for n in names
                                    if n.strip().casefold() in available))
        if len(layers) > 2:
            raise ValueError("孔距定位最多支持两个钻孔层。")
        try:
            size = float(request.size_mm or 0)
        except (ValueError, TypeError):
            size = 0
        try:
            points = tuple(map(float, (request.x1, request.y1, request.x2, request.y2)))
            plan = plan_ruler(*points, size_mm=size) if layers else None
        except (ValueError, TypeError):
            plan = None
        com = client.checked_com
        with client.command_scope(scope_errors):
            client.open_step(job, step)
            with client.working_units("mm", unit_errors):
                if layers:
                    com("affected_layer", mode="all", affected="no")
                    com("clear_layers")
                    for idx, name in enumerate(layers, 1):
                        com("display_layer", name=name, display="yes", number=str(idx))
                    com("work_layer", name=layers[0])
                if plan:
                    ruler = draw_ruler(client, job, step, layers[0], plan, ruler)
                    if len(layers) == 2:
                        com("clear_layers")
                        for idx, name in enumerate((*layers, ruler), 1):
                            com("display_layer", name=name, display="yes", number=str(idx))
                        com("work_layer", name=layers[0])
                    x1, y1, x2, y2 = points
                    x, y, span = (x1+x2)/2, (y1+y2)/2, plan.span_mm
                else:
                    if ruler:
                        errors.extend(clear_ruler_layer(client, job, step, ruler))
                        if not errors:
                            ruler = ""
                    x, y, span = float(request.x), float(request.y), 2.0
                if not all(math.isfinite(v) for v in (x, y, span)):
                    raise ValueError("孔距定位坐标无效。")
                com("zoom_area", x1=f"{x-span:.4f}", y1=f"{y-span:.4f}",
                    x2=f"{x+span:.4f}", y2=f"{y+span:.4f}")
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, EOFError) as exc:
        errors.append(f"孔距定位失败：{exc}")
    errors.extend(unit_errors)
    errors.extend(scope_errors)
    return DrillAnalysisResult(not errors, step, message="；".join(errors) or "已定位最小孔距。",
                               ruler_layer=ruler)


logger = logging.getLogger(__name__)

CHECKLIST = "valor_analysis_brd_drill"
RAW_TEXT_LIMIT = 400
MAX_MEASUREMENTS_PER_CATEGORY = 64
PROBE_DIR = DEFAULT_PROBE_DIR


# 现场录制原样（SINGLE + CROSS、整板、全部钻孔层、全部孔类型组合、带补偿 Rout）。
# params 必须整体再套一层外层括号，否则 Genesis 返回 58010。
BRD_DRILL_PARAMS = (
    "((pp_operation_modes=Single;Cross)(pp_layers_all=Board)"
    "(pp_input_layer=.type=drill&context=board)(pp_1_element=Via)"
    "(pp_2_element=Via;PTH;NPTH;Rout)(pp_3_element=PTH)"
    "(pp_4_element=PTH;NPTH;Rout)(pp_5_element=NPTH)"
    "(pp_6_element=NPTH;Rout)(pp_use_compensated_rout=Yes))"
)
# 合并取整窗口只请求钻孔之间的测量，保留独立分析服务的原有范围。
HOLE_PARAMS = BRD_DRILL_PARAMS.replace(";Rout", "").replace("pp_use_compensated_rout=Yes", "pp_use_compensated_rout=No")


def _resolve_probe_dir() -> Path:
    return resolve_probe_dir(PROBE_DIR, default_dir=DEFAULT_PROBE_DIR)


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Tuple[LayerMeta, ...] = ()


class DrillAnalysisService(StepService):
    """只读工具：跑钻孔分析检查表并汇总两孔最小间距（零 shapely 依赖）。"""

    def __init__(self, client, job=None, step=None, *, holes_only: bool = False):
        super().__init__(client, job, step)
        self._holes_only = holes_only

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> DrillAnalysisContext:
        def read(job, target, steps):
            layers = drill_layers(self._client.list_layers(job))
            if not layers:
                return DrillAnalysisContext(
                    job,
                    target,
                    steps,
                    (),
                    "当前料号没有钻孔层（矩阵 layer_type=drill），无法钻孔分析检查。",
                )
            return DrillAnalysisContext(job, target, steps, layers)

        return load_step_context(
            self, step, DrillAnalysisContext, read, logger, "钻孔分析检查",
        )

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> DrillAnalysisResult:
        return clear_spacing_ruler(self._client, job, step, ruler_layer)

    def locate(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        return locate_spacing(self._client, request)

    # ---------- 检查 ----------

    def run(self, request: DrillAnalysisRequest) -> DrillAnalysisResult:
        job, step = (request.job or "").strip(), (request.step or "").strip()
        if not job or not step:
            return DrillAnalysisResult(False, step, message="请提供有效的工单与 Step。")

        client = self._client
        notes: List[str] = []
        unit_errors: List[str] = []
        findings: List[DrillSpacingFinding] = []
        incomplete = False
        raw = ""
        catalog = ""
        execution = _ChecklistRun()
        failure = ""
        stamp = uuid4().hex
        try:
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return DrillAnalysisResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            matrix = client.list_layers(job)
            layers = drill_layers(matrix)
            if not layers:
                return DrillAnalysisResult(
                    False,
                    step,
                    message=f"Step {step} 中没有钻孔层（矩阵 layer_type=drill）。",
                )
            client.open_step(job, step)
            with client.working_units("mm", unit_errors):
                raw, catalog = self._execute(job, step, stamp, notes, execution)
                if catalog:
                    try:
                        incomplete = self._read_results(catalog, stamp, notes, findings)
                    except (OSError, RuntimeError, ValueError, EOFError) as exc:
                        # 保留中断前已核验的测量，不能继续向失效会话索取快照。
                        incomplete = True
                        notes.append(f"钻孔间距测量读取中断：{exc}")
                        logger.exception("读取钻孔间距测量失败")
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("钻孔分析检查失败")
            failure = str(exc) or "Genesis 通信中断，请核对检查表和临时层。"
            if incomplete:
                notes.append(f"钻孔分析异常：{exc}")
        finally:
            if execution.opened:
                try:
                    self._cleanup(job, step, execution, notes)
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    notes.append(f"无法确认检查表或临时层清理状态，请人工核对：{exc}")
                    failure = failure or str(exc) or "Genesis 通信中断，无法确认临时层清理状态。"
                finally:
                    self._cleanup_probe_files(stamp)
        notes.extend(unit_errors)

        if failure and not incomplete:
            message = f"钻孔分析检查失败：{failure}"
            if notes:
                message += "\n" + "\n".join(notes)
            return DrillAnalysisResult(
                False,
                step,
                raw_text=_clip(raw),
                notes=tuple(notes),
                findings=tuple(findings),
                finding_count=len(findings),
                message=message,
            )
        if not catalog:
            return DrillAnalysisResult(
                False,
                step,
                raw_text=_clip(raw),
                notes=tuple(notes),
                incomplete=True,
                message=f"{step}：钻孔分析检查未返回分类清单，无法读取孔间距结果。",
            )
        if incomplete:
            if findings:
                best = min(findings, key=lambda item: (item.distance_um, item.index))
                header = (
                    f"{step}：结果不完整（未确认全局最小距离，仅作局部参考）："
                    f"已采集最小距离 {format_mm(best.distance_um)} mm"
                    f"（{best.screen}，{best.layer}，x={best.x} y={best.y} mm，"
                    f"共采集 {len(findings)} 处）"
                )
                return DrillAnalysisResult(
                    ok=False,
                    step=step,
                    min_distance_um=best.distance_um,
                    category=best.category,
                    screen=best.screen,
                    layer=best.layer,
                    x=best.x,
                    y=best.y,
                    finding_count=len(findings),
                    findings=tuple(findings),
                    raw_text=_clip(raw),
                    notes=tuple(notes),
                    incomplete=True,
                    message=header + ("\n" + "\n".join(notes) if notes else ""),
                )
            message = f"{step}：钻孔分析检查结果不完整，未能读取有效孔间距测量。"
            if notes:
                message += "\n" + "\n".join(notes)
            return DrillAnalysisResult(
                ok=False,
                step=step,
                raw_text=_clip(raw),
                notes=tuple(notes),
                incomplete=True,
                message=message,
            )
        if not findings:
            message = f"{step}：未检出钻孔间距测量（已返回的孔距分类均为零处）"
            if notes:
                message += "\n" + "\n".join(notes)
            return DrillAnalysisResult(
                ok=not unit_errors,
                step=step,
                raw_text=_clip(raw),
                notes=tuple(notes),
                incomplete=False,
                message=message,
            )

        best = min(findings, key=lambda item: (item.distance_um, item.index))
        message = (
            f"{step}：检查表最小距离 {format_mm(best.distance_um)} mm"
            f"（{best.screen}，{best.layer}，x={best.x} y={best.y} mm，"
            f"共 {len(findings)} 处孔间距测量）"
        )
        if notes:
            message += "\n" + "\n".join(notes)
        return DrillAnalysisResult(
            ok=not unit_errors,
            step=step,
            min_distance_um=best.distance_um,
            category=best.category,
            screen=best.screen,
            layer=best.layer,
            x=best.x,
            y=best.y,
            finding_count=len(findings),
            findings=tuple(findings),
            raw_text=_clip(raw),
            notes=tuple(notes),
            incomplete=False,
            message=message,
        )

    def _ownership_matrix(self, job: str, step: str) -> Tuple[LayerMeta, ...]:
        # 归属不能利用缓存或默认填入的 misc/none。矩阵查询本身也可能跨越编辑页切换。
        require_active(self._client, job, step)
        matrix = self._client.list_layers(job, strict_metadata=True, fresh=True)
        require_active(self._client, job, step)
        if not drill_layers(matrix) or any(
            not (row.context and row.layer_type and row.side) for row in matrix
        ):
            raise RuntimeError("钻孔层或矩阵属性不完整，无法确认临时层归属，请人工核对。")
        return matrix

    def _execute(self, job: str, step: str, stamp: str, notes: List[str],
                 execution: _ChecklistRun) -> Tuple[str, str]:
        com = self._client.checked_com
        require_active(self._client, job, step)
        com("chklist_single", show="no", action=CHECKLIST)
        execution.opened = True
        params = HOLE_PARAMS if self._holes_only else BRD_DRILL_PARAMS
        com("chklist_cupd", params=params, mode="regular", nact="1", chklist=CHECKLIST)
        matrix = self._ownership_matrix(job, step)
        before = {layer.name.casefold() for layer in matrix}
        expected = {name.casefold() + "+++" for name in drill_layers(matrix)}
        expected.add("xytd+++")
        require_active(self._client, job, step)
        execution.started = True
        status, answer = self._client.com("chklist_run", area="global", nact="1", chklist=CHECKLIST)
        if status != "0":
            notes.append("检查未成功，未删除新增层，请人工核对。")
            detail = f"：{_clip(answer)}" if (answer or "").strip() else ""
            raise RuntimeError(f"Genesis chklist_run 返回非零状态码 {status}{detail}")
        # 仅清理检查命令期间新增、符合已知命名和类型的辅助层。
        after = self._ownership_matrix(job, step)
        candidates = expected - before
        execution.created = tuple(
            layer for layer in after
            if layer.name.casefold() in candidates and layer.layer_type == "misc"
        )
        unknown = [layer.name for layer in after
                   if layer.name.casefold() not in before and layer not in execution.created]
        if unknown:
            notes.append("新增层归属未确认，已保留：" + "、".join(unknown))
        com("chklist_res_show", w=0, y=0, h=0, x=0, nact="1", chklist=CHECKLIST)
        catalog = self._category_catalog(stamp)
        if not catalog:
            notes.append("chklist_report_cat 未返回分类清单")
        return (answer or "").strip(), catalog

    def _category_catalog(self, stamp: str) -> str:
        path = _resolve_probe_dir() / f"xytd_brddrill_cat_{stamp}.txt"
        try:
            status, _ = self._client.com(
                "chklist_report_cat",
                chklist=CHECKLIST,
                out_file=path.as_posix(),
            )
            if status != "0":
                return ""
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, RuntimeError, ValueError):
            logger.debug("读取钻孔分析分类清单失败 %s", path, exc_info=True)
            return ""
        finally:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        return text

    def _read_results(
        self,
        catalog: str,
        stamp: str,
        notes: List[str],
        findings: List[DrillSpacingFinding],
    ) -> bool:
        issues: List[str] = []
        targets = spacing_category_bands(catalog, issues=issues, holes_only=self._holes_only)
        notes.extend(issues)
        incomplete = bool(issues)
        directory = _resolve_probe_dir()
        for key, screen, counts in targets:
            severity, band_total = select_spacing_severity(counts)
            with self._client.command_scope(notes):
                status, _ = self._client.com(
                    "chklist_res_set_severity", chklist=CHECKLIST, nact="1", severity=severity,
                )
            if status != "0":
                incomplete = True
                notes.append(f"结果分类「{screen}」严重度切换失败（Sv={severity}，状态码 {status}）")
                continue
            status, _ = self._client.com(
                "chklist_res_sel_category",
                chklist=CHECKLIST,
                nact="1",
                # E105 接收显示名时也会返回 0，但快照可能仍是默认的 pth2rout。
                category=key,
            )
            if status != "0":
                incomplete = True
                notes.append(f"结果分类「{screen}」选择失败（状态码 {status}）")
                continue
            limit = min(band_total, MAX_MEASUREMENTS_PER_CATEGORY)
            seen = set()
            for index in range(1, limit + 1):
                # E105 的测量编号不一定是分类内序号。逐个 goto 可能一直停在首条。
                if index == 1:
                    status, _ = self._client.com(
                        "chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind="1",
                    )
                else:
                    with self._client.command_scope(notes):
                        status, _ = self._client.com("chklist_next_meas")
                if status != "0":
                    incomplete = True
                    notes.append(f"{screen} 第 {index} 处无法读取（状态码 {status}）")
                    break
                stem = directory / f"xytd_brddrill_{stamp}_{key}_{index}"
                status, _ = self._client.com(
                    "chklist_res_snapshot",
                    chklist=CHECKLIST,
                    nact="1",
                    mode="txt",
                    note="xytd",
                    dir_path=stem.as_posix(),
                )
                if status != "0":
                    incomplete = True
                    self._discard_probe(stem)
                    notes.append(f"{screen} 测量快照导出失败（状态码 {status}）")
                    break
                try:
                    finding, location = self._read_snapshot(stem, key, screen, index)
                finally:
                    self._discard_probe(stem)
                if finding is None:
                    incomplete = True
                    notes.append(f"{screen} 第 {index} 处快照无效或格式异常")
                    break
                if location in seen:
                    incomplete = True
                    notes.append(f"{screen} 第 {index} 处快照重复，无法确认已切换测量位置")
                    break
                seen.add(location)
                findings.append(finding)
            if band_total > MAX_MEASUREMENTS_PER_CATEGORY:
                incomplete = True
                notes.append(
                    f"{screen} 当前档共 {band_total} 处，超过单档上限 {MAX_MEASUREMENTS_PER_CATEGORY} 处，已截断"
                )
        return incomplete

    @staticmethod
    def _read_snapshot(
        stem: Path,
        key: str,
        screen: str,
        index: int,
    ) -> Tuple[Optional[DrillSpacingFinding], Tuple[str, ...]]:
        path = stem / f"{stem.name}.txt"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None, ()
        finding = parse_spacing_snapshot(text, key, screen, index)
        # 用原始层、坐标和距离查重，避免把仅显示值相同的两条测量合并。
        location = tuple(text.strip().splitlines()[0].split()[4:8]) if finding else ()
        return finding, location

    @staticmethod
    def _discard_probe(stem: Path) -> None:
        try:
            if stem.is_dir():
                shutil.rmtree(str(stem), ignore_errors=True)
            elif stem.exists():
                stem.unlink()
        except OSError:
            pass

    @staticmethod
    def _cleanup_probe_files(stamp: str) -> None:
        try:
            directory = _resolve_probe_dir()
            entries = [directory / f"xytd_brddrill_cat_{stamp}.txt"]
            entries.extend(directory.glob(f"xytd_brddrill_{stamp}_*"))
        except OSError:
            return
        cleanup_probe_entries(entries)

    def _cleanup(self, job: str, step: str, execution: _ChecklistRun, notes: List[str]) -> None:
        client = self._client
        if execution.started:
            require_active(client, job, step)
            client.checked_com("chklist_res_close", chklist=CHECKLIST, nact="1", mode="close")
        require_active(client, job, step)
        client.checked_com("chklist_close", mode="hide", chklist=CHECKLIST)
        if not execution.created:
            return
        # 一旦观察到候选层消失或变化，就算随后出现同名同属性层，也不再属于本轮。
        pending = list(execution.created)
        with client.command_scope(notes):
            while pending:
                current = {item.name: item for item in self._ownership_matrix(job, step)}
                for layer in tuple(pending):
                    if current.get(layer.name) != layer:
                        pending.remove(layer)
                        notes.append(f"临时层 {layer.name} 已变化或消失，未执行删除，请人工核对。")
                if not pending:
                    break
                layer = pending.pop(0)
                errors = client.delete_layers_quietly([layer.name], known_existing=current)
                if errors:
                    raise RuntimeError("临时层清理已停止，请人工核对：" + "；".join(errors))
