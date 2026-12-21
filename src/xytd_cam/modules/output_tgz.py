"""通过 Genesis 导出当前工单的完整 ODB++ TGZ 归档。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from xytd_cam.core.export_sorter import (
    default_job_export_dir, resolve_version_root, run_staged_export, sort_exported_files, validate_export_names,
)
from xytd_cam.core.genesis_client import ExportService
from xytd_cam.ui.contracts import OutputTgzContext, OutputTgzRequest, OutputTgzResult

logger = logging.getLogger(__name__)


def default_job_cam_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "_CAM", export_root)


class OutputTgzService(ExportService):
    def load_context(self) -> OutputTgzContext:
        job, step = self._client.resolve_context(self._job, self._step, error_message="未提供有效的 TGZ 工单和 Step。")
        return OutputTgzContext(job, step, default_job_cam_dir(job, self._export_root), f"{job}.tgz")

    def run(self, request: OutputTgzRequest) -> OutputTgzResult:
        job, output_dir = request.job.strip(), request.output_dir.strip()
        if not job or not output_dir:
            return OutputTgzResult(False, message="请提供工单名称和 TGZ 输出目录。")

        target_dir = Path(output_dir)
        posix_dir = target_dir.as_posix().rstrip("/") + "/"
        client = self._client
        try:
            expected = f"{job}.tgz"
            validate_export_names((expected,))
            with run_staged_export(target_dir, ".tgz", auto_sort=request.auto_sort, isolate=True) as (
                export_dir, staged, verified_files,
            ):
                delivery_dir = resolve_version_root(target_dir, job) / "CAM" if request.auto_sort else target_dir
                if not request.overwrite and (delivery_dir / expected).exists():
                    raise FileExistsError(f"已存在同名 TGZ 归档：{delivery_dir / expected}")
                if request.save_before_export:
                    try:
                        client.checked_com("save_job", job=job, override="no")
                    except RuntimeError as exc:
                        raise RuntimeError(f"保存工单失败：{exc}") from exc
                client.checked_com(
                    "export_job", submode="full", mode="tar_gzip",
                    overwrite="yes" if request.overwrite else "no",
                    path=export_dir.as_posix().rstrip("/") + "/", job=job,
                )
                name, = verified_files((expected,))
                found = export_dir / name
                size = found.stat().st_size
                result = sort_exported_files((found,), job=job, selected_dir=target_dir,
                                             kind="tgz", auto_sort=request.auto_sort, overwrite=request.overwrite)
                return OutputTgzResult(True, result.base_dir if staged else posix_dir, result.target_paths[0],
                                       size, "TGZ 导出完成", result.target_paths if staged else ())
        except (OSError, RuntimeError) as exc:
            logger.exception("导出 TGZ 失败，工单 %s", job)
            return OutputTgzResult(False, output_dir=posix_dir, message=f"导出 TGZ 失败：{exc}")
