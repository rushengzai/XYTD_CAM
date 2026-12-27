"""批量拉边（stretch_edge）后端业务逻辑与零 GUI 纯函数。"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.gateway_client import configured_genesis_dir
from xytd_cam.ui.contracts import (
    LayerMeta, StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult,
)

from .origin_common import require_active
from .origin_profile_temp import profile_route
from .stretch_plan import (
    _arc_segments, _blocks, BoxEdge, _clip_range, ClosedBox, _discretize_arc, _edge, _edge_pos,
    extract_closed_boxes, _INDEX, _near, _NON_LINE_RE, _pad_size_mm, parse_odb_profile,
    parse_reference_features, parse_selected_lines, plan_stretch_boxes, _prof_limits_segments,
    _reference_ranges, _reference_shape, RefSegment, _segments, _SELECT_LINE_RE, SelectedLine,
    _side_of_edge, _SIDES, _signed_area, _snap, StretchPlan, _symbol_half_width_mm, _TOL,
    _validate_request,
)


logger = logging.getLogger(__name__)


@dataclass
class _WriteProgress:
    """仅计有成功回执的命令。中途停止时不把未闭合的框算作已完成。"""

    pending: str = ""
    deleted: int = 0
    written: int = 0
    modified: int = 0
    unchanged: int = 0
    moved_edges: int = 0

    def failure(self, layer, error, cleanup_errors):
        parts = [f"批量拉边失败：{error}"]
        if self.deleted:
            parts.append(f"{layer} 已删除 {self.deleted} 条原线，重绘成功 {self.written}/{self.deleted} 条，"
                         f"完整重绘 {self.modified + self.unchanged} 个框")
        if self.pending:
            parts.append(f"{self.pending}未确认")
        if cleanup_errors:
            parts.append("收尾异常：" + "；".join(cleanup_errors))
        if self.deleted or self.pending:
            parts.append("未自动回滚，请核对现场，勿重复执行。")
        return StretchEdgeResult(False, layer, self.modified + self.unchanged, self.modified,
                                 self.unchanged, self.moved_edges, message="；".join(parts))


def _find_profile_path(profile_root: Optional[Path], job: str, step: str) -> Optional[Path]:
    relative = Path(job) / "steps" / step / "profile"
    roots = [profile_root]
    if jobs := os.environ.get("XYTD_GENESIS_JOBS_DIR"):
        roots.extend((Path(jobs), Path(jobs) / "fw" / "jobs"))
    for root in roots:
        if root and (root / relative).is_file():
            return root / relative
    for root in (os.environ.get("GENESIS_DIR"), configured_genesis_dir(), "C:/genesis", "D:/genesis", "E:/genesis"):
        if root and (candidate := Path(root) / "fw" / "jobs" / relative).is_file():
            return candidate
    return None


class StretchEdgeService:
    def __init__(self, client: GenesisClient, job: Optional[str] = None,
                 step: Optional[str] = None, profile_root: Optional[Path] = None) -> None:
        self._client = client
        self._job = job
        self._step = step
        self._profile_root = profile_root

    def _selection_text(self, job, step, layer):
        return self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES -o select", units="mm")

    def _load_profile(self, job: str, step: str) -> Tuple[Tuple[RefSegment, ...], str, str]:
        # 只在明确未生成临时层时走兜底。未知回执、归属变化、清理失败都必须阻断。
        with profile_route(self._client, job, step, kind="prof", optional=True) as (name, edges):
            if name:
                segments = []
                for edge in edges:
                    if edge.center:
                        segments.extend(_arc_segments((*edge.a, *edge.b, *edge.center), edge.cw))
                    else:
                        segments.append(RefSegment(*edge.a, *edge.b, 0.0))
                if not segments:
                    raise ValueError("实时 Profile 未返回有效轮廓。")
                return tuple(segments), "live_profile", ""

        # 第 2 优先级：非空磁盘 ODB++ profile 文件
        path = _find_profile_path(self._profile_root, job, step)
        if path is not None:
            try:
                segments = parse_odb_profile(path.read_text(encoding="utf-8"))
                if segments:
                    return segments, "disk_profile", ""
            except (OSError, ValueError):
                pass

        # 第 3 优先级：PROF_LIMITS 外接矩形
        try:
            info = self._client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
            bounds = (float(info["gPROF_LIMITS" + k]) for k in ("xmin", "ymin", "xmax", "ymax"))
            warning = "实时导出与磁盘 profile 均不可用，已回退至 PROF_LIMITS 外接矩形（异形凹凸边可能不精确）。"
            return _prof_limits_segments(*bounds), "prof_limits", warning
        except (KeyError, TypeError, ValueError, RuntimeError):
            return (), "", ""

    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext:
        client = self._client
        try:
            job, target_step = client.resolve_context(
                self._job, step or self._step,
                error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
            )
            _, steps = GenesisClient.resolve_step_context(self._client, job, target_step)
            layers = client.list_layers(job)
            if step is None:
                require_active(client, job, target_step)
            elif client.get_active_context(live=True)[0].casefold() != job.casefold():
                raise RuntimeError("活动料号已变化，请刷新。")
            client.open_step(job, target_step)
            require_active(client, job, target_step)
            status, work_layer = client.com("get_work_layer")
            work_layer = (work_layer or "").strip()
            context = dict(job=job, step=target_step, layers=layers, steps=steps)
            if status != "0" or not work_layer:
                return StretchEdgeContext(**context, error_message="未检测到当前工作层，请先在 Genesis 中激活目标工作层。")
            text = self._selection_text(job, target_step, work_layer)
            try:
                lines = parse_selected_lines(text)
                boxes = extract_closed_boxes(lines)
            except ValueError as exc:
                return StretchEdgeContext(**context, work_layer=work_layer, error_message=str(exc))
            if not boxes:
                return StretchEdgeContext(**context, work_layer=work_layer, selected_feature_count=len(lines),
                                          error_message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            try:
                ref_segments, source, warning = self._load_profile(job, target_step)
                require_active(client, job, target_step)
            except (OSError, RuntimeError, ValueError, EOFError) as exc:
                logger.exception("批量拉边 Profile 探测失败")
                return StretchEdgeContext(**context, work_layer=work_layer, selected_feature_count=len(lines),
                                          selected_box_count=len(boxes), error_message=str(exc))
            return StretchEdgeContext(job, target_step, work_layer, len(lines), len(boxes), layers, steps,
                                      bool(ref_segments), source, True, warning_message=warning)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("读取批量拉边执行条件失败")
            return StretchEdgeContext("", "", error_message=str(exc))

    def _redraw(self, request, selection, boxes, plan, progress, cleanup_errors):
        client = self._client
        layer = request.work_layer
        total = sum(len(box.edges) for box in boxes)

        def active():
            require_active(client, request.job, request.step)

        def target():
            if client.get_editor_layer_state(strict=True) != (layer, (layer,)):
                raise RuntimeError("当前工作层或影响层与请求不一致。")
            if client.get_units(fresh=True) != "mm":
                raise RuntimeError("无法确认当前工作单位为毫米。")
            active()

        def selected():
            count = client.checked_com("get_select_count").strip()
            if not count.isdecimal() or int(count) != total:
                raise RuntimeError("选中图元数量已变化，已中止操作。")
            active()

        active()
        with client.command_scope(cleanup_errors), client.metric_units(cleanup_errors, guard=active):
            if client.checked_com("get_work_layer").strip() != layer:
                raise RuntimeError("当前工作层已变化，与请求不一致，已中止操作。")
            selected()
            with client.preserve_editor_state(cleanup_errors, guard=active, strict_snapshot=True):
                active()
                with client.isolated_layer_scope(layer, work_layer=layer, clear_selection=False,
                                                 restore_state=False, errors=cleanup_errors):
                    target()
                    selected()
                    if self._selection_text(request.job, request.step, layer) != selection:
                        raise RuntimeError("选中图元内容已变化，请重新框选并刷新。")
                    active()
                    progress.pending = f"删除 {total} 条原线"
                    client.checked_com("sel_delete")
                    if client.checked_com("get_select_count").strip() != "0":
                        raise RuntimeError("删除后未确认选区已清空，已停止重绘。")
                    active()
                    progress.deleted, progress.pending = total, ""
                    client.checked_com("cur_atr_reset")
                    try:
                        for box, edges in zip(boxes, plan.output_boxes):
                            for edge in edges:
                                target()
                                progress.pending = f"重绘第 {progress.written + 1} 条线"
                                client.checked_com(
                                    "add_line", attributes="no",
                                    xs=round(edge.xs, 6), ys=round(edge.ys, 6),
                                    xe=round(edge.xe, 6), ye=round(edge.ye, 6),
                                    symbol=edge.symbol, polarity=edge.polarity,
                                )
                                progress.written += 1
                                progress.pending = ""
                            if box.edges == edges:
                                progress.unchanged += 1
                            else:
                                progress.modified += 1
                        progress.moved_edges = plan.moved_edges
                    finally:
                        try:
                            active()
                            client.checked_com("cur_atr_reset")
                        except (OSError, RuntimeError, ValueError, EOFError) as exc:
                            cleanup_errors.append(f"收尾 cur_atr_reset：{exc}")

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        client = self._client
        cleanup_errors: List[str] = []
        progress = _WriteProgress()
        try:
            _validate_request(request)
            require_active(client, request.job, request.step)
            client.open_step(request.job, request.step)
            require_active(client, request.job, request.step)
            selection = self._selection_text(request.job, request.step, request.work_layer)
            lines = parse_selected_lines(selection)
            boxes = extract_closed_boxes(lines)
            if not boxes:
                return StretchEdgeResult(False, request.work_layer,
                                         message="当前工作层未选中闭合线框，请先框选闭合线段框。")
            if request.ref_type == "profile":
                ref_segments, _source, warning = self._load_profile(request.job, request.step)
                if not ref_segments:
                    raise RuntimeError("Profile 不可用，请检查板外形。")
            elif request.ref_type == "layer":
                if not request.ref_layer:
                    return StretchEdgeResult(False, request.work_layer, len(boxes), 0, len(boxes), 0,
                                             message="请指定参考层。")
                try:
                    entity = f"{request.job}/{request.step}/{request.ref_layer}"
                    ref_text = client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm")
                    ref_segments = parse_reference_features(ref_text)
                except (OSError, RuntimeError, ValueError) as exc:
                    return StretchEdgeResult(False, request.work_layer, len(boxes), 0, len(boxes), 0,
                                             message=f"读取参考层失败：{exc}")
            else:
                ref_segments = ()

            plan = plan_stretch_boxes(boxes, ref_segments, request)
            if plan.modified_boxes == 0:
                return StretchEdgeResult(True, request.work_layer, len(boxes), 0, len(boxes), 0,
                                         message=f"全部 {len(boxes)} 个闭合框均已到位，无需调整。")

            self._redraw(request, selection, boxes, plan, progress, cleanup_errors)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            logger.exception("批量拉边失败")
            return progress.failure(request.work_layer, exc, cleanup_errors)
        if cleanup_errors:
            logger.warning("批量拉边收尾异常：%s", "；".join(cleanup_errors))
            return progress.failure(request.work_layer, "重绘后未完整恢复现场", cleanup_errors)
        message = f"已完成 {plan.modified_boxes} 个闭合框、{plan.moved_edges} 条边的拉伸。"
        return StretchEdgeResult(True, request.work_layer, len(boxes), plan.modified_boxes,
                                 plan.unchanged_boxes, plan.moved_edges, message=message)
