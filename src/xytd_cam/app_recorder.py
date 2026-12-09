"""独立需求采集器入口，支持离线预览。"""

from __future__ import annotations

import ctypes
import logging
import sys
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Iterator, Optional, Sequence

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.modules.recorder import RecorderService
from xytd_cam.ui.tokens import BRAND_NAME, RECORDER_VERSION

_MUTEX_NAME = "Local\\XYTD_CAM_Recorder"
_ERROR_ALREADY_EXISTS = 183
_WINDOW_TITLE = f"Genesis 需求采集器 {RECORDER_VERSION} - {BRAND_NAME}"


@contextmanager
def _single_instance() -> Iterator[bool]:
    if sys.platform != "win32":
        yield True
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    ctypes.set_last_error(0)
    handle = create(None, False, _MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != _ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(handle)


def _wake_existing_window() -> None:
    if sys.platform != "win32":
        return
    user = ctypes.WinDLL("user32")
    user.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    user.FindWindowW.restype = wintypes.HWND
    user.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
    user.SetForegroundWindow.argtypes = (wintypes.HWND,)
    hwnd = user.FindWindowW(None, _WINDOW_TITLE)
    if hwnd:
        user.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        user.SetForegroundWindow(hwnd)


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        with _single_instance() as first:
            if not first:
                _wake_existing_window()
                return 0
            from xytd_cam.ui.recorder_window import RecorderWindow, _PreviewRecorderService

            args = sys.argv[1:] if argv is None else argv
            RecorderWindow(_PreviewRecorderService() if "--preview" in args else RecorderService()).show()
            return 0
    except Exception as exc:
        logging.getLogger(__name__).exception("Genesis 需求采集器启动失败")
        from xytd_cam.ui.window_utils import show_error_dialog

        show_error_dialog("Genesis 需求采集器启动失败", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
