"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import logging
import math
import os
import re
from pathlib import Path
from typing import List, Mapping, Sequence, Tuple

from xytd_cam.core.export_sorter import genesis_staging_dir, snapshot_export_files, sort_exported_files
from xytd_cam.core.genesis_client import GenesisClient, Info
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest,
    MakeDwgResult, MakeDwgServiceProtocol,
)

logger = logging.getLogger(__name__)
MAX_COLS_PER_GROUP_ROW = 4
GAP_MM = 20.0
GKO_SYMBOL = "r10"

MAKEDWG_LAYER_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("signal", "线路层"),
    ("solder_mask_cover", "阻焊（覆盖膜）"),
    ("solder_mask_ink", "阻焊油墨"),
    ("green_oil", "绿油"),
    ("silk_screen", "丝印"),
    ("solder_paste", "锡膏"),
    ("emi", "电磁膜"),
    ("drill", "钻孔"),
    ("rout", "外形 / 成型"),
    ("other", "其他 / 辅料"),
)


def _classify(group_index: int, rank: Tuple[int, int]) -> Tuple[int, str, str, Tuple[int, int]]:
    group_id, group_title = MAKEDWG_LAYER_GROUPS[group_index]
    return group_index, group_id, group_title, rank


def classify_makedwg_layer(layer: LayerMeta) -> Tuple[int, str, str, Tuple[int, int]]:
    name = layer.name.strip().lower()

    # 第 1 优先级：厂内专有层名
    if name == "ct":
        return _classify(1, (0, 0))
    if name == "cb":
        return _classify(1, (2, 0))
    if name in ("ly1", "ly-1", "ly_1"):
        return _classify(3, (0, 1))
    if name in ("ly2", "ly-2", "ly_2"):
        return _classify(3, (2, 2))
    if name in ("ym-1", "ym1", "ym_1"):
        return _classify(6, (0, 1))
    if name in ("ym-2", "ym2", "ym_2"):
        return _classify(6, (2, 2))

    # 第 2 优先级：标准工艺层名
    if name in ("gtl", "t", "top", "l1", "g1", "comp", "component"):
        return _classify(0, (0, 0))
    if name in ("gbl", "b", "bot", "bottom", "sold", "solder"):
        return _classify(0, (2, 0))
    match = re.fullmatch(r"(?:l|g)(\d+)", name)
    if match and int(match.group(1)) >= 2:
        return _classify(0, (1, int(match.group(1))))
    match = re.fullmatch(r"(?:in|inner|mid|sig)[-_]?(\d+)", name)
    if match:
        return _classify(0, (1, int(match.group(1))))
    match = re.fullmatch(r"(\d+)", name)
    if match and 2 <= int(match.group(1)) <= 99:
        return _classify(0, (1, int(match.group(1))))
    match = re.fullmatch(r"(?:vcc|gnd|pwr|plane)[-_]?(\d*)", name)
    if match:
        return _classify(0, (1, 10000 + int(match.group(1) or 0)))
    if name in ("gts", "tsm", "sm-t", "sm_t", "mask-t", "mask_t", "solder_mask_top"):
        return _classify(2, (0, 0))
    if name in ("gbs", "bsm", "sm-b", "sm_b", "mask-b", "mask_b", "solder_mask_bottom"):
        return _classify(2, (2, 0))
    if name in ("gto", "to", "sst", "ss-t", "ss_t", "silk-t", "silk_t", "gw-gto"):
        return _classify(4, (0, 0))
    if name in ("gbo", "bo", "ssb", "ss-b", "ss_b", "silk-b", "silk_b", "gw-gbo"):
        return _classify(4, (2, 0))
    if name in ("gtp", "tp", "spt", "sp-t", "sp_t", "paste-t", "paste_t", "gw-gtp"):
        return _classify(5, (0, 0))
    if name in ("gbp", "bp", "spb", "sp-b", "sp_b", "paste-b", "paste_b", "gw-gbp"):
        return _classify(5, (2, 0))
    if name in ("drl", "drill", "pth", "npth", "slot", "via"):
        return _classify(7, (1, 0))
    match = re.fullmatch(r"f(\d+)", name)
    if match:
        return _classify(7, (1, int(match.group(1))))
    match = re.fullmatch(r"(?:drl|drill)[-_]?(\d+)", name)
    if match:
        return _classify(7, (1, int(match.group(1))))
    if name == "gko":
        return _classify(8, (1, 0))
    if name == "mk":
        return _classify(8, (1, 1))
    if name in ("ko", "outline", "rout", "profile", "mill", "vcut"):
        return _classify(8, (1, 2))
    match = re.fullmatch(r"gm(\d+)", name)
    if match:
        return _classify(8, (1, 10 + int(match.group(1))))

    # 未命中明确常规工艺命名，一律归入第 10 组「其他 / 辅料」，保持原 Matrix 相对顺序
    return _classify(9, (1, 0))


def sort_layers_for_makedwg(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    def sort_key(indexed: Tuple[int, LayerMeta]) -> Tuple[int, int, int, int]:
        index, layer = indexed
        group_index, _, _, (side_rank, num_rank) = classify_makedwg_layer(layer)
        return group_index, side_rank, num_rank, index
    return tuple(layer for _, layer in sorted(enumerate(layers), key=sort_key))


def group_layers_for_makedwg(layers: Sequence[LayerMeta]) -> Tuple[Tuple[str, str, Tuple[LayerMeta, ...]], ...]:
    ordered = sort_layers_for_makedwg(layers)
    grouped = []
    for group_index, (group_id, group_title) in enumerate(MAKEDWG_LAYER_GROUPS):
        members = tuple(layer for layer in ordered if classify_makedwg_layer(layer)[0] == group_index)
        if members:
            grouped.append((group_id, group_title, members))
    return tuple(grouped)


def build_layout_plan(layers: Sequence[LayerMeta], max_cols: int = MAX_COLS_PER_GROUP_ROW) -> Tuple[Tuple[LayerMeta, int, int], ...]:
    if max_cols < 1:
        raise ValueError("max_cols 必须大于等于 1")
    plan = []
    current_row = 0
    for _group_id, _group_title, group_layers in group_layers_for_makedwg(layers):
        for idx, layer in enumerate(group_layers):
            local_row, col = divmod(idx, max_cols)
            plan.append((layer, current_row + local_row, col))
        current_row += math.ceil(len(group_layers) / max_cols)
    return tuple(plan)


def _limits(info: Info) -> tuple[float, float, float, float]:
    try:
        xmin, xmax, ymin, ymax = (
            float(info["gLIMITS" + field]) for field in ("xmin", "xmax", "ymin", "ymax")
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Genesis 图层边界 LIMITS 缺失或无效：{exc}") from exc
    if not all(map(math.isfinite, (xmin, xmax, ymin, ymax))) or xmax < xmin or ymax < ymin:
        raise RuntimeError("Genesis 图层边界 LIMITS 无效。")
    return xmin, xmax, ymin, ymax


class MakeDwgService(MakeDwgServiceProtocol):
    def __init__(self, client: GenesisClient, job: str | None = None,
                 step: str | None = None, pid: int | None = None):
        self._client = client
        self._job = job
        self._step = step
        self._pid = os.getpid() if pid is None else pid

    def load_context(self) -> MakeDwgContext:
        client = self._client
        job, step = client.resolve_context(
            self._job, self._step,
            error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
        )
        client.checked_com("delete_unused_sym", job=job)
        layers = client.list_layers(job)
        if not any(layer.name == "gko" for layer in layers):
            raise RuntimeError("当前 STEP 缺少外形层 gko，无法生成单体图。")
        steps = self._safe_list_steps(job, step)
        return MakeDwgContext(job, step, layers, steps)

    def _safe_list_steps(self, job: str, step: str) -> tuple[str, ...]:
        try:
            steps = self._client.list_steps(job)
            return steps if steps else (step,)
        except (OSError, RuntimeError, ValueError):
            return (step,)

    def _create(self, layer: str) -> None:
        self._client.checked_com("create_layer", ins_layer="", layer=layer, context="misc",
                  polarity="positive", type="signal")

    def _clear(self) -> None:
        self._client.checked_com("affected_layer", affected="no", mode="all")
        self._client.checked_com("clear_layers")

    def _select(self, name: str, affected: str = "yes") -> None:
        self._client.checked_com("affected_layer", affected=affected, mode="single", name=name)

    def _copy(self, source: str, target: str) -> None:
        self._select(source)
        self._client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        self._select(source, "no")

    def _bounds(self, base: str, layer: str) -> tuple[float, float, float, float]:
        return _limits(self._client.do_info(f"-t layer -e {base}/{layer} -d LIMITS", units="mm"))

    def _layout(self, request: MakeDwgRequest, output: str, tmp: str, outline: str,
                layers: Mapping[str, LayerMeta], cleanup_errors: List[str]) -> Tuple[bool, Tuple[str, ...]]:
        base = f"{request.job}/{request.step}"
        com = self._client.checked_com
        self._create(tmp)
        self._copy("gko", outline)
        self._select(outline)
        self._client.checked_com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
        self._select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        rotate = ymax - ymin > xmax - xmin

        unique_names = tuple(dict.fromkeys(request.selected_layers))
        plan = build_layout_plan([layers[name] for name in unique_names])
        for layer_meta, row, col in plan:
            name = layer_meta.name
            self._copy(name, tmp)
            self._copy(outline, tmp)
            com("clear_layers")
            with self._client.isolated_layer_scope(
                tmp, clear_selection=False, restore_state=False, errors=cleanup_errors,
            ):
                if layer_meta.side == "bottom":
                    com("sel_transform", x_offset=0, mode="anchor", angle=0, x_scale=1,
                        y_offset=0, y_scale=1, x_anchor=cx, oper="mirror", duplicate="no", y_anchor=cy)
                if rotate:
                    com("sel_transform", x_offset=0, mode="anchor", angle=90, x_scale=1,
                        y_offset=0, y_scale=1, x_anchor=cx, oper="rotate", duplicate="no", y_anchor=cy)
                if layer_meta.layer_type == "solder_mask":
                    com("sel_surf2outline", width=0)
                left, right, bottom, top = self._bounds(base, tmp)
                dx = 0.0 if col == 0 else round(col * (right - left + GAP_MM), 6)
                dy = 0.0 if row == 0 else round(-row * (top - bottom + GAP_MM), 6)
                com("sel_move_other", rotation=0, x_anchor=0, dy=dy, mirror="none",
                    target_layer=output, dx=dx, invert="no", y_anchor=0, size=0)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
            com("clear_layers")
        return rotate, tuple(layer_meta.name for layer_meta, _, _ in plan)

    def _cleanup(self, job: str, outline: str, tmp: str, layout_completed: bool) -> list[str]:
        client = self._client
        errors = []
        for command, params in (("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {})):
            try:
                client.checked_com(command, **params)
            except RuntimeError as exc:
                errors.append(str(exc))
        try:
            existing = None if layout_completed else {layer.name for layer in client.list_layers(job)}
            errors.extend(client.delete_layers_quietly((outline, tmp), known_existing=existing))
        except RuntimeError as exc:
            errors.append(f"查询临时层：{exc}")
        return errors

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        if not request.selected_layers:
            return MakeDwgResult(ok=False, message="未选择任何图层。")
        output = f"{request.step}-dwg"
        tmp, outline = str(self._pid), f"{self._pid}gko"
        client = self._client
        cleanup_errors = []
        try:
            layers = {layer.name: layer for layer in client.list_layers(request.job)}
            missing = [name for name in ("gko", *request.selected_layers) if name not in layers]
            if missing:
                return MakeDwgResult(False, output_layer=output, message=f"Step {request.step} 缺少图层：{', '.join(missing)}")
            if {output, tmp, outline}.intersection(request.selected_layers):
                return MakeDwgResult(False, output_layer=output, message="所选图层与输出层或临时层重名。")
            client.open_step(request.job, request.step)
            with client.metric_units(cleanup_errors):
                self._clear()
                stale = client.delete_layers_quietly((tmp, outline, output), known_existing=layers)
                if stale:
                    raise RuntimeError("图层预清理失败：" + "、".join(stale))
                self._create(output)
                complete = False
                try:
                    rotated, processed_layers = self._layout(request, output, tmp, outline, layers, cleanup_errors)
                    complete = True
                finally:
                    cleanup_errors.extend(self._cleanup(request.job, outline, tmp, complete))
                if not cleanup_errors:
                    client.checked_com("display_layer", number=1, name=output, display="yes")
                    client.checked_com("work_layer", name=output)
                    client.checked_com("zoom_home")
            if cleanup_errors:
                raise RuntimeError("单体图收尾未完成")
        except Exception as exc:
            logger.exception("生成 %s 失败", output)
            message = f"单体图生成失败：{exc}"
            if cleanup_errors:
                message += "\n请检查临时层：" + "；".join(cleanup_errors)
            return MakeDwgResult(ok=False, output_layer=output, message=message)
        return MakeDwgResult(ok=True, output_layer=output, processed_layers=processed_layers,
                             message="单体图生成完成", rotated_90=rotated)

    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        job, step = request.job.strip(), request.step.strip()
        layer, directory = request.output_layer.strip(), request.output_dir.strip()
        if not all((job, step, layer, directory)):
            return MakeDwgExportResult(False, message="请提供工单、Step、单体图层和输出目录。")

        client = self._client
        target = Path(directory)
        try:
            if step not in client.list_steps(job):
                return MakeDwgExportResult(False, message=f"工单 {job} 中不存在 Step {step}。")
            if layer not in {meta.name for meta in client.list_layers(job)}:
                return MakeDwgExportResult(False, message=f"Step {step} 缺少单体图层：{layer}")

            client.open_step(job, step)
            with genesis_staging_dir(target, auto_sort=request.auto_sort) as (export_dir, staged):
                before = snapshot_export_files(export_dir, ".dxf")
                com = client.checked_com
                com("output_layer_reset")
                com(
                    "output_layer_set", layer=layer, angle=0, mirror="no", x_scale=1, y_scale=1, comp=0,
                    polarity="positive", setupfile="", setupfiletmp="", line_units="inch",
                    gscl_file="", step_scale="no",
                )
                com(
                    "output", job=job, step=step, format="DXF", dir_path=export_dir.as_posix().rstrip("/"),
                    prefix="", suffix=".dxf", break_sr="yes", break_symbols="yes", break_arc="no",
                    scale_mode="all", surface_mode="fill", min_brush=1, units="mm",
                    x_anchor=0, y_anchor=0, x_offset=0, y_offset=0, line_units="inch",
                    override_online="yes", pads_2circles="no", draft="no", contour_to_hatch="no",
                    pad_outline="no", output_files="multiple", file_ver="autocad2002",
                )
                changed = [name for name, state in snapshot_export_files(export_dir, ".dxf").items()
                           if before.get(name) != state]
                expected = f"{layer}.dxf".lower()
                found = next((name for name in changed if name.lower() == expected), None)
                if found is None:
                    if len(changed) != 1:
                        raise RuntimeError("无法唯一定位本次导出的单体图 DXF 文件。")
                    found = changed[0]
                output = export_dir / f"{step}-dwg.dxf"
                if found != output.name:
                    (export_dir / found).replace(output)
                if staged:
                    result = sort_exported_files((output,), job=job, selected_dir=target,
                                                 kind="dwg", auto_sort=request.auto_sort)
                    return MakeDwgExportResult(True, result.base_dir, result.target_paths[0],
                                               result.target_paths, "单体图 DXF 导出完成")
                return MakeDwgExportResult(True, target.as_posix(), output.absolute().as_posix(),
                                           message="单体图 DXF 导出完成")
        except (OSError, RuntimeError) as exc:
            logger.exception("单体图 DXF 导出失败，工单 %s，Step %s", job, step)
            return MakeDwgExportResult(False, message=f"单体图 DXF 导出失败：{exc}")
