"""钻带源归档读取与整批交付。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union


# 只读访问单工单目录或 TGZ 中指定 Step、钻层的原始文本。
_READ_ERRORS = (OSError, EOFError, tarfile.TarError, zlib.error, ValueError)


def _component(name: str) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9_+.-]+", name) or name.endswith(".")
            or PureWindowsPath(name).is_reserved()):
        raise ValueError(f"不支持的 Step 或层名 {name!r}")
    return name.lower()


def _check_path(path: Path, directory: bool) -> None:
    info = path.lstat()
    # Windows 目录联接也会将读取重定向到工单外，不能仅判断 is_symlink()。
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"不支持链接或重解析点 {path}")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"不是目录 {path}")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"不是独立普通文件 {path}")


class DrillArchive:
    """使用 with 管理归档句柄，仅在内存中读取目标文件，保持原始行尾。"""

    def __init__(self, path: Union[Path, str]):
        self.path = Path(path).absolute()
        self.job = ""
        self._tar: Optional[tarfile.TarFile] = None
        self._files: Dict[str, tarfile.TarInfo] = {}

    def __enter__(self) -> DrillArchive:
        if self.job:
            raise ValueError(f"{self.path} 已打开")
        try:
            if self.path.is_dir():
                _check_path(self.path, True)
                _check_path(self.path / "steps", True)
                self.job = self.path.name
            else:
                _check_path(self.path, False)
                if self.path.suffix.lower() != ".tgz":
                    raise ValueError("仅支持工单根目录或 .tgz")
                self._tar = tarfile.open(self.path, "r:gz")
                self._index(self._tar)
        except _READ_ERRORS as exc:
            self._close()
            raise ValueError(f"{self.path} 无法打开工单，{exc}") from exc
        return self

    def _index(self, tar: tarfile.TarFile) -> None:
        for member in tar:
            name = member.name
            if name.startswith("./"):
                name = name[2:]
            if name == "." and member.isdir():
                continue
            parts = name.split("/")
            if (any(part in ("", ".", "..") for part in parts) or "\\" in name or ":" in name
                    or not (member.isdir() or member.isfile())):
                raise ValueError(f"不安全的归档路径或成员类型 {member.name}")
            if not self.job:
                self.job = parts[0]
            if self.job != parts[0]:
                raise ValueError(f"归档包含多个根目录 {self.job}、{parts[0]}")
            if member.isfile() and len(parts) > 2 and parts[1].lower() == "steps":
                key = "/".join(parts[1:]).lower()
                if key in self._files:
                    raise ValueError(f"重复的归档文件 {member.name}")
                self._files[key] = member
        if not self._files:
            raise ValueError("未找到单工单的 steps 文件")

    def _close(self) -> None:
        if self._tar is not None:
            self._tar.close()
            self._tar = None
        self._files.clear()
        self.job = ""

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._close()

    def _exists(self, relative: str) -> bool:
        if self._tar is not None:
            return relative.lower() in self._files
        path = self.path
        *parents, filename = relative.split("/")
        try:
            for parent in parents:
                path /= parent
                _check_path(path, True)
            _check_path(path / filename, False)
        except FileNotFoundError:
            return False
        return True

    def _read(self, relative: str) -> str:
        exists = self._exists(relative)
        if relative.endswith("/features") and self._exists(relative + ".Z"):
            reason = "原文与压缩文件并存" if exists else "暂不支持压缩图元"
            raise ValueError(f"{reason} {relative}.Z")
        if not exists:
            raise ValueError(f"缺少 {relative}")
        try:
            if self._tar is None:
                data = (self.path / relative).read_bytes()
            else:
                with self._tar.extractfile(self._files[relative.lower()]) as stream:
                    data = stream.read()
            return data.decode("ascii")
        except _READ_ERRORS as exc:
            raise ValueError(f"{relative} 读取失败，{exc}") from exc

    def read_step(self, step: str, layer: str) -> Tuple[str, str, str]:
        if not self.job:
            raise ValueError(f"{self.path} 请在 with DrillArchive(...) 中读取")
        try:
            base = f"steps/{_component(step)}"
            target = f"{base}/layers/{_component(layer)}"
            return self._read(f"{base}/stephdr"), self._read(f"{target}/tools"), self._read(f"{target}/features")
        except _READ_ERRORS as exc:
            raise ValueError(f"{self.path}，{exc}") from exc


# 钻带整批交付。可捕获异常逆序恢复，进程中断后按完整目标清单显式恢复。
class DrlDeliveryError(RuntimeError):
    """delivered 仅表示全部成品已交付但收尾失败。"""

    def __init__(self, message: str, *, delivered: bool = False):
        super().__init__(message)
        self.delivered = delivered


@dataclass(frozen=True)
class _Snapshot:
    device: int
    inode: int
    digest: bytes


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _check_stamp(path, expected):
    if _stamp(path.lstat()) != expected:
        raise OSError(f"文件在交付或恢复期间已变化：{path}")


def _snapshot(path: Path) -> Optional[_Snapshot]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError(f"路径不是普通文件：{path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if not _stamp(info) == _stamp(os.fstat(stream.fileno())) == _stamp(path.lstat()):
            raise OSError(f"读取期间文件发生变化：{path}")
    return _Snapshot(info.st_dev, info.st_ino, digest.digest())


def snapshot_drl_targets(targets: Sequence[Path]) -> Dict[Path, Optional[_Snapshot]]:
    """在修改工单前确认旧件可读，同时记录原本不存在的目标。"""
    targets = tuple(targets)
    for path in _journals(targets):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise DrlDeliveryError(f"无法检查钻带恢复记录：{path}（{exc}）") from exc
        raise DrlDeliveryError(f"钻带交付正在进行或上次交付中断：{path}。请暂停使用该批，核对全部目标及备份后恢复。")
    snapshots = {}
    for target in targets:
        try:
            snapshots[target] = _snapshot(target)
        except OSError as exc:
            raise DrlDeliveryError(f"无法核对原有钻带文件：{target}（{exc}）") from exc
    return snapshots


def _temporary(target: Path, suffix: str) -> Path:
    # 进程被强杀时也能从备份名核对原件。长路径保留短名，避免超过 Windows 路径限制。
    if suffix == ".bak" and len(str(target).encode("utf-16-le")) <= 230 * 2:
        suffix = f"_{target.name}.bak"
    with tempfile.NamedTemporaryFile(
        dir=target.parent, prefix=".xytd_drl_", suffix=suffix, delete=False,
    ) as stream:
        return Path(stream.name)


@dataclass
class _Delivery:
    source: Path
    target: Path
    original: Optional[_Snapshot]
    pending: Optional[Path] = None
    backup: Optional[Path] = None
    prepared: Optional[_Snapshot] = None
    saved: Optional[_Snapshot] = None
    attempted: bool = False

    def prepare(self, digest: bytes) -> None:
        self.check_original()
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.pending = _temporary(self.target, ".tmp")
        shutil.copyfile(self.source, self.pending)
        self.prepared = _snapshot(self.pending)
        if not self.prepared or self.prepared.digest != digest:
            raise OSError("待交付副本与已校验的钻带内容不一致")

        if self.original:
            self.backup = _temporary(self.target, ".bak")
            shutil.copy2(self.target, self.backup)
            self.saved = _snapshot(self.backup)
            self._check_backup()

    def _check_backup(self) -> None:
        saved = _snapshot(self.backup)
        if not saved or saved != self.saved or saved.digest != self.original.digest:
            raise OSError(f"旧文件备份校验失败：{self.backup}")

    def check_original(self) -> None:
        if _snapshot(self.target) != self.original:
            raise OSError("目标文件发生变化，停止覆盖")

    def publish(self) -> None:
        if self.backup:
            backup_stamp = _stamp(self.backup.lstat())
            self._check_backup()
        pending_stamp = _stamp(self.pending.lstat())
        if _snapshot(self.pending) != self.prepared:
            raise OSError("待交付副本发生变化")
        self.check_original()
        if self.backup:
            _check_stamp(self.backup, backup_stamp)
        _check_stamp(self.pending, pending_stamp)
        self.attempted = True
        if self.original:
            self.pending.replace(self.target)
        else:
            # Windows 的 rename 在并发创建了同名文件时会失败。
            self.pending.rename(self.target)
        if self.pending.exists():
            raise OSError("替换后待交付副本仍在，无法确认写入")
        self.pending = None

    def restore(self) -> bool:
        if not self.attempted:
            return False
        if self.pending:
            # 替换后、Python 记录结果前，原临时名可能已被别的文件占用。
            current = _snapshot(self.target)
            if current == self.original:
                return False
            if current != self.prepared:
                raise OSError("无法确认替换结果，未覆盖或删除")
            self.pending = None
        if self.backup:
            backup_stamp = _stamp(self.backup.lstat())
            self._check_backup()
        # 备份可能很大。完成备份核验后，紧邻替换或删除再次确认目标归属。
        if _snapshot(self.target) != self.prepared:
            raise OSError("无法确认目标仍为本批文件，未覆盖或删除")
        if self.backup:
            _check_stamp(self.backup, backup_stamp)
            self.backup.replace(self.target)
            if self.backup.exists():
                raise OSError("备份仍在原处，无法确认恢复成功")
            self.backup = None
            restored = _snapshot(self.target)
            if not restored or restored.digest != self.original.digest:
                raise OSError("恢复旧文件后回读校验失败")
        else:
            self.target.unlink()
            if _snapshot(self.target) is not None:
                raise OSError("撤销新增文件后目标仍存在")
        return True


def _cleanup(batch: Sequence[_Delivery]) -> List[str]:
    errors = []
    for item in batch:
        for path, expected in ((item.pending, item.prepared), (item.backup, item.saved)):
            if path:
                try:
                    current = _snapshot(path)
                    if current is None:
                        continue
                    if expected and current != expected:
                        raise OSError("临时文件已变化，保留现场")
                    path.unlink(missing_ok=True)
                except Exception as exc:
                    errors.append(f"临时文件清理失败：{path}（{exc}）")
    return errors


_RECORD = ".xytd_drl.txn"
_COMMIT = b"COMMIT\n"


def _journals(targets):
    # 同一批可能同时落在 DRL 和 DRL/一比一。每个目录都要拦截后续预检。
    return sorted({target.absolute().parent / _RECORD for target in targets})


def _pack(snapshot):
    if snapshot:
        return [snapshot.device, snapshot.inode, snapshot.digest.hex()]


def _unpack(data):
    if data is None:
        return None
    if (not isinstance(data, list) or len(data) != 3 or type(data[0]) is not int
            or type(data[1]) is not int or not re.fullmatch("[0-9a-f]{64}", data[2])):
        raise ValueError("文件标识或摘要无效")
    return _Snapshot(data[0], data[1], bytes.fromhex(data[2]))


def _encode(batch):
    rows = [[str(item.target.absolute()), _pack(item.original), item.pending.name, _pack(item.prepared),
             item.backup.name if item.backup else None, _pack(item.saved)] for item in batch]
    payload = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return b"XYTD-DRL-1 " + hashlib.sha256(payload).hexdigest().encode("ascii") + b"\n" + payload + b"\n"


def _decode(payload, targets):
    # 文件名只用于匹配调用方独立提供的目标。临时文件只允许本程序生成的同目录短名或具名备份。
    header, data, tail = payload.split(b"\n")
    if tail or header != b"XYTD-DRL-1 " + hashlib.sha256(data).hexdigest().encode("ascii"):
        raise ValueError("恢复记录不完整或已改变")
    allowed = {str(p.absolute()): p.absolute() for p in targets}
    if len(allowed) != len(targets) or len(set(allowed.values())) != len(targets):
        raise ValueError("目标重复")
    used = set(allowed.values())
    batch = []
    for name, original, pending, prepared, backup, saved in json.loads(data):
        if name not in allowed:
            raise ValueError("须提供上次交付的全部原目标")
        target = allowed.pop(name)
        if (target.suffix.lower() != ".drl" or not re.fullmatch(r"\.xytd_drl_[a-z0-9_]{8}\.tmp", pending)
                or (backup is not None and not re.fullmatch(
                    r"\.xytd_drl_[a-z0-9_]{8}(?:_" + re.escape(target.name) + r")?\.bak", backup))):
            raise ValueError("恢复记录含无效文件名")
        entry = _Delivery(target, target, _unpack(original), target.with_name(pending),
                          target.with_name(backup) if backup else None, _unpack(prepared), _unpack(saved))
        if (not entry.prepared or bool(entry.original) != bool(entry.backup)
                or bool(entry.saved) != bool(entry.backup)
                or (entry.saved and entry.saved.digest != entry.original.digest)):
            raise ValueError("待发或备份标识不完整")
        for candidate in (entry.pending, entry.backup):
            if candidate in used:
                raise ValueError("目标与临时文件重复")
            if candidate:
                used.add(candidate)
        batch.append(entry)
    if allowed or not batch:
        raise ValueError("恢复目标与上次交付清单不符")
    return batch


def _write_sync(stream, data):
    if stream.write(data) != len(data):
        raise OSError("恢复记录写入不完整")
    stream.flush()
    os.fsync(stream.fileno())


class _Journal:
    """目录内独占建档。在任何成品替换之前落盘，整批复核后仅在主记录追加完成标志。"""

    def __init__(self, targets):
        self.paths = _journals(targets)
        self.streams = {}

    def _open(self, path, create):
        if not create:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise OSError(f"恢复记录不是独立普通文件：{path}")
        stream = path.open("x+b" if create else "r+b")
        self.streams[path] = stream
        # 进程退出时由系统释放。拒绝并发恢复正在交付的批次。
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream

    def begin(self, batch):
        record = _encode(batch)
        for item in batch:
            for path in (item.pending, item.backup):
                if path:
                    with path.open("r+b") as stream:
                        os.fsync(stream.fileno())
        for path in self.paths:
            _write_sync(self._open(path, True), record)

    def commit(self):
        _write_sync(self.streams[self.paths[0]], _COMMIT)

    def read(self, targets):
        record = self._open(self.paths[0], False).read()
        committed = record.endswith(_COMMIT)
        if committed:
            record = record[:-len(_COMMIT)]
        batch = _decode(record, targets)
        for path in self.paths[1:]:
            if self._open(path, False).read() != record:
                raise ValueError(f"跨目录恢复记录不一致：{path}")
        return batch, committed

    def close(self, remove):
        errors = []
        for path, stream in reversed(list(self.streams.items())):
            try:
                try:
                    if remove:
                        opened = os.fstat(stream.fileno())
                finally:
                    stream.close()
                if remove:
                    if not os.path.samestat(opened, path.lstat()):
                        raise OSError("恢复记录已替换，保留现场")
                    path.unlink()
            except OSError as exc:
                errors.append(f"恢复记录清理失败：{path}（{exc}）")
        return errors


def _check_recovery(entry, committed):
    """完整计划核对通过后才恢复。接受已被上次恢复正常撤销的目标，支持再次中断。"""
    target = _snapshot(entry.target)
    pending = _snapshot(entry.pending)
    saved = _snapshot(entry.backup) if entry.backup else None
    if pending not in (None, entry.prepared) or saved not in (None, entry.saved):
        raise OSError(f"待发副本或旧件备份已变化：{entry.target}，备份：{entry.backup}")
    if target == entry.prepared and pending is None:
        if not committed:
            if entry.original and saved is None:
                raise OSError(f"旧件备份缺失：{entry.backup}")
            entry.pending = None
            entry.attempted = True
    elif committed or not (target == entry.original or
                           (entry.saved and target == entry.saved and pending is None and saved is None)):
        raise OSError(f"无法确认目标仍属于该批：{entry.target}，备份：{entry.backup}")


def recover_drl_batch(targets: Sequence[Path]) -> bool:
    """显式复核上次整批，True 保留已确认交付的成品，False 恢复至交付前。不会回滚工单。"""
    targets = tuple(targets)
    if not targets:
        raise DrlDeliveryError("缺少待恢复的目标")
    journal = _Journal(targets)
    complete = False
    verified_delivery = False
    try:
        batch, committed = journal.read(targets)
        for entry in batch:
            _check_recovery(entry, committed)
        verified_delivery = committed
        if not committed:
            for entry in reversed(batch):
                entry.restore()
        errors = _cleanup(batch)
        if errors:
            raise OSError("\n".join(errors))
        complete = True
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise DrlDeliveryError(
            f"钻带恢复失败：{exc}。请暂停使用该批，核对目标、备份和记录：{journal.paths[0]}",
            delivered=verified_delivery,
        ) from exc
    finally:
        cleanup = journal.close(complete)
    if cleanup:
        raise DrlDeliveryError("\n".join(cleanup), delivered=committed)
    return committed


def deliver_drl_batch(files: Sequence[Tuple[Path, Path]], *, digests: Mapping[Path, bytes],
                      originals: Mapping[Path, Optional[_Snapshot]]) -> None:
    """按解析时的 SHA-256 校验整批待发内容。中转源由调用方统一清理。"""
    if (not files or len(files) != len(originals) or len(files) != len(digests)
            or {target for _, target in files} != originals.keys()
            or {source for source, _ in files} != digests.keys()):
        raise DrlDeliveryError("钻带交付清单为空、重复或与预检和回读清单不符")
    batch = [_Delivery(source, target, originals[target]) for source, target in files]
    journal = _Journal(originals)
    try:
        for item in batch:
            item.prepare(digests[item.source])
        journal.begin(batch)
        for item in batch:
            item.publish()
        for item in batch:
            if _snapshot(item.target) != item.prepared:
                raise OSError("交付后回读校验失败")
        journal.commit()
    except BaseException as exc:
        # 包含中断信号。先尽量恢复所有已写路径，再按原类型传播中断。
        errors = [f"钻带交付失败：{item.target}（{str(exc) or type(exc).__name__}）"]
        restored = 0
        incomplete = False
        for entry in reversed(batch):
            try:
                if entry.restore():
                    restored += 1
            except Exception as recovery:
                incomplete = True
                detail = f"恢复失败：{entry.target}（{recovery}）"
                if entry.backup:
                    detail += f"，请核对保留的旧文件备份：{entry.backup}"
                errors.append(detail)
        if incomplete:
            errors.append(f"可能存在部分交付，请勿使用本批钻带。保留整批备份、待发件及恢复记录：{journal.paths[0]}")
        else:
            if restored:
                errors.append(f"本批已写入的 {restored} 个文件已恢复至交付前状态。")
            else:
                errors.append("尚未写入正式文件。")
            errors.extend(_cleanup(batch))
        errors.extend(journal.close(not incomplete))
        error = DrlDeliveryError("\n".join(errors))
        if not isinstance(exc, Exception):
            raise exc from error
        raise error from exc
    cleanup = _cleanup(batch)
    cleanup.extend(journal.close(True))
    if cleanup:
        raise DrlDeliveryError("\n".join(["整批钻带已交付。", *cleanup]), delivered=True)
