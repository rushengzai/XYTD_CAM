"""贴边侧栏入口，使用 --preview 离线预览。"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.dock_window import DockWindow
from xytd_cam.ui.tokens import APP_TITLE_DOCK
from xytd_cam.ui.window_utils import show_error_dialog, single_instance_guard

_MUTEX_NAME = "Local\\XYTD_CAM_Dock"


def _is_dev_mode() -> bool:
    return not getattr(sys, "frozen", False) and bool(os.environ.get("XYTD_DEV_SRC", "").strip())


def _install_excepthook() -> None:
    logger = logging.getLogger(__name__)
    previous = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            previous(exc_type, exc_value, exc_tb)
            return
        logger.error("未捕获的界面异常", exc_info=(exc_type, exc_value, exc_tb))
        try:
            show_error_dialog("程序运行异常", str(exc_value) or exc_type.__name__)
        except Exception:
            previous(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def main() -> int:
    if "--preview" in sys.argv:
        from xytd_cam.ui.preview import _PreviewDockService

        return DockWindow(_PreviewDockService(), preview_mode=True).run()
    dev_mode = _is_dev_mode()
    mutex_name = "Local\\XYTD_CAM_Dock_Dev" if dev_mode else _MUTEX_NAME
    title = f"{APP_TITLE_DOCK} [DEV]" if dev_mode else APP_TITLE_DOCK
    try:
        with single_instance_guard(mutex_name, title) as first_instance:
            if not first_instance:
                return 0
            setup_logging()
            _install_excepthook()
            dock = DockWindow(DockService())
            if dev_mode:
                dock.setWindowTitle(title)
            return dock.run()
    except Exception as exc:
        logging.getLogger(__name__).exception("鑫盈通达 CAM 启动失败")
        show_error_dialog("鑫盈通达 CAM 启动失败", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
