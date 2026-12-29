"""网格与铜皮互转、圆滑铜皮及单层保护。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.contracts import CopperRequest
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper.common import (
    CONTOURIZE, COPY_OTHER, CROSS_FILL, CopperLayer, DEFAULT_GRID_SPACING, DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD, DEFAULT_SMOOTH_MODE, GRID_SPACING_MAX, GRID_WIDTH_MAX, HOLE_THRESHOLD_MAX,
    MODE_PARTIAL, MODE_WHOLE, MOVE_OTHER, REF_FEAT_COVER_ALL, REF_FEAT_TOUCH, cleanup_command, clip_text,
    ensure_layers_absent, get_select_count, normalize_layers, parse_positive_number, remaining_snapshot,
    require_copper_targets, require_selection_count, same_snapshot, select_features, stop_on_cleanup,
    surface_snapshot, validate_command_tokens,
)
from xytd_cam.modules.origin.common import LayerSnapshot, layer_snapshot

__all__ = [
    "FILL_GRID",
    "GRID_SPACING_MAX",
    "GRID_WIDTH_MAX",
    "HOLE_THRESHOLD_MAX",
    "SMOOTH_MODE_SIZES",
    "build_smooth_fill_params",
    "detect_selected_layers",
    "mesh_parameters",
    "run_mesh_action",
    "run_smooth_action",
    "smooth_parameters",
]


def _grid(width: str, spacing: str) -> Dict[str, str]:
    return dict(CROSS_FILL, std_line_width=width, outline_width=width, std_step_dist=spacing)


FILL_GRID = _grid(DEFAULT_GRID_WIDTH, DEFAULT_GRID_SPACING)


def detect_selected_layers(client: GenesisClient, job: str, step: str, pool: Sequence[str]) -> Tuple[str, ...]:
    selected = []
    for layer in pool:
        entity = f"{job}/{step}/{layer}"
        text = client.do_info_text(f"-t layer -e {entity} -d FEATURES -o select", units="mm")
        if layer_snapshot(text, entity).count > 0:
            selected.append(layer)
    return tuple(selected)


def _validate_partial_mode(client: GenesisClient, layers: Sequence[str]) -> str:
    """局部模式通用防呆：仅允许单选且目标层必须与 Genesis 当前激活工作层一致。"""
    if len(layers) != 1:
        return "局部模式仅支持单选当前激活工作层，请取消多余勾选或改用整板模式。"
    target = layers[0].strip()
    if not target:
        return "局部模式仅支持单选当前激活工作层，请取消多余勾选或改用整板模式。"
    status, answer = client.com("get_work_layer")
    if status != "0":
        return f"读取当前工作层失败（状态码 {status}）：{clip_text(answer)}"
    live_work = (answer or "").strip()
    if not live_work:
        return f"当前 Genesis 未激活工作层，请先在 Genesis 切到目标工作层 {target} 并选中图元。"
    if live_work.casefold() != target.casefold():
        return (
            f"局部模式仅支持操作当前激活工作层（当前工作层为 {live_work}，所选为 {target}），"
            "请先在 Genesis 切到目标工作层。"
        )
    return ""


_ERRORS = (RuntimeError, OSError, EOFError, ValueError)
_ISLAND_TYPES = "surface;line;arc;pad"
_GRID_TYPES = "line;arc;surface"
_TYPE_FILTER_MAP = {
    "L": "line",
    "P": "pad",
    "S": "surface",
    "A": "arc",
    "T": "text",
}
_TYPE_FILTER_ORDER = ("line", "pad", "surface", "arc", "text")


def _selection_ref_filter(selected: LayerSnapshot) -> Dict[str, str]:
    """按原始选区快照精准收敛 sel_ref_feat(mode='cover') 的类型、极性与符号，避免大铜皮误选下压焊盘/走线。"""
    types = set()
    polarities = set()
    symbols: List[str] = []
    seen_syms = set()
    all_symbol_kinds = bool(selected.geometry)
    for item in selected.geometry:
        head = item[0][0]
        kind = head[0]
        mapped = _TYPE_FILTER_MAP.get(kind)
        if not mapped:
            return dict(REF_FEAT_COVER_ALL)
        types.add(mapped)
        tail = head[1] if len(head) > 1 else ""
        tokens = tail.partition(";")[0].split()
        pol_index = 0 if kind == "S" else 1
        if len(tokens) > pol_index and tokens[pol_index] in ("P", "N"):
            polarities.add("positive" if tokens[pol_index] == "P" else "negative")
        elif kind == "P" and len(tokens) == 1:
            polarities.add("positive")
        else:
            polarities.update(("positive", "negative"))
        if kind in ("L", "P", "A") and tokens:
            sym = tokens[0]
            if not sym or any(ch in sym for ch in ";,=/ \t\r\n"):
                all_symbol_kinds = False
            elif sym not in seen_syms:
                seen_syms.add(sym)
                symbols.append(sym)
        else:
            all_symbol_kinds = False

    f_types = ";".join(name for name in _TYPE_FILTER_ORDER if name in types) or REF_FEAT_COVER_ALL["f_types"]
    polarity = ";".join(p for p in ("positive", "negative") if p in polarities) or REF_FEAT_COVER_ALL["polarity"]
    include_syms = ";".join(symbols) if (all_symbol_kinds and 0 < len(symbols) <= 20) else ""
    return {
        **REF_FEAT_COVER_ALL,
        "f_types": f_types,
        "polarity": polarity,
        "include_syms": include_syms,
    }


@dataclass
class _Conversion(CopperLayer):
    """单层互转的源图、加工层和恢复副本各自管理，写回未确认时保留副本。"""

    partial: bool

    @property
    def selection_mirror(self) -> str:
        return f"xytd_sel_ref_{self.work}"

    @property
    def backup(self) -> str:
        return f"xytd_cu_bak_{self.work}"

    @property
    def scratch(self) -> Tuple[str, ...]:
        prefixes = ("m2c_tmp", "m2c_isl", "m2c_hol", "m2c_shr") if self.action == "mesh_to_copper" else ("c2m_tmp",)
        return tuple(f"xytd_{prefix}_{self.work}" for prefix in prefixes)

    def _prepare(self, *names: str) -> None:
        self._check_absent("互转临时层", *names)
        self.temps.extend(names)

    def _copy_layer(self, source: str, dest: str) -> None:
        self.client.checked_com(
            "copy_layer", source_job=self.job, source_step=self.step, source_layer=source,
            dest="layer_name", dest_layer=dest, mode="replace", invert="no",
        )

    def _capture(self, temp: str) -> Optional[Tuple[LayerSnapshot, LayerSnapshot]]:
        client, work = self.client, self.work
        to_mesh = self.action == "copper_to_mesh"
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            work, work_layer=work, clear_selection=not self.partial, strict_snapshot=True, errors=self.errors,
        ):
            types = "surface" if to_mesh else "line;pad;surface;arc;text"
            count = get_select_count(client) if self.partial else select_features(client, types)
            if not count:
                if self.partial:
                    kind = "铜皮" if to_mesh else "网格"
                    raise ValueError(f"局部模式请先在 Genesis 选中要转换的{kind}图元。")
                kind = "铜皮（surface）" if to_mesh else "图元"
                self.notes.append(f"图层 {work} 无可转换{kind}，已跳过。")
                return None
            original = self._snapshot(work)
            selected = self._snapshot(work, selection_count=count)
            if not self.partial:
                expected = surface_snapshot(original) if to_mesh else original
                if not same_snapshot(selected, expected):
                    raise RuntimeError(f"图层 {work} 选区与目标图元不符，已停止转换。")
            self._guard(work)
            require_selection_count(client, count)
            self._prepare(temp)
            client.checked_com("sel_copy_other", target_layer=temp, **COPY_OTHER)
            if not same_snapshot(self._snapshot(temp), selected):
                raise RuntimeError(f"图层 {work} 选区与临时副本不一致，已停止转换。")
            if self.partial:
                self._prepare(self.selection_mirror)
                self._copy_layer(temp, self.selection_mirror)
                if not same_snapshot(self._snapshot(self.selection_mirror), selected):
                    raise RuntimeError(f"图层 {work} 选区镜像不一致，已停止转换。")
            self.count = count
            return original, selected

    def _product(self, layer: str, types: str, label: str) -> Tuple[str, str, LayerSnapshot]:
        count = select_features(self.client, types)
        if not count:
            if types == _GRID_TYPES:
                raise RuntimeError("临时层未生成有效网格，已中止写回以保护原层。")
            raise RuntimeError(f"临时层 {layer} 未生成有效{label}，已中止写回以保护原层 {self.work}。")
        product = self._snapshot(layer)
        if count != product.count:
            raise RuntimeError(f"临时层 {layer} 存在未选中的产物，已停止写回。")
        return layer, types, product

    def _to_copper(self, threshold: str) -> Tuple[str, str, LayerSnapshot]:
        client = self.client
        temp, islands, holes, shrunk = self.scratch
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            temp, work_layer=temp, strict_snapshot=True, errors=self.errors,
        ):
            client.checked_com("sel_contourize", **CONTOURIZE)
            self._prepare(islands, holes)
            client.checked_com("sel_break_isl_hole", islands_layer=islands, holes_layer=holes)

        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            holes, work_layer=holes, strict_snapshot=True, errors=self.errors,
        ):
            hole_count = select_features(client, _ISLAND_TYPES)
            if hole_count:
                chosen = self._snapshot(holes, selection_count=hole_count)
                self._prepare(shrunk)
                client.checked_com("sel_copy_other", target_layer=shrunk, **COPY_OTHER)
                if not same_snapshot(self._snapshot(shrunk), chosen):
                    raise RuntimeError("缩孔副本与所选孔不符，已停止处理。")

        big_holes = 0
        if hole_count:
            with stop_on_cleanup(self.errors), client.isolated_layer_scope(
                shrunk, work_layer=shrunk, strict_snapshot=True, errors=self.errors,
            ):
                self._guard(shrunk)
                client.checked_com("sel_resize", size=f"-{threshold}", corner_ctl="no")

            with stop_on_cleanup(self.errors), client.isolated_layer_scope(
                holes, work_layer=holes, strict_snapshot=True, errors=self.errors,
            ):
                client.checked_com("sel_ref_feat", layers=shrunk, **REF_FEAT_TOUCH)
                big_holes = get_select_count(client)
                if big_holes:
                    client.checked_com("sel_copy_other", target_layer=islands, **{**COPY_OTHER, "invert": "yes"})

        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            islands, work_layer=islands, strict_snapshot=True, errors=self.errors,
        ):
            if big_holes:
                client.checked_com("sel_contourize", **CONTOURIZE)
                client.checked_com("sel_clear_feat")
            return self._product(islands, _ISLAND_TYPES, "实心铜皮")

    def _to_mesh(self, grid: Dict[str, str]) -> Tuple[str, str, LayerSnapshot]:
        client = self.client
        temp, = self.scratch
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            temp, work_layer=temp, strict_snapshot=True, errors=self.errors,
        ):
            client.checked_com("sel_contourize", **CONTOURIZE)
            client.checked_com("fill_params", **grid)
            client.checked_com("sel_fill")
            old_count = get_select_count(client)
            if old_count > 0:
                self._guard(temp)
                require_selection_count(client, old_count)
                client.checked_com("sel_delete")
            client.checked_com("sel_clear_feat")
            return self._product(temp, _GRID_TYPES, "网格")

    def _restore_partial_selection(self, selected: LayerSnapshot) -> None:
        client = self.client
        ref_filter = _selection_ref_filter(selected)
        popup_filter: Dict[str, str] = {
            "filter_name": "popup",
            "update_popup": "no",
            "feat_types": ref_filter["f_types"],
        }
        if ref_filter["polarity"] in ("positive", "negative"):
            popup_filter["polarity"] = ref_filter["polarity"]
        if ref_filter["include_syms"]:
            popup_filter["include_syms"] = ref_filter["include_syms"]
        client.checked_com("filter_reset", filter_name="popup")
        try:
            client.checked_com("filter_set", **popup_filter)
            client.checked_com("sel_ref_feat", layers=self.selection_mirror, **ref_filter)
        finally:
            cleanup_command(client, self.errors, "复位选区过滤器", "filter_reset", filter_name="popup")
        if self.errors:
            raise RuntimeError("复位选区过滤器失败，已中止写回。")

    def _writeback(self, original: LayerSnapshot, selected: LayerSnapshot, output: str, types: str,
                   product: LayerSnapshot) -> None:
        client, work = self.client, self.work
        replace = not self.partial and self.action == "mesh_to_copper"
        retained = remaining_snapshot(original, selected)
        self._active()
        require_copper_targets(client, self.job, self.action, (work,))
        self._check_absent("恢复备份层", self.backup)
        try:
            self._copy_layer(work, self.backup)
            self._check_backup(self.backup, original)
        except _ERRORS as exc:
            detail = str(exc).strip() or type(exc).__name__
            raise RuntimeError(f"备份层 {self.backup} 未确认，请核对，已停止写回：{detail}") from exc
        verified = False
        try:
            if replace:
                self._check_source(original)
                if self._snapshot(output) != product:
                    raise RuntimeError(f"临时层 {output} 产物已变化。")
                self._active()
                self.attempted = True
                self._copy_layer(output, work)
            else:
                with stop_on_cleanup(self.errors), client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=not self.partial, strict_snapshot=True, errors=self.errors,
                ):
                    self._check_source(original)
                    if self.partial and get_select_count(client) == 0:
                        self._restore_partial_selection(selected)
                    self._check_selection(selected, partial=self.partial)
                    self.attempted = True
                    client.checked_com("sel_delete")

                self._append_product(output, types, retained, product,
                                     failure=f"临时层 {output} 产物已变化，已停止追加。")

            self._verify_result(retained, product, failure=f"{work} 写回图元复核不一致。")
            verified = True
        finally:
            # 未确认写回时，任何异常都不能把唯一的恢复副本当作加工层删除。
            if self.attempted and not verified:
                self._recovery_note(self.backup, original)
            else:
                self.releasable = original

    def run(self, threshold: str, grid: Dict[str, str]) -> None:
        with stop_on_cleanup(self.errors):
            try:
                self._active()
                source = self._capture(self.scratch[0])
                if source is None:
                    return
                product = self._to_copper(threshold) if self.action == "mesh_to_copper" else self._to_mesh(grid)
                self._writeback(*source, *product)
            finally:
                self._cleanup(self.backup)


def mesh_parameters(action: str, request: CopperRequest) -> Tuple[str, Dict[str, str]]:
    if action == "mesh_to_copper":
        threshold, _ = parse_positive_number(
            request.hole_threshold, DEFAULT_HOLE_THRESHOLD, "最大填孔阈值", max_value=HOLE_THRESHOLD_MAX,
        )
        return threshold, {}
    if action != "copper_to_mesh":
        raise ValueError(f"不支持的网格互转动作：{action}")
    width, width_val = parse_positive_number(
        request.grid_width, DEFAULT_GRID_WIDTH, "网格线宽", max_value=GRID_WIDTH_MAX,
    )
    spacing, spacing_val = parse_positive_number(
        request.grid_spacing, DEFAULT_GRID_SPACING, "网格步距", max_value=GRID_SPACING_MAX,
    )
    if spacing_val <= width_val:
        raise ValueError(f"网格步距必须大于网格线宽（当前步距 {spacing} µm，线宽 {width} µm）。")
    return "", _grid(width, spacing)


def run_mesh_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    mode: str,
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行网格互转动作（mesh_to_copper / copper_to_mesh），返回 (selected_count, attempted, failure)。"""
    if action not in ("mesh_to_copper", "copper_to_mesh"):
        return 0, False, f"不支持的网格互转动作：{action}"
    if mode not in (MODE_WHOLE, MODE_PARTIAL):
        return 0, False, f"不支持的执行模式：{mode}"

    if mode == MODE_PARTIAL:
        try:
            guard = _validate_partial_mode(client, layers)
        except (RuntimeError, OSError, EOFError, ValueError) as exc:
            return 0, False, str(exc).strip() or type(exc).__name__
        if guard:
            return 0, False, guard

    targets = normalize_layers(layers)
    if not targets:
        return 0, False, "请至少选择一个目标图层。"

    total = 0
    attempted = False
    try:
        threshold, grid = mesh_parameters(action, request)
        batch = [_Conversion(client, job, step, work, action, notes, errors, partial=mode == MODE_PARTIAL)
                 for work in targets]
        names = [name for item in batch for name in (*item.scratch, item.backup)]
        names.extend(item.selection_mirror for item in batch if item.partial)
        validate_command_tokens(job, step, *targets, *names)
        matrix = require_copper_targets(client, job, action, targets)
        ensure_layers_absent(client, job, names, "互转临时层或备份层", matrix=matrix)
        for item in batch:
            try:
                item.run(threshold, grid)
            finally:
                total += item.count
                attempted |= item.attempted
    except _ERRORS as exc:
        return total, attempted, str(exc).strip() or type(exc).__name__
    return total, attempted, ""


# 单只处理铜皮工具：圆滑铜皮（smooth_copper）。
#
# 采用“先复制加工、确认非空后再移出原层铜皮至隔离备份层并写回”的不丢铜设计：
# - 加工阶段完全在独立临时层（xytd_smt_tmp_<layer>）上执行，任一步异常时原层零改动；
# - 写回阶段先将原层 surface 移入独立备份层（xytd_smt_bak_<layer>），仅在确认新圆滑铜皮
#   成功写回并复核一致后才清理备份层；写回中途失败时绝不删除备份层，并在报错与备注中明确提示。
SMOOTH_MODE_SIZES: Dict[str, str] = {
    "small": "100",
    "medium": "200",
    "large": "300",
}

_SMOOTH_FILL_TEMPLATE = {
    key: CROSS_FILL[key] for key in (
        "type", "origin_type", "solid_type", "std_type", "min_brush", "use_arcs", "symbol",
        "dx", "dy", "std_angle", "std_indent", "break_partial", "cut_prims", "outline_draw", "outline_invert",
    )
}


_RESULT_TYPES = "surface;line;arc;pad"


def build_smooth_fill_params(size: str) -> Dict[str, str]:
    """按录制口径构造圆滑铜皮交叉填充参数（线宽/步距/外框均为 S）。"""
    return dict(_SMOOTH_FILL_TEMPLATE, std_line_width=size, std_step_dist=size, outline_width=size)


def smooth_parameters(request: CopperRequest) -> Tuple[str, str]:
    """校验圆滑模式枚举并返回 (mode, size_um)。"""
    mode = (request.smooth_mode or DEFAULT_SMOOTH_MODE).strip()
    size = SMOOTH_MODE_SIZES.get(mode)
    if size is None:
        raise ValueError(f"圆滑铜皮模式无效（仅支持 small / medium / large）：{mode}")
    return mode, size


@dataclass
class _SmoothLayer(CopperLayer):
    """单层圆滑铜皮状态机：隔离加工、验证产物、备份移出与安全写回。"""

    @property
    def temp(self) -> str:
        return f"xytd_smt_tmp_{self.work}"

    @property
    def backup(self) -> str:
        return f"xytd_smt_bak_{self.work}"

    def _capture(self) -> Optional[Tuple[LayerSnapshot, LayerSnapshot]]:
        client, work = self.client, self.work
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            work, work_layer=work, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._active()
            count = select_features(client, "surface")
            if not count:
                self.notes.append(f"图层 {work} 无可圆滑铜皮（surface），已跳过。")
                return None
            original = self._snapshot(work)
            selected = self._snapshot(work, selection_count=count)
            if not same_snapshot(selected, surface_snapshot(original)):
                raise RuntimeError(f"图层 {work} 选区与 surface 图元不符，已停止圆滑。")
            self._guard(work)
            self._check_absent("圆滑临时层", self.temp)
            require_selection_count(client, count)
            self.temps.append(self.temp)
            client.checked_com("sel_copy_other", target_layer=self.temp, **COPY_OTHER)
            if not same_snapshot(self._snapshot(self.temp), selected):
                raise RuntimeError(f"图层 {work} 复制到临时层 {self.temp} 后图元不一致，已停止圆滑。")
            self.count = count
            return original, selected

    def _smooth(self, size: str) -> LayerSnapshot:
        client = self.client
        fill = build_smooth_fill_params(size)
        with stop_on_cleanup(self.errors), client.isolated_layer_scope(
            self.temp, work_layer=self.temp, clear_selection=True, restore_state=True,
            strict_snapshot=True, errors=self.errors,
        ):
            self._guard(self.temp)
            client.checked_com("fill_params", **fill)
            client.checked_com("sel_fill")
            client.checked_com("sel_resize", size=size, corner_ctl="no")
            client.checked_com("sel_contourize", **CONTOURIZE)
            client.checked_com("sel_resize", size=f"-{size}", corner_ctl="no")
            client.checked_com("sel_clear_feat")
            out_count = select_features(client, _RESULT_TYPES)
            if not out_count:
                raise RuntimeError(f"临时层 {self.temp} 未生成有效圆滑铜皮，已中止写回以保护原层 {self.work}。")
            product = self._snapshot(self.temp)
            if out_count != product.count:
                raise RuntimeError(f"临时层 {self.temp} 存在未选中的圆滑产物，已停止写回。")
            return product

    def _writeback(self, original: LayerSnapshot, selected: LayerSnapshot, product: LayerSnapshot) -> None:
        client, work = self.client, self.work
        retained = remaining_snapshot(original, selected)
        self._active()
        matrix = require_copper_targets(client, self.job, "smooth_copper", (work,))
        ensure_layers_absent(client, self.job, (self.backup,), "圆滑备份层", matrix=matrix)

        try:
            with stop_on_cleanup(self.errors), client.isolated_layer_scope(
                work, work_layer=work, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=self.errors,
            ):
                self._check_source(original)
                self._check_selection(selected)
                self._check_absent("圆滑备份层", self.backup)
                require_selection_count(client, selected.count)
                self.attempted = True
                client.checked_com("sel_move_other", target_layer=self.backup, **MOVE_OTHER)

            self._check_backup(self.backup, selected)

            self._append_product(self.temp, _RESULT_TYPES, retained, product,
                                 failure=f"临时层 {self.temp} 产物已变化，已停止写回。")
            self._verify_result(retained, product, failure=f"{work} 写回圆滑铜皮复核不一致。")
        except _ERRORS as exc:
            if not self.attempted:
                raise
            status = self._recovery_note(self.backup, selected)
            detail = str(exc).strip() or type(exc).__name__
            raise RuntimeError(f"{detail}（{status}）") from exc
        self.releasable = selected

    def run(self, size: str) -> None:
        with stop_on_cleanup(self.errors):
            try:
                self._active()
                captured = self._capture()
                if captured is None:
                    return
                product = self._smooth(size)
                self._writeback(*captured, product)
            finally:
                self._cleanup(self.backup)


def run_smooth_action(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行圆滑铜皮（smooth_copper），返回 (selected_count, attempted, failure)。"""
    try:
        _, size = smooth_parameters(request)
    except ValueError as exc:
        return 0, False, f"参数设置错误：{exc}"

    targets = normalize_layers(layers)
    if not targets:
        return 0, False, "请至少指定一个目标信号层。"

    total = 0
    attempted = False
    try:
        batch = [_SmoothLayer(client, job, step, work, "smooth_copper", notes, errors) for work in targets]
        reserved = [name for item in batch for name in (item.temp, item.backup)]
        validate_command_tokens(job, step, *targets, *reserved)
        matrix = require_copper_targets(client, job, "smooth_copper", targets)
        ensure_layers_absent(client, job, reserved, "圆滑临时层或备份层", matrix=matrix)
        for item in batch:
            try:
                item.run(size)
            finally:
                total += item.count
                attempted |= item.attempted
    except _ERRORS as exc:
        return total, attempted, str(exc).strip() or type(exc).__name__
    return total, attempted, ""
