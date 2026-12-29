"""保留旧候选组查询入口，活动页由统一上下文解析器决定。"""

from __future__ import annotations

from dataclasses import dataclass

from .genesis_context import resolve_editor


@dataclass(frozen=True)
class ActiveEditor:
    job: str
    step: str
    group: str
    host: tuple[int, int, int]
    window: int


def identify_editor(instance, choices, gateway, directory, jobs):
    try:
        context = resolve_editor(instance, jobs, choices, gateway, directory)
    except (RuntimeError, OSError):
        return None
    if not context.group:
        return None
    # 多窗没有组号与 HWND 的直接对应关系，旧接口以 0 表示未知，不猜测首个句柄。
    view = context.view
    visible = view.editors - view.iconic if view else ()
    window = next(iter(visible)) if len(visible) == 1 else 0
    return ActiveEditor(context.job, context.step, context.group, view.host if view else (0, 0, 0), window)
