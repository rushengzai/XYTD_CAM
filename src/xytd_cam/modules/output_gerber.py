"""通过 Genesis 指令输出 Gerber 274X 菲林。"""

from __future__ import annotations

import logging
import math
import re
import tempfile
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.export_sorter import (
    default_job_export_dir, run_staged_export, sort_exported_files, validate_export_names,
)
from xytd_cam.core.genesis_client import ExportService
from xytd_cam.core.step_naming import ROLE_PNL, is_step_role
from xytd_cam.modules.output_dxf import build_dxf_scale_suffix, is_scale_active
from xytd_cam.ui.contracts import (
    GerberLayerOption, NetlistCompareReport, NetlistMismatchGroup, OutputGerberContext, OutputGerberRequest,
    OutputGerberResult,
)

logger = logging.getLogger(__name__)

__all__ = [
    "OutputGerberService", "build_gerber_output_suffix", "default_job_gerber_dir", "is_scale_active",
    "parse_netlist_compare_report", "format_netlist_mismatch_lines",
]


def default_job_gerber_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "", export_root)


def build_gerber_output_suffix(x_scale: float, y_scale: float, base_suffix: str = ".gbr") -> str:
    """按万分比涨缩规则拼接最终 Gerber 文件后缀；1:1 返回归一化基础后缀。"""
    base = base_suffix.strip() or ".gbr"
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}{base}"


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


def _restore_scale_separators(directory: Path, compact_names: Dict[str, str]) -> None:
    if not compact_names:
        return
    actual = {path.name.casefold(): path for path in directory.iterdir()}
    for compact, expected in compact_names.items():
        source = actual.get(compact.casefold())
        if source is None:
            continue
        if expected.casefold() in actual:
            raise OSError(f"同一图层同时生成了带空格和不带空格的涨缩文件：{expected}、{source.name}")
        source.rename(directory / expected)


def parse_netlist_compare_report(text: str, ref_step: str, target_step: str) -> NetlistCompareReport:
    """读取短路、开路区块的权威计数和网络映射。"""
    totals: Dict[str, int] = {}
    groups: Dict[Tuple[str, str], Dict[str, None]] = {}
    section = ""
    previous_ref = previous_target = ""
    for line in text.splitlines():
        line = line.strip()
        heading = re.fullmatch(r"Mismatch\s+Type\s*:\s*(.*)", line, re.IGNORECASE)
        if heading:
            section = heading[1].casefold()
            previous_ref = previous_target = ""
            continue
        if section not in ("shorted", "broken"):
            continue
        total = re.fullmatch(r"Total\s*:\s*(.*)", line, re.IGNORECASE)
        if total:
            if section in totals or not re.fullmatch(r"[0-9]+", total[1]):
                raise ValueError(f"网络检测报告区块 {section} 的 Total 无效或重复。")
            totals[section] = int(total[1])
            continue
        if section in totals:
            continue
        row = re.fullmatch(r"(\S+)\s+-\s+(\S+)", line)
        if row:
            ref_net, target_net = row.groups()
            previous_ref = previous_ref if ref_net == '"' else ref_net
            previous_target = previous_target if target_net == '"' else target_net
            if previous_ref and previous_target:
                if section == "shorted":
                    groups.setdefault(("short", previous_target), {})[previous_ref] = None
                else:
                    groups.setdefault(("broken", previous_ref), {})[previous_target] = None

    for heading in ("Shorted", "Broken"):
        if heading.casefold() not in totals:
            raise ValueError(f"网络检测报告缺少 {heading} 区块的 Total。")
    mismatches = tuple(
        NetlistMismatchGroup(kind, tuple(nets), (anchor,)) if kind == "short"
        else NetlistMismatchGroup(kind, (anchor,), tuple(nets))
        for (kind, anchor), nets in groups.items()
    )
    return NetlistCompareReport(ref_step, target_step, totals["shorted"], totals["broken"], mismatches, text)


def format_netlist_mismatch_lines(report: NetlistCompareReport) -> Tuple[str, ...]:
    def format_nets(nets: Tuple[str, ...]) -> str:
        return nets[0] if len(nets) == 1 else f"[{', '.join(nets)}]"

    lines = []
    counts = {"short": 0, "broken": 0}
    labels = {"short": "短路", "broken": "开路"}
    for mismatch in report.mismatches:
        kind = mismatch.kind
        counts[kind] += 1
        lines.append(
            f"{labels[kind]} #{counts[kind]}：{report.ref_step} {format_nets(mismatch.ref_nets)} → "
            f"{report.target_step} {format_nets(mismatch.target_nets)}"
        )
    return tuple(lines)


class OutputGerberService(ExportService):
    _format = "GBR"

    def load_context(self) -> OutputGerberContext:
        data = self._export_context(default_job_gerber_dir)
        return OutputGerberContext(*data, f"{data[0].upper()}-" if is_step_role(data[1], ROLE_PNL) else "")

    def _compare_netlists(self, job: str, ref_step: str, target_step: str, *, show_page: bool) -> None:
        client = self._client
        netlists = dict(job1=job, step1=ref_step, type1="cur", job2=job, step2=target_step, type2="cur")
        if show_page:
            client.checked_com("netlist_page_open", set="check", **netlists)
        client.checked_com("netlist_recalc", job=job, step=ref_step, type="cur", display="top", layer_list="")
        client.checked_com("netlist_recalc", job=job, step=target_step, type="cur", display="bottom", layer_list="")
        client.checked_com(
            "netlist_compare", **netlists, display="yes" if show_page else "no",
            filter_ignore_net_names="no", filter_cad_problem="no", filter_nfp="no", filter_attr_diff="no",
            filter_extra_on_pad="no", filter_backdrill="no",
        )

    def _check_netlist(self, job: str, ref_step: str, target_step: str) -> NetlistCompareReport:
        try:
            with tempfile.TemporaryDirectory(prefix="xytd_net_") as directory:
                path = Path(directory) / "compare_report.txt"
                report_posix = path.as_posix()
                if not report_posix.isascii() or "," in report_posix:
                    raise RuntimeError("网络检测报告的临时路径必须使用不含逗号的英文路径。")
                self._compare_netlists(job, ref_step, target_step, show_page=False)
                self._client.checked_com("netlist_save_compare_results", output="file", out_file=report_posix)
                data = path.read_bytes()
        except OSError as exc:
            raise RuntimeError(f"无法读取网络检测报告：{exc}") from exc

        for encoding in ("utf-8-sig", "gbk"):
            try:
                text = data.decode(encoding)
            except UnicodeDecodeError:
                continue
            break
        else:
            text = data.decode("latin-1")
        try:
            report = parse_netlist_compare_report(text, ref_step, target_step)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        if report.has_defects:
            try:
                self._compare_netlists(job, ref_step, target_step, show_page=True)
            except RuntimeError as exc:
                logger.warning("无法显示 Genesis 网络比对高亮，工单 %s，%s 与 %s：%s", job, ref_step, target_step, exc)
            else:
                report = replace(report, genesis_page_opened=True)
        return report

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
                _restore_scale_separators(export_dir, compact_names)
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
