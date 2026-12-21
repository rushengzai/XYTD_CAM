"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import logging
import math
import os
import re
import tempfile
from contextlib import contextmanager
from itertools import zip_longest
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.export_sorter import _genesis_safe_path, run_staged_export, sort_exported_files, validate_export_names
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, Info
from xytd_cam.core.makedwg_frame import (
    CLEAR_BOX_ASPECT, build_reference_frame_segments, compute_frame_placement, inject_native_dxf_frame,
    inspect_makedwg_dxf, load_makedwg_frame_config, write_r12_dxf,
)
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest,
    MakeDwgResult,
)

logger = logging.getLogger(__name__)
MAX_COLS_PER_GROUP_ROW = 4
GAP_MM = 20.0
GROUP_GAP_MM = 40.0
GKO_SYMBOL = "r10"
REFERENCE_FRAME_SYMBOL = "r10"
_GENESIS_TEMP_ROOT = Path("C:/tmp")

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


_LAYER_ALIASES = {
    name: _classify(group, rank)
    for aliases, group, rank in (
        ('ct', 1, (0, 0)),
        ('cb', 1, (2, 0)),
        ('ly1 ly-1 ly_1', 3, (0, 1)),
        ('ly2 ly-2 ly_2', 3, (2, 2)),
        ('ym-1 ym1 ym_1', 6, (0, 1)),
        ('ym-2 ym2 ym_2', 6, (2, 2)),
        ('gtl t top l1 g1 comp component', 0, (0, 0)),
        ('gbl b bot bottom sold solder', 0, (2, 0)),
        ('gts tsm sm-t sm_t mask-t mask_t solder_mask_top', 2, (0, 0)),
        ('gbs bsm sm-b sm_b mask-b mask_b solder_mask_bottom', 2, (2, 0)),
        ('gto to sst ss-t ss_t silk-t silk_t gw-gto', 4, (0, 0)),
        ('gbo bo ssb ss-b ss_b silk-b silk_b gw-gbo', 4, (2, 0)),
        ('gtp tp spt sp-t sp_t paste-t paste_t gw-gtp', 5, (0, 0)),
        ('gbp bp spb sp-b sp_b paste-b paste_b gw-gbp', 5, (2, 0)),
        ('drl drill pth npth slot via', 7, (1, 0)),
        ('gko', 8, (1, 0)),
        ('mk', 8, (1, 1)),
        ('ko outline rout profile mill vcut', 8, (1, 2)),
    )
    for name in aliases.split()
}


def classify_makedwg_layer(layer: LayerMeta) -> Tuple[int, str, str, Tuple[int, int]]:
    name = layer.name.strip().lower()
    if name in _LAYER_ALIASES:
        return _LAYER_ALIASES[name]
    for pattern, group, offset, minimum, maximum in (
        (r"[lg](\d+)", 0, 0, 2, None),
        (r"(?:in|inner|mid|sig)[-_]?(\d+)", 0, 0, 0, None),
        (r"(\d+)", 0, 0, 2, 99),
        (r"(?:vcc|gnd|pwr|plane)[-_]?(\d*)", 0, 10000, 0, None),
        (r"(?:f|(?:drl|drill)[-_]?)(\d+)", 7, 0, 0, None),
        (r"gm(\d+)", 8, 10, 0, None),
    ):
        match = re.fullmatch(pattern, name)
        if match:
            number = int(match[1] or 0)
            if minimum <= number and (maximum is None or number <= maximum):
                return _classify(group, (1, offset + number))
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


def _column_positions(
    rows: Sequence[Sequence[Tuple[LayerMeta, float]]], sizes: Mapping[str, Tuple[float, float]],
) -> Tuple[Tuple[float, ...], float]:
    offsets = []
    width = 0.0
    for entries in zip_longest(*rows):
        cells = [cell for cell in entries if cell is not None]
        if offsets:
            width += max(gap for _, gap in cells)
        offsets.append(width)
        width += max(sizes[layer.name][0] for layer, _ in cells)
    return tuple(offsets), width


def _adaptive_plan(
    layers: Sequence[LayerMeta], sizes: Mapping[str, Tuple[float, float]], target_aspect: float,
    *, gap_mm: Optional[float] = None, group_gap_mm: Optional[float] = None,
) -> Tuple[Tuple[LayerMeta, float, float], ...]:
    if not layers:
        return ()
    automatic = gap_mm is None and group_gap_mm is None
    if automatic:
        avg_w = sum(sizes[layer.name][0] for layer in layers) / len(layers)
        avg_h = sum(sizes[layer.name][1] for layer in layers) / len(layers)
        col_gap = max(25.0, round(0.08 * avg_w, 1))
        group_gap = max(45.0, round(col_gap * 1.5, 1))
        row_gap = max(25.0, round(0.25 * avg_h, 1))
    else:
        col_gap = row_gap = GAP_MM if gap_mm is None else gap_mm
        group_gap = GROUP_GAP_MM if group_gap_mm is None else group_gap_mm

    groups = group_layers_for_makedwg(layers)
    best_score = (math.inf, math.inf, math.inf)
    best_plan = ()
    for cols in range(1, len(layers) + 1):
        rows = []
        row = []
        for _, _, members in groups:
            if row and len(members) > cols - len(row):
                rows.append(row)
                row = []
            for index, layer in enumerate(members):
                if len(row) == cols:
                    rows.append(row)
                    row = []
                row.append((layer, group_gap if index == 0 else col_gap))
        rows.append(row)

        plan = []
        column_x, width = _column_positions(rows, sizes) if automatic else ((), 0.0)
        height = 0.0
        for row_index, row in enumerate(rows):
            if row_index:
                height += row_gap
            row_width = row_height = 0.0
            for col, (layer, spacing) in enumerate(row):
                cell_w, cell_h = sizes[layer.name]
                if column_x:
                    x = column_x[col]
                else:
                    if col:
                        row_width += spacing
                    x = row_width
                    row_width += cell_w
                plan.append((layer, x, -height, col, row_index))
                row_height = max(row_height, cell_h)
            width = max(width, row_width)
            height += row_height
        # 按净空区宽高归一化，省略所有候选共享的净空区高度。
        score = (max(width / target_aspect, height), width * height, len(rows))
        if score < best_score:
            best_score = score
            best_plan = tuple(plan)
            raw_w, raw_h = width, height
            col_count = max(map(len, rows))
            row_count = len(rows)

    extra_col = extra_row = 0.0
    if automatic:
        target_h = max(raw_w / target_aspect, raw_h)
        target_w = target_h * target_aspect
        if col_count > 1 and target_w > raw_w:
            extra_col = min((target_w - raw_w) / (col_count - 1), max(group_gap * 2.0, avg_w * 0.45))
        if row_count > 1 and target_h > raw_h:
            extra_row = min((target_h - raw_h) / (row_count - 1), max(row_gap * 2.5, avg_h * 0.8))
    return tuple((layer, x + col * extra_col, y - row * extra_row) for layer, x, y, col, row in best_plan)


def build_adaptive_layout_plan(
    layers: Sequence[LayerMeta], cell_w: float, cell_h: float, *, gap_mm: Optional[float] = None,
    group_gap_mm: Optional[float] = None, target_aspect: float = CLEAR_BOX_ASPECT,
) -> Tuple[Tuple[LayerMeta, float, float], ...]:
    """返回单元格左上角的毫米偏移，显式间距沿用原排布。"""
    values = (cell_w, cell_h, *(gap for gap in (gap_mm, group_gap_mm) if gap is not None))
    if not all(math.isfinite(value) and value >= 0 for value in values):
        raise ValueError("排布单元尺寸和间距必须为有限非负数。")
    if not math.isfinite(target_aspect) or target_aspect <= 0:
        raise ValueError("排布目标宽高比必须为有限正数。")
    return _adaptive_plan(layers, {layer.name: (cell_w, cell_h) for layer in layers}, target_aspect,
                          gap_mm=gap_mm, group_gap_mm=group_gap_mm)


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


class MakeDwgService:
    def __init__(self, client: GenesisClient, job: str | None = None,
                 step: str | None = None, pid: int | None = None):
        self._client = client
        self._job = job
        self._step = step
        self._pid = os.getpid() if pid is None else pid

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
        if "gko" not in names and not (resuming and any(
                name.casefold() == f"{step}-dwg".casefold() for name in names)):
            raise RuntimeError("当前 STEP 缺少外形层 gko，无法生成单体图。")
        resolved, steps = GenesisClient.resolve_step_context(self._client, job, step)
        if resume_keys:
            step = resolved
        return MakeDwgContext(job, step, layers, steps)


    def _check_job(self, job: str) -> None:
        # 工作台允许手动指定同料号的其它 Step，但失去当前料号后不能再写旧图。
        if self._job is None and self._step is None:
            active_job, _ = self._client.get_active_context(live=True)
            if active_job.casefold() != job.casefold():
                raise RuntimeError("活动料号已切换，请刷新后再操作。")

    def _create(self, layer: str) -> None:
        try:
            self._client.checked_com("create_layer", ins_layer="", layer=layer, context="misc",
                                     polarity="positive", type="signal")
        except (GenesisCommunicationError, EOFError, OSError) as exc:
            raise RuntimeError(f"{layer} 创建结果未知，请核对现场：{exc}") from exc

    def _verify_editor(self, request: MakeDwgRequest) -> None:
        if self._client.communication_failed:
            raise RuntimeError("通信中断")
        if self._job is None and self._step is None:
            job, step = self._client.get_active_context(live=True)
            if (job.casefold(), step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise RuntimeError("活动料号或 Step 已切换，未继续写入。")

    def _clear(self) -> None:
        self._client.checked_com("affected_layer", affected="no", mode="all")
        self._client.checked_com("clear_layers")

    def _select(self, name: str, affected: str = "yes") -> None:
        self._client.checked_com("affected_layer", affected=affected, mode="single", name=name)

    def _copy(self, source: str, target: str, request: Optional[MakeDwgRequest] = None) -> None:
        self._select(source)
        if request:
            self._verify_editor(request)
        self._client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        if request:
            self._verify_editor(request)
        self._select(source, "no")

    def _bounds(self, base: str, layer: str) -> tuple[float, float, float, float]:
        return _limits(self._client.do_info(f"-t layer -e {base}/{layer} -d LIMITS", units="mm"))

    def _move(self, output: str, dx: float, dy: float) -> None:
        self._client.checked_com(
            "sel_move_other", rotation=0, x_anchor=0, dy=round(dy, 6), mirror="none",
            target_layer=output, dx=round(dx, 6), invert="no", y_anchor=0, size=0,
        )

    def _layout(self, request: MakeDwgRequest, output: str, cell_layers: Mapping[str, str],
                outline: str, layers: Mapping[str, LayerMeta],
                cleanup_errors: List[str], created: List[str]) -> Tuple[bool, Tuple[str, ...]]:
        base = f"{request.job}/{request.step}"
        client = self._client
        com = client.checked_com
        self._create(outline)
        created.append(outline)
        self._copy("gko", outline)
        self._select(outline)
        self._client.checked_com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
        self._select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        if xmin == xmax or ymin == ymax:
            raise RuntimeError("GKO 外形边界 LIMITS 的宽和高必须大于零。")
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        rotate = ymax - ymin > xmax - xmin

        ordered = sort_layers_for_makedwg([layers[name] for name in cell_layers])
        cells = {}
        sizes = {}
        for layer_meta in ordered:
            name = layer_meta.name
            tmp = cell_layers[name]
            self._create(tmp)
            created.append(tmp)
            self._copy(name, tmp)
            self._copy(outline, tmp)
            com("clear_layers")
            with client.isolated_layer_scope(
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
            cells[name] = (left, top)
            sizes[name] = (right - left, top - bottom)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        plan = _adaptive_plan(ordered, sizes, CLEAR_BOX_ASPECT)
        anchor_x, anchor_y = cells[plan[0][0].name]
        for layer, x, y in plan:
            left, top = cells[layer.name]
            with client.isolated_layer_scope(
                cell_layers[layer.name], clear_selection=False, restore_state=False, errors=cleanup_errors,
            ):
                self._move(output, anchor_x + x - left, anchor_y + y - top)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        return rotate, tuple(layer.name for layer, _, _ in plan)

    def _apply_reference_frame(
        self, request: MakeDwgRequest, output: str, reference_layer: str, frame_layer: str,
        frame_cleanup_layers: List[str], cleanup_errors: List[str], created: List[str],
    ) -> float:
        xmin, xmax, ymin, ymax = self._bounds(f"{request.job}/{request.step}", output)
        placement = compute_frame_placement((xmin, ymin, xmax, ymax))
        segments = build_reference_frame_segments(placement)
        client = self._client
        com = client.checked_com
        with _frame_dxf_directory() as directory:
            dxf_path = write_r12_dxf(directory / "frame.dxf", segments, frame_layer)
            before_layers = {layer.name for layer in client.list_layers(request.job)}
            if any(name.casefold() == frame_layer or name.casefold().startswith(frame_layer + ".")
                   for name in before_layers):
                raise RuntimeError(f"导入图框前临时层 {frame_layer} 已被占用。")
            com("input_manual_reset")
            com(
                "input_manual_set", path=dxf_path.as_posix(), job=request.job, step=request.step, format="DXF",
                data_type="ascii", units="mm", coordinates="absolute", zeroes="none", nf1=2, nf2=4,
                decimal="no", separator="*", tool_units="inch", wheel="", wheel_template="", nf_comp=0,
                multiplier=1, text_line_width=0.0024, signed_coords="no", break_sr="yes", drill_only="no",
                merge_by_rule="no", threshold=200, resolution=3, layer=frame_layer,
            )
            try:
                com("input_manual", script_path="")
            finally:
                after_layers = [layer.name for layer in client.list_layers(request.job)]
                imported_layers = tuple(name for name in after_layers if name not in before_layers
                                        and (name == frame_layer or name.startswith(frame_layer + ".")))
                frame_cleanup_layers.extend(imported_layers)
        if not imported_layers:
            raise RuntimeError("图框 DXF 导入后未检测到新图层。")
        self._clear()
        self._create(reference_layer)
        created.append(reference_layer)
        for layer in imported_layers:
            with client.isolated_layer_scope(layer, restore_state=False, errors=cleanup_errors):
                com("sel_change_sym", symbol=REFERENCE_FRAME_SYMBOL, reset_angle="no")
                self._move(reference_layer, 0, 0)
            if cleanup_errors:
                raise RuntimeError("图框层隔离收尾失败")
        return round(placement.scale, 6)

    def _cleanup(self, request: MakeDwgRequest, layers: Sequence[str], *, clear=True) -> List[str]:
        client = self._client
        errors = []
        if not layers and not clear:
            return errors
        try:
            self._verify_editor(request)
        except (RuntimeError, OSError, ValueError, EOFError) as exc:
            return [f"{exc}，未清理 {'、'.join(layers)}"]
        commands = (("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}))
        for command, params in commands if clear else ():
            try:
                client.checked_com(command, **params)
            except RuntimeError as exc:
                errors.append(str(exc))
        errors.extend(client.delete_layers_quietly(layers))
        return errors

    def _features(self, request: MakeDwgRequest, layer: str) -> Tuple[str, ...]:
        # 保留正负片、属性、面边界及图元次序，只去掉与图层有关的标题和图元索引。
        entity = f"{request.job}/{request.step}/{layer}"
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm")
        lines = iter(text.splitlines())
        if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
            raise RuntimeError(f"{layer} 图元回读层名不符。")
        rows = tuple(re.sub(r"^#\d+\s+", "", line.strip()) for line in lines if line.strip())
        count = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        total = 0
        contour = False
        minimum = {"L": 7, "A": 9, "P": 5, "T": 5, "B": 5, "S": 2, "OB": 3,
                   "OS": 3, "OC": 5, "OE": 1, "SE": 1}
        for row in rows:
            parts = row.lstrip("#").partition(";")[0].split()
            kind = parts[0] if parts else ""
            if kind not in minimum or len(parts) < minimum[kind]:
                raise RuntimeError(f"{layer} 图元记录缺失或未知。")
            if kind in ("OS", "OC", "OE"):
                if not contour:
                    raise RuntimeError(f"{layer} 面边界缺少起点。")
                contour = kind != "OE"
            elif contour:
                raise RuntimeError(f"{layer} 面边界未结束。")
            elif kind == "OB":
                contour = True
            elif kind != "SE":
                total += 1
        if contour or not str(count).isdecimal() or (rows and not total) or int(count) != total:
            raise RuntimeError(f"{layer} 图元数量无法核实。")
        return rows

    def _show(self, output: str, reference: str) -> None:
        com = self._client.checked_com
        com("display_layer", number=1, name=output, display="yes")
        if reference:
            com("display_layer", number=2, name=reference, display="yes")
        com("work_layer", name=output)
        com("zoom_home")

    def _publish(self, request: MakeDwgRequest, output: str, reference: str,
                 replacements: Mapping[str, str], previous: Mapping[str, Tuple[str, ...]], scratch: List[str]) -> None:
        """旧画布与参考框共同发布。变动前验证备份，异常时逆序恢复已触及的目标。"""
        client = self._client
        present = {m.name for m in client.list_layers(request.job)}
        target_keys = {n.casefold() for n in replacements}
        if set(previous) != {name for name in present if name.casefold() in target_keys}:
            raise RuntimeError("旧画布或图框已变化，请刷新后再生成。")
        proposed = {name: self._features(request, layer) for name, layer in replacements.items() if layer}
        if any(not rows for rows in proposed.values()):
            raise RuntimeError("临时画布或参考框为空，已保留原图。")
        backups = {}
        touched = []
        for index, name in enumerate(replacements):
            self._verify_editor(request)
            if name in previous and self._features(request, name) != previous[name]:
                raise RuntimeError(f"{name} 排版期间出现微调，已停止替换。")
            if not previous.get(name):
                continue
            backup = f"xytd_old{index}_{os.urandom(4).hex()}"
            if backup in {n.casefold() for n in present}:
                raise RuntimeError(f"备份层 {backup} 已被占用。")
            self._create(backup)
            scratch.append(backup)
            self._verify_editor(request)
            client.checked_com("sel_clear_feat")
            self._copy(name, backup, request)
            if self._features(request, backup) != previous[name]:
                raise RuntimeError(f"{name} 备份复核失败，已保留原图。")
            backups[name] = backup

        def check_content(name, restoring):
            current = self._features(request, name)
            if restoring:
                if current not in ((), proposed.get(name)):
                    raise RuntimeError(f"{name} 出现非本次写入的图元，保留现场")
            elif current != previous.get(name, ()):
                raise RuntimeError(f"{name} 备份后出现微调，已停止替换。")
            return current

        def replace_content(name, source, expected, *, restoring=False):
            # 只清当前 Step 的目标层，保留其他 Step 的同名图层和图元。
            self._verify_editor(request)
            self._clear()
            current = check_content(name, restoring)
            if current:
                errors = []
                with client.isolated_layer_scope(name, restore_state=False, errors=errors):
                    if client.checked_com("get_affect_layer").split() != [name]:
                        raise RuntimeError(f"影响层与 {name} 不符，已停止清空。")
                    if check_content(name, restoring) != current:
                        raise RuntimeError("清空前图元已变化。")
                    self._verify_editor(request)
                    if not restoring:
                        touched.append(name)
                    client.checked_com("sel_delete")
                if errors:
                    raise RuntimeError("；".join(errors))
                if self._features(request, name):
                    raise RuntimeError(f"{name} 清空未确认。")
            elif not restoring:
                touched.append(name)
            if source:
                self._verify_editor(request)
                client.checked_com("sel_clear_feat")
                self._copy(source, name, request)
            if self._features(request, name) != expected:
                raise RuntimeError(f"{name} 图元回读不符。")

        try:
            for name, source in replacements.items():
                if name not in previous:
                    if not source:
                        continue
                    self._verify_editor(request)
                    self._create(name)
                replace_content(name, source, proposed.get(name, ()))
            for name in touched:
                if self._features(request, name) != proposed.get(name, ()):
                    raise RuntimeError(f"{name} 写回后内容已变化。")
            self._verify_editor(request)
            self._show(output, reference)
        except Exception as exc:
            failed = []
            for name in reversed(touched):
                backup = backups.get(name)
                try:
                    self._verify_editor(request)
                    if name not in previous:
                        check_content(name, True)
                        client.checked_com("delete_layer", layer=name)
                    else:
                        if backup and self._features(request, backup) != previous[name]:
                            raise RuntimeError("备份已变化")
                        if self._features(request, name) != previous[name]:
                            replace_content(name, backup, previous[name], restoring=True)
                except Exception as recovery:
                    if backup:
                        scratch.remove(backup)
                    failed.append(f"{name} 恢复未确认（{recovery}）" + (f"，保留备份层 {backup}" if backup else ""))
            if failed:
                raise RuntimeError(f"{exc}\n{'；'.join(failed)}。请先核对现场，不要重复生成。") from exc
            raise

    def run(self, request: MakeDwgRequest) -> MakeDwgResult:
        if not request.selected_layers:
            return MakeDwgResult(ok=False, message="未选择任何图层。")
        output = f"{request.step}-dwg"
        reference_layer = f"{output}-frame"
        client = self._client
        cleanup_errors = []
        frame_cleanup_layers = []
        created = []
        scratch = []
        frame_applied, frame_scale = False, 0.0
        try:
            matrix = client.list_layers(request.job)
            layers = {layer.name: layer for layer in matrix}
            missing = [name for name in ("gko", *request.selected_layers) if name not in layers]
            if missing:
                return MakeDwgResult(False, output_layer=output, message=f"Step {request.step} 缺少图层：{', '.join(missing)}")
            occupied = {name.casefold() for name in layers}
            if len(occupied) != len(matrix) or any(name.casefold() in occupied and name not in layers
                                                   for name in (output, reference_layer)):
                raise RuntimeError("矩阵图层重名或旧图层大小写不一致，已停止生成。")
            existing = {output, reference_layer}.intersection(layers)
            # PID 可复用，旧的同名层不能视为本次创建。冲突时换用独立的一组临时层。
            prefix = str(self._pid)
            for _ in range(8):
                outline, frame_layer = prefix + "gko", prefix + "frm"
                cell_layers = {name: prefix if i == 1 else f"{prefix}_{i}"
                               for i, name in enumerate(dict.fromkeys(request.selected_layers), 1)}
                reserved = {outline, frame_layer, *cell_layers.values(), prefix + "new", prefix + "ref"}
                reserved.update(name for name in occupied if name.startswith(frame_layer + "."))
                if reserved.union({output.casefold(), reference_layer.casefold()}).intersection(
                        name.casefold() for name in request.selected_layers):
                    return MakeDwgResult(False, output_layer=output, message="所选图层与输出层或临时层重名。")
                if not reserved.intersection(occupied):
                    break
                prefix = "xytd_" + os.urandom(4).hex()
            else:
                raise RuntimeError("无法分配独立临时层。")
            draft = prefix + "new" if existing else output
            frame = prefix + "ref" if existing else reference_layer
            config = (request.frame_config or load_makedwg_frame_config()) if request.add_frame else None
            self._check_job(request.job)
            client.open_step(request.job, request.step)
            if existing:
                self._verify_editor(request)
                previous = {name: self._features(request, name) for name in existing}
            with client.working_units("mm", cleanup_errors):
                self._clear()
                self._create(draft)
                if existing:
                    scratch.append(draft)
                try:
                    rotated, processed_layers = self._layout(
                        request, draft, cell_layers, outline, layers, cleanup_errors, created,
                    )
                    if config is not None and config.enabled:
                        frame_scale = self._apply_reference_frame(
                            request, draft, frame, frame_layer, frame_cleanup_layers, cleanup_errors, created,
                        )
                        frame_applied = True
                        created.remove(frame)
                        if existing:
                            scratch.append(frame)
                finally:
                    owned = set(created)
                    layout = (name for name in (outline, *cell_layers.values(), frame) if name in owned)
                    cleanup_errors.extend(self._cleanup(request, (*layout, *frame_cleanup_layers)))
            if cleanup_errors:
                raise RuntimeError("单体图收尾未完成")
            if existing:
                self._check_job(request.job)
                self._publish(request, output, reference_layer if frame_applied else "",
                              {output: draft, reference_layer: frame if frame_applied else ""}, previous, scratch)
            else:
                self._show(output, reference_layer if frame_applied else "")
        except Exception as exc:
            logger.exception("生成 %s 失败", output)
            cleanup_errors.extend(self._cleanup(request, scratch, clear=False))
            message = f"单体图生成失败：{exc}"
            if cleanup_errors:
                message += "\n请检查临时层：" + "；".join(cleanup_errors)
            return MakeDwgResult(ok=False, output_layer=output, message=message)
        cleanup_errors.extend(self._cleanup(request, scratch, clear=False))
        if cleanup_errors:
            return MakeDwgResult(False, output_layer=output, message="新图已生成，请检查临时层：" + "；".join(cleanup_errors))
        return MakeDwgResult(ok=True, output_layer=output, processed_layers=processed_layers,
                             message="单体图生成完成", rotated_90=rotated,
                             frame_applied=frame_applied, frame_scale=frame_scale)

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
            # 矩阵只证明料号有同名层。微调后可继续导出，但禁止导出已清空的 Step 图层。
            histogram = client.do_info(f"-t layer -e {job}/{step}/{layer} -d FEAT_HIST", units="mm")
            try:
                count = int(histogram["gFEAT_HISTtotal"])
            except (KeyError, TypeError, ValueError):
                return MakeDwgExportResult(False, message=f"无法核实 {step} 的 {layer} 图元数量，请刷新后重试。")
            if count <= 0:
                return MakeDwgExportResult(False, message=f"Step {step} 的 {layer} 为空，请检查或重新生成单体图。")

            validate_export_names((f"{step}-dwg.dxf",))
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
                        raise RuntimeError("无法唯一定位本次导出的单体图 DXF 文件。")
                    found = changed[0]
                output = export_dir / f"{step}-dwg.dxf"
                if found != output.name:
                    (export_dir / found).replace(output)
                if request.add_frame:
                    config = request.frame_config or load_makedwg_frame_config()
                    xmin, xmax, ymin, ymax = self._bounds(f"{job}/{step}", layer)
                    placement = compute_frame_placement((xmin, ymin, xmax, ymax))
                    inject_native_dxf_frame(output, job=job, config=config, placement=placement)
                inspect_makedwg_dxf(output.read_bytes())
                if not staged:
                    # 英文目录关闭分拣时仍需安全交付，保留原有直出回执。
                    delivery = sort_exported_files((output,), job=job, selected_dir=target,
                                                   kind="dwg", auto_sort=False)
                    output = Path(delivery.target_paths[0])
                if staged:
                    result = sort_exported_files((output,), job=job, selected_dir=target,
                                                 kind="dwg", auto_sort=request.auto_sort)
                    return MakeDwgExportResult(True, result.base_dir, result.target_paths[0],
                                               result.target_paths, "单体图 DXF 导出完成")
                return MakeDwgExportResult(True, target.as_posix(), output.absolute().as_posix(),
                                           message="单体图 DXF 导出完成")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("单体图 DXF 导出失败，工单 %s，Step %s", job, step)
            return MakeDwgExportResult(False, message=f"单体图 DXF 导出失败：{exc}")
