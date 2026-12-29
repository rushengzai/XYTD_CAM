"""以实时实体清单约束同一 Genesis 实例的编辑组时间线。"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .editor_binding import EditorChanged, window_view
from .gateway_client import GatewayClient
from .genesis_instance import GenesisInstance
from .genesis_log import parse_group_timeline, read_instance_log
from .genesis_windows import EditorWindows
from .open_jobs import gateway_jobs, gateway_steps

Choices = tuple[tuple[str, tuple[str, ...]], ...]


class NoOpenTargets(EditorChanged):
    """已成功查询清单，但没有可用目标。"""


@dataclass(frozen=True)
class EditorGroup:
    job: str
    step: str
    group: str


@dataclass(frozen=True)
class ResolvedContext:
    instance: GenesisInstance
    jobs: tuple[str, ...]
    choices: Choices
    job: str
    step: str
    group: str | None
    source: str
    groups: tuple[EditorGroup, ...] = ()
    view: EditorWindows | None = None

    def group_for(self, job: str, step: str) -> str | None:
        return next((page.group for page in self.groups if _key(page.job, page.step) == _key(job, step)), None)


def _key(job: str, step: str) -> tuple[str, str]:
    return job.casefold(), step.casefold()


def _fallback(gateway, directory, instance):
    try:
        session, job, step = gateway.probe_editor(directory, timeout=5, can_dispatch=lambda: True, fresh=True)
    except EditorChanged:
        raise
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    if session != instance.session:
        raise EditorChanged("核对编辑页期间 Genesis 会话已变化，请刷新。")
    return _key(job, step)


def resolve_editor(instance: GenesisInstance, jobs: tuple[str, ...], choices: Choices,
                   gateway: GatewayClient, directory: Path, *, allow_display: bool = True) -> ResolvedContext:
    """已取到清单时复用同一次决策，避免旧入口与工作台采用不同排序。"""
    inventory = {_key(job, step): (job, step) for job, steps in choices for step in steps}
    view = window_view(instance)
    visible = view is None or bool(view.editors - view.iconic)
    hidden = {_key(*page) for page in view.icon_pages} if view else set()
    groups = ()
    job = step = source = ""
    group = None
    if visible:
        timeline = parse_group_timeline(read_instance_log(instance), instance)
        groups = tuple(EditorGroup(*inventory[_key(*page)], gid)
                       for gid, page in timeline.groups if _key(*page) in inventory and _key(*page) not in timeline.closed)
        active_key = _key(*timeline.active) if timeline.active else None
        if active_key in inventory and active_key not in hidden and active_key not in timeline.closed:
            candidate = next((item for item in groups if _key(item.job, item.step) == active_key), None)
            if candidate is None:
                job, step = inventory[active_key]
                source = "log_open"
        else:
            candidate = next((item for item in groups if _key(item.job, item.step) not in hidden), None)
        if candidate:
            job, step, group, source = candidate.job, candidate.step, candidate.group, "log_group"
        elif not job and view and allow_display:
            fallback = _fallback(gateway, directory, instance)
            if fallback in inventory and fallback not in hidden and fallback not in timeline.closed:
                job, step = inventory[fallback]
                source = "display_conf"
    if not job and len(jobs) == 1 and len(inventory) == 1:
        job, step = next(iter(inventory.values()))
        source = "single_step"
    if window_view(instance) != view:
        raise EditorChanged("识别期间 Genesis 图形窗口已变化，请刷新。")
    return ResolvedContext(instance, jobs, choices, job, step, group, source, groups, view)


def resolve_context(gateway: GatewayClient, directory: Path, *, allow_display: bool = True) -> ResolvedContext:
    instance = gateway.unique_instance()
    jobs = gateway_jobs(gateway, instance.session, directory)
    if not jobs:
        raise NoOpenTargets("请先打开工单及目标 Step 编辑页。")
    choices = tuple((job, steps) for job in jobs
                    if (steps := gateway_steps(gateway, instance.session, directory, job)))
    if not choices:
        raise NoOpenTargets("当前工单没有可用的 Step，请核对后刷新。")
    context = resolve_editor(instance, jobs, choices, gateway, directory, allow_display=allow_display)
    if gateway.unique_instance() != instance:
        raise EditorChanged("识别期间 Genesis 实例已变化，请刷新。")
    return context
