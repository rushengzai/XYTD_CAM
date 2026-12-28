"""执行 PNL封边 / SET封边（按当前 STEP 实际层自动适配 2~10 层，保留原子事务保护）。"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import logging
import os
import re
from typing import Dict, List, Optional, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import (
    ROLE_PNL,
    ROLE_SET,
    STEP_ROLES,
    StepNamingConfig,
    is_step_role,
    load_step_naming_config,
    resolve_step_by_role,
)
from xytd_cam.modules.fengbian_fill import FillMixin
from xytd_cam.modules.fengbian_params import PNL_LAYER_PAIRS, _mode_config, resolve_styles
from xytd_cam.modules.fengbian_text import TextMixin
from xytd_cam.modules.origin_common import live_editor, require_active
from xytd_cam.modules.origin_translation import LayerSnapshot, _records as feature_rows
from xytd_cam.ui.contracts import (
    FengbianContext, FengbianLayerStatus, FengbianRequest, FengbianResult,
)

logger = logging.getLogger(__name__)


def _has_unique_role(step: str, expected_role: str, config: StepNamingConfig) -> bool:
    return [role for role in STEP_ROLES if is_step_role(step, role, config)] == [expected_role]


_ERRORS = (OSError, RuntimeError, ValueError, EOFError)


class _PanelWork(TextMixin, FillMixin):
    """先在独立层完成填充与合并，待原件和备份一致后才逐层写回。"""

    def __init__(self, client: GenesisClient, context: FengbianContext, errors: List[str],
                 styles: dict[str, str], known_layers: set[str]):
        self.client = client
        self.context = context
        self.styles = styles
        self.dynamic = {}
        self._known_layers = {name.casefold() for name in known_layers}
        self._flat_texts: dict[str, str] = {}
        self._stage_counts: dict[str, int] = {}
        self._static_rows = {}
        self._text_bounds_cache: dict[tuple[str, ...], tuple[float, float, float, float]] = {}
        self.errors = errors
        self.created: List[str] = []
        self.originals: Dict[str, bytes] = {}
        self.backups: Dict[str, str] = {}
        self.staged: Dict[str, str] = {}
        self.incoming: Dict[str, bytes] = {}
        self.touched: List[str] = []
        self.confirmed = set()

    def check_active(self) -> None:
        require_active(self.client, self.context.job, self.context.step)

    def check_active_job(self) -> None:
        current_job, _ = live_editor(self.client)
        if current_job.casefold() != self.context.job.casefold():
            raise RuntimeError("活动料号已切换，已停止操作，请检查并刷新。")

    def _confirm_affected(self, targets: Tuple[str, ...]) -> None:
        self.check_active()
        actual = self.client.checked_com("get_affect_layer").split()
        if sorted(actual) != sorted(targets):
            raise RuntimeError("影响层与本次封边目标不符，已停止操作。")

    def _snapshot(self, layer: str, text: str | None = None, *, count: int | None = None) -> bytes:
        # 有序核对正负片、面边界和图元属性，只忽略可重新编号的图元索引。
        if text is None:
            text = self._features_text(layer)
        lines = iter(text.splitlines())
        if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
            raise RuntimeError(f"{layer} 图元回读层名不符或内容缺失。")
        digest = hashlib.sha256()
        records = feature_rows(text)
        if count is None:
            count = self._count(layer)
        if count != LayerSnapshot.complete(records).count:
            raise RuntimeError(f"{layer} 的 FEATURES 与 FEAT_HIST 数量不一致。")
        rows = 0
        for line in lines:
            row = re.sub(r"^#\d+\s+", "", line.strip())
            if not row:
                continue
            if not re.match(r"^#?(?:L|A|P|T|B|S|OB|OS|OC|OE|SE)(?:\s|;|$)", row):
                raise RuntimeError(f"{layer} 图元报告含未知记录，无法核实。")
            digest.update((row + "\n").encode("utf-8"))
            rows += 1
        if rows != len(records):
            raise RuntimeError(f"{layer} 含无法核实的图元记录。")
        return digest.digest() if rows else b""

    def _new(self, kind: str, source: str = "") -> str:
        self.check_active()
        if not re.fullmatch("[a-z0-9]{1,6}", kind):
            raise ValueError("临时层用途无效。")
        for _ in range(16):
            name = f"xytd_{kind}_{os.urandom(4).hex()}"
            if name not in self._known_layers:
                self._known_layers.add(name)
                break
        else:
            raise RuntimeError("无法分配唯一临时层名。")
        try:
            if source:
                self.client.checked_com("flatten_layer", source_layer=source, target_layer=name, selective="no")
            else:
                self.client.checked_com("create_layer", ins_layer="", layer=name, context="misc",
                                        polarity="positive", type="signal")
        except _ERRORS:
            self.errors.append(f"{name} 创建未确认，未按名称删除，请核对。")
            raise
        self.created.append(name)
        if source:
            text = self._features_text(name)
            if not self._snapshot(name, text):
                raise RuntimeError(f"{source} 展平结果为空。")
            self._flat_texts[name] = text
        elif self._count(name):
            raise RuntimeError(f"{name} 新建层不为空。")
        return name

    def _copy(self, source: str, target: str, expected: bytes) -> str:
        if expected:
            with self.client.isolated_layer_scope(source, work_layer=source, restore_state=False, errors=self.errors):
                self._confirm_affected((source,))
                self.client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        if not expected and not self._count(target):
            return ""
        text = self._features_text(target)
        if self._snapshot(target, text) != expected:
            raise RuntimeError(f"{source} → {target} 图元或属性复核不一致。")
        return text

    def _current(self, layer: str) -> bytes:
        count = self._count(layer)
        return self._snapshot(layer, count=count) if count else b""

    def _clear(self, target: str, *, remember: bool) -> None:
        with self.client.isolated_layer_scope(target, work_layer=target, restore_state=False, errors=self.errors):
            current = self._current(target)
            self._confirm_affected((target,))
            if remember:
                if current != self.originals[target]:
                    raise RuntimeError(f"{target} 已变化，停止写回。")
                self.touched.append(target)
            elif current != (self.incoming[target] if target in self.confirmed else b""):
                # 未确认写回的层只允许恢复到刚清空的现场，不能覆盖他人新加的图元。
                raise RuntimeError("目标与本次可确认的中间状态不一致，保留现场")
            if current:
                self.client.checked_com("sel_delete")
                if self._count(target):
                    raise RuntimeError(f"{target} 清空未确认。")

    def prepare(self) -> None:
        com = self.client.checked_com
        active = self.context.active_pairs
        anchor = active[0].source_layer
        com("affected_layer", affected="no", mode="all")
        com("clear_layers")
        com("display_layer", name=anchor, display="yes", number=1)
        com("work_layer", name=anchor)
        com("display_sr", display="yes")
        flattened = {p.target_layer: self._new("fb", p.source_layer) for p in active}
        com("display_layer", name=anchor, display="no", number=1)
        self.staged = {target: self._new("fs") for target in flattened}
        self.prepare_fill(flattened)
        self._flat_texts.clear()
        for target, stage in self.staged.items():
            text = self._features_text(stage)
            if self.styles[target] != "solid":
                self.verify_static(target, text)
            count = self._count(stage)
            self.incoming[target] = self._snapshot(stage, text, count=count)
            self._stage_counts[target] = count
            if not self.incoming[target]:
                raise RuntimeError(f"{target} 的封边试算结果为空。")

    def commit(self) -> None:
        for target in self.staged:
            self.originals[target] = self._current(target)
            backup = self._new("fbak")
            self.backups[target] = backup
            self._copy(target, backup, self.originals[target])

        for target, stage in self.staged.items():
            if self.errors or self._count(stage) != self._stage_counts[target]:
                raise RuntimeError(f"{target} 试算结果或编辑器现场无法确认，停止写回。")
            if self._current(self.backups[target]) != self.originals[target]:
                raise RuntimeError(f"{target} 写前备份不符，停止写回。")
            self._clear(target, remember=True)
            before_text = self._copy(stage, target, self.incoming[target])
            self.confirmed.add(target)
            if target in self.dynamic:
                self.incoming[target] = self.restore_text(target, before_text)
        # 最后一层刚完成完整回读，其余层需排除后续写入期间的并发改动。
        for target in tuple(self.staged)[:-1]:
            if self._snapshot(target) != self.incoming[target]:
                raise RuntimeError(f"{target} 整批回读时已变化。")
        if self.errors:
            raise RuntimeError("写回时编辑器状态未确认。")

    def recover(self) -> str:
        pending = []
        for target in reversed(self.touched):
            backup, original = self.backups[target], self.originals[target]
            try:
                if self.client.communication_failed:
                    raise RuntimeError("通信中断")
                self.check_active()
                if self._snapshot(target) == original:
                    continue
                if self._snapshot(backup) != original:
                    raise RuntimeError("备份复核不符")
                self._clear(target, remember=False)
                self._copy(backup, target, original)
            except _ERRORS as exc:
                self.created.remove(backup)
                pending.append(f"{target} 保留备份 {backup}（{exc}）")
        if pending:
            return "恢复未确认，请核对现场，不要重复执行：" + "、".join(pending)
        return "已恢复并复核：" + "、".join(self.touched) if self.touched else "未清除目标层。"

    def cleanup(self) -> None:
        if not self.created:
            return
        try:
            self.check_active()
            self.errors.extend(self.client.delete_layers_quietly(self.created))
            remaining = set(self.created).intersection(layer.name for layer in self.client.list_layers(self.context.job))
            if remaining:
                self.errors.append("临时层仍存在：" + "、".join(sorted(remaining)))
        except _ERRORS as exc:
            self.errors.append(f"未确认清理 {'、'.join(self.created)}：{exc}")


class FengbianService:
    def __init__(
        self, client: GenesisClient, mode: str = "pnl", job: Optional[str] = None,
        step: Optional[str] = None,
    ) -> None:
        _mode_config(mode)
        self._client = client
        self._mode = mode
        self._job = job
        self._step = step

    def _context(self, job: str, step: str, mode: str, *, known_layers: set[str] | None = None) -> FengbianContext:
        title, pairs, _ = _mode_config(mode)
        if any(c in part for part in (job, step) for c in ",=/\r\n\0"):
            raise ValueError("封边工单或 Step 名称无效。")
        names = {layer.name for layer in self._client.list_layers(job)}
        if known_layers is not None:
            known_layers.update(names)

        def present(layer: str) -> bool:
            return layer in names and self._client.exists("layer", f"{job}/{step}/{layer}")

        layers = tuple(FengbianLayerStatus(src, temp, dst, present(src), present(dst))
                       for src, temp, dst in pairs)
        return FengbianContext(job, step, mode, title, layers)

    def _resolve_set_step(self, job: str, config: StepNamingConfig) -> str:
        try:
            steps = self._client.list_steps(job)
        except (OSError, RuntimeError, ValueError):
            steps = ()
        target = resolve_step_by_role(steps, ROLE_SET, config)
        if not target:
            raise RuntimeError(f"当前 JOB {job} 没有 SET（连片）Step，无法执行 SET封边。")
        if not _has_unique_role(target, ROLE_SET, config):
            raise RuntimeError(f"{target} 未识别为唯一连片角色，已停止封边。")
        return target

    def load_context(self) -> FengbianContext:
        client = self._client
        if self._job is None and self._step is None:
            job, step = client.get_active_context(live=True)
        else:
            job, step = client.resolve_context(self._job, self._step, error_message="未提供有效的封边工单和 Step。")
        if self._mode == "set":
            config = load_step_naming_config()
            if not _has_unique_role(step, ROLE_SET, config):
                step = self._resolve_set_step(job, config)
        return self._context(job, step, self._mode)

    def run_if_ready(self) -> Tuple[FengbianContext, Optional[FengbianResult]]:
        context = self.load_context()
        if context.mode in ("vent_pnl", "complex") or context.missing_layers or not context.active_pairs:
            return context, None
        return context, self.run(FengbianRequest(context.job, context.step, context.mode))

    def run(self, request: FengbianRequest) -> FengbianResult:
        job, step, mode = request.job.strip(), request.step.strip(), request.mode
        title, _, expected_role = _mode_config(mode)
        if not job or not step:
            return FengbianResult(False, mode, message="未提供有效的封边工单和 Step。")
        config = load_step_naming_config()
        if not _has_unique_role(step, expected_role, config):
            role_label = "拼板" if expected_role == ROLE_PNL else "连片"
            return FengbianResult(False, mode, message=f"{step} 未识别为唯一{role_label}角色，已停止封边。")
        client = self._client
        cleanup_errors: List[str] = []
        failure = ""
        completed = False
        context: Optional[FengbianContext] = None
        try:
            names: set[str] = set()
            context = self._context(job, step, mode, known_layers=names)
            if context.missing_layers:
                missing = ", ".join(context.missing_layers)
                return FengbianResult(False, mode, message=f"当前 STEP 存在源/目标层不成对的图层：{missing}")
            if not context.active_pairs:
                return FengbianResult(False, mode, message="当前 STEP 没有可执行的封边图层。")

            styles = resolve_styles(request, tuple(p.target_layer for p in context.active_pairs))
            context = replace(context, pairs=tuple(p for p in context.active_pairs if p.target_layer in styles))
            work = _PanelWork(client, context, cleanup_errors, styles, names)
            if mode == "set":
                work.check_active_job()
            else:
                work.check_active()
            with client.command_scope(cleanup_errors):
                client.open_step(job, step)
                work.check_active()
                with client.working_units("mm", cleanup_errors), client.preserve_editor_state(
                    cleanup_errors, guard=work.check_active, strict_snapshot=True,
                ):
                    try:
                        work.prepare()
                        work.commit()
                        completed = True
                    except _ERRORS as exc:
                        raise RuntimeError(f"{exc}\n{job}/{step} {work.recover()}") from exc
                    finally:
                        work.cleanup()
        except _ERRORS as exc:
            logger.exception("%s失败", title)
            failure = f"{title}失败：{exc}"

        if cleanup_errors:
            cleanup_message = "收尾失败：" + "、".join(cleanup_errors)
            failure = f"{failure}\n{cleanup_message}" if failure else cleanup_message
        targets = tuple(pair.target_layer for pair in context.active_pairs) if completed and context is not None else ()
        if failure:
            if completed:
                failure += "\n目标层已写回并复核，请核对现场，不要重复执行。"
            return FengbianResult(False, mode, targets, failure)
        return FengbianResult(True, mode, targets, f"{title}完成")
