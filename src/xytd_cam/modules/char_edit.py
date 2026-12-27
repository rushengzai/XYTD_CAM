"""字符编辑（char_edit）：将当前工作层选中文字重建为圆点阵列字符。

核心安全与工艺保障：
1. 实时校验活动工单/Step 并动态读取当前活动工作层（get_work_layer），杜绝连续框选串层。
2. 完整解析 Genesis ``info -d FEATURES``（剥离可选图元序号，提取线段起终点、弧段极值与轮廓顶点）。
3. 基于几何连通组件（Union-Find）与主轴投影重叠进行 X/Y 方向字符聚类，支持 0.8mm 密排与竖排文字。
4. 原字备份（orig）与打散换圆点（src -> stage）彻底分离，不叠加原文字、不建无用临时层。
5. 逐字符先清选区（sel_clear_feat）再精确框选与选区数量核验，分别单次缩放与防碰撞序精准位移重排。
6. 使用唯一隔离临时层名（origin_common.temporary_names），以 mode="cover" 精准删除原字，
   所有高危选区写命令均置于 isolated_layer_scope 内，收尾清理失败绝不返回 ok=True。
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, info_lines
from xytd_cam.modules.origin_common import require_active, temporary_names
from xytd_cam.modules.origin_snapshots import (
    LayerDigest,
    LayerSnapshot,
    layer_digest_from_lines,
    layer_snapshot,
    layer_snapshot_from_lines,
    snapshot_digest,
    snapshot_digest_chain,
)
from xytd_cam.ui.contracts import (
    CharEditContext,
    CharEditRequest,
    CharEditResult,
)

from .char_arrange import _CharArrangeMixin, _parse_count, _snapshots_match_rotated
from .char_features import (
    _ARC_EPS, _arc_points, _bbox_from_points, bounds_of, DEFAULT_DOT_DIAMETER, DEFAULT_HEIGHT,
    _DEFAULT_SELECT_PAD, DEFAULT_SPACING, _detect_arc_cw, dot_symbol, _FEATURE_LINE_RE, _FeatureGeom,
    _MIN_SELECT_PAD, _parse_feature_geoms, _parse_text_metas, parse_feature_points, _parse_floats,
    rotate_coords_cw, scale_for_char, _TEMP_KINDS, VALID_DIRECTIONS, validate_params,
)
from .char_boxes import (
    _char_boxes_from_features, _CharBox, _Components, _geometry_pairs, _geoms_connected,
    _group_uniform_scale, _merge_split_strokes, _nearby_pairs, _plan_rearrange_moves,
    _point_to_segment_dist, _safe_select_rect, _scale_box, _segment_to_segment_dist,
    _segments_intersect, _union_boxes,
)
from .char_groups import _CharGroupPlan, plan_char_groups


logger = logging.getLogger(__name__)


def _retained_features(original: LayerSnapshot, selected: LayerSnapshot) -> LayerSnapshot:
    """有重叠同形图元且仅选中其中一部分时，cover 无法唯一确定原字。"""
    available = Counter(original.geometry)
    remove = Counter(selected.geometry)
    if any(available[item] != count for item, count in remove.items()):
        raise RuntimeError("原字选区与工作层不一致或包含无法区分的重叠图元。")
    kept = tuple(item for item in original.geometry if item not in remove)
    return LayerSnapshot(len(kept), kept)


class CharEditService(_CharArrangeMixin):
    """字符编辑后端：安全操作 Genesis 当前活动工作层选区。"""

    def __init__(
        self,
        client: GenesisClient,
        job: Optional[str] = None,
        step: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step

    def load_context(self, step: Optional[str] = None) -> CharEditContext:
        client = self._client
        job, active_step = client.resolve_context(
            self._job,
            step or self._step,
            error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
        )
        resolved_step, steps = GenesisClient.resolve_step_context(
            client, job, active_step, preferred=step or "",
        )
        layers = client.list_layers(job)
        status_w, raw_work = client.com("get_work_layer")
        work_layer = raw_work.strip() if status_w == "0" else ""
        if work_layer:
            name_map = {layer.name.casefold(): layer.name for layer in layers}
            work_layer = name_map.get(work_layer.casefold(), work_layer)
        status_c, raw_count = client.com("get_select_count")
        selected = _parse_count(raw_count) if status_c == "0" else 0
        return CharEditContext(
            job=job,
            step=resolved_step,
            layers=tuple(layers),
            steps=tuple(steps),
            work_layer=work_layer,
            selected_count=selected,
        )

    def _create_temp_layer(self, layer: str) -> None:
        self._client.checked_com(
            "create_layer",
            ins_layer="",
            layer=layer,
            context="misc",
            polarity="positive",
            type="signal",
        )

    def _copy_layer(self, source: str, target: str) -> None:
        """将 source 层全部图元复制到 target 层，退出时取消 source 影响态。"""
        com = self._client.checked_com
        com("clear_layers")
        com("affected_layer", affected="no", mode="all")
        com("affected_layer", affected="yes", mode="single", name=source)
        com("sel_clear_feat")
        if com("get_affect_layer").strip().casefold() != source.casefold():
            raise RuntimeError(f"无法确认复制源层 {source}，已停止操作。")
        com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        com("affected_layer", affected="no", mode="single", name=source)

    def _allocate_temp_layers(self, job: str) -> Tuple[str, str, str]:
        src, stage, orig = temporary_names(self._client, job, _TEMP_KINDS)
        return src, stage, orig

    def _require_isolated(self, job: str, step: str, layer: str) -> None:
        require_active(self._client, job, step)
        work, affected = self._client.get_editor_layer_state(strict=True)
        if work.casefold() != layer.casefold() or tuple(n.casefold() for n in affected) != (layer.casefold(),):
            raise RuntimeError(f"工作层或影响层与 {layer} 不符，已停止操作。")

    def _snapshot(self, base: str, layer: str, selected: Optional[int] = None) -> LayerSnapshot:
        entity = f"{base}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selected is not None else "")
        with info_lines(self._client, args, units="mm") as lines:
            snapshot = layer_snapshot_from_lines(lines, entity)
        if selected is None:
            selected = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if str(snapshot.count) != str(selected):
            raise RuntimeError(f"{entity} 图元数量与回读不一致，已停止操作。")
        return snapshot

    def _digest(self, base: str, layer: str, selected: Optional[int] = None) -> LayerDigest:
        entity = f"{base}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES" + (" -o select" if selected is not None else "")
        with info_lines(self._client, args, units="mm") as lines:
            digest = layer_digest_from_lines(lines, entity)
        if selected is None:
            selected = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if str(digest.count) != str(selected):
            raise RuntimeError(f"{entity} 图元数量与回读不一致，已停止操作。")
        return digest

    def _check_temp(self, base: str, layer: str, expected: LayerDigest, role: str, temps: List[str]) -> None:
        """临时层发生变化或读不到时，不能再凭创建时的同名记录清理。"""
        try:
            if self._digest(base, layer) != expected:
                raise RuntimeError("图元与快照不一致")
        except (RuntimeError, ValueError, OSError, EOFError) as exc:
            temps.remove(layer)
            raise RuntimeError(f"{role} {layer} 未通过复核，已停止操作并跳过该层清理：{exc}") from exc

    def _apply_symbol_to_strokes(
        self,
        job: str,
        step: str,
        layer: str,
        symbol: str,
        has_surface: bool,
        errors: List[str],
    ) -> None:
        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(job, step, layer)
            if has_surface:
                com("filter_reset", filter_name="popup")
                com("filter_set", filter_name="popup", update_popup="no", feat_types="line;pad;arc")
                com(
                    "filter_area_end",
                    filter_name="popup",
                    operation="select",
                    area_type="none",
                    inside_area="no",
                    intersect_area="no",
                )
                com("sel_change_sym", symbol=symbol, reset_angle="no")
                com("sel_clear_feat")
                com("filter_reset", filter_name="popup")
            else:
                com("sel_change_sym", symbol=symbol, reset_angle="no")

    def run(self, request: CharEditRequest) -> CharEditResult:
        job = (request.job or "").strip()
        step = (request.step or "").strip()
        if not (job and step):
            return CharEditResult(False, message="请提供有效的工单与 Step。")

        error = validate_params(request.height, request.dot_diameter, request.spacing, request.direction)
        if error:
            return CharEditResult(False, work_layer=(request.work_layer or "").strip(), message=error)

        direction = request.direction.strip().upper()
        symbol = dot_symbol(request.dot_diameter)
        client = self._client
        com = client.checked_com
        cleanup_errors: List[str] = []
        created_temps: List[str] = []
        replacement_pending = False
        work = ""
        processed = 0

        try:
            # 1) 实时校验活动工单/Step 并动态读取当前活动工作层（彻底杜绝连续框选串层）。
            live_job, live_step = client.get_active_context(live=True)
            if (live_job.casefold(), live_step.casefold()) != (job.casefold(), step.casefold()):
                return CharEditResult(
                    False,
                    work_layer="",
                    message=(
                        f"活动料号或 Step 已切换（当前为 {live_job}/{live_step}，"
                        f"窗体为 {job}/{step}），已停止操作，请刷新或切回对应 Step。"
                    ),
                )

            raw_work = com("get_work_layer").strip()
            if not raw_work:
                return CharEditResult(
                    False,
                    work_layer="",
                    message="未检测到当前活动工作层，请先在 Genesis 设定工作层并选中文字。",
                )

            layer_map = {layer.name.casefold(): layer.name for layer in client.list_layers(job)}
            work = layer_map.get(raw_work.casefold(), "")
            if not work:
                return CharEditResult(
                    False,
                    work_layer=raw_work,
                    message=f"当前活动工作层 {raw_work} 不在料号 {job} 矩阵中，请刷新后重试。",
                )

            # 2) 在不破坏用户选区的前提下校验选区数量。
            selected = _parse_count(com("get_select_count"))
            if selected <= 0:
                return CharEditResult(
                    False,
                    work_layer=work,
                    message=f"工作层 {work} 当前未选中任何文字，请先在 Genesis 中框选一组文字。",
                )

            # 3) 分配独立临时层名（src / stage / orig，绝不使用固定前缀，也无无用 unit 死层）。
            src, stage, orig = self._allocate_temp_layers(job)
            base = f"{job}/{step}"

            def check_page():
                require_active(client, job, step)

            with client.metric_units(cleanup_errors, guard=check_page):
                with client.preserve_editor_state(
                    cleanup_errors, guard=check_page, strict_snapshot=True,
                ):
                    try:
                        original = self._snapshot(base, work)
                        selected_raw = client.do_info_text(
                            f"-t layer -e {base}/{work} -d FEATURES -o select",
                            units="mm",
                        )
                        text_metas = _parse_text_metas(selected_raw)
                        selected_copy = layer_snapshot(selected_raw, f"{base}/{work}")
                        if selected_copy.count != selected:
                            raise RuntimeError(f"{base}/{work} 选区图元数量与回读不一致，已停止操作。")
                        selected_digest = snapshot_digest(selected_copy)
                        retained = _retained_features(original, selected_copy)
                        # 4) 先创建临时层（此步前绝不 clear_layers，保留用户在 Genesis 框选的选区）。
                        for temp_layer in (src, stage, orig):
                            self._create_temp_layer(temp_layer)
                            created_temps.append(temp_layer)

                        # 5) 首次复制：直接将用户框选选区复制到 src；再将未打散原字备份到 orig。
                        #    严禁将未打散原字拷入 stage！
                        require_active(client, job, step)
                        if (com("get_work_layer").strip().casefold() != work.casefold()
                                or _parse_count(com("get_select_count")) != selected):
                            raise RuntimeError("工作层或选区已变化，已停止复制。")
                        com("sel_copy_other", dest="layer_name", target_layer=src, invert="no", size=0)
                        if self._digest(base, src) != selected_digest:
                            raise RuntimeError("选区复制不一致，已停止加工。")
                        self._copy_layer(src, orig)

                        # 6) 在隔离作用域内打散原文字；加工期先换极细符号 r10 防密排粗 D 码中间态粘连，
                        #    完整保留 surface 实体，待全部缩放与间距拉开后再统一换回目标 D 码。
                        with client.isolated_layer_scope(
                            src, work_layer=src, clear_selection=True, restore_state=False,
                            errors=cleanup_errors,
                        ):
                            self._require_isolated(job, step, src)
                            com("sel_break")
                            broken_geoms = _parse_feature_geoms(
                                client.do_info_text(f"-t layer -e {base}/{src} -d FEATURES", units="mm")
                            )
                            has_stroke = any(g.kind in ("L", "A", "P", "T", "B") for g in broken_geoms)
                            has_surface = any(g.kind == "S" for g in broken_geoms)

                        work_diameter = min(0.01, request.dot_diameter)
                        work_symbol = dot_symbol(work_diameter) if request.dot_diameter > 0.01 else symbol
                        work_radius = work_diameter / 2.0
                        if has_stroke:
                            self._apply_symbol_to_strokes(
                                job, step, src, work_symbol, has_surface, cleanup_errors,
                            )

                        # 7) 自动拆分组并识别每组角度与排向，逐组隔离加工与复核。
                        src_text = client.do_info_text(f"-t layer -e {base}/{src} -d FEATURES", units="mm")
                        src_snapshot = layer_snapshot(src_text, src)
                        plans = plan_char_groups(
                            src_text,
                            direction=direction,
                            dot_diameter=request.dot_diameter,
                            spacing=request.spacing,
                            text_metas=text_metas,
                        )
                        if not plans or not src_snapshot.count:
                            raise RuntimeError("未能从打散后的选中文字读取有效图元坐标，无法重建字符。")

                        if len(plans) == 1:
                            self._copy_layer(src, stage)
                            if self._digest(base, stage) != snapshot_digest(src_snapshot):
                                raise RuntimeError("打散图元与排版副本不一致，已中止。")
                            processed, product = self._process_group_layer(
                                request, base, stage, plans[0], cleanup_errors,
                                select_radius=work_radius,
                            )
                        else:
                            (grp_layer,) = temporary_names(client, job, ("cegrp",))
                            self._create_temp_layer(grp_layer)
                            created_temps.append(grp_layer)
                            src_geoms = _parse_feature_geoms(src_text)
                            stage_items = []
                            for idx, plan in enumerate(plans):
                                if idx > 0:
                                    self._clear_layer(job, step, grp_layer, cleanup_errors)
                                self._copy_layer(src, grp_layer)
                                if abs(plan.rotate_to_align_deg) >= 1e-4:
                                    self._rotate_layer(
                                        job, step, grp_layer, plan.rotate_to_align_deg,
                                        plan.anchor_x, plan.anchor_y, cleanup_errors,
                                    )
                                self._isolate_aligned_group(
                                    job, step, grp_layer, plan, plans, src_geoms,
                                    request.dot_diameter, cleanup_errors,
                                    select_radius=work_radius,
                                )
                                count_g, group_product = self._process_group_layer(
                                    request, base, grp_layer, plan, cleanup_errors,
                                    already_rotated=True,
                                    select_radius=work_radius,
                                )
                                processed += count_g
                                stage_items.extend(group_product.geometry)
                                self._copy_layer(grp_layer, stage)
                            expected_stage = LayerSnapshot(len(stage_items), tuple(stage_items))
                            product = self._snapshot(base, stage)
                            if cleanup_errors or not expected_stage.matches(product):
                                raise RuntimeError("多组文字汇总复核失败，原字未删除。")

                        if has_stroke and work_symbol != symbol:
                            pre_sym = product
                            self._apply_symbol_to_strokes(
                                job, step, stage, symbol, has_surface, cleanup_errors,
                            )
                            product = self._snapshot(base, stage)
                            if cleanup_errors or product.count != pre_sym.count:
                                raise RuntimeError("换回目标圆点符号后图元复核失败，原字未删除。")

                        original_digest = snapshot_digest(original)
                        product_digest = snapshot_digest(product)
                        require_active(client, job, step)
                        self._check_temp(base, orig, selected_digest, "原字备份", created_temps)

                        # 9) 在 work 隔离作用域内以 orig 精准匹配（mode="cover"）选中并核验原文字，再删旧写新。
                        with client.isolated_layer_scope(
                            work, work_layer=work, clear_selection=True, restore_state=False,
                            errors=cleanup_errors,
                        ):
                            com(
                                "sel_ref_feat",
                                layers=orig,
                                use="filter",
                                mode="cover",
                                pads_as="shape",
                                f_types="line;pad;surface;arc;text",
                                polarity="positive;negative",
                                include_syms="",
                                exclude_syms="",
                            )
                            matched = _parse_count(com("get_select_count"))
                            if matched <= 0:
                                raise RuntimeError(
                                    f"在工作层 {work} 未精准匹配到原文字（0 图元），已中止删除与写回，原图形未改动。"
                                )
                            if matched != selected or self._digest(base, work, matched) != selected_digest:
                                raise RuntimeError("工作层或匹配原字与初始选区不一致，已中止删除。")
                            self._require_isolated(job, step, work)
                            self._check_temp(base, orig, selected_digest, "原字备份", created_temps)
                            self._check_temp(base, stage, product_digest, "加工层", created_temps)
                            if cleanup_errors or self._digest(base, work) != original_digest:
                                raise RuntimeError("工作层与初始快照不一致或收尾异常，已中止删除。")
                            # 整层复核可能耗时。再次核对活动页与隔离层，选区摘要紧邻删除，
                            # 避免查询影响层期间换选同数量的背景图元后仅凭数量删旧。
                            self._require_isolated(job, step, work)
                            if (_parse_count(com("get_select_count")) != matched
                                    or self._digest(base, work, matched) != selected_digest):
                                raise RuntimeError("工作层或选区已变化，已中止删除。")
                            replacement_pending = True
                            com("sel_delete")
                        require_active(client, job, step)
                        if cleanup_errors or self._digest(base, work) != snapshot_digest(retained):
                            raise RuntimeError("删旧后工作层复核失败，已停止写回。")
                        self._check_temp(base, stage, product_digest, "加工层", created_temps)
                        self._copy_layer(stage, work)
                        require_active(client, job, step)
                        if self._digest(base, work) != snapshot_digest_chain(retained, product):
                            raise RuntimeError("写回图元与预期不一致。")
                        replacement_pending = False
                    finally:
                        if replacement_pending:
                            created_temps.remove(orig)
                            cleanup_errors.append(
                                f"{base}/{work} 写回未确认，已保留原字备份 {orig}，请人工核对恢复，不要重复执行。"
                            )
                        if created_temps:
                            try:
                                require_active(client, job, step)
                                cleanup_errors.extend(
                                    client.delete_layers_quietly(created_temps, known_existing=created_temps)
                                )
                            except (RuntimeError, ValueError, OSError, EOFError) as exc:
                                cleanup_errors.append(f"请核对临时层 {'、'.join(created_temps)}：{exc}")

                com("zoom_refresh")
        except Exception as exc:
            logger.exception("字符编辑失败")
            notes = tuple(cleanup_errors)
            suffix = f"\n收尾清理异常：{'；'.join(notes)}" if notes else ""
            return CharEditResult(
                False,
                work_layer=work,
                processed_chars=processed,
                symbol=symbol,
                message=f"转圆点字失败：{exc}{suffix}",
                cleanup_notes=notes,
            )

        if cleanup_errors:
            notes = tuple(cleanup_errors)
            logger.warning("字符编辑收尾清理未完成：%s", "；".join(notes))
            return CharEditResult(
                False,
                work_layer=work,
                processed_chars=processed,
                symbol=symbol,
                message=f"字符已写入 {work}，但收尾清理未完成，请核对临时层与编辑器状态：{'；'.join(notes)}",
                cleanup_notes=notes,
            )

        return CharEditResult(
            True,
            work_layer=work,
            processed_chars=processed,
            symbol=symbol,
            message=f"转圆点字完成（{work}），已处理 {processed} 个字符，圆点符号 {symbol}。",
        )
