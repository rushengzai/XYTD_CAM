"""在 Windows 上用 Python 3.8 x64 构建单文件需求采集器。"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from xytd_cam.ui.tokens import RECORDER_VERSION

NAME = f"XYTD_Recorder_{RECORDER_VERSION}"


def main() -> None:
    if os.name != "nt" or sys.version_info[:2] != (3, 8) or struct.calcsize("P") != 8:
        raise RuntimeError("请在 Windows 上使用 Python 3.8 64 位构建。")
    exe = ROOT / "dist" / f"{NAME}.exe"
    build = ROOT / "build"
    for path in (exe, exe.parent, build, build / NAME, build / f"{NAME}.spec"):
        if path.resolve() != path:
            raise RuntimeError(f"构建输出路径被重定向：{path}")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm", "--clean",
        "--name", NAME, "--specpath", str(build), "--workpath", str(build), "--distpath", str(exe.parent),
        "--paths", str(ROOT / "src"), "--icon", str(ROOT / "assets/xytd_logo.ico"),
        "--add-data", f"{ROOT / 'assets/xytd_logo.png'};assets",
        "--add-data", f"{ROOT / 'assets/xytd_logo.ico'};assets",
        "--exclude-module", "tkinter", "--exclude-module", "numpy", "--exclude-module", "matplotlib",
        str(ROOT / "src/xytd_cam/app_recorder.py"),
    ], cwd=ROOT, check=True, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(build)})

    data = exe.read_bytes()
    if not data.startswith(b"MZ"):
        raise RuntimeError("采集器不是有效的 Windows 可执行文件。")
    header, = struct.unpack_from("<I", data, 0x3C)
    machine, = struct.unpack_from("<H", data, header + 4)
    subsystem, = struct.unpack_from("<H", data, header + 24 + 68)
    if data[header:header + 4] != b"PE\0\0" or (machine, subsystem) != (0x8664, 2):
        raise RuntimeError("采集器必须为 x64 Windows GUI（PE Subsystem 2）。")
    if b"requireAdministrator" in data or not re.search(rb'requestedExecutionLevel\s+level=["\']asInvoker["\']', data):
        raise RuntimeError("采集器必须按启动者的权限运行。")
    print(f"已生成 {exe}（{len(data) / (1024 * 1024):.2f} MiB，x64 GUI，asInvoker）")


if __name__ == "__main__":
    main()
