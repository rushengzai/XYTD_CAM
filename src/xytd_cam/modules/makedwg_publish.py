"""单体图图层写入、图元复核、发布回滚和交付后的新建层清理。"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import List, Mapping, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.ui.contracts import MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest

logger = logging.getLogger(__name__)

# 最短字段数、连续坐标数。只校验记录，不改写参与备份比较的原始图元。
_FEATURE_FIELDS = {
    "L": (7, 4), "A": (10, 6), "P": (5, 2), "T": (5, 2), "B": (5, 2),
    "S": (2, 0), "OB": (4, 2), "OS": (3, 2), "OC": (6, 4), "OE": (1, 0), "SE": (1, 0),
}


def _feature_count(rows, layer):
    total = 0
    surface = contour = has_arc = False
    straight_edges = 0
    previous = ""
    for number, row in enumerate(rows, 1):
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
            # 整圆可能只有一条圆弧。直线环即使隐式闭合，也至少要有两条边。
            has_arc = True
        elif kind == "OE" and contour and (has_arc or straight_edges >= 2):
            contour = False
        elif kind == "SE" and previous == "OE":
            surface = False
        # E105 可省略 SE。仅在已校验的 OE 后，下一图元或文件末尾才可结束该面。
        elif kind in ("L", "A", "P", "T", "B", "S") and (not surface or previous == "OE"):
            total += 1
            surface = kind == "S"
        else:
            raise RuntimeError(f"{layer} 面图元记录不完整或顺序异常（第 {number} 条 {kind}，前一条 {previous or '无'}）。")
        previous = kind
    if surface and previous != "OE":
        raise RuntimeError(f"{layer} 面图元记录未结束（末条 {previous}，缺少完整轮廓或 OE）。")
    return total


def drawing_digest(job: str, step: str, layer: str, rows: Sequence[str]) -> str:
    if not rows:
        return ""
    digest = hashlib.sha256()
    for field in (job, step, layer):
        digest.update(field.encode("utf-8") + b"\0")
    for row in rows:
        digest.update(row.encode("utf-8") + b"\n")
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

    def features(self, request: MakeDwgRequest | MakeDwgExportRequest, layer: str) -> Tuple[str, ...]:
        # 保留正负片、属性、面边界及图元次序，只去掉与图层有关的标题和图元索引。
        entity = f"{request.job}/{request.step}/{layer}"
        text = self._client.do_info_text(f"-t layer -e {entity} -d FEATURES", units="mm")
        lines = iter(text.splitlines())
        if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
            raise RuntimeError(f"{layer} 图元回读层名不符。")
        rows = tuple(re.sub(r"^#\d+\s+", "", line.strip()) for line in lines if line.strip())
        count = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        if not str(count).isdecimal() or int(count) != _feature_count(rows, layer):
            raise RuntimeError(f"{layer} 图元数量无法核实。")
        return rows

    def _show(self, output: str, reference: str) -> None:
        com = self._client.checked_com
        com("display_layer", number=1, name=output, display="yes")
        if reference:
            com("display_layer", number=2, name=reference, display="yes")
        com("work_layer", name=output)
        com("zoom_home")

    def publish(
        self, request: MakeDwgRequest, output: str, reference: str, replacements: Mapping[str, str],
        previous: Mapping[str, Tuple[str, ...]], scratch: List[str],
    ) -> Mapping[str, Tuple[str, ...]]:
        """共同替换或清空目标图元，空来源表示清空。变动前验证备份，异常时逆序恢复。"""
        client = self._client
        present = {m.name for m in client.list_layers(request.job)}
        occupied = {name.casefold() for name in present}
        target_keys = {n.casefold() for n in replacements}
        if set(previous) != {name for name in present if name.casefold() in target_keys}:
            raise RuntimeError("旧画布或图框已变化，请刷新后再生成。")
        proposed = {name: self.features(request, layer) for name, layer in replacements.items() if layer}
        if any(not rows for rows in proposed.values()):
            raise RuntimeError("临时画布或参考框为空，已保留原图。")
        backups = {}
        touched = []
        for index, name in enumerate(replacements):
            if name not in previous:
                # 新层无需读取旧图。创建前在下方写入循环中实时核对编辑器。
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
            backups[name] = backup

        def check_content(name, restoring):
            current = self.features(request, name)
            if restoring:
                if current not in ((), proposed.get(name)):
                    raise RuntimeError(f"{name} 出现非本次写入的图元，保留现场")
            elif current != previous.get(name, ()):
                raise RuntimeError(f"{name} 备份后出现微调，已停止替换。")
            return current

        def replace_content(name, source, expected, *, restoring=False):
            # 只清当前 Step 的目标层，保留其他 Step 的同名图层和图元。
            self.verify_editor(request)
            self.clear()
            current = check_content(name, restoring)
            if current:
                errors = []
                with client.isolated_layer_scope(name, restore_state=False, errors=errors):
                    if client.checked_com("get_affect_layer").split() != [name]:
                        raise RuntimeError(f"影响层与 {name} 不符，已停止清空。")
                    if check_content(name, restoring) != current:
                        raise RuntimeError("清空前图元已变化。")
                    self.verify_editor(request)
                    if not restoring:
                        touched.append(name)
                    client.checked_com("sel_delete")
                if errors:
                    raise RuntimeError("；".join(errors))
                if self.features(request, name):
                    raise RuntimeError(f"{name} 清空未确认。")
            elif not restoring and name in previous:
                touched.append(name)
            if source:
                self.verify_editor(request)
                client.checked_com("sel_clear_feat")
                self.copy(source, name, request)
            if self.features(request, name) != expected:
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
                replace_content(name, source, proposed.get(name, ()))
            for name in touched:
                if self.features(request, name) != proposed.get(name, ()):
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
                        if self.features(request, name) != previous[name]:
                            replace_content(name, backup, previous[name], restoring=True)
                except Exception as recovery:
                    if backup:
                        scratch.remove(backup)
                    failed.append(f"{name} 恢复未确认（{recovery}）" + (f"，保留备份层 {backup}" if backup else ""))
            if failed:
                raise RuntimeError(f"{exc}\n{'；'.join(failed)}。请先核对现场，不要重复生成。") from exc
            raise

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
                      exported_digest: str) -> MakeDwgExportResult:
        """交付后删除本次新建的单体图画布和参考框，微调不影响清理。贴片图沿用摘要保护。"""
        if not result.ok or request.cleanup_after_export is not True:
            return result
        if not request.created_layers:
            return replace(result, message=result.message + "，保留原有图层")
        context = MakeDwgRequest(request.job, request.step, ())
        smt = request.frame_variant == "smt"
        output = request.step + ("-smt" if smt else "-dwg")
        frame = output + "-frame"
        owned = set(request.created_layers)
        deleted = []
        notes = []
        cleaned = False

        def smt_digest(name):
            return drawing_digest(request.job, request.step, name, self.features(context, name))

        try:
            delivered = Path(result.exported_file)
            if not delivered.is_file() or not delivered.stat().st_size:
                raise RuntimeError("未确认交付文件")
            if (request.output_layer != output or not owned <= {output, frame}
                    or not request.canvas_digest or not exported_digest):
                raise RuntimeError("未核实本次生成及导出记录")
            self.verify_editor(context)
            if smt:
                if smt_digest(output) != exported_digest:
                    raise RuntimeError("导出期间画布已变化，已保留现场")
                self.verify_editor(context)
            self.clear()
            for name in (frame, output):
                if name not in owned:
                    continue
                self.verify_editor(context)
                self._verify_deletable(context, name)
                if smt:
                    digest = smt_digest(name)
                    if name == frame and digest != request.frame_digest:
                        notes.append(f"已保留微调过的参考框 {name}")
                        continue
                    if name == output and digest != exported_digest:
                        raise RuntimeError(f"{name} 导出后已变化，已保留画布")
                self.verify_editor(context)
                self._client.checked_com("delete_layer", layer=name)
                remaining = self._client.list_layers(request.job, strict_metadata=True)
                if any(item.name.casefold() == name.casefold() for item in remaining):
                    raise RuntimeError(f"{name} 删除未确认")
                deleted.append(name)
            cleaned = True
        except Exception as exc:
            logger.warning("DXF 导出后清理未完成：%s", exc)
            notes.append(f"清理未完成，{exc}。请核对 {'、'.join(sorted(owned.difference(deleted)))}")
        if deleted:
            notes.insert(0, "已删除 " + "、".join(deleted))
        return replace(result, cleaned=cleaned, deleted_layers=tuple(deleted),
                       message="，".join([result.message, *notes]))
