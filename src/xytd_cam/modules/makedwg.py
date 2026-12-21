"""按 Genesis 层顺序生成单体图。"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from itertools import zip_longest
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple

from xytd_cam.core.export_sorter import _genesis_safe_path, run_staged_export, sort_exported_files, validate_export_names
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, Info
from xytd_cam.core.makedwg_frame import (
    DEFAULT_FILL_RATIO, FILL_RATIO_MAX, FILL_RATIO_MIN,
    CLEAR_BOX_ASPECT, build_reference_frame_segments, compute_frame_placement, inject_native_dxf_frame,
    inspect_makedwg_dxf, load_makedwg_frame_config, write_r12_dxf,
)
from xytd_cam.ui.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest,
    MakeDwgResult, MakeDwgFrameConfig, MakeDwgLayoutPreview, MakeDwgPreviewCell,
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
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
) -> Tuple[Tuple[LayerMeta, float, float], ...]:
    if not layers:
        return ()
    legacy_explicit = gap_mm is not None or group_gap_mm is not None
    custom = not legacy_explicit and (
        col_gap_mm is not None or row_gap_mm is not None or max_cols > 0
    )
    avg_w = sum(sizes[layer.name][0] for layer in layers) / len(layers)
    avg_h = sum(sizes[layer.name][1] for layer in layers) / len(layers)
    auto_col = max(25.0, round(0.08 * avg_w, 1))
    auto_group = max(45.0, round(auto_col * 1.5, 1))
    auto_row = max(25.0, round(0.25 * avg_h, 1))
    if legacy_explicit:
        col_gap = row_gap = GAP_MM if gap_mm is None else gap_mm
        group_gap = GROUP_GAP_MM if group_gap_mm is None else group_gap_mm
        align_columns = False
        stretch = False
        column_candidates: Sequence[int] = range(1, len(layers) + 1)
    elif custom:
        # 界面自定义排板：未填的项仍按板尺寸自动；显式给出的间距不再为贴合图框二次拉伸。
        explicit_gap = col_gap_mm is not None or row_gap_mm is not None
        col_gap = auto_col if col_gap_mm is None else col_gap_mm
        row_gap = auto_row if row_gap_mm is None else row_gap_mm
        group_gap = col_gap if explicit_gap else auto_group
        align_columns = True
        stretch = not explicit_gap
        column_candidates = (min(max_cols, len(layers)),) if max_cols > 0 else range(1, len(layers) + 1)
    else:
        col_gap, row_gap, group_gap = auto_col, auto_row, auto_group
        align_columns = True
        stretch = True
        column_candidates = range(1, len(layers) + 1)

    groups = group_layers_for_makedwg(layers)
    best_score = (math.inf, math.inf, math.inf)
    best_plan = ()
    for cols in column_candidates:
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
        column_x, width = _column_positions(rows, sizes) if align_columns else ((), 0.0)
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
    if stretch:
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
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
) -> Tuple[Tuple[LayerMeta, float, float], ...]:
    """返回单元格左上角的毫米偏移，显式间距沿用原排布。"""
    values = (cell_w, cell_h, *(
        gap for gap in (gap_mm, group_gap_mm, col_gap_mm, row_gap_mm) if gap is not None
    ))
    if not all(math.isfinite(value) and value >= 0 for value in values):
        raise ValueError("排布单元尺寸和间距必须为有限非负数。")
    if not math.isfinite(target_aspect) or target_aspect <= 0:
        raise ValueError("排布目标宽高比必须为有限正数。")
    if not isinstance(max_cols, int) or isinstance(max_cols, bool) or max_cols < 0:
        raise ValueError("列数必须为非负整数。")
    return _adaptive_plan(layers, {layer.name: (cell_w, cell_h) for layer in layers}, target_aspect,
                          gap_mm=gap_mm, group_gap_mm=group_gap_mm,
                          col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm, max_cols=max_cols)


def build_layout_preview(
    layers: Sequence[LayerMeta], sizes: Mapping[str, Tuple[float, float]], *,
    col_gap_mm: Optional[float] = None, row_gap_mm: Optional[float] = None, max_cols: int = 0,
    rotation_deg: int = 0, outline_size: Tuple[float, float] = (0.0, 0.0),
    target_aspect: float = CLEAR_BOX_ASPECT,
    outline_offsets: Optional[Mapping[str, Tuple[float, float]]] = None,
    add_frame: bool = False, frame_config: Optional[MakeDwgFrameConfig] = None,
) -> MakeDwgLayoutPreview:
    """按当前排板规则生成只读预览：单元左上角归一化到 (0, 0)，单位毫米。"""
    ordered = sort_layers_for_makedwg(layers)
    plan = _adaptive_plan(
        ordered, sizes, target_aspect, col_gap_mm=col_gap_mm, row_gap_mm=row_gap_mm, max_cols=max_cols,
    )
    rotated = rotation_deg % 180 == 90
    outline_w, outline_h = (round(float(value), 4) for value in outline_size)
    if not plan:
        return MakeDwgLayoutPreview(
            ok=True, rotation_deg=rotation_deg, outline_width=outline_w, outline_height=outline_h,
        )
    min_x = min(x for _, x, _ in plan)
    cells = []
    row_counts: dict = {}
    max_right = max_bottom = 0.0
    for layer, x, y in plan:
        width, height = sizes[layer.name]
        if not all(math.isfinite(value) and value > 0 for value in (width, height)):
            raise ValueError("排布单元尺寸必须为有限正数。")
        left = round(x - min_x, 4)
        top = round(-y, 4)
        cells.append(MakeDwgPreviewCell(
            layer.name, left, top, round(float(width), 4), round(float(height), 4),
            rotated=rotated, mirrored=layer.side.strip().lower() == "bottom",
            group=classify_makedwg_layer(layer)[2],
            outline_x=outline_offsets[layer.name][0] if outline_offsets else 0.0,
            outline_y=outline_offsets[layer.name][1] if outline_offsets else 0.0,
        ))
        row_key = round(top, 3)
        row_counts[row_key] = row_counts.get(row_key, 0) + 1
        max_right = max(max_right, left + width)
        max_bottom = max(max_bottom, top + height)
    frame = {}
    if add_frame and (frame_config is None or frame_config.enabled):
        # 与生成阶段同一 A0 图框口径：以图纸内容 (0,0)-(W,H) 居中求净空区缩放，再换算到预览向下坐标系。
        ratio = frame_config.max_fill_ratio if frame_config is not None else DEFAULT_FILL_RATIO
        placement = compute_frame_placement((0.0, 0.0, max_right, max_bottom), max_fill_ratio=ratio)
        outer = placement.outer_bounds
        frame = dict(
            frame_applied=True,
            frame_scale=round(placement.scale, 6),
            frame_outer_width=round(outer[2] - outer[0], 4),
            frame_outer_height=round(outer[3] - outer[1], 4),
            frame_segments=tuple(
                (round(x0, 4), round(max_bottom - y0, 4), round(x1, 4), round(max_bottom - y1, 4))
                for x0, y0, x1, y1 in build_reference_frame_segments(placement)
            ),
        )
    return MakeDwgLayoutPreview(
        ok=True, cells=tuple(cells), width=round(max_right, 4), height=round(max_bottom, 4),
        outline_width=outline_w, outline_height=outline_h, rotation_deg=rotation_deg,
        columns=max(row_counts.values()) if row_counts else 0, rows=len(row_counts), **frame,
    )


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


def _layout_options(
    request: MakeDwgRequest,
) -> Tuple[Optional[float], Optional[float], int, Optional[int]]:
    """解析前端排板参数：0 间距 / 0 列数 / -1 旋转角均表示自动。"""
    def gap(label: str, value: float) -> Optional[float]:
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0):
            raise ValueError(f"{label}必须为非负有限数值（mm）。")
        return round(float(value), 6) if value > 0 else None

    col_gap = gap("列间距", request.col_gap_mm)
    row_gap = gap("行间距", request.row_gap_mm)
    max_cols = request.max_cols
    if isinstance(max_cols, bool) or not isinstance(max_cols, int) or max_cols < 0:
        raise ValueError("列数必须为非负整数（0 表示自动）。")
    rotation = request.rotation_deg
    if isinstance(rotation, bool) or not isinstance(rotation, int) or rotation not in (-1, 0, 90, 180, 270):
        raise ValueError("旋转角度必须为自动、0°、90°、180° 或 270°。")
    if request.mirror_mode not in ("mirror", "y_mirror") or type(request.clip_outside) is not bool:
        raise ValueError("底层镜像方向或外形裁剪开关无效。")
    return col_gap, row_gap, max_cols, (None if rotation < 0 else rotation)


def _frame_config(request):
    if not request.add_frame:
        return None
    config = request.frame_config or load_makedwg_frame_config()
    ratio = config.max_fill_ratio
    if (type(ratio) not in (float, int) or not FILL_RATIO_MIN <= ratio <= FILL_RATIO_MAX):
        raise ValueError("图框填充率必须在 0.30 到 1.00 之间。")
    return config if config.enabled else None


def _digest(job, step, layer, rows):
    if not rows:
        return ""
    digest = hashlib.sha256()
    for field in (job, step, layer):
        digest.update(field.encode("utf-8") + b"\0")
    for row in rows:
        digest.update(row.encode("utf-8") + b"\n")
    return digest.hexdigest()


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


    def preview_layout(self, request: MakeDwgRequest) -> MakeDwgLayoutPreview:
        """只查询原始几何，不打开编辑器，也不为预览创建临时层。"""
        job, step = request.job, request.step
        try:
            col_gap, row_gap, cols, angle = _layout_options(request)
            config = _frame_config(request)
            names = tuple(dict.fromkeys(request.selected_layers))
            if not job or not step or not names:
                raise ValueError("请选择工单、Step 和图层。")
            self._check_job(job)
            layers = {layer.name: layer for layer in self._client.list_layers(job)}
            if any(name not in layers for name in ("gko", *names)):
                raise ValueError("图层缺失，请刷新后再试。")
            if any(n.casefold() in (f"{step}-dwg".casefold(), f"{step}-dwg-frame".casefold()) for n in names):
                raise ValueError("不能选择单体图画布或参考框。")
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
            for name in names:
                left = top = right = bottom = 0.0
                if not request.clip_outside:
                    a, b, d, e = self._bounds(base, name)
                    left, top = max(0, x0 - a), max(0, e - y1)
                    right, bottom = max(0, b - x1), max(0, y0 - d)
                    if layers[name].side == "bottom":
                        if request.mirror_mode == "y_mirror":
                            left, right = right, left
                        else:
                            top, bottom = bottom, top
                for _ in range(angle // 90):
                    left, top, right, bottom = top, right, bottom, left
                offsets[name] = (left, top)
                sizes[name] = (w + left + right, h + top + bottom)
            result = build_layout_preview(
                [layers[name] for name in names], sizes, col_gap_mm=col_gap, row_gap_mm=row_gap,
                max_cols=cols, rotation_deg=angle, outline_size=(w, h), outline_offsets=offsets,
                add_frame=config is not None, frame_config=config,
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

    def _select_temporary(self, request, layer):
        self._verify_editor(request)
        if self._client.checked_com("get_affect_layer").split() != [layer]:
            raise RuntimeError(f"影响层与临时层 {layer} 不符，已停止处理。")
        self._client.checked_com("sel_all_feat")

    def _layout(self, request: MakeDwgRequest, output: str, cell_layers: Mapping[str, str],
                outline: str, layers: Mapping[str, LayerMeta],
                cleanup_errors: List[str], created: List[str], has_profile: bool) -> Tuple[bool, Tuple[str, ...]]:
        base = f"{request.job}/{request.step}"
        client = self._client
        com = client.checked_com
        col_gap, row_gap, cols, angle = _layout_options(request)
        com("sel_clear_feat")
        if has_profile:
            # PROFILE 和图元在原始坐标下裁剪，一次建轮廓即可供所有单元复用。
            gx0, gx1, gy0, gy1 = self._bounds(base, "gko")
            _rotation(angle, gx1 - gx0, gy1 - gy0)
            try:
                com("profile_to_rout", layer=outline, width=1)
            except (GenesisCommunicationError, EOFError, OSError) as exc:
                raise RuntimeError(f"{outline} 外形创建结果未知，请核对现场：{exc}") from exc
            created.append(outline)
        else:
            self._create(outline)
            created.append(outline)
            self._copy("gko", outline)
            self._select(outline)
            com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
            self._select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        angle = _rotation(angle, xmax - xmin, ymax - ymin)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        if request.clip_outside:
            with client.isolated_layer_scope(outline, restore_state=False, errors=cleanup_errors):
                self._select_temporary(request, outline)
                com("lyr_profile_create", apply_to="layers", layers=outline, oper="replace")
            if cleanup_errors:
                raise RuntimeError("外形层隔离收尾失败")

        ordered = sort_layers_for_makedwg([layers[name] for name in cell_layers])
        cells = {}
        sizes = {}
        for layer_meta in ordered:
            name = layer_meta.name
            tmp = cell_layers[name]
            self._verify_editor(request)
            self._create(tmp)
            created.append(tmp)
            self._copy(name, tmp)
            com("clear_layers")
            if request.clip_outside or layer_meta.layer_type == "solder_mask":
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if layer_meta.layer_type == "solder_mask":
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
            self._copy(outline, tmp)
            if layer_meta.side == "bottom" or angle:
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if layer_meta.side == "bottom":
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
        plan = _adaptive_plan(ordered, sizes, CLEAR_BOX_ASPECT, col_gap_mm=col_gap,
                              row_gap_mm=row_gap, max_cols=cols)
        anchor_x, anchor_y = cells[plan[0][0].name]
        for layer, x, y in plan:
            left, top = cells[layer.name]
            with client.isolated_layer_scope(
                cell_layers[layer.name], clear_selection=True, restore_state=False, errors=cleanup_errors,
            ):
                self._select_temporary(request, cell_layers[layer.name])
                self._move(output, anchor_x + x - left, anchor_y + y - top)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        return angle == 90, tuple(layer.name for layer, _, _ in plan)

    def _apply_reference_frame(
        self, request: MakeDwgRequest, output: str, reference_layer: str, frame_layer: str,
        frame_cleanup_layers: List[str], cleanup_errors: List[str], created: List[str],
        config: MakeDwgFrameConfig,
    ) -> float:
        xmin, xmax, ymin, ymax = self._bounds(f"{request.job}/{request.step}", output)
        placement = compute_frame_placement((xmin, ymin, xmax, ymax), max_fill_ratio=config.max_fill_ratio)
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
                 replacements: Mapping[str, str], previous: Mapping[str, Tuple[str, ...]], scratch: List[str]) -> Mapping[str, Tuple[str, ...]]:
        """共同替换或清空目标图元，空来源表示清空。变动前验证备份，异常时逆序恢复。"""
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
            if output:
                self._show(output, reference)
            return proposed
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
            _layout_options(request)
            config = _frame_config(request)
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
            self._check_job(request.job)
            client.open_step(request.job, request.step)
            if existing:
                self._verify_editor(request)
                previous = {name: self._features(request, name) for name in existing}
            with client.working_units("mm", cleanup_errors):
                self._clear()
                has_profile = _profile_length(client, f"{request.job}/{request.step}") > 0
                self._verify_editor(request)
                self._create(draft)
                if existing:
                    scratch.append(draft)
                try:
                    rotated, processed_layers = self._layout(
                        request, draft, cell_layers, outline, layers, cleanup_errors, created, has_profile,
                    )
                    if config is not None and config.enabled:
                        frame_scale = self._apply_reference_frame(
                            request, draft, frame, frame_layer, frame_cleanup_layers, cleanup_errors, created, config,
                        )
                        frame_applied = True
                        created.remove(frame)
                        if existing:
                            scratch.append(frame)
                    if not existing:
                        proposed = {output: self._features(request, output)}
                        if frame_applied:
                            proposed[reference_layer] = self._features(request, reference_layer)
                        if not all(proposed.values()):
                            raise RuntimeError("画布或参考框为空，无法核实生成结果。")
                finally:
                    owned = set(created)
                    layout = (name for name in (outline, *cell_layers.values(), frame) if name in owned)
                    cleanup_errors.extend(self._cleanup(request, (*layout, *frame_cleanup_layers)))
            if cleanup_errors:
                raise RuntimeError("单体图收尾未完成")
            if existing:
                self._check_job(request.job)
                proposed = self._publish(
                    request, output, reference_layer if frame_applied else "",
                    {output: draft, reference_layer: frame if frame_applied else ""}, previous, scratch,
                )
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
                             frame_applied=frame_applied, frame_scale=frame_scale,
                             canvas_digest=_digest(request.job, request.step, output, proposed[output]),
                             frame_digest=_digest(request.job, request.step, reference_layer,
                                                  proposed.get(reference_layer, ())))

    def _finish_export(self, request: MakeDwgExportRequest, result: MakeDwgExportResult) -> MakeDwgExportResult:
        """DXF 已交付。仅清空该 Step 内自生成以来未变动的图元，沿用发布备份及逆序恢复。"""
        if request.cleanup_after_export is not True:
            return result
        scratch = []
        context = MakeDwgRequest(request.job, request.step, ())
        warning = ""
        cleaned = False
        try:
            delivered = Path(result.exported_file)
            if not delivered.is_file() or not delivered.stat().st_size:
                raise RuntimeError("未确认交付文件")
            output = f"{request.step}-dwg"
            if request.output_layer != output or not request.canvas_digest:
                raise RuntimeError("未核实本次生成记录")
            self._verify_editor(context)
            targets = {output: request.canvas_digest}
            if request.frame_digest:
                targets[output + "-frame"] = request.frame_digest
            previous = {}
            for name, digest in targets.items():
                rows = self._features(context, name)
                if not rows or _digest(request.job, request.step, name, rows) != digest:
                    raise RuntimeError(f"{name} 已微调或无法核实，已保留画布和参考框")
                previous[name] = rows
            self._publish(context, "", "", dict.fromkeys(targets, ""), previous, scratch)
            cleaned = True
        except Exception as exc:
            logger.warning("DXF 导出后清理未完成：%s", exc)
            warning = f"清理未完成，{exc}"
        try:
            errors = self._cleanup(context, scratch, clear=False)
            if errors:
                warning += " 请检查备份层：" + "、".join(errors)
        except Exception as exc:
            warning += f" 请检查备份层 {'、'.join(scratch)}：{exc}"
        note = "，已清空当前 Step 的生成图元" if cleaned else ""
        if warning:
            note += "。" + warning
        return replace(result, cleaned=cleaned, message=result.message + note)

    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        job, step = request.job.strip(), request.step.strip()
        layer, directory = request.output_layer.strip(), request.output_dir.strip()
        if not all((job, step, layer, directory)):
            return MakeDwgExportResult(False, message="请提供工单、Step、单体图层和输出目录。")

        client = self._client
        target = Path(directory)
        try:
            config = _frame_config(request)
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
                if config is not None:
                    xmin, xmax, ymin, ymax = self._bounds(f"{job}/{step}", layer)
                    placement = compute_frame_placement((xmin, ymin, xmax, ymax), max_fill_ratio=config.max_fill_ratio)
                    inject_native_dxf_frame(output, job=job, config=config, placement=placement)
                inspect_makedwg_dxf(output.read_bytes())
                # 两种模式都先交付，再按原回执格式把正式文件路径交给可选清理。
                result = sort_exported_files((output,), job=job, selected_dir=target,
                                             kind="dwg", auto_sort=request.auto_sort)
                if staged:
                    response = MakeDwgExportResult(True, result.base_dir, result.target_paths[0],
                                                   result.target_paths, "单体图 DXF 导出完成")
                else:
                    response = MakeDwgExportResult(True, target.as_posix(), result.target_paths[0],
                                                   message="单体图 DXF 导出完成")
            return self._finish_export(request, response)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("单体图 DXF 导出失败，工单 %s，Step %s", job, step)
            return MakeDwgExportResult(False, message=f"单体图 DXF 导出失败：{exc}")
