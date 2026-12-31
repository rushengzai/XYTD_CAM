"""通过 Genesis 指令输出 Gerber 274X 菲林。"""

from __future__ import annotations

import logging
import math
from contextlib import ExitStack
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.export_sorter import (
    default_job_export_dir, restore_scale_separators, run_staged_export, sort_exported_files, validate_export_names,
)
from xytd_cam.core.genesis_client import ExportService
from xytd_cam.core.step_naming import ROLE_PNL, is_step_role
from xytd_cam.modules.export_format import (
    build_gerber_output_suffix, format_netlist_mismatch_lines, is_scale_active,
)
from xytd_cam.modules.netlist_compare import check_netlist, compare_netlists, parse_netlist_compare_report
from xytd_cam.contracts import (
    GerberLayerOption, NetlistCompareReport, OutputGerberContext, OutputGerberRequest, OutputGerberResult,
)

logger = logging.getLogger(__name__)

__all__ = [
    "OutputGerberService", "build_gerber_output_suffix", "default_job_gerber_dir", "is_scale_active",
    "parse_netlist_compare_report", "format_netlist_mismatch_lines",
]


def default_job_gerber_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "", export_root)


def _gerber_output_names(request: OutputGerberRequest, base_suffix: str) -> Tuple[List[str], Dict[str, str]]:
    expected = []
    compact_names = {}
    for option in request.layers:
        stem = request.prefix + option.name
        suffix = build_gerber_output_suffix(option.x_scale, option.y_scale, base_suffix)
        expected.append(stem + suffix)
        # Genesis 可能去掉 COM suffix 的首个空格。只兼容本层实际生成的涨缩标记。
        if suffix.startswith(" X"):
            compact_names[stem + suffix[1:]] = stem + suffix
    # 无空格写法也不能与同批另一层的正式文件名冲突。
    validate_export_names([*expected, *compact_names])
    return expected, compact_names


class OutputGerberService(ExportService):
    _format = "GBR"

    def load_context(self) -> OutputGerberContext:
        data = self._export_context(default_job_gerber_dir)
        return OutputGerberContext(*data, f"{data[0].upper()}-" if is_step_role(data[1], ROLE_PNL) else "")

    def _compare_netlists(self, job: str, ref_step: str, target_step: str, *, show_page: bool) -> None:
        compare_netlists(self._client, job, ref_step, target_step, show_page=show_page, sync_ref=False)

    def _check_netlist(self, job: str, ref_step: str, target_step: str) -> NetlistCompareReport:
        return check_netlist(self._client, job, ref_step, target_step, sync_ref=False, log=logger)

    def _export(self, job: str, step: str, dir_path: str, base_suffix: str, request: OutputGerberRequest) -> None:
        groups: Dict[str, List[GerberLayerOption]] = {}
        for option in request.layers:
            groups.setdefault(build_gerber_output_suffix(option.x_scale, option.y_scale, base_suffix), []).append(option)
        for suffix, group_layers in groups.items():
            self._client.checked_com("output_layer_reset")
            for option in group_layers:
                self._client.checked_com(
                    "output_layer_set", mirror="yes" if option.mirror else "no", step_scale="no", angle=option.angle,
                    x_scale=f"{option.x_scale:.4f}", line_units="mm", y_scale=f"{option.y_scale:.4f}", gscl_file="",
                    layer=option.name, comp=0, setupfile="", setupfiletmp="", polarity=option.polarity,
                )
            self._client.checked_com(
                "output", x_offset=0, coordinates="absolute", break_sr="yes", override_online="yes",
                break_symbols="yes", surface_mode="contour", min_brush=25.4, dir_path=dir_path, film_size_along_scan=0,
                y_offset=0, line_units="mm", x_anchor=0, zeroes="leading", step=step, break_arc="no",
                suffix=suffix, nf1=3, y_anchor=0, film_size_cross_scan=0, scale_mode="all", ds_model="RG6500",
                job=job, format="Gerber274x", nf2=5, wheel="", prefix=request.prefix, units="mm",
            )

    def run(self, request: OutputGerberRequest) -> OutputGerberResult:
        job, step, directory = request.job.strip(), request.step.strip(), request.output_dir.strip()
        if not job or not step or not directory or not request.layers or any(not opt.name.strip() for opt in request.layers):
            return OutputGerberResult(False, message="请提供工单、Step、输出目录和要导出的图层。")
        for option in request.layers:
            if option.polarity not in ("positive", "negative"):
                return OutputGerberResult(False, message=f"图层 {option.name} 的正负片设置无效。")
            if not all(math.isfinite(value) and value > 0 for value in (option.x_scale, option.y_scale)):
                return OutputGerberResult(False, message=f"图层 {option.name} 的涨缩系数必须为有限正数。")

        target = Path(directory)
        output_dir = target.as_posix().rstrip("/") + "/"
        base_suffix = request.suffix.strip() or ".gbr"
        if request.netlist_check:
            ref_step, cur_step = request.netlist_ref_step.strip(), request.netlist_cur_step.strip()
            if not ref_step or not cur_step:
                return OutputGerberResult(False, output_dir, message="网络检测需要指定参考和目标 Step。")
            if ref_step == cur_step:
                return OutputGerberResult(False, output_dir, message="网络检测的参考和目标 Step 不能相同。")

        report = None
        sorted_paths: Tuple[str, ...] = ()
        try:
            expected, compact_names = _gerber_output_names(request, base_suffix)
            with ExitStack() as stack:
                if not request.netlist_check:
                    export_dir, staged, verified_files = stack.enter_context(
                        run_staged_export(target, base_suffix, auto_sort=request.auto_sort, isolate=True),
                    )
                steps = self._client.list_steps(job)
                if request.netlist_check:
                    if ref_step not in steps:
                        return OutputGerberResult(False, output_dir, message=f"工单 {job} 中不存在参考 Step {ref_step}。")
                    if cur_step not in steps:
                        return OutputGerberResult(False, output_dir, message=f"工单 {job} 中不存在目标 Step {cur_step}。")
                if step not in steps:
                    return OutputGerberResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
                available = {layer.name for layer in self._client.list_layers(job)}
                missing = [option.name for option in request.layers if option.name not in available]
                if missing:
                    return OutputGerberResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")

                if request.netlist_check:
                    report = self._check_netlist(job, ref_step, cur_step)
                    if report.has_defects:
                        page = "已在 Genesis 打开比对页" if report.genesis_page_opened else "未能显示 Genesis 比对高亮"
                        message = f"网络检测阻断 GBR 导出：短路 {report.short_count} 处，开路 {report.broken_count} 处。{page}。"
                        return OutputGerberResult(False, output_dir, message=message, netlist_report=report)
                    export_dir, staged, verified_files = stack.enter_context(
                        run_staged_export(target, base_suffix, auto_sort=request.auto_sort, isolate=True),
                    )

                self._client.sync_dependent_steps(job, step)
                self._client.open_step(job, step)
                with self._client.metric_units():
                    self._export(job, step, export_dir.as_posix().rstrip("/"), base_suffix, request)
                restore_scale_separators(export_dir, compact_names)
                files = verified_files(expected)
                result = sort_exported_files(tuple(export_dir / name for name in files), job=job,
                                             selected_dir=target, kind="gbr", auto_sort=request.auto_sort)
                if staged:
                    output_dir, sorted_paths = result.base_dir, result.target_paths
                    files = tuple(dict.fromkeys(Path(path).name for path in sorted_paths))
        except (OSError, RuntimeError) as exc:
            logger.exception("GBR 导出失败，工单 %s，Step %s", job, step)
            return OutputGerberResult(False, output_dir, message=f"GBR 导出失败：{exc}", netlist_report=report)
        message = "GBR 导出完成（网络检测通过）" if report is not None else "GBR 导出完成"
        return OutputGerberResult(True, output_dir, files, message, netlist_report=report,
                                  sorted_paths=sorted_paths)
