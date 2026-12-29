"""只读枚举当前 Xmanager 窗口。窗口的业务目标由各自的 JobScope 持有。"""

from __future__ import annotations

from .genesis_instance import GenesisInstance
from .genesis_windows import EditorWindows, editor_windows


class EditorChanged(RuntimeError):
    """派发脚本前无法核实当前实例或编辑页。"""


def window_view(instance: GenesisInstance) -> EditorWindows | None:
    try:
        return editor_windows(instance)
    except (RuntimeError, OSError) as exc:
        raise EditorChanged(str(exc)) from exc


class EditorBinding:
    """兼容旧的当前页探测调用。只验证本次快照，不记忆上次窗口或页名。"""

    @staticmethod
    def check(instance: GenesisInstance) -> EditorWindows | None:
        view = window_view(instance)
        if view is not None and not (view.editors - view.iconic):
            if view.iconic:
                raise EditorChanged("Genesis 编辑窗口已最小化，请还原目标页后刷新。")
            raise EditorChanged("没有可核实的 Genesis 编辑窗口，请打开目标页后刷新。")
        return view
