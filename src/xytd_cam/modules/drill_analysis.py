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

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR,
    category_entries,
    cleanup_probe_entries,
    resolve_probe_dir,
)
from xytd_cam.core.genesis_client import StepService
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.drill_table import format_mm
from xytd_cam.modules.origin_common import require_active
from xytd_cam.ui.contracts import (
    DrillAnalysisContext,
    DrillAnalysisRequest,
    DrillAnalysisResult,
    DrillSpacingFinding,
    LayerMeta,
)

logger = logging.getLogger(__name__)

CHECKLIST = "valor_analysis_brd_drill"
RAW_TEXT_LIMIT = 400
MAX_MEASUREMENTS_PER_CATEGORY = 64
PROBE_DIR = DEFAULT_PROBE_DIR

# 严格纯十进制数字（拒绝未知单位后缀、百分号、NaN/Inf 等）
_STRICT_COORD = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_STRICT_NONNEG_NUMBER = re.compile(r"^\+?(?:\d+(?:\.\d+)?|\.\d+)$")

# 现场录制原样（SINGLE + CROSS、整板、全部钻孔层、全部孔类型组合、带补偿 Rout）。
# params 必须整体再套一层外层括号，否则 Genesis 返回 58010。
BRD_DRILL_PARAMS = (
    "((pp_operation_modes=Single;Cross)(pp_layers_all=Board)"
    "(pp_input_layer=.type=drill&context=board)(pp_1_element=Via)"
    "(pp_2_element=Via;PTH;NPTH;Rout)(pp_3_element=PTH)"
    "(pp_4_element=PTH;NPTH;Rout)(pp_5_element=NPTH)"
    "(pp_6_element=NPTH;Rout)(pp_use_compensated_rout=Yes))"
)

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


def _resolve_probe_dir() -> Path:
    return resolve_probe_dir(PROBE_DIR, default_dir=DEFAULT_PROBE_DIR)


def _clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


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


def spacing_categories(text: str, *, issues: Optional[List[str]] = None) -> Tuple[Tuple[str, str, int], ...]:
    """只选择明确有测量的长度分类。重复或损坏的分类不参与最小值比较。"""
    problems = issues if issues is not None else []
    targets = {}
    for key, screen, counts in category_entries(text):
        if not key:
            problems.append("钻孔分析分类行缺少可识别的内部名。")
            continue
        if key not in DRILL_CATEGORY_KEYS:
            continue
        if key in targets:
            problems.append(f"孔距分类 {key} 重复，无法确认测量数。")
            targets[key] = None
        elif not counts:
            problems.append(f"孔距分类 {key} 名称或计数损坏。")
            targets[key] = None
        else:
            targets[key] = (key, screen, sum(counts))
    if not targets:
        problems.append("分类清单中没有可识别的孔距长度分类。")
    return tuple(item for item in targets.values() if item and item[2] > 0)


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Tuple[LayerMeta, ...] = ()


class DrillAnalysisService(StepService):
    """只读工具：跑钻孔分析检查表并汇总两孔最小间距（零 shapely 依赖）。"""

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
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("钻孔分析检查失败")
            failure = str(exc)
            if incomplete:
                notes.append(f"钻孔分析异常：{exc}")
        finally:
            if execution.opened:
                try:
                    self._cleanup(job, step, execution, notes)
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    notes.append(f"无法确认检查表或临时层清理状态，请人工核对：{exc}")
                    failure = failure or str(exc)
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
            f"{step}：两孔最小距离 {format_mm(best.distance_um)} mm"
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

    def _execute(self, job: str, step: str, stamp: str, notes: List[str],
                 execution: _ChecklistRun) -> Tuple[str, str]:
        com = self._client.checked_com
        require_active(self._client, job, step)
        com("chklist_single", show="no", action=CHECKLIST)
        execution.opened = True
        com("chklist_cupd", params=BRD_DRILL_PARAMS, mode="regular", nact="1", chklist=CHECKLIST)
        matrix = self._client.list_layers(job)
        before = {layer.name.casefold() for layer in matrix}
        expected = {name.casefold() + "+++" for name in drill_layers(matrix)}
        expected.add("xytd+++")
        require_active(self._client, job, step)
        execution.started = True
        status, answer = self._client.com("chklist_run", area="global", nact="1", chklist=CHECKLIST)
        # 仅清理检查命令期间新增、符合已知命名和类型的辅助层。
        after = self._client.list_layers(job)
        candidates = expected - before
        execution.created = tuple(
            layer for layer in after
            if layer.name.casefold() in candidates and layer.layer_type == "misc"
        )
        unknown = [layer.name for layer in after
                   if layer.name.casefold() not in before and layer not in execution.created]
        if unknown:
            notes.append("新增层归属未确认，已保留：" + "、".join(unknown))
        if status != "0":
            detail = f"：{_clip(answer)}" if (answer or "").strip() else ""
            raise RuntimeError(f"Genesis chklist_run 返回非零状态码 {status}{detail}")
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
        targets = spacing_categories(catalog, issues=issues)
        notes.extend(issues)
        incomplete = bool(issues)
        directory = _resolve_probe_dir()
        for key, screen, total in targets:
            status, _ = self._client.com(
                "chklist_res_sel_category",
                chklist=CHECKLIST,
                nact="1",
                category=screen,
            )
            if status != "0":
                incomplete = True
                notes.append(f"结果分类「{screen}」选择失败（状态码 {status}）")
                continue
            limit = min(total, MAX_MEASUREMENTS_PER_CATEGORY)
            for index in range(1, limit + 1):
                status, _ = self._client.com(
                    "chklist_res_goto_measure",
                    chklist=CHECKLIST,
                    nact="1",
                    ind=str(index),
                )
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
                finding = self._read_snapshot(stem, key, screen, index)
                self._discard_probe(stem)
                if finding is None:
                    incomplete = True
                    notes.append(f"{screen} 第 {index} 处快照无效或格式异常")
                    break
                findings.append(finding)
            if total > MAX_MEASUREMENTS_PER_CATEGORY:
                incomplete = True
                notes.append(
                    f"{screen} 共 {total} 处，超过单类上限 {MAX_MEASUREMENTS_PER_CATEGORY} 处，已截断"
                )
        return incomplete

    @staticmethod
    def _read_snapshot(
        stem: Path,
        key: str,
        screen: str,
        index: int,
    ) -> Optional[DrillSpacingFinding]:
        path = stem / f"{stem.name}.txt"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return parse_spacing_snapshot(text, key, screen, index)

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
        require_active(client, job, step)
        if execution.started:
            try:
                client.com("chklist_res_close", chklist=CHECKLIST, nact="1", mode="close")
            except (OSError, RuntimeError, ValueError):
                logger.warning("关闭钻孔分析结果窗口失败", exc_info=True)
        try:
            client.com("chklist_close", mode="hide", chklist=CHECKLIST)
        except (OSError, RuntimeError, ValueError):
            logger.warning("关闭钻孔分析检查表失败", exc_info=True)
        if not execution.created:
            return
        current = client.list_layers(job)
        names = []
        for layer in execution.created:
            matches = [item for item in current if item.name.casefold() == layer.name.casefold()]
            if matches == [layer]:
                names.append(layer.name)
            elif matches:
                notes.append(f"临时层 {layer.name} 已变化，已保留，请人工核对。")
        if names:
            require_active(client, job, step)
            notes.extend(client.delete_layers_quietly(names, known_existing=[item.name for item in current]))
