"""通过 Genesis 指令导出 AutoCAD 2002 DXF。"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.export_sorter import default_job_export_dir, run_staged_export, sort_exported_files
from xytd_cam.core.genesis_client import ExportService, GenesisCommunicationError
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, is_step_role
from xytd_cam.ui.contracts import OutputDxfContext, OutputDxfRequest, OutputDxfResult

logger = logging.getLogger(__name__)

SCALE_EPSILON = 1e-9
CHECKLIST_LINE = "valor_dfm_nflr"
CHECKLIST_HOLE = "valor_dfm_nfpr"
LINE_DEDUP_PARAMS = (
    "((pp_layer=.affected)(pp_min_line=0)(pp_max_line=508)(pp_margin=0)"
    "(pp_remove_item=Line\\;Arc)(pp_delete=Covered)(pp_work=Features)(pp_remove_mark=Remove))"
)
HOLE_DEDUP_PARAMS = (
    "((pp_layer=.affected)(pp_delete=Duplicate\\;Drilled Over)(pp_work=Features)"
    "(pp_drill=NPTH)(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
)


def default_job_dxf_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "_DXF", export_root)


def is_scale_active(x_scale: float, y_scale: float) -> bool:
    """判定是否需要实体涨缩；1:1 时返回 False，走零开销直通路径。"""
    return abs(x_scale - 1.0) > SCALE_EPSILON or abs(y_scale - 1.0) > SCALE_EPSILON


def _format_num(value: float) -> str:
    """格式化为无科学计数法、无多余零的紧凑文本（1.0 -> "1"）。"""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def build_dxf_scale_suffix(x_scale: float, y_scale: float) -> str:
    """生成万分比涨缩标识；1:1 或涨缩量不足 1e-6 ppm 时返回空串。"""
    if not is_scale_active(x_scale, y_scale):
        return ""
    x_ppm = round((x_scale - 1.0) * 10000.0, 1)
    y_ppm = round((y_scale - 1.0) * 10000.0, 1)
    if abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6:
        return ""
    if abs(x_ppm) < 1e-6:
        x_ppm = 0.0
    if abs(y_ppm) < 1e-6:
        y_ppm = 0.0
    return f"_X{x_ppm:+.1f}Y{y_ppm:+.1f}"


def build_dxf_output_suffix(x_scale: float, y_scale: float) -> str:
    """生成传给 COM output 的文件后缀；1:1 为 “.dxf”。"""
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}.dxf"


class OutputDxfService(ExportService):
    _format = "DXF"

    def load_context(self) -> OutputDxfContext:
        data = self._export_context(default_job_dxf_dir)
        return OutputDxfContext(*data, f"{data[0].upper()}-")

    @staticmethod
    def _temp_layers(names: Tuple[str, ...], outline_preprocess: bool, needs_scale: bool) -> Tuple[str, ...]:
        """按预处理开关与涨缩需求规划本次可能产生的临时层集合。"""
        if not outline_preprocess and not needs_scale:
            return ()
        if outline_preprocess and not needs_scale:
            return tuple(temp for name in names for temp in (f"{name}-", f"{name}-+++"))
        if not outline_preprocess:
            return tuple(f"{name}-" for name in names)
        return tuple(temp for name in names for temp in (f"{name}-", f"{name}--", f"{name}--+++"))

    @staticmethod
    def _preprocess_sub_steps(related: Tuple[str, ...], dep_map: Dict[str, str]) -> Tuple[str, ...]:
        def _root_source(name: str) -> Optional[str]:
            seen = set()
            key = name.casefold()
            while key in dep_map:
                if key in seen:
                    return None
                seen.add(key)
                name = dep_map[key]
                key = name.casefold()
            return name

        target_key = related[0].casefold()
        sources: Dict[str, str] = {}
        for current in (*related[1:], related[0]):
            source = _root_source(current)
            if source and source.casefold() != target_key:
                sources.setdefault(source.casefold(), source)
        return tuple(sources.values())

    @staticmethod
    def _parse_bounds_center(info: Dict[str, object], prefix: str) -> Optional[Tuple[float, float]]:
        """从 DO_INFO 边界字段解析中心点；缺失/非法/零跨度时返回 None。"""
        try:
            xmin, ymin = float(info[f"{prefix}xmin"]), float(info[f"{prefix}ymin"])
            xmax, ymax = float(info[f"{prefix}xmax"]), float(info[f"{prefix}ymax"])
        except (KeyError, TypeError, ValueError):
            return None
        if not all(math.isfinite(value) for value in (xmin, ymin, xmax, ymax)):
            return None
        if not (xmax > xmin or ymax > ymin):
            return None
        return 0.5 * (xmin + xmax), 0.5 * (ymin + ymax)

    def _resolve_scale_anchor(self, job: str, step: str, scale_layers: Tuple[str, ...]) -> Tuple[float, float]:
        """解析多层共享缩放锚点：PROF_LIMITS 中心 → 首个有效压平层 LIMITS 中心 → (0, 0)。"""
        try:
            info = self._client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
        except GenesisCommunicationError:
            raise
        except RuntimeError:
            info = {}
        center = self._parse_bounds_center(info, "gPROF_LIMITS")
        if center is not None:
            return center
        for layer in scale_layers:
            try:
                info = self._client.do_info(f"-t layer -e {job}/{step}/{layer} -d LIMITS", units="mm")
            except GenesisCommunicationError:
                raise
            except RuntimeError:
                continue
            center = self._parse_bounds_center(info, "gLIMITS")
            if center is not None:
                return center
        return 0.0, 0.0

    def _run_dedup_checklists(self, step: str, layer: str, errors: List[str]) -> None:
        com = self._client.checked_com
        for checklist, params in ((CHECKLIST_LINE, LINE_DEDUP_PARAMS), (CHECKLIST_HOLE, HOLE_DEDUP_PARAMS)):
            com("chklist_single", action=checklist, show="yes")
            completed = False
            disconnected = False
            try:
                com("chklist_cupd", chklist=checklist, nact="1", params=params, mode="regular")
                status, answer = self._client.com("chklist_run", chklist=checklist, nact="1", area="profile")
                if status != "0":
                    detail = (answer or "").strip()[:400]
                    raise RuntimeError(f"{step}/{layer} 检查表 {checklist} 返回非零状态码 {status}"
                                       + (f"：{detail}" if detail else ""))
                completed = True
            except (GenesisCommunicationError, BrokenPipeError):
                disconnected = True
                raise
            finally:
                if not disconnected:
                    try:
                        com("chklist_close", chklist=checklist, mode="hide")
                    except Exception as exc:
                        if completed:
                            raise
                        label = f"关闭检查表 {checklist}"
                        if isinstance(exc, (GenesisCommunicationError, BrokenPipeError)):
                            label += "通信失败"
                        errors.append(f"{label}：{exc}")

    def _preprocess_step(self, job: str, step: str, names: Tuple[str, ...], touched: List[str],
                         errors: List[str], suffix: str = "-") -> None:
        com = self._client.checked_com
        is_edit = is_step_role(step, ROLE_EDIT)
        is_pnl = is_step_role(step, ROLE_PNL)
        for name in names:
            temp = f"{name}{suffix}"
            self._work_layer(name)
            touched.append(temp)
            if is_edit:
                com("flatten_layer", target_layer=temp, source_layer=name)
                com("clear_layers")
                with self._client.isolated_layer_scope(
                    temp, work_layer=temp, clear_selection=True, restore_state=False, errors=errors,
                ):
                    self._run_dedup_checklists(step, temp, errors)
                    com("sel_design2rout", det_tol=25.4, rad_tol=2.54, con_tol=25.4)
                    touched.append(f"{temp}+++")
                    com("sel_cut_data", ignore_width="yes", filter_overlaps="no", use_order="yes",
                        start_positive="yes", polarity_of_touching="same", con_tol=1, det_tol=1,
                        rad_tol=0.1, delete_doubles="no", ignore_holes="none")
            else:
                com("sel_copy_other", dest="layer_name", target_layer=temp, invert="no", size=0)

        if is_pnl and not is_edit:
            existing = {layer.name for layer in self._client.list_layers(job)}
            for name in names:
                temp = f"{name}{suffix}"
                if temp not in existing:
                    continue
                com("clear_layers")
                with self._client.isolated_layer_scope(
                    temp, work_layer=temp, clear_selection=True, restore_state=False, errors=errors,
                ):
                    self._run_dedup_checklists(step, temp, errors)
                    com("sel_design2rout", det_tol=25.4, rad_tol=2.54, con_tol=25.4)

    def _flatten_and_scale(self, job: str, step: str, names: Tuple[str, ...],
                           touched: List[str], request: OutputDxfRequest, errors: List[str]) -> None:
        com = self._client.checked_com
        scale_layers = tuple(f"{name}-" for name in names)
        for name in names:
            source = f"{name}--" if request.outline_preprocess else name
            target = f"{name}-"
            touched.append(target)
            com("flatten_layer", source_layer=source, target_layer=target, selective="no")
        cx, cy = self._resolve_scale_anchor(job, step, scale_layers)
        com("clear_layers")
        com("filter_reset", filter_name="popup")
        with self._client.isolated_layer_scope(
            scale_layers, clear_selection=True, restore_state=False, errors=errors,
        ):
            com("sel_transform", mode="anchor", oper="scale", duplicate="no",
                x_anchor=_format_num(cx), y_anchor=_format_num(cy), angle=0,
                x_scale=_format_num(request.x_scale), y_scale=_format_num(request.y_scale),
                x_offset=0, y_offset=0)

    def _export(self, job: str, step: str, dir_path: str, request: OutputDxfRequest, needs_scale: bool) -> None:
        com = self._client.checked_com
        com("filter_reset", filter_name="popup")
        com("output_layer_reset")
        for option in request.layers:
            layer = f"{option.name}-" if (request.outline_preprocess or needs_scale) else option.name
            com(
                "output_layer_set", mirror="yes" if option.mirror else "no", step_scale="no", angle=0,
                x_scale="1", line_units="mm", y_scale="1", gscl_file="", layer=layer, comp=0,
                setupfile="", setupfiletmp="", polarity="positive",
            )
        com(
            "output", x_offset=0, contour_to_hatch="no", pad_outline="yes", break_sr="yes",
            override_online="yes", break_symbols="yes", surface_mode="contour", min_brush=25.4,
            dir_path=dir_path, y_offset=0, line_units="mm", x_anchor=0, step=step, break_arc="no",
            suffix=build_dxf_output_suffix(request.x_scale, request.y_scale), y_anchor=0,
            pads_2circles="yes", scale_mode="all", job=job, draft="yes", file_ver="autocad2002",
            format="DXF", output_files=request.output_files, prefix=request.prefix, units="mm",
        )

    def run(self, request: OutputDxfRequest) -> OutputDxfResult:
        job, step, directory = request.job.strip(), request.step.strip(), request.output_dir.strip()
        names = tuple(option.name for option in request.layers)
        if not job or not step or not directory or not names or any(not name.strip() for name in names):
            return OutputDxfResult(False, message="请提供工单、Step、输出目录和要导出的图层。")
        if request.output_files not in ("multiple", "single"):
            return OutputDxfResult(False, message="DXF 输出模式必须为 multiple 或 single。")
        if not all(math.isfinite(value) and value > 0 for value in (request.x_scale, request.y_scale)):
            return OutputDxfResult(False, message="DXF 缩放比例必须为有限正数。")
        needs_scale = is_scale_active(request.x_scale, request.y_scale)
        temps = self._temp_layers(names, request.outline_preprocess, needs_scale)
        if {name.casefold() for name in names} & {temp.casefold() for temp in temps}:
            return OutputDxfResult(False, message="所选图层与临时处理层名冲突。")

        target = Path(directory)
        output_dir = target.as_posix().rstrip("/") + "/"
        client = self._client
        errors: List[str] = []
        touched: List[str] = []
        communication_failed = False
        failure = ""
        sorted_paths: Tuple[str, ...] = ()
        try:
            with run_staged_export(target, ".dxf", auto_sort=request.auto_sort) as (export_dir, staged, changed_files):
                dir_path = export_dir.as_posix().rstrip("/")
                if step not in client.list_steps(job):
                    return OutputDxfResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
                available = {layer.name for layer in client.list_layers(job)}
                missing = [name for name in names if name not in available]
                if missing:
                    return OutputDxfResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")

                dep_chain = client.resolve_dependent_steps(job, step)
                dep_map = {dep.casefold(): source for dep, source in dep_chain}
                dep_order = tuple(dep for dep, _ in dep_chain)
                target_is_dependent = step.casefold() in dep_map
                if target_is_dependent and needs_scale:
                    return OutputDxfResult(
                        False, output_dir,
                        message=f"目标 Step {step} 为只读旋转/翻转从属步骤，不支持直接涨缩导出，请切换到源 Step 或拼板 Step 后再导出。",
                    )
                if request.outline_preprocess:
                    related = client.list_related_steps(job, step)
                    preprocess_sub_steps = self._preprocess_sub_steps(related, dep_map)
                else:
                    preprocess_sub_steps = ()
                    client.sync_dependent_steps(job, step, dependent_steps=dep_order)

                pre_suffix = "--" if needs_scale else "-"
                client.open_step(job, step)
                target_active = True
                with client.preserve_editor_state(errors):
                    had_stale_temps = bool(available.intersection(temps))
                    baseline_layers = None
                    try:
                        stale = client.delete_layers_quietly(temps, known_existing=available)
                        if stale:
                            raise RuntimeError("临时层预清理失败：" + "、".join(stale))
                        if request.outline_preprocess:
                            baseline_layers = {name.casefold() for name in available.difference(temps)}

                        for current in preprocess_sub_steps:
                            target_active = False
                            client.open_step(job, current)
                            try:
                                with client.metric_units(errors):
                                    self._preprocess_step(job, current, names, touched, errors, pre_suffix)
                            finally:
                                self._cleanup(errors, f"关闭辅助 Step {current}", client.checked_com, "editor_page_close")
                            if errors:
                                raise RuntimeError(f"辅助 Step {current} 收尾失败。")
                        if request.outline_preprocess and dep_order:
                            target_active = False
                            client.sync_dependent_steps(job, step, dependent_steps=dep_order)
                        if not target_active:
                            client.open_step(job, step)
                            target_active = True

                        with client.metric_units(errors):
                            if request.outline_preprocess and not target_is_dependent:
                                self._preprocess_step(job, step, names, touched, errors, pre_suffix)
                            if needs_scale:
                                self._flatten_and_scale(job, step, names, touched, request, errors)
                            self._export(job, step, dir_path, request, needs_scale)
                        files = changed_files()
                    except (GenesisCommunicationError, BrokenPipeError):
                        communication_failed = True
                        raise
                    finally:
                        if not target_active:
                            target_active = self._cleanup(errors, f"重新打开 Step {step}", client.open_step, job, step)
                        if target_active:
                            self._cleanup(errors, "清除显示图层", client.checked_com, "clear_layers")
                            self._cleanup(errors, "清除影响层", client.checked_com, "affected_layer", affected="no", mode="all")
                            pending = tuple(dict.fromkeys(touched))
                            include_new_layers = False
                            if baseline_layers is not None:
                                pending = tuple(name for name in pending if name.casefold() not in baseline_layers)
                                include_new_layers = not communication_failed and not any(
                                    "通信失败：" in error for error in errors
                                )
                            if pending or include_new_layers:
                                try:
                                    existing = {layer.name for layer in client.list_layers(job)}
                                    if include_new_layers:
                                        pending += tuple(name for name in sorted(existing.difference(pending))
                                                         if name.casefold() not in baseline_layers)
                                    errors.extend(client.delete_layers_quietly(pending, known_existing=existing))
                                except (OSError, RuntimeError) as exc:
                                    errors.append(f"查询临时层：{exc}")
                        if (dep_order and (touched or had_stale_temps) and not communication_failed
                                and not any("通信失败：" in error for error in errors)):
                            self._cleanup(errors, "同步从属 Step", client.sync_dependent_steps, job, step,
                                          dependent_steps=dep_order)
                if staged and not errors:
                    if not files:
                        raise RuntimeError("未找到本次导出的 DXF 文件。")
                    result = sort_exported_files(tuple(export_dir / name for name in files), job=job,
                                                 selected_dir=target, kind="dxf", auto_sort=request.auto_sort)
                    output_dir, sorted_paths = result.base_dir, result.target_paths
                    files = tuple(Path(path).name for path in sorted_paths)
        except (OSError, RuntimeError) as exc:
            logger.exception("DXF 导出失败，工单 %s，Step %s", job, step)
            failure = f"DXF 导出失败：{exc}"

        if errors:
            cleanup_message = "收尾失败：" + "、".join(errors)
            failure = f"{failure}\n{cleanup_message}" if failure else cleanup_message
        if failure:
            return OutputDxfResult(False, output_dir, message=failure)
        return OutputDxfResult(True, output_dir, files, "DXF 导出完成", sorted_paths)
