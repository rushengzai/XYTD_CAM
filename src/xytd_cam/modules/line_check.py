"""由最终铜面计算线宽和线距，并核对 Genesis 五类原生测量。"""

from __future__ import annotations

import logging
from functools import lru_cache
import math
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from uuid import uuid4

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR as _DEFAULT_PROBE_DIR,
    category_rows as _category_rows,
    genesis_roots as _core_genesis_roots,
    parse_category_catalog,
    resolve_probe_dir,
)
from xytd_cam.core.genesis_client import StepService
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_ORIG, resolve_step_by_role
from xytd_cam.modules.origin_common import copper_layers, live_editor, require_active
from .line_analysis import Inspection, LIMIT, timed
from .line_geometry import Finding, TOL
from xytd_cam.ui.contracts import (
    LayerMeta, LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckPlace, LineCheckRequest, LineCheckResult, line_check_level,
)

from .line_measurements import (
    ANNULAR_CATEGORY_KEY, annular_category,
    build_params, CHECKLIST, _ChecklistRun, _clip, DEFAULT_SPACING_UM, _disk_minimum, ERF,
    EXPANDED_SPACING_UM, _feature_position, _feature_records, _histogram, INCH_TO_MM, _LayerFeatures,
    line_layers, _locate_histogram_minimum, _location, logger, _MAX_MEASURES, _measurement_mm, MIL_TO_MM,
    mil_to_mm_text, min_width_from_features, min_width_place, PARAM_TEMPLATE, parse_features,
    _parse_live_features, place_from_snapshot, RAW_TEXT_LIMIT, _record_kind, result_categories,
    _scan_disk, _SIZE_FIELD, size_from_snapshot, SPACING_CATEGORY_KEYS, spacing_locate_half_span,
    _SYMBOL_FIELD, _SYMBOL_SIZE, symbol_size_mil, _trace_symbol, WIDTH_CATEGORY_KEY,
    width_locate_half_span,
)
from .line_check_actions import _LineCheckActions


PROBE_DIR = _DEFAULT_PROBE_DIR


def genesis_roots() -> Tuple[Path, ...]:
    """猜 Genesis 的**数据根**（`fw/jobs` 所在目录）。"""
    return _core_genesis_roots()


def _resolve_probe_dir() -> Path:
    return resolve_probe_dir(PROBE_DIR, default_dir=_DEFAULT_PROBE_DIR, roots=genesis_roots())


def layer_features_path(job: str, step: str, layer: str) -> Optional[Path]:
    """优先读取同名层目录，否则取最新的带矩阵行号前缀的目录。"""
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


class LineCheckService(_LineCheckActions, StepService):
    def __init__(self, client, job=None, step=None, *, origin=False):
        super().__init__(client, job, step)
        self._role = ROLE_ORIG if origin else ROLE_EDIT

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
        job = step_hint = ""
        try:
            if self._job or self._step:
                job, active_step = self._client.resolve_context(self._job, self._step)
            else:
                job, active_step = live_editor(self._client)
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested, strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return LineCheckContext(job, requested, steps,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
            if not requested:
                target = resolve_step_by_role(steps, self._role) or ""
            step_hint = target
            layers = line_layers(self._client.list_layers(job))
            if not target:
                return LineCheckContext(job, "", steps, layers, "未识别到对应的 Step，请手动选择。")
            if not layers:
                return LineCheckContext(
                    job, target, steps, layers,
                    error_message="当前料号没有可检查的线路层。",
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

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        """在请求指定的 Step 读取图元并执行检查表。"""
        stats = {"ok": False}
        try:
            with timed(stats, "total"):
                result = self._run(request, stats)
            stats.update(ok=result.ok, states=result.states, findings=len(result.findings),
                         min_width=result.min_width, min_spacing=result.min_spacing)
            return result
        finally:
            logger.info("线宽线距检查统计 %s", stats)

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        """绑定结果所属 Step，隔离目标线路层并高亮测量位置。"""
        place = request.place
        label = {"spacing": "最小线距", "width": "最小线宽", "annular": "最小孔环尺寸"}.get(request.kind, "")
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
            with client.working_units("mm", unit_errors):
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
                    span = max(spacing_locate_half_span(size_mm), _measurement_mm(place.span_mm) * 0.65)
                    marker = self._mark_spacing(request, x, y, size_mm, label)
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

    def close_results(self, job: str = "", step: str = "", *, clear_markers: bool = True) -> None:
        try:
            job, step = job.strip(), step.strip()
            if job or step:
                # 关窗任务异步到达，不能把操作员切到旧工单，或清除新编辑页的选择。
                require_active(self._client, job, step)
                self._client.open_step(job, step)
                require_active(self._client, job, step)
            with self._vof_scope():
                self._close_checklist_results("close")
                if clear_markers:
                    if job and step:
                        require_active(self._client, job, step)
                    self._clear_markers()
        except Exception:
            logger.warning("卸载线宽线距结果失败", exc_info=True)

    def _verify_spacing_marker(self, place: LineCheckPlace, key: str, screen: str,
                               x: float, y: float, size_mm: float) -> bool:
        """按当前箭标重新导出快照。快照没有序号，核对该序号应对应的测量位置和尺寸。"""
        stamp = uuid4().hex
        try:
            offset = 0
            spacing_keys = dict(SPACING_CATEGORY_KEYS)
            annular = key == ANNULAR_CATEGORY_KEY[0]
            for name, category, bands in _category_rows(self._category_catalog(stamp)):
                if name == key:
                    if annular:
                        screen = category
                    break
                if key in spacing_keys and name in spacing_keys:
                    offset += sum(bands)
            else:
                return False
            if place.index > sum(bands):
                return False
            directory = _resolve_probe_dir()

            def read(attempt):
                stem = directory / f"xytd_snap_{stamp}_locate_{attempt}"
                if not self._try_com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                                     mode="txt", note="xytd", dir_path=stem.as_posix()):
                    return None
                return self._read_snapshot(stem, key, None, place.index, severity=severity)

            def matches(native):
                # Inspection.result 保留原生坐标至 7 位小数，尺寸则来自几何核验。
                return (native.layer.casefold() == place.layer.casefold()
                        and round(native.x, 7) == round(x, 7) and round(native.y, 7) == round(y, 7)
                        and abs(native.value - size_mm) <= 3 * TOL
                        and (annular or (native.value < LIMIT) == (size_mm < LIMIT)))

            # 红档仅有未勾选层时，孔环位置记录的是全档内的实际序号。
            first = self._severity_for(bands, place.index)
            levels = ("3", "0") if annular and first == "3" and bands[0] < sum(bands) else (first,)
            for attempt, severity in enumerate(levels):
                if not (self._set_severity(severity)
                        and self._try_com("chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)
                        and self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=str(place.index))):
                    return False
                direct = read("all" if attempt else 0)
                if direct is None:
                    return False
                if matches(direct):
                    return True
            if not 1 < place.index <= _MAX_MEASURES:
                return False
            # 单一红档长列表的 Index 有时包含前面分类的测量数。只试一次短偏移，
            # 必须由目标快照独立证实。读取检查结果时没有目标坐标，不能这样跳读。
            if bands[0] == sum(bands) and 0 < offset < place.index:
                if not self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1",
                                     ind=str(place.index + offset)):
                    return False
                candidate = read("offset")
                if candidate is None:
                    return False
                if matches(candidate):
                    return True
            # Index 可能在筛选后保留偏移。按可见顺序重放，最终仍须独立核对快照。
            if not self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind="1"):
                return False
            mixed = severity == "0" and bands[0] > 0
            visited = set()
            for rank in range(1, place.index + 1):
                if rank > 1 and not self._try_com("chklist_next_meas"):
                    return False
                native = read(rank)
                if native is None or _location(native) in visited:
                    return False
                visited.add(_location(native))
                # 全档的非红项可能排在已读红档前。其他情况下须依次读到目标项。
                if matches(native):
                    return mixed or rank == place.index
            return False
        except (OSError, RuntimeError, ValueError):
            logger.debug("校验 Genesis 原生箭标失败", exc_info=True)
            return False
        finally:
            self._cleanup_probe_files(stamp)

    def _read_band(self, check, stamp, key, screen, selected, severity, count, known_red):
        """读一个筛选档。返回 True 仅表示该档全部读完且仍需后续档。"""
        stats = check.stats
        directory = _resolve_probe_dir()
        prefix = []
        visited = {}
        rank = 0
        stepping = False
        index = len(known_red or ()) + 1
        while rank < count and index <= min(_MAX_MEASURES, count):
            rank += 1
            stem = directory / f"xytd_snap_{stamp}_{stats['snapshots'] + 1}"
            status = self._capture_measure(stats, stem, rank, stepping)
            if status != "0":
                check.errors.append(f"{screen} 第 {index} 处无法读取（{status}）")
                return False
            issues = []
            native = self._read_snapshot(stem, key, selected, index, issues, severity=severity,
                                         known_red=known_red)
            if native is not None:
                location = _location(native)
                if rank <= len(prefix):
                    if location == prefix[rank - 1]:
                        continue
                    issues.append("逐条重放时已读位置发生变化")
                elif location in visited:
                    if not stepping:
                        # 有些筛选结果的 Index 并非从 1 开始，goto(1)、goto(2) 会落到同一条。
                        # 回首条并核对已读前缀，防止从重复点直接前进而跳过真正重复的测量。
                        stepping = True
                        rank = 0
                        continue
                    issues.append(f"与第 {visited[location]} 处的图层、位置和尺寸重复")
            if issues:
                stats.setdefault("snapshot_errors", {})[key] = (index, issues[0])
                check.errors.append(f"{screen} 第 {index} 处快照重复或无效（{issues[0]}）")
                return False
            prefix.append(location)
            visited[location] = known_red.get(location, index) if known_red else index
            if known_red and location in known_red:
                continue
            check.dfm.append(native)
            if native.value >= LIMIT:
                return False
            index += 1
        return True

    def _read_annular(self, check, stamp, catalog):
        """按升序读取勾选层最小孔环及同值处数。整档读完或越过最小值后才提交结果。"""
        key, screen, total = annular_category(catalog)
        if not total:
            return
        bands = {name: counts for name, _, counts in _category_rows(catalog)}
        red = bands[key][0]
        selected = {name.casefold(): name for name in check.selected}
        directory = _resolve_probe_dir()
        sequence = 0
        with self._vof_scope():
            for severity, count in (("3", red), ("0", total)):
                if not count:
                    continue
                if not (self._set_severity(severity) and self._try_com(
                        "chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)):
                    raise RuntimeError("孔环分类或严重度选择失败")
                minimum = math.inf
                places = []
                for index in range(1, min(count, _MAX_MEASURES) + 1):
                    sequence += 1
                    stem = directory / f"xytd_snap_{stamp}_ann_{sequence}"
                    status = self._capture_measure(check.stats, stem, index)
                    if status != "0":
                        raise RuntimeError(f"孔环第 {index} 处跳转失败（{status}）")
                    native = self._read_snapshot(stem, key, None, index, severity=severity)
                    if native is None:
                        raise ValueError(f"孔环第 {index} 处快照无效")
                    layer = selected.get(native.layer.casefold())
                    if not layer or native.value <= 0:
                        continue
                    if native.value > minimum + 1e-8:
                        break
                    minimum = min(minimum, native.value)
                    places.append(replace(native, layer=layer))
                else:
                    if count > _MAX_MEASURES:
                        raise RuntimeError("孔环处数超过读取上限，未确认同值处数")
                if places:
                    check.annular.extend(places)
                    return

    def _category_catalog(self, stamp: str) -> str:
        """用 `chklist_report_cat` 导出分类清单文本；失败返回空串。"""
        path = _resolve_probe_dir() / f"xytd_cat_{stamp}.txt"
        try:
            status, _ = self._client.com("chklist_report_cat", chklist=CHECKLIST, out_file=path.as_posix())
            if status != "0":
                return ""
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, RuntimeError, ValueError):
            logger.debug("读取分类清单失败 %s", path, exc_info=True)
            return ""
        return text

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
                text = self._query_layer_features(job, step, best)
                results[best] = _locate_histogram_minimum(text, results[best])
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
        return _scan_disk(text, locate=True)

    @staticmethod
    def _min_width_by_dcode(features: Dict[str, _LayerFeatures]) -> Tuple[str, str, int, str, str, str, str]:
        """从已读取的全部线路层图元中取最小 D 码及其位置。"""
        widths = ((layer, data) for layer, data in features.items() if data.min_mm_text)
        best = min(widths, key=lambda candidate: float(candidate[1].min_mm_text), default=None)
        if best is None:
            return "", "", 0, "", "", "", ""
        layer, data = best
        return data.min_mm_text, data.min_symbol, data.min_count, layer, data.x_mm, data.y_mm, data.span_mm

    def _cleanup(self, job: str, step: str, stamp: str, execution: _ChecklistRun,
                 keep_results: bool = False) -> List[str]:
        """收起检查表与结果窗口，清理本轮新增的临时层和探针文件。"""
        client = self._client
        self._cleanup_probe_files(stamp)
        if execution.started:
            self._close_checklist_results("hide" if keep_results else "close")
        elif execution.opened:
            self._try_com("chklist_close", mode="hide", chklist=CHECKLIST)
        if not execution.created:
            return []
        try:
            after = client.list_layers(job)
            created = [layer.name for layer in after if layer in execution.created]
            if not created:
                return []
            require_active(client, job, step)
            return client.delete_layers_quietly(created, known_existing=(layer.name for layer in after))
        except (RuntimeError, ValueError, OSError) as exc:
            return [f"未能确认检查临时层的清理状态：{exc}"]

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
