"""贴边侧栏入口，使用 --preview 离线预览。"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt5.QtCore import QTimer

from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.core.diagnostics import prune_history, record
from xytd_cam.ui.widgets.diagnostic_center import new_task
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.tokens import APP_TITLE_DOCK
from xytd_cam.ui.widgets.window_utils import show_error_dialog, single_instance_guard

_MUTEX_NAME = "Local\\XYTD_CAM_Dock"
_LOGGER = logging.getLogger("xytd_cam.app_dock")


def _is_dev_mode() -> bool:
    return not getattr(sys, "frozen", False) and bool(os.environ.get("XYTD_DEV_SRC", "").strip())


def _ensure_dev_runner() -> None:
    """仅维护当前仓库的开发启动器指定的独立 Runner。"""
    root = Path(__file__).resolve().parents[2]
    src = root / "src"
    runner = root / "dist/XYTD_Runner/XYTD_Runner.exe"
    if (Path(os.environ["XYTD_DEV_SRC"].strip()) != src
            or Path(os.environ.get("XYTD_RUNNER_EXE", "")) != runner):
        return
    if runner.resolve() != runner:
        raise RuntimeError(f"开发 Runner 路径被重定向：{runner}")

    def run(command, timeout):
        return subprocess.run(
            command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace", timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def check():
        result = run([str(runner), "--dev-src", src.as_posix(), "--self-check"], 15)
        if (result.returncode or "OK" not in result.stdout.splitlines()
                or "Traceback" in result.stderr or "ModuleNotFoundError" in result.stderr):
            raise RuntimeError(result.stderr.strip() or f"自检未返回 OK（退出码 {result.returncode}）")

    try:
        check()
        return
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        _LOGGER.warning("开发 Runner 自检失败，尝试重新构建：%s", exc)

    # F11 由 pythonw.exe 启动，构建脚本需要同一个环境的控制台解释器。
    python = Path(sys.executable).with_name("python.exe")
    try:
        result = run([str(python), "scripts/build_installer.py", "--target", "runner"], 180)
        if result.returncode:
            _LOGGER.error("开发 Runner 构建失败：%s\n%s", result.stdout, result.stderr)
            raise RuntimeError((result.stderr or result.stdout).strip()[-500:] or f"退出码 {result.returncode}")
        check()
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        raise RuntimeError(
            f"开发 Runner 自动重建或复检失败：{exc}\n"
            "请在仓库根目录运行 .venv312\\Scripts\\python.exe scripts/build_installer.py --target runner（或 py -3.12）排查。"
        ) from exc
    _LOGGER.info("开发 Runner 已重建，源码自检通过")


def _install_excepthook() -> None:
    previous = sys.excepthook
    previous_thread = threading.excepthook

    def _thread_hook(args):
        try:
            if not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
                record(new_task(), "后台线程异常", str(args.exc_value), args.exc_value,
                       critical=True, tb=args.exc_traceback)
        finally:
            previous_thread(args)

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            previous(exc_type, exc_value, exc_tb)
            return
        _LOGGER.error("未捕获的界面异常", exc_info=(exc_type, exc_value, exc_tb))
        try:
            detail = str(exc_value) or exc_type.__name__
            report = record(new_task(), "程序运行异常", detail, exc_value, critical=True, tb=exc_tb)
            show_error_dialog("程序运行异常", detail, report=report)
        except Exception:
            previous(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook
    threading.excepthook = _thread_hook


def _run_prune_history_safely() -> None:
    try:
        prune_history()
    except Exception:
        _LOGGER.debug("后台清理诊断历史失败", exc_info=True)


def _schedule_history_prune() -> None:
    def _start_thread() -> None:
        try:
            threading.Thread(
                target=_run_prune_history_safely,
                name="xytd-prune-history",
                daemon=True,
            ).start()
        except Exception:
            _LOGGER.debug("启动后台诊断清理线程失败", exc_info=True)

    QTimer.singleShot(3000, _start_thread)


def main() -> int:
    if "--preview" in sys.argv:
        try:
            from xytd_cam.ui.previews.preview import _PreviewDockService
        except ModuleNotFoundError as exc:
            if not (exc.name or "").startswith("xytd_cam.ui.previews"):
                raise
            show_error_dialog("离线预览不可用", "当前生产版本不包含离线预览模块，请在源码环境运行预览。")
            return 1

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
            if dev_mode:
                _ensure_dev_runner()
            dock = DockWindow(DockService())
            if dev_mode:
                dock.setWindowTitle(title)
            _schedule_history_prune()
            return dock.run()
    except Exception as exc:
        _LOGGER.exception("鑫盈通达 CAM 启动失败")
        report = record(new_task(), "工作台启动失败", str(exc), exc, critical=True)
        show_error_dialog("鑫盈通达 CAM 启动失败", str(exc), report=report)
        return 1


if __name__ == "__main__":
    sys.exit(main())
