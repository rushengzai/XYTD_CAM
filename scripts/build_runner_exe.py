"""在项目目录内构建 Windows 统一执行器。"""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "XYTD_Runner"


def main() -> None:
    subprocess.run([
        "py", "-3.8", "-m", "PyInstaller", "--onedir", "--console", "--noconfirm", "--clean",
        "--name", NAME, "--specpath", "build", "--paths", str(ROOT / "src"),
        "--exclude-module", "tkinter", "--exclude-module", "numpy", "--exclude-module", "matplotlib",
        "--exclude-module", "PyQt5",
        "--icon", str(ROOT / "assets/xytd_logo.ico"),
        "--add-data", f"{ROOT / 'assets/xytd_logo.png'};assets",
        "--add-data", f"{ROOT / 'assets/xytd_logo.ico'};assets",
        str(ROOT / "src/xytd_cam/app_runner.py"),
    ], cwd=ROOT, check=True)
    exe = ROOT / "dist" / NAME / f"{NAME}.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"未找到打包产物 {exe}")
    data = exe.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    subsystem = struct.unpack_from("<H", data, pe + 0x5C)[0]
    if subsystem != 3:
        raise RuntimeError(f"期望 Console 子系统(3)，实际为 {subsystem}")
    print(f"已生成 {exe}")


if __name__ == "__main__":
    main()
