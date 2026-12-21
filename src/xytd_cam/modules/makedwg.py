"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import logging
import math
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from functools import wraps
from pathlib import Path
from typing import List, Mapping, Tuple

from xytd_cam.core.export_sorter import _genesis_safe_path, run_staged_export, sort_exported_files, validate_export_names
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, Info
from xytd_cam.core.makedwg_frame import (
    FILL_RATIO_MAX, FILL_RATIO_MIN,
    CLEAR_BOX_ASPECT, build_reference_frame_segments, clear_box_aspect, compute_frame_placement,
    inject_native_dxf_frame, inspect_makedwg_dxf, load_makedwg_frame_config, validate_frame_variant,
    write_r12_dxf, label_bounds,
)
# 原有排版函数仍可从此模块导入，生产路径只传递一次分组结果。
from xytd_cam.core.makedwg_layout import (
    GAP_MM, GROUP_GAP_MM, MAKEDWG_LAYER_GROUPS, MAX_COLS_PER_GROUP_ROW, SMT_FIXED_LAYERS,
    _adaptive_plan, _layout_options, build_adaptive_layout_plan, build_layout_plan,
    build_layout_preview, classify_makedwg_layer, group_layers_for_makedwg, is_smt_group_mirrored,
    smt_cell_groups, sort_layers_for_makedwg, drawing_plan,
)
from xytd_cam.core.makedwg_rules import resolve_units
from xytd_cam.modules.makedwg_publish import DrawingPublisher, drawing_digest
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest,
    MakeDwgResult, MakeDwgFrameConfig, MakeDwgLayoutPreview,
)

logger = logging.getLogger(__name__)
GKO_SYMBOL = "r10"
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


def _limits(info: Info, prefix: str = "gLIMITS") -> tuple[float, float, float, float]:
    try:
        xmin, xmax, ymin, ymax = (
            float(info[prefix + field]) for field in ("xmin", "xmax", "ymin", "ymax")
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Genesis 图层边界 LIMITS 缺失或无效：{exc}") from exc
    if not all(map(math.isfinite, (xmin, xmax, ymin, ymax))) or xmax < xmin or ymax < ymin:
        raise RuntimeError("Genesis 图层边界 LIMITS 无效。")
    return xmin, xmax, ymin, ymax


def _frame_config(request):
    if request.bom:
        if request.frame_variant != "smt" or not request.add_frame:
            raise ValueError("BOM 仅支持启用标准图框的贴片图。")
        # 在打开编辑器或暂存 DXF 之前验证表格完整性和单页容量。
        clear_box_aspect("smt", request.bom)
    if not request.add_frame:
        return None
    config = request.frame_config or load_makedwg_frame_config()
    if request.bom and not config.enabled:
        raise ValueError("导入 BOM 后请启用标准图框。")
    ratio = config.max_fill_ratio
    if (type(ratio) not in (float, int) or not FILL_RATIO_MIN <= ratio <= FILL_RATIO_MAX):
        raise ValueError("图框填充率必须在 0.30 到 1.00 之间。")
    return config if config.enabled else None


def _drawing_layers(client, job, selected):
    # 缺列时默认的 document/none 会跳过轮廓化和镜像。无方向的内层仍允许空 side。
    layers = {layer.name: layer for layer in client.list_layers(job, strict_metadata=True)}
    for name in selected:
        if name in layers and not layers[name].layer_type:
            raise RuntimeError(f"矩阵图层 {name} 的 layer_type 为空，请刷新后重试。")
    return layers


def _profile_length(client, base):
    info = client.do_info(f"-t step -e {base} -d PROF_LENGTH", units="mm")
    try:
        value = float(info["gPROF_LENGTH"])
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("无法核实 PROFILE 长度。") from exc
    if not math.isfinite(value) or value < 0:
        raise RuntimeError("PROFILE 长度无效。")
    return value


def _preview_outline(client, job, step, length, bounds):
    # 实时 profile_to_rout 会写层。只读预览用已保存且尺寸和周长相符的轮廓作为示意。
    from .stretch_edge import _find_profile_path, parse_odb_profile, parse_reference_features

    x0, x1, y0, y1 = bounds
    try:
        if length:
            if any(not re.fullmatch(r"[\w+.-]+", s) or s in (".", "..") for s in (job, step)):
                return ()
            path = _find_profile_path(None, job, step)
            if not path or path.stat().st_size > 4_000_000:
                return ()
            edges = parse_odb_profile(path.read_text(encoding="ascii", errors="replace"))
        else:
            data = client.do_info_text(f"-t layer -e {job}/{step}/gko -d FEATURES", units="mm")
            edges = parse_reference_features(data)
        if not edges or len(edges) > 5000:
            return ()
        xs = [x for e in edges for x in (e.xs, e.xe)]
        ys = [y for e in edges for y in (e.ys, e.ye)]
        if not all(map(math.isfinite, xs + ys)):
            return ()
        if length:
            perimeter = sum(math.hypot(e.xe - e.xs, e.ye - e.ys) for e in edges)
            if (not math.isclose(length, perimeter, abs_tol=0.02, rel_tol=0.001)
                    or any(abs(v - b) > 0.02 for v, b in zip((min(xs), max(xs), min(ys), max(ys)), bounds))):
                return ()
        return tuple(((e.xs - x0) / (x1 - x0), (y1 - e.ys) / (y1 - y0),
                      (e.xe - x0) / (x1 - x0), (y1 - e.ye) / (y1 - y0)) for e in edges)
    except (OSError, ValueError, OverflowError):
        if client.communication_failed:
            raise
        return ()


def _rotation(angle, width, height):
    if width <= 0 or height <= 0:
        raise RuntimeError("外形边界 LIMITS 的宽和高必须大于零。")
    return (90 if height > width else 0) if angle is None else angle


def _timed(action):
    @wraps(action)
    def measured(self, *args, **kwargs):
        with self._client.time_commands("makedwg.timing action=" + action.__name__):
            return action(self, *args, **kwargs)
    return measured


def _output_layer_name(step: str, variant: str) -> str:
    return f"{step}-smt" if variant == "smt" else f"{step}-dwg"


def _drawing_title(variant: str) -> str:
    return "贴片图" if variant == "smt" else "单体图"


def _resolve_smt_selection(selected: Tuple[str, ...], layers: Mapping[str, LayerMeta], step: str) -> Tuple[str, ...]:
    """贴片图仅处理 GW-GTP/GW-GTO/GW-GBP/GW-GBO（大小写不敏感）；缺失部分层自动跳过，四层全缺报错。"""
    allowed = set(SMT_FIXED_LAYERS)
    invalid = [name for name in selected if name.strip().lower() not in allowed]
    if invalid:
        raise ValueError("贴片图仅支持固定源层 GW-GTP、GW-GTO、GW-GBP、GW-GBO。")
    by_lower = {}
    for actual in layers:
        key = actual.strip().lower()
        if key not in by_lower:
            by_lower[key] = actual
    resolved = tuple(dict.fromkeys(
        by_lower[name.strip().lower()] for name in selected if name.strip().lower() in by_lower
    ))
    if not resolved:
        raise RuntimeError(f"Step {step} 缺少贴片图固定源层（GW-GTP、GW-GTO、GW-GBP、GW-GBO），无法生成贴片图。")
    return resolved


class MakeDwgService:
    def __init__(self, client: GenesisClient, job: str | None = None,
                 step: str | None = None, pid: int | None = None, *, frame_variant: str = "dwg"):
        self._client = client
        self._job = job
        self._step = step
        self._pid = os.getpid() if pid is None else pid
        self._frame_variant = validate_frame_variant(frame_variant)
        self._publisher = DrawingPublisher(client, live=job is None and step is None)

    @_timed
    def load_context(self, *, resume_keys=()) -> MakeDwgContext:
        client = self._client
        if resume_keys and self._job is None and self._step is None:
            # 恢复时只读当前编辑器，避免环境变量或历史日志将进度指向旧页面。
            job, step = client.get_active_context(live=True)
        else:
            job, step = client.resolve_context(
                self._job, self._step,
                error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
            )
        if not resume_keys:
            client.checked_com("delete_unused_sym", job=job)
        layers = client.list_layers(job)
        # gko 用于生成，已有画布的导出不依赖原始外形层。生成前 run 仍逐项检查。
        names = {layer.name for layer in layers}
        resuming = (job.strip().casefold(), step.strip().casefold()) in resume_keys
        expected_output = _output_layer_name(step, self._frame_variant)
        if "gko" not in names and not (resuming and any(
                name.casefold() == expected_output.casefold() for name in names)):
            raise RuntimeError(f"当前 STEP 缺少外形层 gko，无法生成{_drawing_title(self._frame_variant)}。")
        resolved, steps = GenesisClient.resolve_step_context(self._client, job, step)
        if resume_keys:
            step = resolved
        return MakeDwgContext(job, step, layers, steps)

    @_timed
    def preview_layout(self, request: MakeDwgRequest) -> MakeDwgLayoutPreview:
        """只查询原始几何，不打开编辑器，也不为预览创建临时层。"""
        job, step = request.job, request.step
        try:
            variant = validate_frame_variant(getattr(request, "frame_variant", "dwg"))
            col_gap, row_gap, cols, angle = _layout_options(request)
            config = _frame_config(request)
            names = tuple(dict.fromkeys(request.selected_layers))
            if not job or not step or not names:
                raise ValueError("请选择工单、Step 和图层。")
            self._check_job(job)
            protected = {
                f"{step}-dwg".casefold(), f"{step}-dwg-frame".casefold(),
                f"{step}-smt".casefold(), f"{step}-smt-frame".casefold(),
            }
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
            length = _profile_length(self._client, base)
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
            for rep, members, mirrored in cells:
                left = top = right = bottom = 0.0
                if not request.clip_outside:
                    for name in members:
                        a, b, d, e = bounds if not length and name == "gko" else self._bounds(base, name)
                        left, top = max(left, x0 - a), max(top, e - y1)
                        right, bottom = max(right, b - x1), max(bottom, y0 - d)
                    if mirrored:
                        if request.mirror_mode == "y_mirror":
                            left, right = right, left
                        else:
                            top, bottom = bottom, top
                for _ in range(angle // 90):
                    left, top, right, bottom = top, right, bottom, left
                offsets[rep] = (left, top)
                sizes[rep] = (w + left + right, h + top + bottom)
            preview_kwargs = {"variant": variant, "bom": request.bom} if variant != "dwg" else {}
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

    def _bounds(self, base: str, layer: str) -> tuple[float, float, float, float]:
        return _limits(self._client.do_info(f"-t layer -e {base}/{layer} -d LIMITS", units="mm"))

    def _move(self, output: str, dx: float, dy: float) -> None:
        self._client.checked_com(
            "sel_move_other", rotation=0, x_anchor=0, dy=round(dy, 6), mirror="none",
            target_layer=output, dx=round(dx, 6), invert="no", y_anchor=0, size=0,
        )

    def _select_temporary(self, request, layer):
        self._publisher.verify_editor(request)
        if self._client.checked_com("get_affect_layer").split() != [layer]:
            raise RuntimeError(f"影响层与临时层 {layer} 不符，已停止处理。")
        self._client.checked_com("sel_all_feat")

    def _layout(self, request: MakeDwgRequest, output: str, cell_layers: Mapping[str, str],
                outline: str, layers: Mapping[str, LayerMeta],
                cleanup_errors: List[str], created: List[str], has_profile: bool, options,
                *, variant: str = "dwg",
                unit_defs: Tuple[Tuple[str, Tuple[str, ...]], ...] = (), drawing=()):
        base = f"{request.job}/{request.step}"
        client = self._client
        com = client.checked_com
        col_gap, row_gap, cols, angle = options
        self._publisher.verify_editor(request)
        com("sel_clear_feat")
        if has_profile:
            # PROFILE 和图元在原始坐标下裁剪，一次建轮廓即可供所有单元复用。
            gx0, gx1, gy0, gy1 = self._bounds(base, "gko")
            _rotation(angle, gx1 - gx0, gy1 - gy0)
            self._publisher.verify_editor(request)
            try:
                com("profile_to_rout", layer=outline, width=1)
            except (GenesisCommunicationError, EOFError, OSError) as exc:
                raise RuntimeError(f"{outline} 外形创建结果未知，请核对现场：{exc}") from exc
            created.append(outline)
        else:
            self._publisher.verify_editor(request)
            self._publisher.create(outline)
            created.append(outline)
            self._publisher.copy("gko", outline, request)
            self._publisher.select(outline)
            self._publisher.verify_editor(request)
            com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
            self._publisher.select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        angle = _rotation(angle, xmax - xmin, ymax - ymin)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        if request.clip_outside:
            with client.isolated_layer_scope(outline, restore_state=False, errors=cleanup_errors):
                self._select_temporary(request, outline)
                com("lyr_profile_create", apply_to="layers", layers=outline, oper="replace")
            if cleanup_errors:
                raise RuntimeError("外形层隔离收尾失败")

        if variant == "smt":
            units = [(layers[rep], tuple(layers[member] for member in members)) for rep, members in unit_defs]
            groups = (("smt", "贴片图", tuple(rep for rep, _ in units)),)
            target_aspect = clear_box_aspect("smt", request.bom)
        elif drawing:
            units = [(layers[u.members[0]], tuple(layers[n] for n in u.members)) for u in drawing]
            mirrored_by_rep = {u.members[0]: u.side == "bottom" for u in drawing}
            target_aspect = CLEAR_BOX_ASPECT
        else:
            groups = group_layers_for_makedwg([layers[name] for name in cell_layers])
            units = [(layer, (layer,)) for _, _, members in groups for layer in members]
            target_aspect = CLEAR_BOX_ASPECT
        cells = {}
        sizes = {}
        for layer_meta, members in units:
            name = layer_meta.name
            tmp = cell_layers[name]
            self._publisher.verify_editor(request)
            self._publisher.create(tmp)
            created.append(tmp)
            masks = [m for m in members if m.layer_type == "solder_mask"]
            has_solder_mask = bool(masks)
            if drawing and masks and len(masks) != len(members):
                # 同一辅料组可能混有阻焊和普通面。仅轮廓化阻焊副本，避免改变其它辅料的填充。
                for member in masks:
                    self._publisher.copy(member.name, tmp, request)
                com("clear_layers")
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    self._select_temporary(request, tmp)
                    com("sel_surf2outline", width=0)
                if cleanup_errors:
                    raise RuntimeError("辅料阻焊轮廓化收尾失败")
                members = tuple(m for m in members if m.layer_type != "solder_mask")
                has_solder_mask = False
            for member in members:
                self._publisher.copy(member.name, tmp, request)
            com("clear_layers")
            if request.clip_outside or has_solder_mask:
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if has_solder_mask:
                        self._select_temporary(request, tmp)
                        com("sel_surf2outline", width=0)
                    if request.clip_outside:
                        self._select_temporary(request, tmp)
                        com("lyr_profile_copy", apply_to="layers", layers=tmp, from_layer=outline)
                        com("clip_area_end", layers_mode="layer_name", layer=tmp, area="lyr_profile",
                            area_type="rectangle", inout="outside", contour_cut="no", margin=0)
                if cleanup_errors:
                    raise RuntimeError("临时层裁剪收尾失败")
            # 裁剪后再叠加完整外形，和内容一起变换，避免边界线被裁掉。
            self._publisher.copy(outline, tmp, request)
            if drawing:
                mirrored = mirrored_by_rep[name]
            else:
                mirrored = is_smt_group_mirrored(members) if variant == "smt" else (layer_meta.side == "bottom")
            if mirrored or angle:
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if mirrored:
                        self._select_temporary(request, tmp)
                        com("sel_transform", x_offset=0, mode="anchor", angle=0, x_scale=1,
                            y_offset=0, y_scale=1, x_anchor=cx, oper=request.mirror_mode, duplicate="no", y_anchor=cy)
                    if angle:
                        self._select_temporary(request, tmp)
                        com("sel_transform", x_offset=0, mode="anchor", angle=angle, x_scale=1,
                            y_offset=0, y_scale=1, x_anchor=cx, oper="rotate", duplicate="no", y_anchor=cy)
            left, right, bottom, top = self._bounds(base, tmp)
            if right <= left or top <= bottom:
                raise RuntimeError(f"{name} 排版单元边界无效。")
            cells[name] = (left, top)
            sizes[name] = (right - left, top - bottom)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        gaps = dict(col_gap_mm=col_gap, row_gap_mm=row_gap, max_cols=cols)
        labels = ()
        if drawing:
            plan, labels = drawing_plan(drawing, layers, sizes, request, target_aspect, **gaps)
        else:
            plan = _adaptive_plan(groups, sizes, target_aspect, **gaps)
        first, dx, dy = plan[0]
        anchor_x, anchor_y = cells[first.name]
        anchor_x -= dx
        anchor_y -= dy
        labels = tuple(replace(label, x=anchor_x + label.x, y=anchor_y + label.y) for label in labels)
        for layer, x, y in plan:
            left, top = cells[layer.name]
            with client.isolated_layer_scope(
                cell_layers[layer.name], clear_selection=True, restore_state=False, errors=cleanup_errors,
            ):
                self._select_temporary(request, cell_layers[layer.name])
                self._move(output, anchor_x + x - left, anchor_y + y - top)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        if variant == "smt" or drawing:
            member_map = {rep.name: tuple(m.name for m in members) for rep, members in units}
            processed = tuple(member for layer, _, _ in plan for member in member_map[layer.name])
        else:
            processed = tuple(layer.name for layer, _, _ in plan)
        return angle == 90, processed, labels

    def _apply_reference_frame(
        self, request: MakeDwgRequest, output: str, reference_layer: str, frame_layer: str,
        frame_cleanup_layers: List[str], cleanup_errors: List[str], created: List[str],
        config: MakeDwgFrameConfig, *, variant: str = "dwg", labels=(),
    ) -> float:
        xmin, xmax, ymin, ymax = self._bounds(f"{request.job}/{request.step}", output)
        extra = {"variant": variant, "bom": request.bom} if variant != "dwg" else {}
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
        output = _output_layer_name(request.step, variant)
        reference_layer = f"{output}-frame"
        client = self._client
        cleanup_errors = []
        frame_cleanup_layers = []
        created = []
        scratch = []
        frame_applied, frame_scale = False, 0.0
        drawing = ()
        try:
            options = _layout_options(request)
            config = _frame_config(request)
            if variant == "smt":
                raw_layers = {layer.name: layer for layer in client.list_layers(request.job, strict_metadata=True)}
                if "gko" not in raw_layers:
                    return MakeDwgResult(False, output_layer=output, message=f"Step {request.step} 缺少图层：gko")
                selected_names = _resolve_smt_selection(tuple(dict.fromkeys(request.selected_layers)), raw_layers, request.step)
                for name in selected_names:
                    if not raw_layers[name].layer_type:
                        raise RuntimeError(f"矩阵图层 {name} 的 layer_type 为空，请刷新后重试。")
                layers = raw_layers
                unit_defs = smt_cell_groups(selected_names)
                unit_names = tuple(rep for rep, _ in unit_defs)
            else:
                selected_names = tuple(dict.fromkeys(request.selected_layers))
                layers = _drawing_layers(client, request.job, selected_names)
                missing = [name for name in ("gko", *selected_names) if name not in layers]
                if missing:
                    return MakeDwgResult(False, output_layer=output, message=f"Step {request.step} 缺少图层：{', '.join(missing)}")
                unit_defs = ()
                if request.rules is not None:
                    drawing = resolve_units([layers[n] for n in selected_names], request.rules, request.overrides)
                unit_names = tuple(u.members[0] for u in drawing) if drawing else selected_names
            occupied = {name.casefold() for name in layers}
            if any(name.casefold() in occupied and name not in layers for name in (output, reference_layer)):
                raise RuntimeError("矩阵图层重名或旧图层大小写不一致，已停止生成。")
            existing = {output, reference_layer}.intersection(layers)
            # PID 可复用，旧的同名层不能视为本次创建。冲突时换用独立的一组临时层。
            prefix = str(self._pid)
            for _ in range(8):
                outline, frame_layer = prefix + "gko", prefix + "frm"
                cell_layers = {name: prefix if i == 1 else f"{prefix}_{i}"
                               for i, name in enumerate(unit_names, 1)}
                reserved = {outline, frame_layer, *cell_layers.values(), prefix + "new", prefix + "ref"}
                reserved.update(name for name in occupied if name.startswith(frame_layer + "."))
                if reserved.union({output.casefold(), reference_layer.casefold()}).intersection(
                        name.casefold() for name in selected_names):
                    return MakeDwgResult(False, output_layer=output, message="所选图层与输出层或临时层重名。")
                if not reserved.intersection(occupied):
                    break
                prefix = "xytd_" + os.urandom(4).hex()
            else:
                raise RuntimeError("无法分配独立临时层。")
            draft, frame = prefix + "new", prefix + "ref"
            self._check_job(request.job)
            client.open_step(request.job, request.step)
            if existing:
                self._publisher.verify_editor(request)
            previous = {name: self._publisher.features(request, name) for name in existing}
            self._publisher.verify_editor(request)
            with client.working_units("mm", cleanup_errors):
                self._publisher.clear()
                has_profile = _profile_length(client, f"{request.job}/{request.step}") > 0
                self._publisher.verify_editor(request)
                self._publisher.create(draft)
                scratch.append(draft)
                try:
                    with client.time_commands("layout"):
                        rotated, processed_layers, labels = self._layout(
                            request, draft, cell_layers, outline, layers, cleanup_errors, created, has_profile, options,
                            variant=variant, unit_defs=unit_defs, drawing=drawing,
                        )
                    if config is not None:
                        with client.time_commands("frame"):
                            frame_scale = self._apply_reference_frame(
                                request, draft, frame, frame_layer, frame_cleanup_layers, cleanup_errors, created, config,
                                variant=variant, labels=labels,
                            )
                        frame_applied = True
                        created.remove(frame)
                        scratch.append(frame)
                finally:
                    owned = set(created)
                    layout = (name for name in (outline, *cell_layers.values(), frame) if name in owned)
                    with client.time_commands("layout_cleanup"):
                        cleanup_errors.extend(self._publisher.cleanup(request, (*layout, *frame_cleanup_layers)))
            if cleanup_errors:
                raise RuntimeError(f"{title}收尾未完成")
            self._publisher.verify_editor(request)
            with client.time_commands("publish"):
                proposed = self._publisher.publish(
                    request, output, reference_layer if frame_applied else "",
                    {output: draft, reference_layer: frame if frame_applied else ""}, previous, scratch,
                )
        except Exception as exc:
            logger.exception("生成 %s 失败", output)
            cleanup_errors.extend(self._publisher.cleanup(request, scratch, clear=False))
            message = f"{title}生成失败：{exc}"
            if cleanup_errors:
                message += "\n请检查临时层：" + "；".join(cleanup_errors)
            return MakeDwgResult(ok=False, output_layer=output, message=message)
        cleanup_errors.extend(self._publisher.cleanup(request, scratch, clear=False))
        if cleanup_errors:
            return MakeDwgResult(False, output_layer=output, message="新图已生成，请检查临时层：" + "；".join(cleanup_errors))
        return MakeDwgResult(ok=True, output_layer=output, processed_layers=processed_layers,
                             message=f"{title}生成完成", rotated_90=rotated,
                             frame_applied=frame_applied, frame_scale=frame_scale, units=drawing, labels=labels,
                             created_layers=tuple(name for name in proposed if name not in existing),
                             canvas_digest=drawing_digest(request.job, request.step, output, proposed[output]),
                             frame_digest=drawing_digest(request.job, request.step, reference_layer,
                                                  proposed.get(reference_layer, ())))

    @_timed
    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        job, step = request.job.strip(), request.step.strip()
        layer, directory = request.output_layer.strip(), request.output_dir.strip()
        try:
            variant = validate_frame_variant(getattr(request, "frame_variant", "dwg"))
        except ValueError as exc:
            return MakeDwgExportResult(False, message=str(exc))
        title = _drawing_title(variant)
        if not all((job, step, layer, directory)):
            return MakeDwgExportResult(False, message=f"请提供工单、Step、{title}层和输出目录。")

        client = self._client
        target = Path(directory)
        try:
            config = _frame_config(request)
            if step not in client.list_steps(job):
                return MakeDwgExportResult(False, message=f"工单 {job} 中不存在 Step {step}。")
            if layer not in {meta.name for meta in client.list_layers(job)}:
                return MakeDwgExportResult(False, message=f"Step {step} 缺少{title}层：{layer}")
            # 矩阵只证明料号有同名层。微调后可继续导出，但禁止导出已清空的 Step 图层。
            histogram = client.do_info(f"-t layer -e {job}/{step}/{layer} -d FEAT_HIST", units="mm")
            try:
                count = int(histogram["gFEAT_HISTtotal"])
            except (KeyError, TypeError, ValueError):
                return MakeDwgExportResult(False, message=f"无法核实 {step} 的 {layer} 图元数量，请刷新后重试。")
            if count <= 0:
                return MakeDwgExportResult(False, message=f"Step {step} 的 {layer} 为空，请检查或重新生成{title}。")

            export_filename = f"{job.upper()}-贴片图.dxf" if variant == "smt" else f"{step}-dwg.dxf"
            validate_export_names((export_filename,))
            validate_export_names((f"{layer}.dxf",))
            self._check_job(job)
            client.open_step(job, step)
            with run_staged_export(target, ".dxf", auto_sort=request.auto_sort, isolate=True) as (
                export_dir, staged, verified_files,
            ):
                com = client.checked_com
                com("output_layer_reset")
                com(
                    "output_layer_set", layer=layer, angle=0, mirror="no", x_scale=1, y_scale=1, comp=0,
                    polarity="positive", setupfile="", setupfiletmp="", line_units="inch",
                    gscl_file="", step_scale="no",
                )
                # 手动微调后的内容也会交付。禁止删除导出期间再次变化的画布。
                exported_digest = ""
                labels = request.labels if variant == "dwg" else ()
                if labels or (request.cleanup_after_export and request.created_layers and request.canvas_digest):
                    rows = self._publisher.features(request, layer)
                    exported_digest = drawing_digest(job, step, layer, rows)
                    if labels and exported_digest != request.canvas_digest:
                        return MakeDwgExportResult(False, labels_stale=True,
                                                   message="画布已调整，名称位置无法核对。请重新生成或不带名称导出。")
                com(
                    "output", job=job, step=step, format="DXF", dir_path=export_dir.as_posix().rstrip("/"),
                    prefix="", suffix=".dxf", break_sr="yes", break_symbols="yes", break_arc="no",
                    scale_mode="all", surface_mode="fill", min_brush=1, units="mm",
                    x_anchor=0, y_anchor=0, x_offset=0, y_offset=0, line_units="inch",
                    override_online="yes", pads_2circles="no", draft="no", contour_to_hatch="no",
                    pad_outline="no", output_files="multiple", file_ver="autocad2002",
                )
                changed = verified_files(single=False)
                expected = f"{layer}.dxf".lower()
                found = next((name for name in changed if name.lower() == expected), None)
                if found is None:
                    if len(changed) != 1:
                        raise RuntimeError(f"无法唯一定位本次导出的{title} DXF 文件。")
                    found = changed[0]
                output = export_dir / export_filename
                if found != output.name:
                    (export_dir / found).replace(output)
                if labels:
                    current = self._publisher.features(request, layer)
                    if drawing_digest(job, step, layer, current) != exported_digest:
                        return MakeDwgExportResult(False, labels_stale=True,
                                                   message="导出期间画布已变化，请核对后重试。")
                placement = None
                extra = {"variant": variant} if variant != "dwg" else {}
                if config is not None:
                    xmin, xmax, ymin, ymax = self._bounds(f"{job}/{step}", layer)
                    placement = compute_frame_placement(
                        label_bounds((xmin, ymin, xmax, ymax), labels),
                        max_fill_ratio=config.max_fill_ratio, bom=request.bom, **extra,
                    )
                if labels:
                    extra["labels"] = labels
                if config is not None or labels:
                    inject_native_dxf_frame(output, job=job, config=config, placement=placement, **extra)
                inspect_makedwg_dxf(output.read_bytes())
                # 两种模式都先交付，退出暂存目录后再核对可删除的图层。
                result = sort_exported_files((output,), job=job, selected_dir=target,
                                             kind="smt" if variant == "smt" else "dwg",
                                             auto_sort=request.auto_sort)
                if staged:
                    response = MakeDwgExportResult(True, result.base_dir, result.target_paths[0],
                                                   result.target_paths, f"{title} DXF 导出完成")
                else:
                    response = MakeDwgExportResult(True, target.as_posix(), result.target_paths[0],
                                                   message=f"{title} DXF 导出完成")
            with client.time_commands("finish_export"):
                return self._publisher.finish_export(request, response, exported_digest)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("%s DXF 导出失败，工单 %s，Step %s", title, job, step)
            return MakeDwgExportResult(False, message=f"{title} DXF 导出失败：{exc}")
