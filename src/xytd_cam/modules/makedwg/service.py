"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from functools import wraps
from pathlib import Path
from typing import List

from xytd_cam.core.export_sorter import _genesis_safe_path, run_staged_export, sort_exported_files, validate_export_names
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.makedwg.frame_inspection import validate_smt_dxf_layers
from xytd_cam.modules.makedwg.layout import (
    FILL_RATIO_MAX, FILL_RATIO_MIN, build_reference_frame_segments, choose_smt_placement, clear_box_aspect,
    compute_dim_scale, compute_frame_placement, inject_native_dxf_frame, inspect_makedwg_dxf,
    load_makedwg_frame_config, validate_frame_variant, write_r12_dxf, label_bounds,
)
# 原有排版函数仍可从此模块导入，生产路径只传递一次分组结果。
from xytd_cam.modules.makedwg.layout import (
    SMT_PROCESS_KEYS, _layout_options, build_adaptive_layout_plan, build_layout_plan,
    build_layout_preview, classify_makedwg_layer, group_layers_for_makedwg, is_smt_group_mirrored,
    protected_drawing_layers, smt_cell_groups, smt_output_layers, sort_layers_for_makedwg,
    clip_smt_outside, resolve_outline_source,
)
from xytd_cam.modules.makedwg.rules import resolve_units
from .publish import DrawingPublisher, canvas_digest, drawing_digest
from xytd_cam.contracts import (
    MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest, MakeDwgResult,
    MakeDwgFrameConfig, MakeDwgLayoutPreview,
)

from .drawing import (
    _allocate_temp_layers, _drawing_layers, _drawing_title, _limits, _MakedwgDrawing,
    _output_layer_name, _pick_exported_dxf, _preview_outline, _profile_length, _resolve_export_layers,
    _resolve_run_layers, _resolve_smt_selection, _rotation,
)


__all__ = [
    "MakeDwgService", "build_layout_preview", "build_adaptive_layout_plan", "build_layout_plan",
    "classify_makedwg_layer", "group_layers_for_makedwg", "sort_layers_for_makedwg",
]

logger = logging.getLogger("xytd_cam.modules.makedwg")
REFERENCE_FRAME_SYMBOL = "r10"
_GENESIS_TEMP_ROOT = Path("C:/tmp")


@contextmanager
def _frame_dxf_directory():
    roots = (_GENESIS_TEMP_ROOT, None, Path(os.getenv("SystemRoot", "C:/Windows")) / "Temp")
    genesis = Path("C:/genesis/e105").resolve()
    for candidate in roots:
        try:
            root = (candidate if candidate is not None else Path(tempfile.gettempdir())).absolute()
            resolved = root.resolve()
        except OSError:
            continue
        if (not _genesis_safe_path(root) or not root.is_dir()
                or resolved == genesis or genesis in resolved.parents):
            continue
        try:
            directory = tempfile.TemporaryDirectory(prefix="xytd_frame_", dir=root)
        except OSError:
            continue
        with directory as name:
            yield Path(name)
        return
    raise RuntimeError("找不到可供 Genesis 导入图框的可写 ASCII 临时目录。")


def _frame_config(request):
    if request.bom:
        if request.frame_variant != "smt" or not request.add_frame:
            raise ValueError("BOM 仅支持启用标准图框的贴片图。")
        # 在打开编辑器或暂存 DXF 之前验证表格完整性和单页容量。
        clear_box_aspect("smt", request.bom, request.bom_placement)
    if not request.add_frame:
        return None
    config = request.frame_config or load_makedwg_frame_config(request.frame_variant)
    if request.bom and not config.enabled:
        raise ValueError("导入 BOM 后请启用标准图框。")
    ratio = config.max_fill_ratio
    if (type(ratio) not in (float, int) or not FILL_RATIO_MIN <= ratio <= FILL_RATIO_MAX):
        raise ValueError("图框填充率必须在 0.30 到 1.00 之间。")
    return config if config.enabled else None


def _timed(action):
    @wraps(action)
    def measured(self, *args, **kwargs):
        with self._client.time_commands("makedwg.timing action=" + action.__name__):
            return action(self, *args, **kwargs)
    return measured


class MakeDwgService(_MakedwgDrawing):
    def __init__(self, client: GenesisClient, job: str | None = None,
                 step: str | None = None, pid: int | None = None, *, frame_variant: str = "dwg"):
        self._client = client
        self._job = job
        self._step = step
        self._pid = os.getpid() if pid is None else pid
        self._frame_variant = validate_frame_variant(frame_variant)
        self._publisher = DrawingPublisher(client, live=job is None and step is None)

    @_timed
    def load_context(self, *, resume_keys=(), expected_editor: tuple[str, str] | None = None) -> MakeDwgContext:
        client = self._client
        if resume_keys and self._job is None and self._step is None:
            # 恢复时只读当前编辑器，避免环境变量或历史日志将进度指向旧页面。
            job, step = client.get_active_context(live=True)
        else:
            error = "未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。"
            job, step = client.resolve_context(self._job, self._step, error_message=error)
        target = (job.strip().casefold(), step.strip().casefold())
        if expected_editor is not None and tuple(v.strip().casefold() for v in expected_editor) != target:
            raise RuntimeError("独立核对的编辑页与加载目标不一致，未清理符号。请核对编辑页后刷新。")
        if not resume_keys:
            if self._job is None or self._step is None:
                current = client.get_active_context(live=True)
                if tuple(value.strip().casefold() for value in current) != target:
                    raise RuntimeError("活动料号或 Step 与加载目标不一致，未清理符号。请核对编辑页后刷新。")
            client.checked_com("delete_unused_sym", job=job)
        layers = client.list_layers(job)
        # gko 用于生成，已有画布的导出不依赖原始外形层。生成前 run 仍逐项检查。
        names = {layer.name for layer in layers}
        variant = self._frame_variant
        expected_outputs = smt_output_layers(step) if variant == "smt" else (_output_layer_name(step, variant),)
        names_by_key = {name.casefold() for name in names}
        if "gko" not in names and not (target in resume_keys and all(
                name.casefold() in names_by_key for name in expected_outputs)):
            raise RuntimeError(f"当前 STEP 缺少外形层 gko，无法生成{_drawing_title(variant)}。")
        resolved, steps = GenesisClient.resolve_step_context(self._client, job, step)
        return MakeDwgContext(job, resolved if resume_keys else step, layers, steps)

    @_timed
    def preview_layout(self, request: MakeDwgRequest) -> MakeDwgLayoutPreview:
        """只查询原始几何，不打开编辑器，也不为预览创建临时层。"""
        job, step = request.job, request.step
        try:
            variant = validate_frame_variant(getattr(request, "frame_variant", "dwg"))
            outline_source = resolve_outline_source(request)
            col_gap, row_gap, cols, angle = _layout_options(request)
            config = _frame_config(request)
            names = tuple(dict.fromkeys(request.selected_layers))
            if not job or not step or not names:
                raise ValueError("请选择工单、Step 和图层。")
            self._check_job(job)
            protected = {name.casefold() for name in protected_drawing_layers(step)}
            if any(n.casefold() in protected for n in names):
                raise ValueError(f"不能选择{_drawing_title(variant)}画布或参考框。")
            if variant == "smt":
                raw_layers = {layer.name: layer for layer in self._client.list_layers(job, strict_metadata=True)}
                if "gko" not in raw_layers:
                    raise ValueError("图层缺失，请刷新后再试。")
                names = _resolve_smt_selection(names, raw_layers, step)
                for name in names:
                    if not raw_layers[name].layer_type:
                        raise RuntimeError(f"矩阵图层 {name} 的 layer_type 为空，请刷新后重试。")
                layers = raw_layers
            else:
                layers = _drawing_layers(self._client, job, names)
                if any(name not in layers for name in ("gko", *names)):
                    raise ValueError("图层缺失，请刷新后再试。")
            base = f"{job}/{step}"
            length = 0.0 if outline_source == "gko" else _profile_length(self._client, base)
            bounds = (_limits(self._client.do_info(f"-t step -e {base} -d PROF_LIMITS", units="mm"),
                              "gPROF_LIMITS") if length else self._bounds(base, "gko"))
            x0, x1, y0, y1 = bounds
            width, height = x1 - x0, y1 - y0
            angle = _rotation(angle, width, height)
            segments = _preview_outline(self._client, job, step, length, bounds)
            sizes, offsets = {}, {}
            w, h = (height, width) if angle % 180 else (width, height)
            drawing = ()
            if variant == "smt":
                cells = [(rep, members, is_smt_group_mirrored([layers[n] for n in members]))
                         for rep, members in smt_cell_groups(names)]
            elif request.rules is not None:
                drawing = resolve_units([layers[n] for n in names], request.rules, request.overrides)
                cells = [(u.members[0], u.members, u.side == "bottom") for u in drawing]
            else:
                cells = [(n, (n,), layers[n].side == "bottom") for n in names]
            clip = clip_smt_outside(request)
            for rep, members, mirrored in cells:
                left = top = right = bottom = 0.0
                if not clip:
                    for name in members:
                        a, b, d, e = bounds if not length and name == "gko" else self._bounds(base, name)
                        left, top = max(left, x0 - a), max(top, e - y1)
                        right, bottom = max(right, b - x1), max(bottom, y0 - d)
                    if mirrored:
                        if request.mirror_mode == "y_mirror":
                            top, bottom = bottom, top
                        else:
                            left, right = right, left
                for _ in range(angle // 90):
                    left, top, right, bottom = bottom, left, top, right
                offsets[rep] = (left, top)
                sizes[rep] = (w + left + right, h + top + bottom)
            preview_kwargs = dict(variant=variant, bom=request.bom, bom_placement=request.bom_placement) if variant != "dwg" else {}
            if drawing:
                preview_kwargs.update(units=drawing, request=request)
                names = tuple(u.members[0] for u in drawing)
            result = build_layout_preview(
                [layers[name] for name in names], sizes, col_gap_mm=col_gap, row_gap_mm=row_gap,
                max_cols=cols, rotation_deg=angle, outline_size=(w, h), outline_offsets=offsets,
                add_frame=config is not None, frame_config=config, **preview_kwargs,
            )
            source = "已保存的 PROFILE" if length else "GKO"
            note = f"{source} 轮廓示意" if segments else ("PROFILE" if length else "GKO") + " 外接矩形"
            return replace(result, outline_segments=segments, mirror_mode=request.mirror_mode,
                           message=note + "，实际尺寸以生成后的图元边界为准")
        except (RuntimeError, ValueError, OSError, EOFError) as exc:
            return MakeDwgLayoutPreview(False, message=str(exc))

    def _check_job(self, job: str) -> None:
        # 工作台允许手动指定同料号的其它 Step，但失去当前料号后不能再写旧图。
        if self._job is None and self._step is None:
            active_job, _ = self._client.get_active_context(live=True)
            if active_job.casefold() != job.casefold():
                raise RuntimeError("活动料号已切换，请刷新后再操作。")

    def _apply_reference_frame(
        self, request: MakeDwgRequest, outputs, reference_layer: str, frame_layer: str,
        frame_cleanup_layers: List[str], cleanup_errors: List[str], created: List[str],
        config: MakeDwgFrameConfig, *, variant: str = "dwg", labels=(),
    ) -> float:
        if isinstance(outputs, str):
            outputs = (outputs,)
        xmin, xmax, ymin, ymax = self._layers_bounds(f"{request.job}/{request.step}", tuple(outputs))
        extra = dict(variant=variant, bom=request.bom, bom_placement=request.bom_placement) if variant != "dwg" else {}
        placement = compute_frame_placement(label_bounds((xmin, ymin, xmax, ymax), labels), max_fill_ratio=config.max_fill_ratio, **extra)
        segments = build_reference_frame_segments(placement)
        client = self._client
        com = client.checked_com
        with _frame_dxf_directory() as directory:
            dxf_path = write_r12_dxf(directory / "frame.dxf", segments, frame_layer)
            before_layers = {layer.name for layer in client.list_layers(request.job)}
            if any(name.casefold() == frame_layer or name.casefold().startswith(frame_layer + ".")
                   for name in before_layers):
                raise RuntimeError(f"导入图框前临时层 {frame_layer} 已被占用。")
            self._publisher.verify_editor(request)
            com("input_manual_reset")
            com(
                "input_manual_set", path=dxf_path.as_posix(), job=request.job, step=request.step, format="DXF",
                data_type="ascii", units="mm", coordinates="absolute", zeroes="none", nf1=2, nf2=4,
                decimal="no", separator="*", tool_units="inch", wheel="", wheel_template="", nf_comp=0,
                multiplier=1, text_line_width=0.0024, signed_coords="no", break_sr="yes", drill_only="no",
                merge_by_rule="no", threshold=200, resolution=3, layer=frame_layer,
            )
            self._publisher.verify_editor(request)
            try:
                com("input_manual", script_path="")
            finally:
                after_layers = [layer.name for layer in client.list_layers(request.job)]
                imported_layers = tuple(name for name in after_layers if name not in before_layers
                                        and (name == frame_layer or name.startswith(frame_layer + ".")))
                frame_cleanup_layers.extend(imported_layers)
        if not imported_layers:
            raise RuntimeError("图框 DXF 导入后未检测到新图层。")
        self._publisher.verify_editor(request)
        self._publisher.clear()
        self._publisher.verify_editor(request)
        self._publisher.create(reference_layer)
        created.append(reference_layer)
        for layer in imported_layers:
            with client.isolated_layer_scope(layer, restore_state=False, errors=cleanup_errors):
                self._select_temporary(request, layer)
                com("sel_change_sym", symbol=REFERENCE_FRAME_SYMBOL, reset_angle="no")
                self._select_temporary(request, layer)
                self._move(reference_layer, 0, 0)
            if cleanup_errors:
                raise RuntimeError("图框层隔离收尾失败")
        return round(placement.scale, 6)

    @_timed
    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        if not request.selected_layers:
            return MakeDwgResult(ok=False, message="未选择任何图层。")
        try:
            variant = validate_frame_variant(getattr(request, "frame_variant", "dwg"))
        except ValueError as exc:
            return MakeDwgResult(ok=False, message=str(exc))
        title = _drawing_title(variant)
        base_output = _output_layer_name(request.step, variant)
        output_layers = smt_output_layers(request.step) if variant == "smt" else (base_output,)
        result_output_layers = output_layers if variant == "smt" else ()
        output = output_layers[0]
        reference_layer = f"{base_output}-frame"
        client = self._client
        cleanup_errors = []
        frame_cleanup_layers = []
        created = []
        scratch = []
        frame_applied, frame_scale = False, 0.0
        drawing = ()
        try:
            outline_source = resolve_outline_source(request)
            options = _layout_options(request)
            config = _frame_config(request)
            resolved_run, missing_msg = _resolve_run_layers(client, request, variant)
            if missing_msg:
                return MakeDwgResult(False, output_layer=output, output_layers=result_output_layers, message=missing_msg)
            selected_names, layers, unit_defs, drawing, unit_names = resolved_run
            occupied = {name.casefold() for name in layers}
            targets = (*output_layers, reference_layer)
            if any(name.casefold() in occupied and name not in layers for name in targets):
                raise RuntimeError("矩阵图层重名或旧图层大小写不一致，已停止生成。")
            existing = set(targets).intersection(layers)
            # PID 可复用，旧的同名层不能视为本次创建。冲突时换用独立的一组临时层。
            allocated = _allocate_temp_layers(self._pid, variant, unit_names, selected_names, targets, occupied)
            if allocated is None:
                return MakeDwgResult(False, output_layer=output, output_layers=result_output_layers,
                                     message="所选图层与输出层或临时层重名。")
            outline, frame_layer, neg_ref, cell_layers, draft, frame = allocated
            self._check_job(request.job)
            client.open_step(request.job, request.step)
            if existing:
                self._publisher.verify_editor(request)
            previous = {name: self._publisher.features(request, name) for name in existing}
            self._publisher.verify_editor(request)
            with client.working_units("mm", cleanup_errors):
                self._publisher.clear()
                has_profile = False if outline_source == "gko" else _profile_length(client, f"{request.job}/{request.step}") > 0
                self._publisher.verify_editor(request)
                for index, name in enumerate(draft.values()):
                    if index:
                        self._publisher.verify_editor(request)
                    self._publisher.create(name)
                    scratch.append(name)
                try:
                    with client.time_commands("layout"):
                        rotated, processed_layers, labels, resolved = self._layout(
                            request, draft, cell_layers, outline, layers, cleanup_errors, created, has_profile, options,
                            variant=variant, neg_ref=neg_ref, unit_defs=unit_defs, drawing=drawing, frame_config=config,
                        )
                    if config is not None:
                        with client.time_commands("frame"):
                            frame_scale = self._apply_reference_frame(
                                replace(request, bom_placement=resolved) if resolved else request,
                                tuple(draft.values()), frame, frame_layer, frame_cleanup_layers,
                                cleanup_errors, created, config, variant=variant, labels=labels,
                            )
                        frame_applied = True
                        created.remove(frame)
                        scratch.append(frame)
                finally:
                    owned = set(created)
                    layout = (
                        name for name in (
                            outline, neg_ref, *(tmp for temps in cell_layers.values() for tmp in temps), frame,
                        ) if name in owned
                    )
                    with client.time_commands("layout_cleanup"):
                        cleanup_errors.extend(self._publisher.cleanup(request, (*layout, *frame_cleanup_layers)))
            if cleanup_errors:
                raise RuntimeError(f"{title}收尾未完成")
            self._publisher.verify_editor(request)
            replacements = (
                {name: draft[key] for key, name in zip(SMT_PROCESS_KEYS, output_layers)}
                if variant == "smt" else {output: draft[""]}
            )
            replacements[reference_layer] = frame if frame_applied else ""
            with client.time_commands("publish"):
                proposed = self._publisher.publish(
                    request, output_layers, reference_layer if frame_applied else "",
                    replacements, previous, scratch,
                )
        except Exception as exc:
            logger.exception("生成 %s 失败", output)
            cleanup_errors.extend(self._publisher.cleanup(request, scratch, clear=False))
            message = f"{title}生成失败：{exc}"
            if cleanup_errors:
                message += "\n请检查临时层：" + "；".join(cleanup_errors)
            return MakeDwgResult(ok=False, output_layer=output, output_layers=result_output_layers, message=message)
        cleanup_errors.extend(self._publisher.cleanup(request, scratch, clear=False))
        if cleanup_errors:
            return MakeDwgResult(False, output_layer=output, output_layers=result_output_layers,
                                 message="新图已生成，请检查临时层：" + "；".join(cleanup_errors))
        return MakeDwgResult(ok=True, output_layer=output, output_layers=result_output_layers,
                             processed_layers=processed_layers, resolved_bom_placement=resolved,
                             message=f"{title}生成完成", rotated_90=rotated,
                             frame_applied=frame_applied, frame_scale=frame_scale, units=drawing, labels=labels,
                             created_layers=tuple(name for name in proposed if name not in existing),
                             canvas_digest=canvas_digest(
                                 request.job, request.step,
                                 tuple((name, proposed[name]) for name in output_layers)),
                             frame_digest=drawing_digest(request.job, request.step, reference_layer,
                                                  proposed.get(reference_layer, ())))

    @_timed
    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        job, step = request.job.strip(), request.step.strip()
        primary, directory = request.output_layer.strip(), request.output_dir.strip()
        try:
            variant = validate_frame_variant(getattr(request, "frame_variant", "dwg"))
        except ValueError as exc:
            return MakeDwgExportResult(False, message=str(exc))
        title = _drawing_title(variant)
        if not all((job, step, primary, directory)):
            return MakeDwgExportResult(False, message=f"请提供工单、Step、{title}层和输出目录。")

        client = self._client
        target = Path(directory)
        try:
            config = _frame_config(request)
            if step not in client.list_steps(job):
                return MakeDwgExportResult(False, message=f"工单 {job} 中不存在 Step {step}。")
            available = tuple(meta.name for meta in client.list_layers(job))
            try:
                layers = _resolve_export_layers(
                    variant, step, primary, getattr(request, "output_layers", ()), available,
                )
            except KeyError as missing_exc:
                return MakeDwgExportResult(False, message=f"Step {step} 缺少{title}层：{missing_exc.args[0]}")
            except ValueError as exc:
                return MakeDwgExportResult(False, message=str(exc))
            try:
                self._publisher.require_nonempty_layers(job, step, layers, title)
            except RuntimeError as exc:
                return MakeDwgExportResult(False, message=str(exc))

            export_filename = f"{job.upper()}-贴片图.dxf" if variant == "smt" else f"{job.upper()}-单体图.dxf"
            validate_export_names((export_filename,))
            validate_export_names(tuple(f"{name}.dxf" for name in layers))
            self._check_job(job)
            client.open_step(job, step)
            with run_staged_export(target, ".dxf", auto_sort=request.auto_sort, isolate=True) as (
                export_dir, staged, verified_files,
            ):
                com = client.checked_com
                com("output_layer_reset")
                for name in layers:
                    com("output_layer_set", layer=name, angle=0, mirror="no", x_scale=1, y_scale=1, comp=0,
                        polarity="positive", setupfile="", setupfiletmp="", line_units="inch",
                        gscl_file="", step_scale="no")
                # 带名称时须核实坐标仍与画布匹配。清理时另核实本次生成与导出记录。
                exported_digest = ""
                layer_digests = {}
                labels = request.labels if variant == "dwg" else ()
                if labels or (request.cleanup_after_export and request.created_layers and request.canvas_digest):
                    digest_layers = tuple((name, self._publisher.features(request, name)) for name in layers)
                    layer_digests = {name: drawing_digest(job, step, name, rows) for name, rows in digest_layers}
                    exported_digest = canvas_digest(job, step, digest_layers)
                    if labels and exported_digest != request.canvas_digest:
                        return MakeDwgExportResult(False, labels_stale=True,
                                                   message="画布已调整，名称位置无法核对。请重新生成或不带名称导出。")
                com(
                    "output", job=job, step=step, format="DXF", dir_path=export_dir.as_posix().rstrip("/"),
                    prefix="", suffix=".dxf", break_sr="yes", break_symbols="yes", break_arc="yes",
                    scale_mode="all", surface_mode="contour", min_brush=1, units="mm",
                    x_anchor=0, y_anchor=0, x_offset=0, y_offset=0, line_units="inch",
                    override_online="yes", pads_2circles="no", draft="no", contour_to_hatch="yes",
                    pad_outline="no", output_files="single" if variant == "smt" else "multiple",
                    file_ver="autocad2002",
                )
                found = _pick_exported_dxf(variant, layers, title, verified_files)
                output = export_dir / export_filename
                if found != output.name:
                    (export_dir / found).replace(output)
                if labels:
                    current = self._publisher.features(request, layers[0])
                    if canvas_digest(job, step, ((layers[0], current),)) != exported_digest:
                        return MakeDwgExportResult(False, labels_stale=True,
                                                   message="导出期间画布已变化，请核对后重试。")
                placement = None
                extra = {"variant": variant} if variant != "dwg" else {}
                if config is not None or variant == "dwg":
                    xmin, xmax, ymin, ymax = self._layers_bounds(f"{job}/{step}", layers)
                    bounds = label_bounds((xmin, ymin, xmax, ymax), labels)
                    if config is not None and request.bom:
                        # UI 传入生成时锁定的位置。独立导出时按当前画布边界择优。
                        placement = choose_smt_placement(
                            request.bom, request.bom_placement,
                            lambda side: compute_frame_placement(bounds, max_fill_ratio=config.max_fill_ratio,
                                                                 bom=request.bom, bom_placement=side, **extra),
                        )
                    elif config is not None:
                        placement = compute_frame_placement(bounds, max_fill_ratio=config.max_fill_ratio,
                                                            bom=request.bom, **extra)
                    if variant == "dwg":
                        extra["dim_scale"] = compute_dim_scale(bounds, placement)
                if labels:
                    extra["labels"] = labels
                if config is not None or labels or "dim_scale" in extra:
                    inject_native_dxf_frame(output, job=job, config=config, placement=placement, **extra)
                index = inspect_makedwg_dxf(output.read_bytes())
                if variant == "smt":
                    validate_smt_dxf_layers(index, layers)
                # 两种模式都先交付，退出暂存目录后再核对可删除的图层。
                result = sort_exported_files((output,), job=job, selected_dir=target,
                                             kind=variant, auto_sort=request.auto_sort)
                if staged:
                    response = MakeDwgExportResult(True, result.base_dir, result.target_paths[0],
                                                   result.target_paths, f"{title} DXF 导出完成")
                else:
                    response = MakeDwgExportResult(True, target.as_posix(), result.target_paths[0],
                                                   message=f"{title} DXF 导出完成")
            with client.time_commands("finish_export"):
                return self._publisher.finish_export(request, response, exported_digest, layer_digests=layer_digests)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("%s DXF 导出失败，工单 %s，Step %s", title, job, step)
            return MakeDwgExportResult(False, message=f"{title} DXF 导出失败：{exc}")
