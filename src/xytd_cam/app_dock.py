"""贴边侧栏入口，使用 --preview 离线预览。"""

from __future__ import annotations

import ctypes
import logging
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Iterator

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.dock_window import DockWindow, _PreviewDockService
from xytd_cam.ui.tokens import APP_TITLE_DOCK
from xytd_cam.ui.window_utils import show_error_dialog

_MUTEX_NAME = "Local\\XYTD_CAM_Dock"
_ERROR_ALREADY_EXISTS = 183


@contextmanager
def _single_instance() -> Iterator[bool]:
    if sys.platform != "win32":
        yield True
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    handle = create_mutex(None, False, _MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != _ERROR_ALREADY_EXISTS
    finally:
        close_handle(handle)


def _wake_existing_window() -> None:
    user32 = ctypes.WinDLL("user32")
    find_window = user32.FindWindowW
    find_window.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find_window.restype = wintypes.HWND
    show_window = user32.ShowWindowAsync
    show_window.argtypes = (wintypes.HWND, ctypes.c_int)
    show_window.restype = wintypes.BOOL
    set_foreground = user32.SetForegroundWindow
    set_foreground.argtypes = (wintypes.HWND,)
    set_foreground.restype = wintypes.BOOL

    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        hwnd = find_window(None, APP_TITLE_DOCK)
        if hwnd:
            show_window(hwnd, 9)  # SW_RESTORE
            set_foreground(hwnd)
            return
        time.sleep(0.05)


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
        return DockWindow(_PreviewDockService(), preview_mode=True).show()
    try:
        with _single_instance() as first_instance:
            if not first_instance:
                _wake_existing_window()
                return 0
            setup_logging()
            _install_excepthook()
            return DockWindow(DockService()).show()
    except Exception as exc:
        logging.getLogger(__name__).exception("鑫盈通达 CAM 启动失败")
        show_error_dialog("鑫盈通达 CAM 启动失败", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
