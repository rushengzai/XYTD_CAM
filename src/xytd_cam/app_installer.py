"""图形安装向导和静默安装入口。"""

from __future__ import annotations

import argparse
import importlib
import os
import shutil
import sys
import zipfile
from contextlib import ExitStack
from pathlib import Path, PurePosixPath
from typing import Optional, Sequence

if not __package__ and not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xytd_cam.modules.installer import InstallerService
from xytd_cam.contracts import InstallRequest


class _InstallerArguments(argparse.ArgumentParser):
    def _print_message(self, message, file=None):
        if file is None and sys.stderr is None:
            return
        super()._print_message(message, file)


def _prepare_gui_runtime():
    """首次导入界面前释放套件共用的 PyQt5 运行库和图标。"""
    unpacked = getattr(sys, "_MEIPASS", None)
    if not unpacked:
        return None
    root = Path(unpacked).resolve()
    with zipfile.ZipFile(root / "payload/XYTD_CAM_Suite.zip") as payload:
        for entry in payload.infolist():
            parts = PurePosixPath(entry.filename).parts
            if parts[:2] not in (("_internal", "PyQt5"), ("_internal", "assets")) or entry.is_dir():
                continue
            target = root.joinpath(*parts[1:]).resolve()
            if root not in target.parents or ".." in parts or "\\" in entry.filename:
                raise ValueError("安装包内的 Qt 运行库路径无效。")
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                with payload.open(entry) as source, target.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
    importlib.invalidate_caches()
    return os.add_dll_directory(str(root / "PyQt5/Qt5/bin")) if os.name == "nt" else None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _InstallerArguments(description="鑫盈通达 CAM 安装程序")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--silent", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--install-dir")
    parser.add_argument("--genesis-dir")
    parser.add_argument("--password", default="")
    args = parser.parse_args(argv)
    if args.silent:
        if not args.install_dir or not args.genesis_dir:
            parser.error("--silent 需要 --install-dir 和 --genesis-dir")
        service = InstallerService()
        # 静默入口没有预设选择器。由安装服务在持锁后沿用目标配置，新装取默认值。
        request = InstallRequest(args.install_dir, args.genesis_dir, step_naming_preset="", password=args.password)
        result = service.uninstall(request) if args.uninstall else service.install(request)
        output = sys.stdout if result.ok else sys.stderr
        if output is not None:
            print(result.message, file=output)
        return 0 if result.ok else 1
    if args.uninstall or args.install_dir is not None or args.genesis_dir is not None or args.password:
        parser.error("--uninstall、--install-dir、--genesis-dir 和 --password 需要 --silent")

    with ExitStack() as scope:
        directory = _prepare_gui_runtime()
        if directory is not None:
            scope.enter_context(directory)
        from xytd_cam.ui.apps.installer_window import InstallerWindow

        if args.preview:
            try:
                from xytd_cam.ui.previews.preview import _PreviewInstallerService
            except ModuleNotFoundError as exc:
                if not (exc.name or "").startswith("xytd_cam.ui.previews"):
                    raise
                from xytd_cam.ui.widgets.window_utils import show_error_dialog

                show_error_dialog("离线预览不可用", "当前生产版本不包含离线预览模块，请在源码环境运行预览。")
                return 1

            service: object = _PreviewInstallerService()
        else:
            service = InstallerService()
        InstallerWindow(service).show_modal()
    return 0


if __name__ == "__main__":
    sys.exit(main())
