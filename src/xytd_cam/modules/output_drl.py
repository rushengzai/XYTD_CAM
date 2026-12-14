"""通过 Genesis 指令输出 Excellon 钻带。

**输出前先删重孔**：钻带输出默认必执行一次「删除重孔」前置清洗——对 `edit`、`pnl`
两个 Step 各跑一遍（只处理矩阵 `layer_type=drill` 的钻孔层），再按所选 Step 导出钻带。
任一步骤删除重孔失败即中止输出，避免把带重孔的钻带发出去。
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from xytd_cam.core.export_sorter import genesis_staging_dir, snapshot_export_files, sort_exported_files
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService, drill_layers
from xytd_cam.modules.output_dxf import is_scale_active
from xytd_cam.ui.contracts import (
    DeleteDupHoleRequest, OutputDrlContext, OutputDrlRequest, OutputDrlResult, OutputDrlServiceProtocol,
)

logger = logging.getLogger(__name__)
_DEFAULT_MACHINE = "lt_excellon"
# 钻带输出前必须清重孔的 Step（工单里没有的自动跳过）
DEDUP_STEPS = ("edit", "pnl")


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

    def _dedup_before_output(self, job: str, steps: Sequence[str],
                             wanted: Sequence[str]) -> Tuple[List[str], str]:
        """钻带输出前，只对所选钻孔层在 edit / pnl 各跑一遍删除重孔；返回（执行记录, 失败原因）。

        只动用户勾选要导出的层，未勾选的钻孔层一律不碰。
        失败即中止（fail-closed）：宁可不输出钻带，也不把带重孔的钻带发出去。
        """
        notes: List[str] = []
        by_name = {name.strip().lower(): name.strip() for name in steps if name.strip()}
        targets = [name.strip() for name in wanted if name and name.strip()]
        service = DeleteDupHoleService(self._client)
        for wanted_step in DEDUP_STEPS:
            step = by_name.get(wanted_step)
            if not step:
                notes.append(f"{wanted_step}：工单无此 Step，跳过删除重孔")
                continue
            self._client.open_step(job, step)
            known = set(drill_layers(self._client.list_layers(job)))
            layers = [name for name in targets if name in known]
            if not layers:
                notes.append(f"{step}：所选图层无钻孔层，跳过删除重孔")
                continue
            result = service.run(DeleteDupHoleRequest(job=job, step=step, layers=tuple(layers)))
            if not result.ok:
                detail = "；".join(notes + [f"{step} 删除重孔失败：{result.message}"])
                return notes, f"删除重孔前置失败，已中止钻带输出（{detail}）"
            notes.append(f"{step}：{'、'.join(layers)} 已删除重孔")
            logger.info("钻带输出前删除重孔完成：%s %s", step, layers)
        return notes, ""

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
        output_dir = target.as_posix().rstrip("/") + "/"
        errors: List[str] = []
        failure = ""
        dedup_notes: List[str] = []
        files: Tuple[str, ...] = ()
        sorted_paths: Tuple[str, ...] = ()
        try:
            steps = self._client.list_steps(job)
            if step not in steps:
                return OutputDrlResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
            available = {layer.name for layer in self._client.list_layers(job)}
            missing = [layer for layer in request.layers if layer not in available]
            if missing:
                return OutputDrlResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")
            dedup_notes, dedup_error = self._dedup_before_output(job, steps, request.layers)
            if dedup_error:
                return OutputDrlResult(False, output_dir, message=dedup_error)
            with genesis_staging_dir(target, auto_sort=request.auto_sort) as (export_dir, staged):
                dir_path = export_dir.as_posix().rstrip("/")
                previous = snapshot_export_files(export_dir, ".drl")
                self._client.sync_dependent_steps(job, step)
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
                    exported = tuple(sorted(name for name, state in snapshot_export_files(export_dir, ".drl").items()
                                            if previous.get(name) != state))
                finally:
                    if original_units != "inch":
                        self._cleanup(errors, "恢复毫米单位", self._client.checked_com, "units", type="mm")
                if staged and not errors:
                    if not exported:
                        raise RuntimeError("未找到本次导出的钻带文件。")
                    result = sort_exported_files(
                        tuple(export_dir / name for name in exported), job=job, selected_dir=target,
                        kind="drl", auto_sort=request.auto_sort,
                        drl_is_scaled=is_scale_active(request.x_scale, request.y_scale),
                    )
                    output_dir, sorted_paths = result.base_dir, result.target_paths
                    files = tuple(Path(path).name for path in sorted_paths)
                elif not staged:
                    files = exported
        except (OSError, RuntimeError) as exc:
            logger.exception("钻带导出失败，工单 %s，Step %s", job, step)
            failure = f"钻带导出失败：{exc}"
        if errors:
            cleanup = "收尾失败：" + "、".join(errors)
            failure = f"{failure}\n{cleanup}" if failure else cleanup
        if failure:
            if dedup_notes:
                failure += "\n" + "\n".join(dedup_notes)
            return OutputDrlResult(False, output_dir, files, failure)
        message = "钻带导出完成"
        if dedup_notes:
            message += "\n" + "\n".join(dedup_notes)
        return OutputDrlResult(True, output_dir, files, message, sorted_paths)
