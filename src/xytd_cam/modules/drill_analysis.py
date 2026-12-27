"""钻孔分析检查：驱动 Genesis 钻孔分析检查表 valor_analysis_brd_drill，报出两孔之间最小距离（mm）。"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from uuid import uuid4

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR, category_entries, cleanup_probe_entries, resolve_probe_dir,
)
from xytd_cam.core.genesis_client import StepService
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.drill_table import format_mm
from xytd_cam.modules.origin_common import require_active
from xytd_cam.ui.contracts import (
    DrillAnalysisContext, DrillAnalysisRequest, DrillAnalysisResult, DrillSpacingFinding, LayerMeta,
)
from xytd_cam.modules.drill_spacing import (
    DRILL_CATEGORIES, DRILL_CATEGORY_KEYS, _STRICT_COORD, _STRICT_NONNEG_NUMBER,
    clear_spacing_ruler, locate_spacing, parse_spacing_snapshot, spacing_categories,
    select_spacing_severity, spacing_category_bands,
)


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
        job = step_hint = ""
        try:
            job, active_step = self._client.resolve_context(
                self._job,
                self._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job,
                active_step,
                preferred=requested,
                strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return DrillAnalysisContext(
                    job,
                    requested,
                    steps,
                    error_message=f"工单 {job} 中不存在 Step {requested}。",
                )
            step_hint = target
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
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取钻孔分析检查上下文失败")
            return DrillAnalysisContext(job, step_hint, error_message=str(exc))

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
