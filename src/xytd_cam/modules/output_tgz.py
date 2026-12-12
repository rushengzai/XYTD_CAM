"""通过 Genesis 导出当前工单的完整 ODB++ TGZ 归档。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from xytd_cam.core.export_sorter import genesis_staging_dir, resolve_version_root, sort_exported_files
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import OutputTgzContext, OutputTgzRequest, OutputTgzResult, OutputTgzServiceProtocol

logger = logging.getLogger(__name__)


def default_job_cam_dir(job: str, export_root: Optional[str] = None) -> str:
    root = Path(export_root or os.getenv("XYTD_JOB_EXPORT_ROOT") or "D:/job").as_posix().rstrip("/")
    upper_job = job.strip().upper()
    return f"{root}/{upper_job}/{upper_job}_CAM/"


class OutputTgzService(OutputTgzServiceProtocol):
    def __init__(
        self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
        export_root: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._export_root = export_root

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
            with genesis_staging_dir(target_dir, auto_sort=request.auto_sort) as (export_dir, staged):
                if request.save_before_export:
                    try:
                        client.checked_com("save_job", job=job, override="no")
                    except RuntimeError as exc:
                        raise RuntimeError(f"保存工单失败：{exc}") from exc
                with client.metric_units():
                    client.checked_com(
                        "export_job", submode="full", mode="tar_gzip",
                        overwrite="yes" if request.overwrite else "no",
                        path=export_dir.as_posix().rstrip("/") + "/", job=job,
                    )
                try:
                    if staged:
                        archive_name = f"{job}.tgz".casefold()
                        candidates = (path for path in export_dir.iterdir() if path.name.casefold() == archive_name)
                    else:
                        candidates = (export_dir / f"{name}.tgz" for name in (job, job.lower(), job.upper()))
                    found = next((path for path in candidates if path.is_file()), None)
                    file_path = found.as_posix() if found is not None else f"{posix_dir}{job}.tgz"
                    size = found.stat().st_size if found is not None else 0
                except OSError as exc:
                    logger.exception("读取 TGZ 归档失败，工单 %s", job)
                    return OutputTgzResult(False, output_dir=posix_dir, message=f"读取 TGZ 归档失败：{exc}")
                if staged:
                    if found is None:
                        raise RuntimeError("未找到本次导出的 TGZ 归档。")
                    delivery_dir = resolve_version_root(target_dir, job) / "CAM" if request.auto_sort else target_dir
                    if not request.overwrite and (delivery_dir / found.name).exists():
                        raise FileExistsError(f"已存在同名 TGZ 归档：{delivery_dir / found.name}")
                    result = sort_exported_files((found,), job=job, selected_dir=target_dir,
                                                 kind="tgz", auto_sort=request.auto_sort)
                    return OutputTgzResult(True, result.base_dir, result.target_paths[0], size,
                                           "TGZ 导出完成", result.target_paths)
        except (OSError, RuntimeError) as exc:
            logger.exception("导出 TGZ 失败，工单 %s", job)
            return OutputTgzResult(False, output_dir=posix_dir, message=f"导出 TGZ 失败：{exc}")
        return OutputTgzResult(True, posix_dir, file_path, size, "TGZ 导出完成")
