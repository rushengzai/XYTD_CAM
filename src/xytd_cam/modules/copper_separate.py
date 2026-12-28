"""单只处理铜皮工具：铜皮分离组（线性铜皮分离、Surface铜皮分离）。"""

from __future__ import annotations

from collections import Counter
from typing import Callable, List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, info_lines
from xytd_cam.modules.copper_common import (
    MOVE_OTHER,
    REF_FEAT_COVER_LINE_ARC,
    clean_suffix,
    cleanup_command,
    ensure_layers_absent,
    get_select_count,
    normalize_layers,
    present_layers,
    require_copper_targets,
    require_empty_steps,
    require_selection_count,
    stop_on_cleanup,
    validate_command_tokens,
    verify_active_context,
    verify_write_scope,
)
from xytd_cam.modules.copper_dfm import format_dfm_params, linear_output_names, require_fresh_matrix, run_profile_checklist
from xytd_cam.modules.copper_rules import separation_suffix
from xytd_cam.modules.copper_writeback import CopperLayer, remaining_snapshot
from xytd_cam.modules.origin_contours import Edge
from xytd_cam.modules.origin_snapshots import (
    LayerDigest, LayerSnapshot, _geometry_polarity, layer_snapshot_from_lines, snapshot_digest,
)
from xytd_cam.ui.contracts import CopperRequest, LayerMeta

FILL_TO_OUTLINE_CHECKLIST = "valor_dfm_fill_to_outline"

__all__ = [
    "FILL_TO_OUTLINE_CHECKLIST",
    "build_fill_to_outline_params",
    "run_separate_action",
    "separation_suffix",
]


def build_fill_to_outline_params(suffix: str) -> str:
    """构造 valor_dfm_fill_to_outline 的外层双括号参数串。"""
    cleaned = clean_suffix(suffix, max_len=10)
    return format_dfm_params((
        ("pp_layers", ".affected"),
        ("pp_suffix", cleaned),
        ("pp_clean_pinholes", "No"),
        ("pp_size", "76.2"),
        ("pp_brk_surface", "No"),
    ))


def _check_outline_layers(
    client: GenesisClient, job: str, step: str, action: str, layer: str, out_layer: str,
) -> None:
    matrix = require_copper_targets(client, job, action, (layer,))
    if not present_layers(client, job, (out_layer,), matrix=matrix):
        raise RuntimeError(f"输出层 {out_layer} 已不存在，已停止处理原层 {layer} 的线弧。")
    verify_write_scope(client, job, step, (layer,), work=layer)


def _linear_symbols(data: LayerSnapshot):
    for signature, points in data.geometry:
        record = signature[0]
        arc = record[0] == "A"
        fields, separator, attributes = (record[1] if len(record) > 1 else "").partition(";")
        parts = fields.split()
        if (len(parts) < (4 if arc else 3) or parts[1] not in ("P", "N")
                or (arc and parts[-1] not in ("Y", "N"))):
            raise RuntimeError("线弧回读缺少符号、极性或方向，无法核对中心线。")
        edge = Edge(points[:2], points[2:4], points[4:] if arc else None, arc and parts[-1] == "Y",
                    parts[1] == "N")
        # 反向录入的弧同时交换端点和方向。圆心不变，整圆保留原方向。
        if edge.a > edge.b:
            edge = edge.reverse()
        metadata = (tuple(parts[2:-1] if arc else parts[2:]), separator + attributes)
        yield (edge, metadata), parts[0]


def _changed_linear_symbol(original: LayerSnapshot, output: LayerSnapshot) -> tuple[str, str] | None:
    """仅识别整层中心线与极性逐条相同却换了符号的产物，不作为几何等效或放行依据。"""
    if not original.count or original.count != output.count:
        return None
    if any(item[0][0][0] not in ("L", "A") for data in (original, output) for item in data.geometry):
        return None
    before, after = Counter(_linear_symbols(original)), Counter(_linear_symbols(output))
    if before == after:
        return None
    lost, gained = before - after, after - before
    old = Counter((edge, symbol) for (edge, _), symbol in lost.elements())
    new = Counter((edge, symbol) for (edge, _), symbol in gained.elements())
    if Counter(edge for edge, _ in old.elements()) != Counter(edge for edge, _ in new.elements()):
        return None
    # 同位置同极性的重叠线可能彼此换用符号。保留属性对应关系，避免被其他位置的属性变化掩盖。
    lost_keys = Counter(key for key, _ in lost.elements())
    gained_keys = Counter(key for key, _ in gained.elements())
    for key, symbol in lost:
        if lost_keys[key] == gained_keys[key]:
            return symbol, next(value for match, value in gained if match == key)
    if old != new:
        edge, symbol = next(iter(old - new))
        return symbol, next(value for match, value in new - old if match == edge)
    return None


def _cutout_kind(original: LayerSnapshot) -> str:
    """只识别原图已明确的负片与面内孔，不从输出的正面数或轮廓闭合推断孔洞保留。"""
    for item in original.geometry:
        signature = item[0]
        if _geometry_polarity(item) == "N":
            return "负 PAD" if signature[0][0] == "P" else "负片图元"
        if signature[0][0] == "S" and any(
            row[0] == "OB" and len(row) > 1 and row[1].partition(";")[0].strip() == "H" for row in signature
        ):
            return "面内孔"
    return ""


def _linear_digest(
    client: GenesisClient, job: str, step: str, output: str, *, original: LayerSnapshot | None = None,
) -> LayerDigest:
    """完整输出仅允许面、线、弧。不能凭非空选区接受夹带其他图元的参考层。"""
    verify_active_context(client, job, step, check_step=True)
    entity = f"{job}/{step}/{output}"
    hist = client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
    with info_lines(client, f"-t layer -e {entity} -d FEATURES", units="mm") as lines:
        data = layer_snapshot_from_lines(lines, entity)
    counts = Counter(item[0][0][0] for item in data.geometry)
    allowed = counts["L"] + counts["A"] + counts["S"]
    if allowed != data.count:
        raise RuntimeError(f"无法确认输出层 {output}，面、线、弧仅占 {allowed}/{data.count}，"
                           "含焊盘、文字或其他非目标图元，已停止分离。")
    expected = {"total": data.count, "line": counts["L"], "arc": counts["A"], "surf": counts["S"],
                "pad": 0, "text": 0}
    for key, value in expected.items():
        if hist.get("gFEAT_HIST" + key) != str(value):
            raise RuntimeError(f"无法确认输出层 {output}，{key} 统计与图元回读不一致，已停止分离。")
    digest = snapshot_digest(data)
    if original is not None and data.count:
        try:
            changed = _changed_linear_symbol(original, data)
        except RuntimeError as exc:
            raise RuntimeError(f"无法确认输出层 {output}：{exc}") from exc
        if changed:
            raise RuntimeError(
                f"输出层 {output} 与原层的 {data.count} 条线弧中心线和极性相同，但符号发生变化"
                f"（{changed[0]} → {changed[1]}），存在改宽风险，已保留产物并停止分离。"
            )
        cutout = _cutout_kind(original)
        if cutout and digest != snapshot_digest(original):
            raise RuntimeError(
                f"原层含{cutout}，输出层 {output} 与原图不一致，无法核实孔洞及掏空区域是否保留，"
                "已停止分离。请核对原层和产物的极性与边界。"
            )
    return digest


def _remove_empty_output(
    client: GenesisClient, job: str, step: str, output: str, snapshot: Sequence[LayerMeta],
    notes: List[str], errors: List[str],
) -> None:
    require_empty_steps(client, job, step, output, include_current=True)
    verify_active_context(client, job, step, check_step=True)
    require_fresh_matrix(client, job, snapshot)
    if cleanup_command(client, errors, f"清理空输出层 {output}", "delete_layer", layer=output):
        require_fresh_matrix(client, job, tuple(row for row in snapshot if row.name != output))
        notes.append(f"已清理空输出层：{output}")


class _LinearSource(CopperLayer):
    """以检查表运行前的原图为基准，回删只允许移除同一批选中线弧。"""

    original: LayerSnapshot
    baseline: LayerDigest

    def capture(self) -> None:
        self._active()
        self.original = self._snapshot(self.work)
        self.baseline = snapshot_digest(self.original)

    def verify_source(self) -> None:
        self._active()
        if self._digest(self.work) != self.baseline:
            raise RuntimeError(f"原层 {self.work} 图元已变化，已停止分离。")

    def _select_covered(
        self, output: str, verify_reference: Callable[[], None], matrix: Sequence[LayerMeta],
    ) -> tuple[int, LayerSnapshot]:
        verify_reference()
        self.client.checked_com("sel_ref_feat", layers=output, **REF_FEAT_COVER_LINE_ARC)
        count = get_select_count(self.client)
        # 参考复核会查询多个 Step。先锁定实际选区，避免查完后认领等量换入的图元。
        selected = self._snapshot(self.work, selection_count=count) if count else None
        verify_reference()
        self.verify_source()
        if selected is None:
            if get_select_count(self.client):
                raise RuntimeError(f"原层 {self.work} 选区数量已变化，已停止分离。")
            return 0, self.original
        if any(item[0][0][0] not in ("L", "A") for item in selected.geometry):
            raise RuntimeError(f"原层 {self.work} 回删选区含非线弧图元，已停止分离。")
        try:
            retained = remaining_snapshot(self.original, selected)
            require_selection_count(self.client, count)
            if self._digest(self.work, selection_count=count) != snapshot_digest(selected):
                raise RuntimeError("选中图元已变化。")
            # 导出选区同样会耗时。读完后复核编辑页、工作层、影响层和矩阵，再紧贴删除查数量。
            self._guard(self.work)
            require_fresh_matrix(self.client, self.job, matrix)
            require_selection_count(self.client, count)
        except (OSError, RuntimeError, EOFError, ValueError) as exc:
            raise RuntimeError(f"原层 {self.work} 回删前复核失败：{exc}") from exc
        return count, retained

    def remove_covered(
        self, output: str, verify_reference: Callable[[], None], matrix: Sequence[LayerMeta],
    ) -> int:
        with stop_on_cleanup(self.errors), self.client.isolated_layer_scope(
            self.work, work_layer=self.work, clear_selection=True,
            restore_state=True, strict_snapshot=True, errors=self.errors,
        ):
            count, retained = self._select_covered(output, verify_reference, matrix)
            if not count:
                return 0
            self.client.checked_com("sel_delete")
            try:
                verify_reference()
                if self._digest(self.work) != snapshot_digest(retained):
                    raise RuntimeError("剩余图元与预期不符。")
                self._active()
            except (OSError, RuntimeError, EOFError, ValueError) as exc:
                raise RuntimeError(f"原层 {self.work} 回删后复核失败，已停止处理，请核对现场：{exc}") from exc
            return count


def _run_linear_separate(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    suffix: str,
    notes: List[str],
    errors: List[str],
    matrix: Sequence[LayerMeta],
) -> Tuple[int, bool, str]:
    params = build_fill_to_outline_params(suffix)
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix
            source = _LinearSource(client, job, step, layer, "linear_separate", notes, errors)
            source.capture()

            # 阶段 A：单层隔离下运行 valor_dfm_fill_to_outline 生成线性铜皮层
            expected = list(matrix)
            initial: LayerDigest | None = None

            def capture() -> None:
                nonlocal initial
                initial = _linear_digest(client, job, step, out_layer, original=source.original)

            def before_backup_delete(_name: str) -> None:
                source.verify_source()
                if initial is not None and _linear_digest(client, job, step, out_layer) != initial:
                    raise RuntimeError(f"输出层 {out_layer} 图元已变化，已保留备份。")

            with stop_on_cleanup(errors):
                _, layer_attempted, failure = run_profile_checklist(
                    client, job, step, "linear_separate", (layer,), FILL_TO_OUTLINE_CHECKLIST,
                    params, notes, errors, output_layer=out_layer, linear_matrix=expected, capture_output=capture,
                    before_backup_delete=before_backup_delete,
                )
                attempted = attempted or layer_attempted
                if failure:
                    raise RuntimeError(failure)

            # 阶段 B：核验产出层；有图元则保留并移除原层被包络线/弧，无图元则清理空层
            source.verify_source()
            snapshot = require_fresh_matrix(client, job, expected)
            if not present_layers(client, job, (out_layer,), matrix=snapshot):
                notes.append(f"{layer}：未识别到线性铺铜，已跳过")
                continue

            with stop_on_cleanup(errors), client.isolated_layer_scope(
                out_layer, work_layer=out_layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat",
                    operation="select",
                    feat_types="surface;line;arc",
                    include_syms="",
                )
                out_count = get_select_count(client)

            if initial is None or initial.count != out_count:
                raise RuntimeError(f"无法确认输出层 {out_layer}，选区数量与检查表产出不符，已停止分离。")
            if out_count == 0:
                with stop_on_cleanup(errors):
                    if _linear_digest(client, job, step, out_layer) != initial:
                        raise RuntimeError(f"输出层 {out_layer} 已变化，已停止清理。")
                    source.verify_source()
                    _remove_empty_output(client, job, step, out_layer, snapshot, notes, errors)
                notes.append(f"{layer}：未识别到线性铺铜（输出层 {out_layer} 为空），已跳过")
                continue

            def verify_reference() -> None:
                try:
                    verify_active_context(client, job, step, check_step=True)
                    require_empty_steps(client, job, step, out_layer)
                    if _linear_digest(client, job, step, out_layer) != initial:
                        raise RuntimeError("图元已变化，已停止分离。")
                    _check_outline_layers(client, job, step, "linear_separate", layer, out_layer)
                    require_fresh_matrix(client, job, snapshot)
                except (OSError, RuntimeError, EOFError, ValueError) as exc:
                    detail = str(exc).strip() or type(exc).__name__
                    raise RuntimeError(f"输出层 {out_layer} 参考复核失败：{detail}") from exc

            removed = source.remove_covered(out_layer, verify_reference, snapshot)
            matrix = snapshot
            selected_count += out_count
            if removed > 0:
                notes.append(
                    f"{layer} -> {out_layer}：分离保留 {out_count} 个线性铜皮图元，原层移除 {removed} 个被包络线/弧"
                )
            else:
                notes.append(
                    f"{layer} -> {out_layer}：分离保留 {out_count} 个线性铜皮图元，原层无被包络线/弧"
                )
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return selected_count, attempted, str(exc).strip() or type(exc).__name__

    return selected_count, attempted, ""


def _run_surface_separate(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    suffix: str,
    outline: bool,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix
            with stop_on_cleanup(errors), client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat",
                    operation="select",
                    feat_types="surface",
                    include_syms="",
                )
                count = get_select_count(client)
                if count == 0:
                    notes.append(f"{layer}：未找到 surface 图元，已跳过")
                    continue

                matrix = require_copper_targets(client, job, "surface_separate", (layer,))
                ensure_layers_absent(client, job, (out_layer,), "目标铜皮层", matrix=matrix)
                verify_write_scope(client, job, step, (layer,), work=layer)
                require_fresh_matrix(client, job, matrix)
                require_selection_count(client, count)
                attempted = True
                client.checked_com("sel_move_other", target_layer=out_layer, **MOVE_OTHER)
                selected_count += count

                if outline:
                    client.checked_com("sel_clear_feat")
                    client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                    outline_count = get_select_count(client)
                    if outline_count > 0:
                        _check_outline_layers(client, job, step, "surface_separate", layer, out_layer)
                        require_selection_count(client, outline_count)
                        client.checked_com("sel_move_other", target_layer=out_layer, **MOVE_OTHER)
                        notes.append(
                            f"{layer} -> {out_layer}：移出 {count} 个 surface 图元及 {outline_count} 个被包络外框线/弧"
                        )
                    else:
                        notes.append(f"{layer} -> {out_layer}：移出 {count} 个 surface 图元（无被包络外框线/弧）")
                else:
                    notes.append(f"{layer} -> {out_layer}：移出 {count} 个 surface 图元")
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return selected_count, attempted, str(exc).strip() or type(exc).__name__

    return selected_count, attempted, ""


def run_separate_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行铜皮分离组动作（linear_separate / surface_separate）。"""
    if action not in ("linear_separate", "surface_separate"):
        return 0, False, f"不支持的铜皮分离动作：{action}"

    target_layers = normalize_layers(layers)
    if not target_layers:
        return 0, False, "未指定目标图层。"

    try:
        suffix = separation_suffix(request.suffix, target_layers)
    except ValueError as exc:
        return 0, False, f"参数设置错误：{exc}"

    try:
        matrix = require_copper_targets(client, job, action, target_layers)
        if action == "linear_separate":
            backups = tuple(layer + "+++" for layer in target_layers)
            outputs = tuple(name for layer in target_layers for name in linear_output_names(layer, suffix))
            reserved = set()
            for name in (*outputs, *backups):
                if name.casefold() in reserved:
                    raise ValueError(f"线性铜皮输出层或备份层名称冲突：{name}。请调整后缀或选层。")
                reserved.add(name.casefold())
            ensure_layers_absent(client, job, backups, "DFM 备份层", matrix=matrix)
        else:
            outputs = tuple(layer + suffix for layer in target_layers)
        ensure_layers_absent(client, job, outputs, "目标铜皮层", matrix=matrix)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return 0, False, str(exc).strip() or type(exc).__name__

    if action == "linear_separate":
        return _run_linear_separate(client, job, step, target_layers, suffix, notes, errors, matrix)
    return _run_surface_separate(client, job, step, target_layers, suffix, bool(request.outline), notes, errors)
