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
