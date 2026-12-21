"""Windows session-local save watcher for the current checkout."""

import argparse
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import subprocess
import sys
import time

from lint import ROOT, check_paths, code_paths


def snapshot(root):
    state = {}
    for path in code_paths(root):
        try:
            info = (root / path).lstat()
        except FileNotFoundError:
            continue
        state[path] = info.st_mtime_ns, info.st_size, info.st_ino
    return state


def event_name(root):
    key = hashlib.sha256(str(root.resolve()).casefold().encode()).hexdigest()
    return "Local\\XYTD_CAM_Lint_" + key


def kernel_api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, flag, word = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
    signatures = {
        "CreateEventW": (handle, [wintypes.LPVOID, flag, flag, wintypes.LPCWSTR]),
        "OpenEventW": (handle, [word, flag, wintypes.LPCWSTR]),
        "SetEvent": (flag, [handle]),
        "CloseHandle": (flag, [handle]),
        "FindFirstChangeNotificationW": (handle, [wintypes.LPCWSTR, flag, word]),
        "FindNextChangeNotification": (flag, [handle]),
        "FindCloseChangeNotification": (flag, [handle]),
    }
    for name, (result, args) in signatures.items():
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, args
    return kernel


def running(root, stop=False):
    kernel = kernel_api()
    event = kernel.OpenEventW(0x0002, False, event_name(root))  # EVENT_MODIFY_STATE
    if not event:
        if ctypes.get_last_error() != 2:
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    try:
        if stop and not kernel.SetEvent(event):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        kernel.CloseHandle(event)


def watch(root):
    from PyQt5.QtCore import QTimer, Qt, QWinEventNotifier
    from PyQt5.QtWidgets import QApplication, QMessageBox

    # The desktop notifier needs the native Windows backend even in a Qt test shell.
    app = QApplication(["lint_watch", "-platform", "windows"])
    app.setQuitOnLastWindowClosed(False)
    box = QMessageBox()
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle("XYTD_CAM · 保存检查失败")
    box.setTextFormat(Qt.PlainText)
    box.setWindowFlag(Qt.WindowStaysOnTopHint)

    def report(errors):
        if not errors:
            box.hide()
            return
        box.setText("\n".join(errors[:6]))
        box.setDetailedText("\n".join(errors) if len(errors) > 6 else "")
        box.show()
        box.raise_()

    kernel = kernel_api()
    # Watch names, size and last writes, including atomic replace and new directories.
    change = kernel.FindFirstChangeNotificationW(str(root), True, 0x01 | 0x02 | 0x08 | 0x10)
    if change == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    stop = None
    try:
        previous = snapshot(root)
        stop = kernel.CreateEventW(None, True, False, event_name(root))
        if not stop:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return 0
        changes = QWinEventNotifier(change)
        shutdown = QWinEventNotifier(stop)
        timer = QTimer()
        timer.setSingleShot(True)
        pending = {}

        def rescan():
            nonlocal previous
            try:
                current = snapshot(root)
                changed = [p for p, stamp in current.items() if previous.get(p) != stamp]
                removed = set(pending).difference(current)
                if changed or removed:
                    if not box.isVisible():
                        pending.clear()
                    for path in removed:
                        pending.pop(path, None)
                    for path in changed:
                        issues = list(check_paths(root, [path]))
                        if issues:
                            pending[path] = issues
                        else:
                            pending.pop(path, None)
                    report([error for group in pending.values() for error in group])
                previous = current
            except (OSError, UnicodeError) as exc:
                report([f"lint 监听检查失败：{exc}"])

        def schedule():
            if not kernel.FindNextChangeNotification(change):
                changes.setEnabled(False)
                QMessageBox.critical(None, "XYTD_CAM", "文件监听已中断，请重新启动监听。")
                app.exit(1)
            elif not timer.isActive():
                timer.start(300)

        timer.timeout.connect(rescan)
        changes.activated.connect(schedule)
        shutdown.activated.connect(app.quit)
        return app.exec_()
    finally:
        kernel.FindCloseChangeNotification(change)
        if stop:
            kernel.CloseHandle(stop)


def main():
    parser = argparse.ArgumentParser(description="本次 Windows 登录期间监听项目代码保存")
    parser.add_argument("action", choices=("start", "stop", "status", "run"))
    action = parser.parse_args().action
    if action == "run":
        return watch(ROOT)
    active = running(ROOT, stop=action == "stop")
    child = None
    if action == "start" and not active:
        child = subprocess.Popen(
            [str(Path(sys.executable).with_name("pythonw.exe")), "-B", str(Path(__file__).resolve()), "run"],
            cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if action != "status":
        for _ in range(100):
            active = running(ROOT)
            if active == (action == "start"):
                break
            if child is not None and child.poll() is not None:
                break
            time.sleep(0.1)
    print("XYTD_CAM lint 监听" + ("运行中" if active else "未运行"))
    return int(active != (action != "stop"))


if __name__ == "__main__":
    sys.exit(main())
