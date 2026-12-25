"""单体图图层写入、图元复核、发布回滚和交付后的新建层清理。"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable, List, Mapping, Sequence, Tuple, Union

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, info_lines
from xytd_cam.core.makedwg_groups import smt_output_layers
from xytd_cam.ui.contracts import MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest

logger = logging.getLogger(__name__)

# 最短字段数、连续坐标数。只校验记录，不改写参与备份比较的原始图元。
_FEATURE_FIELDS = {
    "L": (7, 4), "A": (10, 6), "P": (5, 2), "T": (5, 2), "B": (5, 2),
    "S": (2, 0), "OB": (4, 2), "OS": (3, 2), "OC": (6, 4), "OE": (1, 0), "SE": (1, 0),
}
_INDEX_PREFIX_RE = re.compile(r"^#\d+\s+")


@dataclass(frozen=True)
class LayerFingerprint:
    """整层 FEATURES 单遍流式轻量摘要（O(1) 内存，不留存整层文本或图元列表）。"""
    count: int
    sha256: str
    layer_sha256: str = ""
    entity: Tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.count > 0

    def __eq__(self, other: object) -> bool:
        if isinstance(other, LayerFingerprint):
            return self.count == other.count and self.sha256 == other.sha256
        return NotImplemented


EMPTY_FINGERPRINT = LayerFingerprint(0, "")


def _scan_features(lines: Iterable[str], layer: str, *, job: str = "", step: str = "",
                   digest_layer: str = "") -> LayerFingerprint:
    iterator = iter(lines)
    if next(iterator, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
        raise RuntimeError(f"{layer} 图元回读层名不符。")
    content_hash = hashlib.sha256()
    target_layer = digest_layer or layer
    layer_hash = hashlib.sha256() if job and step else None
    if layer_hash is not None:
        for field in (job, step, target_layer):
            layer_hash.update(field.encode("utf-8") + b"\0")
    total = row_count = straight_edges = 0
    surface = contour = has_arc = False
    previous = ""
    for raw in iterator:
        stripped = raw.strip()
        if not stripped:
            continue
        row = _INDEX_PREFIX_RE.sub("", stripped)
        row_count += 1
        parts = row.lstrip("#").partition(";")[0].split()
        kind = parts[0] if parts else ""
        try:
            minimum, coords = _FEATURE_FIELDS[kind]
            if len(parts) < minimum or not all(math.isfinite(float(v)) for v in parts[1:coords + 1]):
                raise ValueError
        except (KeyError, ValueError, OverflowError) as exc:
            raise RuntimeError(f"{layer} 图元记录缺失或无效。") from exc
        if kind == "OB" and surface and not contour and parts[3] in ("I", "H"):
            contour, has_arc, straight_edges = True, False, 0
        elif kind == "OS" and contour:
            straight_edges += 1
        elif kind == "OC" and contour and parts[5] in ("Y", "N"):
            has_arc = True  # 整圆可能只有一条圆弧；直线环即使隐式闭合也至少需两条边。
        elif kind == "OE" and contour and (has_arc or straight_edges >= 2):
            contour = False
        elif kind == "SE" and previous == "OE":
            surface = False
        elif kind in ("L", "A", "P", "T", "B", "S") and (not surface or previous == "OE"):
            total += 1  # E105 可省略 SE；仅在已校验 OE 后下一图元或文件末尾可结束该面。
            surface = kind == "S"
        else:
            raise RuntimeError(f"{layer} 面图元记录不完整或顺序异常（第 {row_count} 条 {kind}，前一条 {previous or '无'}）。")
        previous = kind
        encoded = row.encode("utf-8") + b"\n"
        content_hash.update(encoded)
        if layer_hash is not None:
            layer_hash.update(encoded)
    if surface and previous != "OE":
        raise RuntimeError(f"{layer} 面图元记录未结束（末条 {previous}，缺少完整轮廓或 OE）。")
    if not row_count:
        return EMPTY_FINGERPRINT
    return LayerFingerprint(total, content_hash.hexdigest(),
                            layer_hash.hexdigest() if layer_hash is not None else "",
                            (job, step, target_layer) if layer_hash is not None else ())


def drawing_digest(job: str, step: str, layer: str, rows: Union[Sequence[str], LayerFingerprint]) -> str:
    if isinstance(rows, LayerFingerprint):
        if not rows.count:
            return ""
        if rows.layer_sha256 and rows.entity == (job, step, layer):
            return rows.layer_sha256
        raise ValueError(f"{layer} 摘要与目标实体不匹配。")
    if not rows:
        return ""
    digest = hashlib.sha256()
    for field in (job, step, layer):
        digest.update(field.encode("utf-8") + b"\0")
    for row in rows:
        digest.update(row.encode("utf-8") + b"\n")
    return digest.hexdigest()


def canvas_digest(job: str, step: str, layers: Sequence[Tuple[str, Union[Sequence[str], LayerFingerprint]]]) -> str:
    """按输出层顺序汇总画布摘要；单层保持原摘要算法，多层逐层摘要后再汇总。"""
    layers = tuple(layers)
    if not layers:
        return ""
    if len(layers) == 1:
        name, rows = layers[0]
        return drawing_digest(job, step, name, rows)
    digest = hashlib.sha256()
    for name, rows in layers:
        digest.update(drawing_digest(job, step, name, rows).encode("ascii") + b"\0")
    return digest.hexdigest()


class DrawingPublisher:
    """生成与清理共用同一套原图保护。所有权清单由每次操作独立持有。"""

    def __init__(self, client: GenesisClient, *, live: bool):
        self._client = client
        self._live = live

    def create(self, layer: str) -> None:
        try:
            self._client.checked_com("create_layer", ins_layer="", layer=layer, context="misc",
                                     polarity="positive", type="signal")
        except (GenesisCommunicationError, EOFError, OSError) as exc:
            raise RuntimeError(f"{layer} 创建结果未知，请核对现场：{exc}") from exc

    def verify_editor(self, request: MakeDwgRequest) -> None:
        if self._client.communication_failed:
            raise RuntimeError("通信中断")
        if self._live:
            job, step = self._client.get_active_context(live=True)
            if (job.casefold(), step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise RuntimeError("活动料号或 Step 已切换，未继续写入。")

    def clear(self) -> None:
        self._client.checked_com("affected_layer", affected="no", mode="all")
        self._client.checked_com("clear_layers")

    def select(self, name: str, affected: str = "yes") -> None:
        self._client.checked_com("affected_layer", affected=affected, mode="single", name=name)

    def copy(self, source: str, target: str, request: MakeDwgRequest) -> None:
        self.verify_editor(request)
        self.select(source)
        if self._client.checked_com("get_affect_layer").split() != [source]:
            raise RuntimeError(f"影响层与复制来源 {source} 不符，已停止复制。")
        self.verify_editor(request)
        self._client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        self.verify_editor(request)
        self.select(source, "no")

    def cleanup(self, request: MakeDwgRequest, layers: Sequence[str], *, clear=True) -> List[str]:
        client = self._client
        errors = []
        if not layers and not clear:
            return errors
        try:
            self.verify_editor(request)
        except (RuntimeError, OSError, ValueError, EOFError) as exc:
            return [f"{exc}，未清理 {'、'.join(layers)}"]
        commands = (("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}))
        for command, params in commands if clear else ():
            try:
                client.checked_com(command, **params)
            except RuntimeError as exc:
                errors.append(str(exc))
        # delete_layer 按矩阵层名操作。上一条删除返回后，编辑器可能已切换到其他料号。
        if not self._live:
            return errors + client.delete_layers_quietly(layers)
        # 只合并单向 VOF/VON。逐层核对页面并检查每条删除回复，不批量删除。
        if not layers:
            return errors
        i = 0
        try:
            with client.command_scope(errors):
                for i, name in enumerate(layers):
                    if clear or i:
                        self.verify_editor(request)
                    errors.extend(client.delete_layers_quietly((name,)))
        except (RuntimeError, OSError, ValueError, EOFError) as exc:
            errors.append(f"{exc}，未清理 {'、'.join(layers[i:])}")
        return errors

    def _layer_count(self, request: MakeDwgRequest | MakeDwgExportRequest, layer: str) -> int:
        entity = f"{request.job}/{request.step}/{layer}"
        count = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if not str(count).isdecimal():
            raise RuntimeError(f"{layer} 图元数量无法核实。")
        return int(count)

    def features(self, request: MakeDwgRequest | MakeDwgExportRequest, layer: str,
                 *, digest_layer: str = "") -> LayerFingerprint:
        # 保留正负片、属性、面边界及图元次序，只去掉与图层有关的标题和图元索引；单遍流式摘要 O(1) 内存。
        entity = f"{request.job}/{request.step}/{layer}"
        with info_lines(self._client, f"-t layer -e {entity} -d FEATURES", units="mm") as lines:
            fp = _scan_features(lines, layer, job=request.job, step=request.step, digest_layer=digest_layer)
        if self._layer_count(request, layer) != fp.count:
            raise RuntimeError(f"{layer} 图元数量无法核实。")
        return fp

    def _show(self, outputs, reference: str) -> None:
        com = self._client.checked_com
        outputs = (outputs,) if isinstance(outputs, str) else outputs
        slot, first = 1, ""
        for name in outputs:
            if not name:
                continue
            first = first or name
            com("display_layer", number=slot, name=name, display="yes")
            slot += 1
        if reference and slot <= 4:
            com("display_layer", number=slot, name=reference, display="yes")
        if first:
            com("work_layer", name=first)
        com("zoom_home")

    def publish(
        self, request: MakeDwgRequest, output, reference: str, replacements: Mapping[str, str],
        previous: Mapping[str, LayerFingerprint], scratch: List[str],
    ) -> Mapping[str, LayerFingerprint]:
        """共同替换或清空目标图元，空来源表示清空。变动前验证备份，异常时逆序恢复。"""
        client = self._client
        present = {m.name for m in client.list_layers(request.job)}
        occupied = {name.casefold() for name in present}
        target_keys = {n.casefold() for n in replacements}
        if set(previous) != {name for name in present if name.casefold() in target_keys}:
            raise RuntimeError("旧画布或图框已变化，请刷新后再生成。")
        proposed = {name: self.features(request, layer, digest_layer=name)
                    for name, layer in replacements.items() if layer}
        if any(not fp for fp in proposed.values()):
            raise RuntimeError("临时画布或参考框为空，已保留原图。")
        backups, last_backed_up, touched = {}, "", []
        for index, name in enumerate(replacements):
            if name not in previous:
                continue
            self.verify_editor(request)
            if self.features(request, name) != previous[name]:
                raise RuntimeError(f"{name} 排版期间出现微调，已停止替换。")
            if not previous[name]:
                continue
            backup = f"xytd_old{index}_{os.urandom(4).hex()}"
            if backup in occupied:
                raise RuntimeError(f"备份层 {backup} 已被占用。")
            self.verify_editor(request)
            self.create(backup)
            scratch.append(backup)
            self.verify_editor(request)
            client.checked_com("sel_clear_feat")
            self.copy(name, backup, request)
            if self.features(request, backup) != previous[name]:
                raise RuntimeError(f"{name} 备份复核失败，已保留原图。")
            backups[name], last_backed_up = backup, name

        def check_content(name, restoring, current=None):
            actual = self.features(request, name) if current is None else current
            if restoring:
                if actual not in (EMPTY_FINGERPRINT, proposed.get(name)):
                    raise RuntimeError(f"{name} 出现非本次写入的图元，保留现场")
            elif actual != previous.get(name, EMPTY_FINGERPRINT):
                raise RuntimeError(f"{name} 备份后出现微调，已停止替换。")
            return actual

        def replace_content(name, source, expected, *, restoring=False, current=None):
            # 只清当前 Step 的目标层，保留其他 Step 的同名图层和图元。
            self.verify_editor(request)
            self.clear()
            prior = previous.get(name, EMPTY_FINGERPRINT)
            if restoring:
                has_existing = bool(check_content(name, True, current))
            elif prior:
                has_existing = True
            else:
                if self._layer_count(request, name) != 0:
                    raise RuntimeError(f"{name} 备份后出现微调，已停止替换。")
                has_existing = False
            if has_existing:
                errors = []
                with client.isolated_layer_scope(name, restore_state=False, errors=errors):
                    if client.checked_com("get_affect_layer").split() != [name]:
                        raise RuntimeError(f"影响层与 {name} 不符，已停止清空。")
                    if restoring:
                        if current is None:
                            check_content(name, True)
                    elif name == last_backed_up:
                        if self._layer_count(request, name) != prior.count:
                            raise RuntimeError(f"{name} 备份后出现微调，已停止替换。")
                    else:
                        check_content(name, False)
                    self.verify_editor(request)
                    if not restoring:
                        touched.append(name)
                    client.checked_com("sel_delete")
                if errors:
                    raise RuntimeError("；".join(errors))
                if self._layer_count(request, name) != 0:
                    raise RuntimeError(f"{name} 清空未确认。")
            elif not restoring and name in previous:
                touched.append(name)
            if source:
                self.verify_editor(request)
                client.checked_com("sel_clear_feat")
                self.copy(source, name, request)
            if restoring and self.features(request, name) != expected:
                raise RuntimeError(f"{name} 图元回读不符。")

        try:
            for name, source in replacements.items():
                if name not in previous:
                    if not source:
                        continue
                    self.verify_editor(request)
                    self.create(name)
                    # 创建后即承担恢复责任。回滚前仍须确认空层或完整的本次内容。
                    touched.append(name)
                replace_content(name, source, proposed.get(name, EMPTY_FINGERPRINT))
            for name in touched:
                if self.features(request, name) != proposed.get(name, EMPTY_FINGERPRINT):
                    raise RuntimeError(f"{name} 写回后内容已变化。")
            self.verify_editor(request)
            if output:
                self._show(output, reference)
            return proposed
        except Exception as exc:
            failed = []
            for name in reversed(touched):
                backup = backups.get(name)
                try:
                    self.verify_editor(request)
                    if name not in previous:
                        check_content(name, True)
                        self.verify_editor(request)
                        client.checked_com("delete_layer", layer=name)
                    else:
                        if backup and self.features(request, backup) != previous[name]:
                            raise RuntimeError("备份已变化")
                        current = self.features(request, name)
                        if current != previous[name]:
                            replace_content(name, backup, previous[name], restoring=True, current=current)
                except Exception as recovery:
                    if backup:
                        scratch.remove(backup)
                    failed.append(f"{name} 恢复未确认（{recovery}）" + (f"，保留备份层 {backup}" if backup else ""))
            if failed:
                raise RuntimeError(f"{exc}\n{'；'.join(failed)}。请先核对现场，不要重复生成。") from exc
            raise

    def require_nonempty_layers(self, job: str, step: str, layers: Sequence[str], title: str) -> None:
        """核实导出目标层在当前 Step 中均存在且至少含 1 个图元。"""
        for name in layers:
            histogram = self._client.do_info(f"-t layer -e {job}/{step}/{name} -d FEAT_HIST", units="mm")
            try:
                count = int(histogram["gFEAT_HISTtotal"])
            except (KeyError, TypeError, ValueError) as exc:
                raise RuntimeError(f"无法核实 {step} 的 {name} 图元数量，请刷新后重试。") from exc
            if count <= 0:
                raise RuntimeError(f"Step {step} 的 {name} 为空，请检查或重新生成{title}。")

    def _verify_deletable(self, context: MakeDwgRequest, layer: str) -> None:
        # delete_layer 会删除整个矩阵行，其他 Step 必须逐一确认无图元。
        client = self._client
        layers = client.list_layers(context.job, strict_metadata=True)
        meta = next((item for item in layers if item.name == layer), None)
        if not meta or (meta.context, meta.layer_type) != ("misc", "signal"):
            raise RuntimeError(f"{layer} 已不存在或矩阵属性有变")
        steps = client.list_steps(context.job)
        if context.step not in steps:
            raise RuntimeError("无法核对当前 Step")
        for step in steps:
            if step == context.step:
                continue
            entity = f"{context.job}/{step}/{layer}"
            hist = client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            if str(hist.get("gFEAT_HISTtotal")) != "0":
                raise RuntimeError(f"{step} 的 {layer} 有图元或无法核实为空，已保留该层")

    def finish_export(self, request: MakeDwgExportRequest, result: MakeDwgExportResult,
                      exported_digest: str, *, layer_digests: Mapping[str, str] = None) -> MakeDwgExportResult:
        """交付后删除本次新建的画布和参考框，微调不影响清理。贴片图沿用多工艺层摘要保护。"""
        if not result.ok or request.cleanup_after_export is not True:
            return result
        if not request.created_layers:
            return replace(result, message=result.message + "，保留原有图层")
        context = MakeDwgRequest(request.job, request.step, ())
        smt = request.frame_variant == "smt"
        base = request.step + ("-smt" if smt else "-dwg")
        expected_frame = base + "-frame"
        expected_outputs = smt_output_layers(request.step) if smt else (base,)
        expected_output_keys = {name.casefold() for name in expected_outputs}
        requested = (tuple(getattr(request, "output_layers", ()) or ())
                     or ((request.output_layer,) if request.output_layer else ()))
        owned = set(request.created_layers)
        owned_by_key = {name.casefold(): name for name in owned}
        requested_by_key = {name.casefold(): name for name in requested}
        # 还原矩阵实际大小写层名并保持工艺顺序，兼容 Step 与矩阵层名大小写不一致的场景。
        outputs = tuple(requested_by_key.get(n.casefold()) or owned_by_key.get(n.casefold()) or n
                        for n in expected_outputs)
        frame = owned_by_key.get(expected_frame.casefold(), expected_frame)
        allowed_owned_keys = expected_output_keys | {expected_frame.casefold()}
        expected_layer_digests = {k.casefold(): v for k, v in (layer_digests or {}).items()}
        deleted, notes, cleaned = [], [], False

        def layer_digest(name):
            return drawing_digest(request.job, request.step, name, self.features(context, name))

        def verify_canvas_unchanged(*, before_cleanup: bool) -> None:
            pairs = tuple((name, self.features(context, name)) for name in outputs)
            if expected_layer_digests:
                changed = [n for n, rows in pairs
                           if drawing_digest(request.job, request.step, n, rows) != expected_layer_digests.get(n.casefold())]
                if changed:
                    raise RuntimeError(f"导出期间 {'、'.join(changed)} 已变化，已保留现场" if before_cleanup
                                       else f"{'、'.join(changed)} 导出后已变化，已保留画布")
            if canvas_digest(request.job, request.step, pairs) != exported_digest:
                raise RuntimeError("导出期间画布已变化，已保留现场" if before_cleanup
                                   else f"{'、'.join(outputs)} 导出后已变化，已保留画布")

        try:
            delivered = Path(result.exported_file)
            if not delivered.is_file() or not delivered.stat().st_size:
                raise RuntimeError("未确认交付文件")
            if (not request.output_layer or request.output_layer.casefold() not in expected_output_keys
                    or {name.casefold() for name in requested} != expected_output_keys
                    or len(requested) != len(expected_outputs)
                    or not {name.casefold() for name in owned} <= allowed_owned_keys
                    or not request.canvas_digest or not exported_digest):
                raise RuntimeError("未核实本次生成及导出记录")
            self.verify_editor(context)
            if smt:
                verify_canvas_unchanged(before_cleanup=True)
            self.verify_editor(context)
            self.clear()

            def delete_owned(name, *, verified=False):
                self.verify_editor(context)
                if not verified:
                    self._verify_deletable(context, name)
                self.verify_editor(context)
                self._client.checked_com("delete_layer", layer=name)
                if any(item.name.casefold() == name.casefold()
                       for item in self._client.list_layers(request.job, strict_metadata=True)):
                    raise RuntimeError(f"{name} 删除未确认")
                deleted.append(name)

            frame_deleted = False
            if frame in owned:
                self.verify_editor(context)
                self._verify_deletable(context, frame)
                if smt and layer_digest(frame) != request.frame_digest:
                    notes.append(f"已保留微调过的参考框 {frame}")
                else:
                    delete_owned(frame, verified=True)
                    frame_deleted = True
            owned_outputs = [name for name in outputs if name in owned]
            # 先对全部输出层完成可删预检，杜绝删完一层后另一层因跨 Step 占用失败导致半删画布。
            for name in owned_outputs:
                self.verify_editor(context)
                self._verify_deletable(context, name)
            # 仅在删除过参考框产生时间窗口时二次复核画布，避免无图框场景重复全层回读。
            if smt and owned_outputs and frame_deleted:
                self.verify_editor(context)
                verify_canvas_unchanged(before_cleanup=False)
            for name in owned_outputs:
                delete_owned(name, verified=True)
            cleaned = True
        except Exception as exc:
            logger.warning("DXF 导出后清理未完成：%s", exc)
            notes.append(f"清理未完成，{exc}。请核对 {'、'.join(sorted(owned.difference(deleted)))}")
        if deleted:
            notes.insert(0, "已删除 " + "、".join(deleted))
        return replace(result, cleaned=cleaned, deleted_layers=tuple(deleted),
                       message="，".join([result.message, *notes]))
