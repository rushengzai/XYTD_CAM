"""通过 Genesis 指令输出 Excellon 钻带。"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import OutputDrlContext, OutputDrlRequest, OutputDrlResult, OutputDrlServiceProtocol

logger = logging.getLogger(__name__)
_DEFAULT_MACHINE = "lt_excellon"


def default_job_drill_dir(job: str, export_root: Optional[str] = None) -> str:
    root = Path(export_root or os.getenv("XYTD_JOB_EXPORT_ROOT") or "D:/job").as_posix().rstrip("/")
    upper_job = job.strip().upper()
    return f"{root}/{upper_job}/{upper_job}_DRILL/"


def build_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    x_ppm = round((x_scale - 1.0) * 10000.0, 1)
    y_ppm = round((y_scale - 1.0) * 10000.0, 1)
    prefix = f"{job.strip().upper()} {layer.strip().upper()}_"
    if abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6:
        return f"{prefix}.DRL"
    return f"{prefix}X{x_ppm:+.1f}Y{y_ppm:+.1f}.DRL"


def _snapshot(directory: Path) -> Dict[str, Tuple[int, int]]:
    files = {}
    for path in directory.iterdir():
        if path.suffix.casefold() == ".drl" and path.is_file():
            stat = path.stat()
            files[path.name] = (stat.st_mtime_ns, stat.st_size)
    return files


class OutputDrlService(OutputDrlServiceProtocol):
    def __init__(
        self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
        export_root: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._export_root = export_root

    def load_context(self) -> OutputDrlContext:
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的 钻带 工单和 Step。")
        steps, layers = client.list_steps(job), client.list_layers(job)
        return OutputDrlContext(job, step, steps, layers, default_job_drill_dir(job, self._export_root), _DEFAULT_MACHINE)

    @staticmethod
    def _cleanup(errors: List[str], label: str, action: Callable[..., object], *args, **kwargs) -> bool:
        try:
            action(*args, **kwargs)
            return True
        except Exception as exc:
            logger.exception("钻带收尾失败：%s", label)
            errors.append(f"{label}：{exc}")
            return False

    def _work_layer(self, name: str) -> None:
        self._client.checked_com("display_layer", number=1, name=name, display="yes")
        self._client.checked_com("work_layer", name=name)

    def _export_layer(self, job: str, step: str, layer: str, dir_path: str,
                      request: OutputDrlRequest, errors: List[str], stale: bool) -> None:
        temp = f"{layer}_"
        filename = build_drill_filename(job, layer, request.x_scale, request.y_scale)
        created = False
        try:
            self._work_layer(layer)
            if stale:
                stale_errors = self._client.delete_layers_quietly((temp,))
                if stale_errors:
                    raise RuntimeError("临时层预清理失败：" + "、".join(stale_errors))
            self._client.checked_com("create_layer", ins_layer="", layer=temp, context="misc", polarity="positive", type="signal")
            created = True
            self._client.checked_com("matrix_layer_type", layer=temp, type="drill", matrix="matrix", job=job)
            self._client.checked_com("flatten_layer", target_layer=temp, source_layer=layer)
            self._work_layer(temp)
            self._client.checked_com("ncset_cur", ncset="", layer=temp, step=step, job=job)
            self._client.checked_com("ncset_cur", ncset=temp, layer=temp, step=step, job=job)
            self._client.checked_com("ncd_set_machine", thickness=0, machine=request.machine.strip())
            self._client.checked_com("ncset_units", units="mm")
            self._client.checked_com("ncd_auto_all", create_drill="no")
            self._client.checked_com(
                "ncd_register", xscale=f"{request.x_scale:.4f}", yorigin=0, yoff=0, yscale_o=0,
                xorigin=0, xoff=0, yscale=f"{request.y_scale:.4f}", version=1,
                mirror="yes" if request.mirror else "no", angle=request.angle, xscale_o=0,
            )
            self._client.checked_com("ncd_cre_drill")
            self._client.checked_com("ncd_ncf_export", stage=1, name=filename, dir=dir_path, split=1)
        finally:
            self._cleanup(errors, f"显示原始图层 {layer}", self._client.checked_com,
                          "display_layer", number=1, name=layer, display="yes")
            self._cleanup(errors, f"恢复工作层 {layer}", self._client.checked_com, "work_layer", name=layer)
            if created:
                errors.extend(self._client.delete_layers_quietly((temp,)))

    def run(self, request: OutputDrlRequest) -> OutputDrlResult:
        job, step, directory = request.job.strip(), request.step.strip(), request.output_dir.strip()
        if (not job or not step or not directory or not request.machine.strip() or not request.layers
                or any(not layer.strip() for layer in request.layers)):
            return OutputDrlResult(False, message="请提供工单、Step、输出目录、机台和要导出的图层。")
        if not all(math.isfinite(scale) and scale > 0 for scale in (request.x_scale, request.y_scale)):
            return OutputDrlResult(False, message="钻带涨缩系数必须为有限正数。")
        if request.angle not in (0, 90, 180, 270):
            return OutputDrlResult(False, message="钻带角度必须为 0、90、180 或 270 度。")
        names = {name.casefold() for name in request.layers}
        if any(f"{name}_" in names for name in names):
            return OutputDrlResult(False, message="所选图层与临时钻孔层名冲突。")

        target = Path(directory)
        dir_path = target.as_posix().rstrip("/")
        output_dir = f"{dir_path}/"
        errors: List[str] = []
        failure = ""
        files: Tuple[str, ...] = ()
        try:
            if step not in self._client.list_steps(job):
                return OutputDrlResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
            available = {layer.name for layer in self._client.list_layers(job)}
            missing = [layer for layer in request.layers if layer not in available]
            if missing:
                return OutputDrlResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")
            target.mkdir(parents=True, exist_ok=True)
            previous = _snapshot(target)
            self._client.open_step(job, step)
            original_units = self._client.get_units()
            try:
                if original_units != "inch":
                    self._client.checked_com("units", type="inch")
                for layer in request.layers:
                    self._export_layer(job, step, layer, dir_path, request, errors, stale=f"{layer}_" in available)
                    available.discard(f"{layer}_")
                    if errors:
                        break
                files = tuple(sorted(name for name, state in _snapshot(target).items() if previous.get(name) != state))
            finally:
                if original_units != "inch":
                    self._cleanup(errors, "恢复毫米单位", self._client.checked_com, "units", type="mm")
        except (OSError, RuntimeError) as exc:
            logger.exception("钻带导出失败，工单 %s，Step %s", job, step)
            failure = f"钻带导出失败：{exc}"
        if errors:
            cleanup = "收尾失败：" + "、".join(errors)
            failure = f"{failure}\n{cleanup}" if failure else cleanup
        if failure:
            return OutputDrlResult(False, output_dir, files, failure)
        return OutputDrlResult(True, output_dir, files, "钻带导出完成")
