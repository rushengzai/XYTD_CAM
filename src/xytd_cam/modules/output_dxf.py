"""通过 Genesis 指令导出 AutoCAD 2002 DXF。"""

from __future__ import annotations

import logging
import math
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.export_sorter import (
    default_job_export_dir, restore_scale_separators, run_staged_export, sort_exported_files, validate_export_names,
)
from xytd_cam.core.genesis_client import ExportService, GenesisCommunicationError
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, is_step_role
from xytd_cam.ui.contracts import OutputDxfContext, OutputDxfRequest, OutputDxfResult

logger = logging.getLogger(__name__)

SCALE_EPSILON = 1e-9
CHECKLIST_LINE = "valor_dfm_nflr"
CHECKLIST_HOLE = "valor_dfm_nfpr"
LINE_DEDUP_PARAMS = (
    "((pp_layer=.affected)(pp_min_line=0)(pp_max_line=508)(pp_margin=0)"
    "(pp_remove_item=Line\\;Arc)(pp_delete=Duplicated)(pp_work=Features)(pp_remove_mark=Remove))"
)
HOLE_DEDUP_PARAMS = (
    "((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)"
    "(pp_drill=NPTH)(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
)
_OUTLINE_EXCLUDED_TYPES = frozenset({"rout", "drill", "silk_screen"})
_OUTLINE_EXCLUDED_NAME = re.compile(r"^(?:gko|outline|rout|mk|drl|f01|gto|gbo)(?:$|\d|[-_])")
_OUTLINE_CONVERT_TYPES = frozenset({"solder_mask", "solder_paste", "signal", "mixed", "power_ground"})
_OUTLINE_CONVERT_NAMES = frozenset({
    "ct", "cb",
    "ym-1", "ym-2", "ym1", "ym2", "ym_1", "ym_2",
    "gts", "gbs", "tsm", "bsm", "sm-t", "sm-b", "sm_t", "sm_b",
    "mask-t", "mask-b", "mask_t", "mask_b", "solder_mask_top", "solder_mask_bottom",
    "ly1", "ly2", "ly-1", "ly-2", "ly_1", "ly_2",
    "gtp", "gbp", "tp", "bp", "spt", "spb", "sp-t", "sp-b", "sp_t", "sp_b",
    "paste-t", "paste-b", "paste_t", "paste_b", "gw-gtp", "gw-gbp",
})


def should_convert_outline(layer_name: str, layer_type: str = "") -> bool:
    """判定该层是否属于需转轮廓熔合的面/开窗层；外形、钻孔、字符、Mark 与补强纯线层仅做严格去重。"""
    low_name = layer_name.strip().lower()
    low_type = layer_type.strip().lower()
    if low_type in _OUTLINE_EXCLUDED_TYPES or _OUTLINE_EXCLUDED_NAME.match(low_name):
        return False
    return low_name in _OUTLINE_CONVERT_NAMES or low_type in _OUTLINE_CONVERT_TYPES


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
    return f" X{x_ppm:+.1f}Y{y_ppm:+.1f}"


def build_dxf_output_suffix(x_scale: float, y_scale: float) -> str:
    """生成传给 COM output 的文件后缀；1:1 为 “.dxf”。"""
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}.dxf"


def _restore_merged_scale_separator(directory: Path, name: str, suffix: str) -> str:
    """合并文件由 Genesis 命名，只在末尾匹配本次涨缩标记时补空格。"""
    if not suffix.startswith(" X"):
        return name
    compact = suffix[1:]
    stem, tail = name[:-len(compact)], name[-len(compact):]
    if not stem or stem.endswith(" ") or tail.casefold() != compact.casefold():
        return name
    restored = stem + " " + tail
    restore_scale_separators(directory, {name: restored})
    return restored


class _TemporaryLayers:
    """只登记指定命令前后新增的已知临时层。矩阵是 Job 级，不可按 Step 预删。"""

    def __init__(self, client, job):
        self.client = client
        self.job = job
        self.owned = {}

    def _matrix(self):
        return {layer.name.casefold(): layer for layer in self.client.list_layers(self.job)}

    def check(self, *names):
        matrix = self._matrix()
        for name in names:
            if matrix.get(name.casefold()) != self.owned.get(name):
                raise RuntimeError(f"DXF 临时层 {name} 已变化或与现有层冲突，保留现场。")
        return matrix

    @contextmanager
    def creating(self, *names, checklist=False):
        before = self.check(*names)
        if checklist and "+++" not in before:
            names += ("+++",)
        try:
            yield
        except (GenesisCommunicationError, BrokenPipeError):
            raise
        except Exception:
            self._remember(before, names)
            raise
        else:
            self._remember(before, names)

    def _remember(self, before, names):
        current = self._matrix()
        for name in names:
            key = name.casefold()
            if key not in before and key in current and current[key].name == name:
                self.owned[name] = current[key]

    def require_step_layers(self, step, names):
        self.check(*names)
        for name in names:
            if name not in self.owned or not self.client.exists("layer", f"{self.job}/{step}/{name}"):
                raise RuntimeError(f"未确认 DXF 临时输出层 {step}/{name}，已停止导出。")

    def cleanup(self, errors):
        current = self._matrix()
        pending = []
        for name, original in self.owned.items():
            if current.get(name.casefold()) == original:
                pending.append(name)
            elif name.casefold() in current:
                errors.append(f"临时层 {name} 属性已变化，未删除")
        errors.extend(self.client.delete_layers_quietly(pending))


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

    def _run_dedup_checklists(self, step: str, layer: str, errors: List[str], temps: _TemporaryLayers) -> None:
        com = self._client.checked_com
        for checklist, params in ((CHECKLIST_LINE, LINE_DEDUP_PARAMS), (CHECKLIST_HOLE, HOLE_DEDUP_PARAMS)):
            com("chklist_single", action=checklist, show="yes")
            completed = False
            disconnected = False
            try:
                com("chklist_cupd", chklist=checklist, nact="1", params=params, mode="regular")
                with temps.creating(f"{layer}+++", checklist=True):
                    status, answer = self._client.com("chklist_run", chklist=checklist, nact="1", area="global")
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

    def _preprocess_step(self, job: str, step: str, names: Tuple[str, ...], temps: _TemporaryLayers,
                         errors: List[str], suffix: str = "-",
                         layer_types: Optional[Dict[str, str]] = None) -> None:
        com = self._client.checked_com
        is_edit = is_step_role(step, ROLE_EDIT)
        is_pnl = is_step_role(step, ROLE_PNL)
        types = layer_types or {}
        for name in names:
            temp = f"{name}{suffix}"
            self._work_layer(name)
            if is_edit:
                with temps.creating(temp):
                    com("flatten_layer", target_layer=temp, source_layer=name)
                temps.require_step_layers(step, (temp,))
                com("clear_layers")
                with self._client.isolated_layer_scope(
                    temp, work_layer=temp, clear_selection=True, restore_state=False, errors=errors,
                ):
                    self._run_dedup_checklists(step, temp, errors, temps)
                    if should_convert_outline(name, types.get(name.casefold(), "")):
                        com("sel_design2rout", det_tol=25.4, rad_tol=2.54, con_tol=25.4)
                        with temps.creating(f"{temp}+++"):
                            com("sel_cut_data", ignore_width="yes", filter_overlaps="no", use_order="yes",
                                start_positive="yes", polarity_of_touching="same", con_tol=25.4, det_tol=25.4,
                                rad_tol=2.54, delete_doubles="no", ignore_holes="none")
            else:
                with temps.creating(temp):
                    com("sel_copy_other", dest="layer_name", target_layer=temp, invert="no", size=0)

        if not is_edit:
            temps.require_step_layers(step, tuple(f"{name}{suffix}" for name in names))
        if is_pnl and not is_edit:
            for name in names:
                temp = f"{name}{suffix}"
                com("clear_layers")
                with self._client.isolated_layer_scope(
                    temp, work_layer=temp, clear_selection=True, restore_state=False, errors=errors,
                ):
                    self._run_dedup_checklists(step, temp, errors, temps)

    def _flatten_and_scale(self, job: str, step: str, names: Tuple[str, ...],
                           temps: _TemporaryLayers, request: OutputDxfRequest, errors: List[str]) -> None:
        com = self._client.checked_com
        scale_layers = tuple(f"{name}-" for name in names)
        if request.outline_preprocess:
            temps.require_step_layers(step, tuple(f"{name}--" for name in names))
        for name in names:
            source = f"{name}--" if request.outline_preprocess else name
            target = f"{name}-"
            with temps.creating(target):
                com("flatten_layer", source_layer=source, target_layer=target, selective="no")
        temps.require_step_layers(step, scale_layers)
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
        planned = self._temp_layers(names, request.outline_preprocess, needs_scale)
        temp_keys = {temp.casefold() for temp in planned}
        if len(temp_keys) != len(planned) or {name.casefold() for name in names} & temp_keys:
            return OutputDxfResult(False, message="所选图层与临时处理层名冲突。")

        target = Path(directory)
        output_dir = target.as_posix().rstrip("/") + "/"
        client = self._client
        errors: List[str] = []
        temps = _TemporaryLayers(client, job)
        communication_failed = False
        failure = ""
        sorted_paths: Tuple[str, ...] = ()
        try:
            output_layers = tuple(name + "-" if planned else name for name in names)
            suffix = build_dxf_output_suffix(request.x_scale, request.y_scale)
            stems = tuple(request.prefix + layer for layer in output_layers)
            expected = tuple(stem + suffix for stem in stems)
            validate_export_names(expected)
            with run_staged_export(target, ".dxf", auto_sort=request.auto_sort, isolate=True) as (
                export_dir, staged, verified_files,
            ):
                dir_path = export_dir.as_posix().rstrip("/")
                if step not in client.list_steps(job):
                    return OutputDxfResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
                matrix_layers = client.list_layers(job)
                available = {layer.name for layer in matrix_layers}
                layer_types = {layer.name.casefold(): layer.layer_type for layer in matrix_layers}
                missing = [name for name in names if name not in available]
                if missing:
                    return OutputDxfResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")
                conflicts = sorted(name for name in available if name.casefold() in temp_keys)
                if conflicts:
                    return OutputDxfResult(False, output_dir, message="DXF 临时层与已有层冲突，未处理：" + "、".join(conflicts))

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
                    try:
                        for current in preprocess_sub_steps:
                            target_active = False
                            client.open_step(job, current)
                            try:
                                with client.metric_units(errors):
                                    self._preprocess_step(
                                        job, current, names, temps, errors, pre_suffix, layer_types,
                                    )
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
                                self._preprocess_step(job, step, names, temps, errors, pre_suffix, layer_types)
                            if needs_scale:
                                self._flatten_and_scale(job, step, names, temps, request, errors)
                            if planned:
                                temps.require_step_layers(step, output_layers)
                            self._export(job, step, dir_path, request, needs_scale)
                        if request.output_files == "multiple":
                            if suffix.startswith(" X"):
                                compact_names = {stem + suffix[1:]: stem + suffix for stem in stems}
                                restore_scale_separators(export_dir, compact_names)
                            files = verified_files(expected)
                        else:
                            name, = verified_files()
                            files = (_restore_merged_scale_separator(export_dir, name, suffix),)
                    except (GenesisCommunicationError, BrokenPipeError):
                        communication_failed = True
                        raise
                    finally:
                        if not target_active:
                            target_active = self._cleanup(errors, f"重新打开 Step {step}", client.open_step, job, step)
                        if target_active:
                            self._cleanup(errors, "清除显示图层", client.checked_com, "clear_layers")
                            self._cleanup(errors, "清除影响层", client.checked_com, "affected_layer", affected="no", mode="all")
                            if temps.owned:
                                try:
                                    temps.cleanup(errors)
                                except (OSError, RuntimeError) as exc:
                                    errors.append(f"查询临时层：{exc}")
                        if (dep_order and temps.owned and not communication_failed
                                and not any("通信失败：" in error for error in errors)):
                            self._cleanup(errors, "同步从属 Step", client.sync_dependent_steps, job, step,
                                          dependent_steps=dep_order)
                if not errors:
                    result = sort_exported_files(tuple(export_dir / name for name in files), job=job,
                                                 selected_dir=target, kind="dxf", auto_sort=request.auto_sort)
                    if staged:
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
