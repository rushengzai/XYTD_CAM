"""通过 Genesis 导出当前工单的完整 ODB++ TGZ 归档。"""

from __future__ import annotations

import gzip
import logging
import os
import tarfile
import zlib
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


def _verified_archive_size(path: Path) -> int:
    """交付前只读检查压缩流及 TAR 边界，允许没有已保存 Step 的工单。"""
    before = path.stat()
    try:
        with gzip.open(path, "rb") as stream:
            with tarfile.open(fileobj=stream, mode="r:") as archive:
                has_data = False
                for member in archive:
                    if member.size < 0 or not member.name:
                        raise ValueError("TAR 成员信息无效")
                    if member.isfile() and member.size:
                        has_data = True
                if not has_data:
                    raise ValueError("TAR 中没有非空文件")
                end = archive.offset

            # tarfile 可能把后续损坏的头当作结束。回到最后成员边界，
            # 检查两个结束块及填充，并读至 gzip EOF 触发 CRC 和长度校验。
            stream.seek(end)
            padding = 0
            while block := stream.read(64 * 1024):
                if block.strip(b"\0"):
                    raise ValueError("TAR 结束区含非零数据")
                padding += len(block)
            if padding < 2 * tarfile.BLOCKSIZE or padding % tarfile.BLOCKSIZE:
                raise ValueError("TAR 结束块不完整")
    except (EOFError, OSError, tarfile.TarError, zlib.error, ValueError, OverflowError) as exc:
        raise RuntimeError(f"TGZ 归档损坏或不完整，未交付：{exc}") from exc
    after = path.stat()
    if (not os.path.samestat(before, after) or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns):
        raise RuntimeError("TGZ 归档在核验期间发生变化，未交付。")
    return after.st_size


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
                size = _verified_archive_size(found)
                result = sort_exported_files((found,), job=job, selected_dir=target_dir,
                                             kind="tgz", auto_sort=request.auto_sort, overwrite=request.overwrite)
                message = "TGZ 导出完成"
                if not request.save_before_export:
                    message += "。归档可能仅含磁盘版本，请核对未保存的修改。"
                return OutputTgzResult(True, result.base_dir if staged else posix_dir, result.target_paths[0],
                                       size, message, result.target_paths if staged else ())
        except (OSError, RuntimeError) as exc:
            logger.exception("导出 TGZ 失败，工单 %s", job)
            return OutputTgzResult(False, output_dir=posix_dir, message=f"导出 TGZ 失败：{exc}")
