"""从当前 Windows CPython 3.12 x64 制作本地独立钻带机台工具包。"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from xytd_cam.modules.drl import drl_machine_site as site

DRL = Path("src/xytd_cam/modules/drl")
FILES = (
    "scripts/drl_machine_install.py", "scripts/genesis_runner_compat.py",
    "src/xytd_cam/__init__.py", "src/xytd_cam/modules/__init__.py", "src/xytd_cam/modules/drl/__init__.py",
    "src/xytd_cam/modules/drl/drl_machine_site.py", *((DRL / name).as_posix() for name in site.SCRIPTS),
)
BINARIES = (
    "python.exe", "python312.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll",
    "DLLs/_ctypes.pyd", "DLLs/libffi-8.dll", "LICENSE.txt",
)
# 仅安装器和两个 Hook 的标准库。哈希走 CPython 内置 _sha2，无 site 或第三方包。
MODULES = """
__future__ _collections_abc _compression _weakrefset abc argparse bisect codecs contextlib copyreg
csv enum fnmatch functools genericpath gettext hashlib io ipaddress keyword locale ntpath operator os
pathlib posixpath random reprlib shutil signal stat struct subprocess tempfile threading types typing
warnings weakref zipimport copy dataclasses traceback linecache textwrap tokenize token string
""".split()
PACKAGES = ("collections", "ctypes", "encodings", "importlib", "json", "re", "urllib")


def _runtime(folder: Path) -> None:
    home = Path(sys.base_prefix).resolve(strict=True)
    folder.mkdir()
    for name in BINARIES:
        (folder / Path(name).name).write_bytes(site.read(home / name))
    lib = home / "Lib"
    with zipfile.ZipFile(folder / "python312.zip", "x") as archive:
        sources = [lib / f"{name}.py" for name in MODULES]
        for package in PACKAGES:
            sources.extend(sorted((lib / package).glob("*.py")))
        for path in sources:
            item = zipfile.ZipInfo(path.relative_to(lib).as_posix())
            site.plain(path)
            archive.writestr(item, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    (folder / "python312._pth").write_bytes(b"python312.zip\r\n.\r\n")


def _inventory(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha256(site.read(p)).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file() and p != folder / "SHA256.json"}


def _probe(folder: Path) -> None:
    # 使用包内解释器执行安装器自己的无副作用预检，无工单、无安装写入。
    probe = (
        "import sys,pathlib; p=pathlib.Path; root=p.cwd();"
        "assert p(sys.executable)==root/'python/python.exe';"
        "assert [p(s) for s in sys.path]==[root/'python/python312.zip',root/'python'];"
        "sys.path[:0]=['src','scripts'];"
        "import drl_machine_install as m;"
        "s=m.site; exe=p(sys.executable);"
        "s.read(root/'machine.def',s.MACHINE_SHA256);"
        "s.manifest(exe,s.sources());"
        "m._probe(exe,root/'src/xytd_cam/modules/drl/drl_machine_hook.py');print('OK')"
    )
    result = subprocess.run([str(folder / "python/python.exe"), "-I", "-B", "-S", "-c", probe],
                            cwd=folder, capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or result.stdout.strip() != b"OK" or result.stderr:
        raise RuntimeError("工具包预检失败 " + result.stderr.decode("ascii", "replace")[-1200:])


def build(dest: Path, machine: Path) -> dict[str, str]:
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise ValueError("需要 Windows 64 位 Python 3.12。")
    if (not dest.is_absolute() or not dest.name or "e105" in {part.lower() for part in dest.parts}
            or not dest.name.isascii() or not dest.name.replace("_", "").replace("-", "").isalnum()):
        raise ValueError("使用本地无空格 ASCII 新目录，禁止 e105。")
    site.plain(dest.parent, directory=True)
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    definition = site.read(machine, site.MACHINE_SHA256)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp) / "kit"
        folder.mkdir()
        _runtime(folder / "python")
        for name in FILES:
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(site.read(ROOT / name))
        (folder / "machine.def").write_bytes(definition)
        entries = _inventory(folder)
        (folder / "SHA256.json").write_text(json.dumps(entries, sort_keys=True, indent=2), encoding="ascii")
        _probe(folder)
        if _inventory(folder) != entries:
            raise ValueError("自检期间文件变化，停止生成。")
        folder.rename(dest)
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--machine", required=True, type=Path)
    args = parser.parse_args()
    try:
        entries = build(args.dest, args.machine)
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"{len(entries)} files, SHA256.json {sha256((args.dest / 'SHA256.json').read_bytes()).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
