"""通过 Genesis 指令输出 Gerber 274X 菲林。"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_dxf import build_dxf_scale_suffix, is_scale_active
from xytd_cam.ui.contracts import (
    GerberLayerOption, OutputGerberContext, OutputGerberRequest, OutputGerberResult, OutputGerberServiceProtocol,
)

logger = logging.getLogger(__name__)

__all__ = ["OutputGerberService", "build_gerber_output_suffix", "default_job_gerber_dir", "is_scale_active"]


def default_job_gerber_dir(job: str, export_root: Optional[str] = None) -> str:
    root = Path(export_root or os.getenv("XYTD_JOB_EXPORT_ROOT") or "D:/job").as_posix().rstrip("/")
    upper_job = job.strip().upper()
    return f"{root}/{upper_job}/{upper_job}/"


def build_gerber_output_suffix(x_scale: float, y_scale: float, base_suffix: str = ".gbr") -> str:
    """按万分比涨缩规则拼接最终 Gerber 文件后缀；1:1 返回归一化基础后缀。"""
    base = base_suffix.strip() or ".gbr"
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}{base}"


def _snapshot(directory: Path, suffix: str) -> Dict[str, Tuple[int, int]]:
    files = {}
    suffix = suffix.casefold()
    for path in directory.iterdir():
        if path.name.casefold().endswith(suffix) and path.is_file():
            stat = path.stat()
            files[path.name] = (stat.st_mtime_ns, stat.st_size)
    return files


class OutputGerberService(OutputGerberServiceProtocol):
    def __init__(
        self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
        export_root: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._export_root = export_root

    def load_context(self) -> OutputGerberContext:
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的 GBR 工单和 Step。")
        steps, layers = client.list_steps(job), client.list_layers(job)
        prefix = f"{job.upper()}-" if step.lower() == "pnl" else ""
        return OutputGerberContext(job, step, steps, layers, default_job_gerber_dir(job, self._export_root), prefix)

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
        dir_path = target.as_posix().rstrip("/")
        output_dir = f"{dir_path}/"
        base_suffix = request.suffix.strip() or ".gbr"
        try:
            target.mkdir(parents=True, exist_ok=True)
            snapshot = _snapshot(target, base_suffix)
            if step not in self._client.list_steps(job):
                return OutputGerberResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
            available = {layer.name for layer in self._client.list_layers(job)}
            missing = [option.name for option in request.layers if option.name not in available]
            if missing:
                return OutputGerberResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")

            self._client.open_step(job, step)
            with self._client.metric_units():
                self._export(job, step, dir_path, base_suffix, request)
            files = tuple(sorted(name for name, state in _snapshot(target, base_suffix).items()
                                 if snapshot.get(name) != state))
        except (OSError, RuntimeError) as exc:
            logger.exception("GBR 导出失败，工单 %s，Step %s", job, step)
            return OutputGerberResult(False, output_dir, message=f"GBR 导出失败：{exc}")
        return OutputGerberResult(True, output_dir, files, "GBR 导出完成")
