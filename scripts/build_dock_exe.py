"""在项目目录内构建 Windows 贴边侧栏。"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "XYTD_Dock"


def main() -> None:
    subprocess.run([
        "py", "-3.8", "-m", "PyInstaller", "--onedir", "--windowed", "--noconfirm", "--clean",
        "--name", NAME, "--specpath", "build", "--paths", str(ROOT / "src"),
        "--exclude-module", "tkinter", "--exclude-module", "numpy",
        "--icon", str(ROOT / "assets/xytd_logo.ico"),
        "--add-data", f"{ROOT / 'assets/xytd_logo.png'};assets",
        "--add-data", f"{ROOT / 'assets/xytd_logo.ico'};assets",
        str(ROOT / "src/xytd_cam/app_dock.py"),
    ], cwd=ROOT, check=True)
    exe = ROOT / "dist" / NAME / f"{NAME}.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"未找到打包产物 {exe}")
    print(f"已生成 {exe}")


if __name__ == "__main__":
    main()
