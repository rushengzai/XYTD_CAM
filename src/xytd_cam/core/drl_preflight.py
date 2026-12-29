"""清重孔前检查 Genesis 钻带机台、已知 LT 布局和交付路径，不执行 Hook。"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Dict, Optional, Sequence, Tuple

from xytd_cam.core.export_sorter import resolve_version_root, sorted_drl_path
from xytd_cam.core.drl_machine import MACHINE
from xytd_cam.core.gateway_client import GENESIS_ROOTS, configured_genesis_dir

PROTOTYPE_MACHINE = "xytd_excellon_proto"
_LT_MACHINE = "lt_excellon"
_NCD = Path("sys/hooks/ncd")
_LT_DEPENDENCIES = (
    _NCD / "set_table",
    _NCD / "out_file",
    Path("AutoCAM.LT/ncd_set_table.LT.exe"),
    Path("AutoCAM.LT/ncd_out_file.LT.exe"),
)


def _genesis_root() -> Path:
    """以本次会话为准，不能借用另一套安装的文件补全缺件。"""
    directory = os.getenv("GENESIS_DIR", "").strip()
    if not directory:
        program = Path(os.getenv("GENESIS_EDIR", "").strip())
        if program.is_absolute():
            return program.parent  # GENESIS_EDIR 指向 e105 等程序目录。
        directory = configured_genesis_dir()
    if directory:
        root = Path(directory)
        if not root.is_absolute():
            raise RuntimeError("Genesis 根目录必须为绝对路径")
        return root
    roots = [root for root in GENESIS_ROOTS if (root / "sys").is_dir()]
    if len(roots) != 1:
        raise RuntimeError("无法确定唯一的 Genesis 根目录，请核对 GENESIS_DIR 和安装配置")
    return roots[0]


def read_drill_font() -> bytes:
    """只从当前 Genesis 根目录读取同版钻孔字体，禁止从其他安装补缺。"""
    return (_genesis_root() / "fw/lib/fonts/canned_57").read_bytes()


def _file_issue(path: Path) -> str:
    try:
        if not path.is_file():
            return "未找到文件"
        with path.open("rb") as stream:
            return "" if stream.read(1) else "空文件"
    except OSError as exc:
        return f"无法读取（{exc}）"


def _invalid_component(name: str) -> bool:
    # NTFS 的单个目录项上限为 255 个 UTF-16 代码单元。
    return (not name or name.endswith((".", " ")) or bool(re.search(r'[\x00-\x1f<>:"/\\|?*]', name))
            or PureWindowsPath(name).is_reserved() or len(name.encode("utf-16-le")) > 255 * 2)


def check_drl_dependencies(machine: str, *, deployment: Optional[Path] = None) -> Optional[Dict[str, dict]]:
    """常规机台只读检查已知依赖。显式指定隔离站清单时另核实部署并返回已验证的工单基准。"""
    name = machine.strip()
    if _invalid_component(name) or "," in name or "=" in name:
        raise RuntimeError("钻带机台名无效，请填写机台名称，勿使用路径或命令分隔符。")
    if name.casefold() == PROTOTYPE_MACHINE:
        if deployment is not None and name == PROTOTYPE_MACHINE:
            from xytd_cam.core.drl_deployment import check_deployment

            return check_deployment(deployment)
        raise RuntimeError(
            f"机台 {PROTOTYPE_MACHINE} 仅供离线原型使用，专用 set_table 和 out_file 接入尚未验证，禁止正式导出。"
        )
    if deployment is not None:
        raise RuntimeError("专用机台部署清单不能用于其他机台。")
    if name.casefold() == _LT_MACHINE and name != _LT_MACHINE:
        raise RuntimeError(f"LT Hook 按机台名精确匹配，请使用 {_LT_MACHINE}。")
    if name.casefold() == MACHINE and name != MACHINE:
        raise RuntimeError(f"独立机台 Hook 按机台名精确匹配，请使用 {MACHINE}。")

    try:
        root = _genesis_root()
    except (OSError, RuntimeError) as exc:
        raise RuntimeError(f"钻带机台 {name} 预检失败：{exc}。") from exc
    if name == MACHINE:
        from xytd_cam.core.drl_machine_site import check_site

        check_site(root)
        return None
    required = [_NCD / "config/machines" / name]
    if name == _LT_MACHINE:
        required.extend(_LT_DEPENDENCIES)
    issues = []
    for item in required:
        issue = _file_issue(root / item)
        if issue:
            issues.append(f"{item.as_posix()}（{issue}）")
    if issues:
        raise RuntimeError(
            f"钻带机台 {name} 依赖预检失败，按标准布局检查 {root.as_posix()}："
            + "、".join(issues) + "。如使用自定义布局，请核对实际部署路径。"
        )


def _probe_directory(directory: Path) -> None:
    """仅在最近已有的上级目录试写，不能因清重孔失败而留下新目录。"""
    parent = directory
    while not parent.exists():
        if parent.is_symlink() or parent == parent.parent:
            raise RuntimeError(f"钻带输出目录不可用：{directory}")
        parent = parent.parent
    if not parent.is_dir():
        raise RuntimeError(f"钻带输出目录被文件占用：{parent}")
    with tempfile.TemporaryFile(dir=parent, prefix=".xytd_drl_") as probe:
        probe.write(b"0")


def drl_output_paths(target: Path, job: str, filenames: Sequence[str], *,
                     auto_sort: bool, scaled: bool) -> Tuple[Path, ...]:
    """预检与交付共用带料号前缀的目标路径，不受 Genesis 中转策略影响。"""
    root = (resolve_version_root(target, job) if auto_sort else target).absolute()
    return tuple(sorted_drl_path(root, name, scaled=scaled) if auto_sort else root / name
                 for name in filenames)


def check_drl_output(target: Path, job: str, filenames: Sequence[str], *, auto_sort: bool, scaled: bool) -> None:
    """核对本批带料号前缀的钻带目标，不创建正式目录或打开旧成品写入。"""
    parts = target.parts[1:] if target.anchor else target.parts
    if (target.anchor and not target.is_absolute()) or any(_invalid_component(part) for part in parts):
        raise RuntimeError(f"钻带输出目录无效：{target}")
    if not filenames or not job.strip():
        raise RuntimeError(f"钻带输出缺少工单或文件名：{target}")
    folders = set()
    seen = set()
    path = target
    try:
        paths = drl_output_paths(target, job, filenames, auto_sort=auto_sort, scaled=scaled)
        for name, path in zip(filenames, paths):
            if _invalid_component(name) or "," in name or not name.lower().endswith(".drl"):
                raise RuntimeError(f"钻带输出文件名无效：{name!r}")
            if name.casefold() in seen:
                raise RuntimeError(f"钻带输出文件名重复：{name}")
            seen.add(name.casefold())
            folders.add(path.parent)
            try:
                mode = path.lstat().st_mode
            except (FileNotFoundError, NotADirectoryError):
                continue
            if not stat.S_ISREG(mode):
                raise RuntimeError(f"钻带输出文件路径已被占用：{path}")
            if not mode & 0o222 or not os.access(path, os.W_OK):
                raise RuntimeError(f"钻带输出文件只读或不可写：{path}")
        for path in folders:
            _probe_directory(path)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"钻带输出路径预检失败：{path}（{exc}）") from exc
