"""独立钻带机台站点检查。只读核对安装组合，不加载站点代码。"""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from .drl_machine import MACHINE

NCD = Path("sys/hooks/ncd")
SITE = NCD / (MACHINE + ".d")
DEFINITION = NCD / "config/machines" / MACHINE
MACHINE_SHA256 = "66227b9b6a63c4d756f0ff698d5533c811551a46f4f4116798b6bf84704bcfd4"
SCRIPTS = ("drl_machine_hook.py", "drl_machine.py", "drl_machine_input.py")
HOOKS = ("set_table", "out_file")
INSTALLED = (*SCRIPTS, "site.json", *(name + ".original" for name in HOOKS))
# 此原包 out_file 在通用机台进入前就有语法错误。站点须显式选择同包已验副本。
ORIGINAL_G01 = ("a761eed3d8858e37fc401dcbfd05c3497065d60d04ba16fb7d03c0bb817207c9",
                "18397c916dc5b45acadbffe13bbc17b855c745e21c6bce5ca1e5e32d3e807dcf")
VERIFIED_SAVE = "8f9d4e067d754f8c5b9aca398e98487fcddb3abf36ac53935f8db793456e31cf"
# 只认已核实的整对原件，不接受单个相似脚本或拼接组合。
PAIRS = {
    (ORIGINAL_G01[0], VERIFIED_SAVE),
    ("9077726cefc537e302531f59c1930cfa56088fb5628dc0c929780881b6dd6fc4",
     "01b79ca334d7e8bee1547b3198c8aa66e21b5ba85c658468dfe709f0e5225974"),
    ("2a8f41164fa5ceab45644427f0527846f5f835034232aec38b7ee666637c425c",
     "da81fbecb0ac9f384dc13b44b2b2fc36da52c1925c0f95fb804ccd9bed60c751"),
}
FILES = {
    "e105/get/gfx.exe": "3b058aad28cc1aa112b81d281a25f7e4bfb8189b78e41e0fe7da812072fa33c8",
    "e105/nt/bin/csh.exe": "c1c3c33b6447191d735ccc4728e9e972557f3d3207e2e1cef14601767c840b67",
    "sys/hooks/ncd/create_nibble": "3afc1111a882dbbe5b83412c8d503c77b218188868ec9e1a7d12107f49ecf18c",
    "sys/hooks/ncd/create_slot": "c05aba5d82950139e39861b1fc65925eed0db434183314a9b0c83d7f9fde6d3d",
}

_BRANCH = b"""if ( $ncMACHINE == 'xytd_excellon') then
	set xytd_args = ( $#argv )
	@ xytd_i = 1
	while ( $xytd_i <= $#argv )
		set xytd_args = ( $xytd_args:q "x$argv[$xytd_i]" )
		@ xytd_i ++
	end
	%s -I -B -S %s %s $xytd_args:q
	exit $status
endif
"""


def _local(path: Path) -> None:
    if (not path.is_absolute() or path.drive.startswith("\\")
            or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part.endswith(".")
                   for part in path.parts[1:])):
        raise ValueError(f"仅支持本地无空格 ASCII 绝对路径：{path}")


def plain(path: Path, *, directory: bool = False) -> os.stat_result:
    _local(path)
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()
        if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"路径中含重解析点：{parent}")
        if parent != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"目录异常：{parent}")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"不支持链接或特殊文件：{path}")
    return info


def read(path: Path, expected: str = "") -> bytes:
    info = plain(path)
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError(f"文件已变化：{path}")
        raw = stream.read()
    if not raw or (expected and sha256(raw).hexdigest() != expected):
        raise ValueError(f"文件为空或版本不匹配：{path}")
    return raw


def check_root(root: Path) -> None:
    plain(root, directory=True)
    if not root.name or any(p.casefold() == "e105" for p in root.parts):
        raise ValueError("请选择独立的 Genesis 根目录。")
    if any(re.match(r"e\d", p.name, re.I) and p.name.lower() != "e105" for p in root.iterdir()):
        raise ValueError("同一根目录含其他 Genesis 版本，共用 Hook 未核验。")
    plain((root / DEFINITION).parent, directory=True)
    for file, digest in FILES.items():
        read(root / file, digest)


def originals(root: Path, *, backup: bool, use_verified_save: bool = False,
              restoring: bool = False, folder: Path = SITE) -> dict[str, bytes]:
    paths = {key: folder / (key + ".original") if backup else NCD / key for key in HOOKS}
    raw = {key: read(root / path) for key, path in paths.items()}
    hashes = tuple(sha256(raw[name]).hexdigest() for name in HOOKS)
    if hashes == ORIGINAL_G01:
        if not (backup or use_verified_save or restoring):
            raise ValueError("已识别原包 out_file 语法错误。须核对同包 1/out_file.save 后显式选择 --use-verified-save。")
        read(root / NCD / "1/out_file.save", VERIFIED_SAVE)
    elif hashes not in PAIRS:
        raise ValueError(f"未知的 set_table / out_file 组合，请保留现场并核对版本：{hashes}")
    elif use_verified_save:
        raise ValueError("--use-verified-save 只能适配已核对的原包语法错误组合。")
    return raw


def patched(raw: bytes, name: str, root: Path, python: Path) -> bytes:
    if name == "out_file" and sha256(raw).hexdigest() == ORIGINAL_G01[1]:
        raw = read(root / NCD / "1/out_file.save", VERIFIED_SAVE)
    # 不改变原脚本的其他字节，保留 LT 分支、通用机台及各自的换行习惯。
    markers = [b"\nsource " + src + eol for src in (b"$source_script", b"$1") for eol in (b"\r\n", b"\n")]
    matches = [m for m in markers if m in raw]
    if len(matches) != 1 or raw.find(matches[0]) != raw.rfind(matches[0]) or MACHINE.encode("ascii") in raw:
        raise ValueError(f"{name} 入口不唯一或已含独立机台分支。")
    marker = matches[0]
    eol = b"\r\n" if marker.endswith(b"\r\n") else b"\n"
    branch = _BRANCH % (python.as_posix().encode("ascii"), (root / SITE / SCRIPTS[0]).as_posix().encode("ascii"),
                        name.encode("ascii"))
    return raw.replace(marker, marker + branch.replace(b"\n", eol))


def sources() -> dict[str, bytes]:
    return {name: read(Path(__file__).parent / name) for name in SCRIPTS}


RUNTIME = ("python312.dll", "python3.dll", "python312.zip", "python312._pth", "python._pth",
           "vcruntime140.dll", "vcruntime140_1.dll", "_hashlib.pyd", "DLLs/_hashlib.pyd",
           "Lib/os.py", "Lib/hashlib.py", "Lib/pathlib.py", "Lib/json/__init__.py", "Lib/re/__init__.py")


def _runtime(python: Path) -> dict[str, str]:
    directory = python.parent
    files = {name: sha256(read(directory / name)).hexdigest()
             for name in RUNTIME if os.path.lexists(directory / name)}
    if "python312.dll" not in files or not {"python312.zip", "Lib/os.py"}.intersection(files):
        raise ValueError("缺少独立的 python312.dll 或标准库，请使用完整的 Python 3.12 运行环境。")
    return files


def manifest(python: Path, scripts: dict[str, bytes], *, version: int = 2) -> bytes:
    if python.name.lower() != "python.exe" or any(part.lower() == "e105" for part in python.parts):
        raise ValueError("须提供独立的 Python 3.12 解释器。")
    files = {name: sha256(data).hexdigest() for name, data in scripts.items()}
    files["python.exe"] = sha256(read(python)).hexdigest()
    if version == 2:
        files.update(_runtime(python))
    return json.dumps({"version": version, "python": python.as_posix(), "hashes": files},
                      sort_keys=True, ensure_ascii=True).encode("ascii")


def inspect_package(root: Path, folder: Path, *, restoring: bool) -> tuple[Path, dict[str, bytes]]:
    plain(folder, directory=True)
    if {p.name for p in folder.iterdir()} != set(INSTALLED):
        raise ValueError("独立机台安装目录残缺或有额外文件。")
    raw = read(folder / "site.json")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("python"), str):
        raise ValueError("独立机台安装记录损坏。")
    python = Path(data["python"])
    _local(python)
    if python.name.lower() != "python.exe" or any(part.lower() == "e105" for part in python.parts):
        raise ValueError("安装记录中的解释器路径异常。")
    scripts = {name: read(folder / name) for name in SCRIPTS}
    if data.get("version") == 1 and not restoring:
        raise ValueError("旧版站点未核验解释器环境，请先 restore 再 apply。")
    if restoring:
        # 撤回时不执行也不访问旧解释器。验证历史结构、部署文件和每个实际分支的归属。
        hashes = data.get("hashes")
        version = data.get("version")
        required = {"python.exe", *SCRIPTS}
        if (set(data) != {"version", "python", "hashes"} or type(version) is not int or version not in (1, 2)
                or not isinstance(hashes, dict) or not required <= hashes.keys()
                or not hashes.keys() <= (required if version == 1 else required.union(RUNTIME))
                or (version == 2 and ("python312.dll" not in hashes
                                      or not {"Lib/os.py", "python312.zip"}.intersection(hashes)))
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v) for v in hashes.values())
                or any(sha256(v).hexdigest() != hashes[k] for k, v in scripts.items())
                or python.as_posix() != data["python"]
                or raw != json.dumps(data, sort_keys=True, ensure_ascii=True).encode("ascii")):
            raise ValueError("原始部署证据不符，无法还原。")
    elif raw != manifest(python, scripts) or scripts != sources():
        raise ValueError("独立机台程序或运行环境与当前版本不符，请核对部署。")
    return python, originals(root, backup=True, folder=folder)


def inspect_site(root: Path, *, restoring: bool = False) -> tuple[Path, dict[str, bytes]]:
    python, original = inspect_package(root, root / SITE, restoring=restoring)
    for name, content in original.items():
        if read(root / NCD / name) != patched(content, name, root, python):
            raise ValueError(f"{name} 已被修改，机台分支或原有内容不一致。")
    read(root / DEFINITION, MACHINE_SHA256)
    return python, original


def check_site(root: Path) -> None:
    try:
        check_root(root)
        if os.path.lexists(root / "sys/.xytd-install.lock"):
            raise ValueError("安装锁存在，不能确认站点状态。")
        if os.environ.get("GENESIS_DIR") and Path(os.environ["GENESIS_DIR"]) != root:
            raise ValueError("当前 Genesis 根目录与机台不一致。")
        if os.environ.get("GENESIS_EDIR") and Path(os.environ["GENESIS_EDIR"]) not in (Path("e105"), root / "e105"):
            raise ValueError("当前 Genesis 版本路径与机台不一致。")
        inspect_site(root)
    except (OSError, ValueError, RecursionError) as exc:
        raise RuntimeError(f"独立机台 {MACHINE} 预检失败：{exc}") from exc
