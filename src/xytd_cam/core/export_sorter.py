"""Genesis 输出文件的中转、归档及目录记忆。"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, Optional, Sequence, Tuple

_VERSION = re.compile(r"([A-Za-z]\d)(?=[-_]|$)")
_PART_PREFIX = re.compile(r"^\d[A-Za-z]\d{4,}")
_DRL_SHRINK = re.compile(r"(?:^|[_ ])[xy]-[0-9]", re.IGNORECASE)
_GKO = re.compile(r"^(.*?gko)(\d+)(.*)$", re.IGNORECASE)
_LEGACY_JG = re.compile(r"^(.*?)-jg-(\d*)(.*)$", re.IGNORECASE)
_GREEN_OIL = re.compile(r"(^|[-_. ])ly\d*([-_. ]|$)", re.IGNORECASE)
_LASER_WORDS = ("gto", "gbo", "gko-")
_GERBER_WORDS = ("gbl", "gtl", "f01", "fo1", "gbs", "gts")


@dataclass(frozen=True)
class SortedFileDelivery:
    source_name: str
    target_path: str
    action: str


@dataclass(frozen=True)
class ExportSortResult:
    base_dir: str
    deliveries: Tuple[SortedFileDelivery, ...]

    @property
    def target_paths(self) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(delivery.target_path for delivery in self.deliveries))


def default_job_export_dir(job: str, kind_suffix: str, export_root=None) -> str:
    root = Path(export_root or os.getenv("XYTD_JOB_EXPORT_ROOT") or "D:/job").as_posix().rstrip("/")
    name = job.strip().upper()
    return f"{root}/{name}/{name}{kind_suffix}/"


def extract_version_dir(job: str) -> str:
    match = _VERSION.search(job.strip())
    return match[1].upper() if match else "A0"


def resolve_version_root(selected_dir: Path, job: str) -> Path:
    version = extract_version_dir(job)
    return selected_dir if selected_dir.name.upper() == version else selected_dir / version


def has_part_prefix(base_name: str, job: str) -> bool:
    name, job = base_name.lower(), job.strip().lower()
    if job and name.startswith(job) and (len(name) == len(job) or name[len(job)] in "-_ ."):
        return True
    first_segment = re.split(r"[-_ ]", job, maxsplit=1)[0]
    return (len(first_segment) >= 4 and name.startswith(first_segment)) or bool(_PART_PREFIX.match(name))


def is_stencil_name(base_name: str) -> bool:
    name = base_name.lower()
    return "gw" in name and "gwj" not in name


def resolve_eq_dir(version_root: Path) -> Path:
    eq = version_root / "EQ"
    children = [path for path in eq.iterdir() if path.is_dir()] if eq.is_dir() else []
    return children[0] if len(children) == 1 else eq


def compute_dxf_name_map(
    names: Sequence[str], jg_dir: Path,
) -> Tuple[Dict[str, str], Tuple[Tuple[Path, Path], ...]]:
    """规划本批 DXF 文件名和已有 JG 文件的改名，不写磁盘。"""
    present = {p.name.lower(): p for p in jg_dir.iterdir() if p.is_file()} if jg_dir.is_dir() else {}
    existing_dxf = (name for name in present if name.endswith(".dxf"))
    known_numbered = {match[1] for match in map(_GKO.match, existing_dxf) if match}
    name_map = {}
    gko_groups, legacy_groups = defaultdict(list), defaultdict(list)
    repairs = {}

    for name in names:
        gko = _GKO.match(name)
        legacy = _LEGACY_JG.match(name)
        if gko:
            gko_groups[gko[1].lower()].append((name, *gko.groups()))
        if legacy:
            legacy_groups[legacy[1].lower()].append((name, *legacy.groups()))
        name_map[name] = name

    for key, items in gko_groups.items():
        numbers = {num for _, _, num, _ in items}
        has_plain = any((pre + post).lower() in present for _, pre, _, post in items)
        multiple = len(numbers) > 1 or key in known_numbered or (has_plain and numbers != {"1"})
        for name, pre, _, post in items:
            plain, numbered = pre + post, pre + "1" + post
            if not multiple:
                name_map[name] = plain
            elif plain.lower() in present and numbered.lower() not in present:
                repairs[present[plain.lower()]] = jg_dir / numbered

    for items in legacy_groups.values():
        numbers = {num for _, _, num, _ in items if num}
        for name, pre, num, post in items:
            if _GKO.match(name):
                continue
            plain = pre + post
            if not num:
                name_map[name] = pre + "-" + post
            elif len(numbers) > 1 or plain.lower() in present:
                name_map[name] = pre + num + post
            else:
                name_map[name] = plain
    return name_map, tuple(repairs.items())


def _genesis_safe_path(path: Path) -> bool:
    value = path.absolute().as_posix()
    return value.isascii() and " " not in value and "," not in value


def needs_genesis_staging(target_dir: Path, *, auto_sort: bool) -> bool:
    return auto_sort or not _genesis_safe_path(target_dir)


@contextmanager
def genesis_staging_dir(target_dir: Path, *, auto_sort: bool) -> Iterator[Tuple[Path, bool]]:
    if not needs_genesis_staging(target_dir, auto_sort=auto_sort):
        target_dir.mkdir(parents=True, exist_ok=True)
        yield target_dir, False
        return

    with genesis_export_tempdir() as directory:
        yield directory, True


@contextmanager
def genesis_export_tempdir() -> Iterator[Path]:
    """每批独立的 Genesis 导出目录。是否使用它与后续分拣规则分开决定。"""
    temp = os.getenv("TEMP")
    root = Path(temp).absolute() if temp else Path("C:/tmp")
    if not _genesis_safe_path(root):
        root = Path("C:/tmp")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xytd_export_", dir=root) as directory:
        yield Path(directory)


def snapshot_export_files(directory: Path, extension: str) -> Dict[str, Tuple[int, int]]:
    files = {}
    for path in directory.iterdir():
        if path.name.casefold().endswith(extension.casefold()) and path.is_file():
            stat = path.stat()
            files[path.name] = (stat.st_mtime_ns, stat.st_size)
    return files


@contextmanager
def run_staged_export(target: Path, extension: str, *, auto_sort: bool):
    with genesis_staging_dir(target, auto_sort=auto_sort) as (directory, staged):
        before = snapshot_export_files(directory, extension)

        def changed_files():
            current = snapshot_export_files(directory, extension)
            return tuple(sorted(name for name, state in current.items() if before.get(name) != state))

        yield directory, staged, changed_files


def _deliver(source: Path, target: Path, action: str) -> SortedFileDelivery:
    destination = SortedFileDelivery(source.name, target.absolute().as_posix(), action)
    if source.absolute() == target.absolute():
        if not source.is_file():
            raise FileNotFoundError(source)
        return destination

    target.parent.mkdir(parents=True, exist_ok=True)
    # 先验证同目录临时副本，再发布，避免复制失败破坏已有目标。
    fd, name = tempfile.mkstemp(prefix=".xytd_export_", dir=target.parent)
    os.close(fd)
    pending = Path(name)
    try:
        shutil.copyfile(source, pending)
        if source.stat().st_size != pending.stat().st_size:
            raise OSError(f"搬运字节数不一致：{source} → {target}")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    if action == "move":
        source.unlink()
    return destination


def _sort_gerber(source: Path, version_root: Path, job: str, prefixed: bool) -> Tuple[SortedFileDelivery, ...]:
    if not prefixed:
        return (_deliver(source, resolve_eq_dir(version_root) / source.name, "move"),)

    production = version_root / "飞针资料" / "生产稿" / source.name
    moved = _deliver(source, production, "move")
    name = source.stem.lower()
    gerber_dir = version_root / "GERBER"
    if any(word in name for word in _LASER_WORDS):
        laser_name = _strip_laser_prefix(source.name, job) if "gko-" in name else source.name
        return moved, _deliver(production, gerber_dir / "激光晒网" / laser_name, "copy")
    if any(word in name for word in _GERBER_WORDS) or _GREEN_OIL.search(name):
        return moved, _deliver(production, gerber_dir / source.name, "copy")
    return (moved,)


def _strip_laser_prefix(name: str, job: str) -> str:
    prefix = re.match(r"^" + re.escape(job.strip()) + r"[-_ .]+", name, re.IGNORECASE) if job.strip() else None
    return name[prefix.end():] if prefix else name[name.lower().index("gko-"):]


def sorted_drl_path(version_root: Path, name: str, *, scaled: Optional[bool]) -> Path:
    """已按料号排除钢网后，预检与正式分拣共用同一套涨缩判定。"""
    stem = Path(name).stem
    directory = version_root / "DRL"
    if not (scaled is True or "+" in stem or _DRL_SHRINK.search(stem)):
        directory /= "一比一"
    return directory / name


def sort_exported_files(
    files: Sequence[Path], *, job: str, selected_dir: Path, kind: str, auto_sort: bool,
    drl_is_scaled: Optional[bool] = None,
) -> ExportSortResult:
    root = (resolve_version_root(selected_dir, job) if auto_sort else selected_dir).absolute()
    if not auto_sort:
        return ExportSortResult(root.as_posix(), tuple(_deliver(path, root / path.name, "move") for path in files))
    if kind not in ("dwg", "dxf", "drl", "tgz", "gbr"):
        raise ValueError(f"不支持的输出类型：{kind}")

    classified = [(path, has_part_prefix(path.stem, job)) for path in files]
    stencils = {path for path, prefixed in classified if not prefixed and is_stencil_name(path.stem)}
    jg = root / "JG"
    dxf_names = {}
    if kind == "dxf":
        dxf_names, repairs = compute_dxf_name_map([path.name for path in files if path not in stencils], jg)
        for old, new in repairs:
            old.rename(new)

    deliveries = []
    for path, prefixed in classified:
        if kind == "dwg":
            target = root / "DWG" / path.name
        elif path in stencils:
            target = root / "SMT" / "钢网" / path.name
        elif kind == "tgz":
            target = root / "CAM" / path.name
        elif kind == "drl":
            target = sorted_drl_path(root, path.name, scaled=drl_is_scaled)
        elif kind == "dxf":
            target = jg / dxf_names[path.name]
        else:
            deliveries.extend(_sort_gerber(path, root, job, prefixed))
            continue
        deliveries.append(_deliver(path, target, "move"))

    parents = {Path(delivery.target_path).parent for delivery in deliveries}
    base_dir = next(iter(parents)) if len(parents) == 1 else root
    return ExportSortResult(base_dir.as_posix(), tuple(deliveries))


def _state_path() -> Path:
    override = os.getenv("XYTD_EXPORT_STATE_PATH")
    if override:
        return Path(override)
    appdata = os.getenv("APPDATA")
    root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return root / "XYTD_CAM" / "export_dir_state.json"


def load_remembered_job_dir(job: str) -> str:
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(state, dict) and str(state.get("job", "")).upper() == job.strip().upper():
        directory = state.get("dir")
        if isinstance(directory, str):
            return directory
    return ""


def save_remembered_job_dir(job: str, directory: str) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            json.dump({"job": job.strip().upper(), "dir": directory}, stream, ensure_ascii=False)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
