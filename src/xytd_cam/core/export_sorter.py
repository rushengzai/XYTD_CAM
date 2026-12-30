"""Genesis 输出文件的中转、归档及目录记忆。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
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
def run_staged_export(target: Path, extension: str, *, auto_sort: bool, isolate: bool = False):
    if isolate:
        # 仅隔离 Genesis 写入。旧版直出目录在返回消息中仍保留原路径格式。
        staged = needs_genesis_staging(target, auto_sort=auto_sort)
        if not staged:
            target.mkdir(parents=True, exist_ok=True)
        with genesis_export_tempdir() as directory:
            def verified_files(expected=None, *, single=True):
                actual = tuple(sorted(path.name for path in directory.iterdir()
                                      if path.name.casefold().endswith(extension.casefold())))
                if expected is None:
                    if single and len(actual) != 1:
                        raise OSError(f"合并 DXF 应仅生成 1 个文件，实际 {len(actual)} 个。")
                    if not single:
                        validate_export_names(actual)
                else:
                    wanted = {name.casefold() for name in expected}
                    found = {name.casefold() for name in actual}
                    if wanted != found or len(wanted) != len(actual) or len(wanted) != len(expected):
                        raise OSError(f"本次导出文件与预期不符，缺少 {sorted(wanted - found)}，"
                                      f"多出 {sorted(found - wanted)}，请检查文件名是否重复。")
                for name in actual:
                    path = directory / name
                    if not _file_stamp(path)[2]:
                        raise OSError(f"本次导出文件为空：{name}")
                return actual
            yield directory, staged, verified_files
        return
    with genesis_staging_dir(target, auto_sort=auto_sort) as (directory, staged):
        before = snapshot_export_files(directory, extension)

        def changed_files():
            current = snapshot_export_files(directory, extension)
            return tuple(sorted(name for name, state in current.items() if before.get(name) != state))

        yield directory, staged, changed_files


def restore_scale_separators(directory: Path, compact_names: Dict[str, str]) -> None:
    """仅在本批隔离目录内补回 Genesis 省略的涨缩后缀首空格。"""
    if not compact_names:
        return
    actual = {path.name.casefold(): path for path in directory.iterdir()}
    for compact, expected in compact_names.items():
        source = actual.get(compact.casefold())
        if source is None:
            continue
        if expected.casefold() in actual:
            raise OSError(f"同一图层同时生成了带空格和不带空格的涨缩文件：{expected}、{source.name}")
        source.rename(directory / expected)


def validate_export_names(names: Sequence[str]) -> None:
    for name in names:
        if (not name or name.endswith((" ", ".")) or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
                or Path(name).is_reserved()):
            raise OSError(f"输出文件名无效：{name}")
    if len({name.casefold() for name in names}) != len(names):
        raise OSError("同批输出文件名冲突，请检查图层和命名参数。")


def _file_stamp(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError(f"无法交付非普通文件：{path}")
    with path.open("rb") as stream:
        if info.st_size and not stream.read(1):
            raise OSError(f"文件读取失败：{path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _pending_file(target, suffix):
    fd, name = tempfile.mkstemp(prefix=".xytd_export_", suffix=suffix, dir=target.parent)
    os.close(fd)
    return Path(name)


def _save_original(path, stamp, saved, repair_to=None):
    if _file_stamp(path) != stamp:
        raise OSError(f"目标文件已变化：{path}")
    backup = repair_to or _pending_file(path, ".bak")
    placeholder = _file_stamp(backup) if not repair_to else None
    try:
        if repair_to:
            if backup.exists():
                raise FileExistsError(backup)
            path.rename(backup)
        else:
            path.replace(backup)
    except OSError as exc:
        # 网络盘可能已执行改名但未返回成功，此时备份是旧件的唯一副本。
        if backup.exists():
            actual = _file_stamp(backup)
            if actual == stamp:
                saved.append((path, backup, stamp))
            elif actual == placeholder:
                backup.unlink()
            else:
                raise OSError(f"{exc}，备份状态未确认，保留现场：{backup}") from exc
        raise
    saved.append((path, backup, stamp))
    if _file_stamp(backup) != stamp:
        raise OSError(f"备份核对失败：{backup}")


def _publish(plans, repairs, overwrite):
    """同批先验证全部目标、完成副本，再移动旧件。出错只撤销仍能确认归属的文件。"""
    targets: dict[str, Path] = {}
    for source, target, _ in plans:
        validate_export_names((target.name,))
        key = target.as_posix().casefold()
        if key in targets:
            raise OSError(f"同批分拣目标冲突：{targets[key].name} 和 {source.name} → {target}")
        targets[key] = source
    saved: list[tuple[Path, Path, tuple[int, int, int, int]]]
    pending, saved, written = {}, [], []
    prepared, sources, digests = {}, {}, {}
    try:
        originals = {}
        for source, target, _ in plans:
            try:
                originals[target] = _file_stamp(target)
            except FileNotFoundError:
                originals[target] = None
            if originals[target] is not None and not overwrite:
                raise FileExistsError(f"已存在同名文件：{target}")
            if source.absolute() == target:
                if originals[target] is None:
                    raise FileNotFoundError(source)
                continue
            stamp = sources[source] = _file_stamp(source)
            if not stamp[2]:
                raise OSError(f"本次导出文件为空：{source}")
            digests[target] = _digest(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = pending[target] = _pending_file(target, ".tmp")
            shutil.copyfile(source, tmp)
            prepared[target] = _file_stamp(tmp)
            if stamp != _file_stamp(source) or stamp[2] != prepared[target][2]:
                raise OSError(f"搬运字节数不一致：{source} → {target}")
            if _digest(tmp) != digests[target]:
                raise OSError(f"待交付副本内容不符：{tmp}")

        for old, new in repairs:
            # 若本批已重导 1 号件，旧无编号件只需备份，无须先迁移至 1 号路径。
            repair_to = None if new.as_posix().casefold() in targets else new
            _save_original(old, _file_stamp(old), saved, repair_to)
        for target, tmp in pending.items():
            if originals[target] is not None and not any(old == target for old, _, _ in saved):
                _save_original(target, originals[target], saved)
            stamp = prepared[target]
            if _file_stamp(tmp) != stamp:
                raise OSError(f"待交付副本已变化：{tmp}")
            if target.exists():
                raise FileExistsError(target)
            try:
                tmp.rename(target)
            except OSError:
                if not tmp.exists() and target.exists() and _file_stamp(target) == stamp:
                    written.append((target, stamp))
                raise
            written.append((target, stamp))
            if _file_stamp(target) != stamp:
                raise OSError(f"文件写回未确认：{target}")
        for target, stamp in written:
            if _file_stamp(target) != stamp or _digest(target) != digests[target]:
                raise OSError(f"整批复核时文件已变化：{target}")
    except OSError as exc:
        errors = []
        for target, stamp in reversed(written):
            try:
                if _file_stamp(target) != stamp or _digest(target) != digests[target]:
                    raise OSError("文件已变化")
                target.unlink()
            except OSError as error:
                errors.append(f"{target}（{error}）")
        for old, backup, stamp in reversed(saved):
            try:
                if old.exists() or _file_stamp(backup) != stamp:
                    raise OSError("原路径或备份已变化")
                backup.rename(old)
            except OSError as error:
                errors.append(f"{old} 的备份 {backup}（{error}）")
        if errors:
            raise OSError(f"{exc}。恢复未确认，请核对现场：" + "、".join(errors)) from exc
        raise
    finally:
        for target, tmp in pending.items():
            if tmp.exists() and (target not in prepared or _file_stamp(tmp) == prepared[target]):
                tmp.unlink()
    for old, backup, stamp in saved:
        if (old, backup) not in repairs:
            if _file_stamp(backup) != stamp:
                raise OSError(f"已交付，备份已变化，保留现场：{backup}")
            backup.unlink()
    for source, target, action in plans:
        if action == "move" and source.absolute() != target:
            if _file_stamp(source) != sources[source]:
                raise OSError(f"已交付，来源文件已变化，保留现场：{source}")
            source.unlink()
    return tuple(SortedFileDelivery(source.name, target.as_posix(), action) for source, target, action in plans)


def _plan_gerber(source: Path, version_root: Path, job: str, prefixed: bool):
    if not prefixed:
        return ((source, resolve_eq_dir(version_root) / source.name, "move"),)

    production = version_root / "飞针资料" / "生产稿" / source.name
    moved = (source, production, "move")
    name = source.stem.lower()
    gerber_dir = version_root / "GERBER"
    if any(word in name for word in _LASER_WORDS):
        laser_name = _strip_laser_prefix(source.name, job) if "gko-" in name else source.name
        return moved, (source, gerber_dir / "激光晒网" / laser_name, "copy")
    if any(word in name for word in _GERBER_WORDS) or _GREEN_OIL.search(name):
        return moved, (source, gerber_dir / source.name, "copy")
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
    drl_is_scaled: Optional[bool] = None, overwrite: bool = True,
) -> ExportSortResult:
    root = (resolve_version_root(selected_dir, job) if auto_sort else selected_dir).absolute()
    if not auto_sort:
        plans = [(path, root / path.name, "move") for path in files]
        return ExportSortResult(root.as_posix(), _publish(plans, (), overwrite))
    if kind not in ("dwg", "smt", "dxf", "drl", "tgz", "gbr"):
        raise ValueError(f"不支持的输出类型：{kind}")

    classified = [(path, has_part_prefix(path.stem, job)) for path in files]
    stencils = {path for path, prefixed in classified if not prefixed and is_stencil_name(path.stem)}
    jg = root / "JG"
    dxf_names: dict[str, str] = {}
    repairs: tuple[tuple[Path, Path], ...] = ()
    if kind == "dxf":
        dxf_names, repairs = compute_dxf_name_map([path.name for path in files if path not in stencils], jg)

    plans = []
    for path, prefixed in classified:
        if kind == "dwg":
            target = root / "DWG" / path.name
        elif kind == "smt":
            target = root / "SMT" / path.name
        elif path in stencils:
            target = root / "SMT" / "钢网" / path.name
        elif kind == "tgz":
            target = root / "CAM" / path.name
        elif kind == "drl":
            target = sorted_drl_path(root, path.name, scaled=drl_is_scaled)
        elif kind == "dxf":
            target = jg / dxf_names[path.name]
        else:
            plans.extend(_plan_gerber(path, root, job, prefixed))
            continue
        plans.append((path, target, "move"))

    deliveries = _publish(plans, repairs, overwrite)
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
