"""通过 Genesis 指令导出 AutoCAD 2002 DXF。"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import OutputDxfContext, OutputDxfRequest, OutputDxfResult, OutputDxfServiceProtocol

logger = logging.getLogger(__name__)


def default_job_dxf_dir(job: str, export_root: Optional[str] = None) -> str:
    root = Path(export_root or os.getenv("XYTD_JOB_EXPORT_ROOT") or "D:/job").as_posix().rstrip("/")
    upper_job = job.strip().upper()
    return f"{root}/{upper_job}/{upper_job}_DXF/"


def _dxf_snapshot(directory: Path) -> Dict[str, Tuple[int, int]]:
    files = {}
    for path in directory.iterdir():
        if path.suffix.lower() == ".dxf" and path.is_file():
            stat = path.stat()
            files[path.name] = (stat.st_mtime_ns, stat.st_size)
    return files


class OutputDxfService(OutputDxfServiceProtocol):
    def __init__(
        self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
        export_root: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._export_root = export_root

    def load_context(self) -> OutputDxfContext:
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的 DXF 工单和 Step。")
        steps, layers = client.list_steps(job), client.list_layers(job)
        return OutputDxfContext(job, step, steps, layers, default_job_dxf_dir(job, self._export_root), f"{job.upper()}-")

    @staticmethod
    def _cleanup(errors: List[str], label: str, action: Callable[..., object], *args, **kwargs) -> bool:
        try:
            action(*args, **kwargs)
            return True
        except Exception as exc:
            logger.exception("DXF 收尾失败：%s", label)
            errors.append(f"{label}：{exc}")
            return False

    def _related_steps(self, job: str, step: str) -> Tuple[str, ...]:
        related = []
        seen = set()

        def visit(current: str) -> None:
            if current.casefold() in seen:
                return
            seen.add(current.casefold())
            related.append(current)
            children = self._client.do_info(f"-t step -e {job}/{current} -d SR", units="mm").get("gSRstep")
            if isinstance(children, str):
                children = [children]
            if isinstance(children, list):
                for child in children:
                    if child.strip():
                        visit(child.strip())

        visit(step)
        return tuple(related)

    def _work_layer(self, name: str) -> None:
        com = self._client.checked_com
        com("display_layer", number=1, name=name, display="yes")
        com("work_layer", name=name)

    def _preprocess_step(self, step: str, names: Tuple[str, ...], touched: List[str]) -> None:
        com = self._client.checked_com
        for name in names:
            temp = f"{name}-"
            self._work_layer(name)
            touched.append(temp)
            if step.lower() == "edit":
                com("flatten_layer", target_layer=temp, source_layer=name)
                self._work_layer(temp)
                com("sel_design2rout", det_tol=25.4, rad_tol=2.54, con_tol=25.4)
                touched.append(f"{temp}+++")
                com("sel_cut_data", ignore_width="yes", filter_overlaps="no", use_order="yes",
                    start_positive="yes", polarity_of_touching="same", con_tol=1, det_tol=1,
                    rad_tol=0.1, delete_doubles="no", ignore_holes="none")
            else:
                com("sel_copy_other", dest="layer_name", target_layer=temp, invert="no", size=0)

    def _export(self, job: str, step: str, dir_path: str, request: OutputDxfRequest) -> None:
        self._client.checked_com("filter_reset", filter_name="popup")
        self._client.checked_com("output_layer_reset")
        for option in request.layers:
            layer = f"{option.name}-" if request.outline_preprocess else option.name
            self._client.checked_com(
                "output_layer_set", mirror="yes" if option.mirror else "no", step_scale="no", angle=0,
                x_scale=f"{request.x_scale:g}", line_units="mm", y_scale=f"{request.y_scale:g}",
                gscl_file="", layer=layer, comp=0, setupfile="", setupfiletmp="", polarity="positive",
            )
        self._client.checked_com(
            "output", x_offset=0, contour_to_hatch="no", pad_outline="yes", break_sr="yes",
            override_online="yes", break_symbols="yes", surface_mode="contour", min_brush=25.4,
            dir_path=dir_path, y_offset=0, line_units="mm", x_anchor=0, step=step, break_arc="no",
            suffix=".dxf", y_anchor=0, pads_2circles="yes", scale_mode="all", job=job, draft="yes",
            file_ver="autocad2002", format="DXF", output_files=request.output_files, prefix=request.prefix, units="mm",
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
        temps = tuple(temp for name in names for temp in (f"{name}-", f"{name}-+++")) if request.outline_preprocess else ()
        if set(names) & set(temps):
            return OutputDxfResult(False, message="所选图层与轮廓预处理的临时层名冲突。")

        target = Path(directory)
        dir_path = target.as_posix().rstrip("/")
        output_dir = f"{dir_path}/"
        client = self._client
        errors: List[str] = []
        touched: List[str] = []
        opened_target = target_active = False
        failure = ""
        try:
            target.mkdir(parents=True, exist_ok=True)
            snapshot = _dxf_snapshot(target)
            if step not in client.list_steps(job):
                return OutputDxfResult(False, output_dir, message=f"工单 {job} 中不存在 Step {step}。")
            available = {layer.name for layer in client.list_layers(job)}
            missing = [name for name in names if name not in available]
            if missing:
                return OutputDxfResult(False, output_dir, message=f"Step {step} 缺少图层：{', '.join(missing)}")

            related = self._related_steps(job, step) if temps else ()
            client.open_step(job, step)
            opened_target = target_active = True
            stale = client.delete_layers_quietly(temps, known_existing=available)
            if stale:
                raise RuntimeError("临时层预清理失败：" + "、".join(stale))

            for current in related[1:]:
                target_active = False
                client.open_step(job, current)
                try:
                    with client.metric_units(errors):
                        self._preprocess_step(current, names, touched)
                finally:
                    self._cleanup(errors, f"关闭辅助 Step {current}", client.checked_com, "editor_page_close")
                if errors:
                    raise RuntimeError(f"辅助 Step {current} 收尾失败。")
            if not target_active:
                client.open_step(job, step)
                target_active = True

            with client.metric_units(errors):
                if related:
                    self._preprocess_step(step, names, touched)
                self._export(job, step, dir_path, request)
            files = tuple(sorted(name for name, state in _dxf_snapshot(target).items() if snapshot.get(name) != state))
        except (OSError, RuntimeError) as exc:
            logger.exception("DXF 导出失败，工单 %s，Step %s", job, step)
            failure = f"DXF 导出失败：{exc}"
        finally:
            if opened_target and not target_active:
                target_active = self._cleanup(errors, f"重新打开 Step {step}", client.open_step, job, step)
            if target_active:
                self._cleanup(errors, "清除显示图层", client.checked_com, "clear_layers")
                self._cleanup(errors, "清除影响层", client.checked_com, "affected_layer", affected="no", mode="all")
                if touched:
                    try:
                        existing = {layer.name for layer in client.list_layers(job)}
                        errors.extend(client.delete_layers_quietly(touched, known_existing=existing))
                    except RuntimeError as exc:
                        errors.append(f"查询临时层：{exc}")

        if errors:
            cleanup_message = "收尾失败：" + "、".join(errors)
            failure = f"{failure}\n{cleanup_message}" if failure else cleanup_message
        if failure:
            return OutputDxfResult(False, output_dir, message=failure)
        return OutputDxfResult(True, output_dir, files, "DXF 导出完成")
