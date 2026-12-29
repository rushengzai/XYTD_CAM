"""离线部署、检查或还原 xytd_excellon。写入前请退出工作台及所有 Genesis 会话。"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).parent.parent / "src"), str(Path(__file__).parent)]

from xytd_cam.modules.drl import drl_machine_site as site

if __package__:
    from .genesis_runner_compat import _exclusive, _require_idle
else:
    from genesis_runner_compat import _exclusive, _require_idle


def _exists(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _probe(python: Path, hook: Path) -> None:
    # 仅探测启动安装器的解释器，绝不从部署记录中取程序执行。
    env = os.environ.copy()
    env.pop("GENESIS_DIR", None)
    cmd = [str(python), "-I", "-B", "-S"]
    code = (
        "import sys,os,stat,re,pathlib,hashlib,json,typing;"
        "print(int(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode "
        "and sys.version_info[:2] == (3,12) and sys.maxsize > 2**32 and 'site' not in sys.modules))"
    )
    try:
        probe = subprocess.run([*cmd, "-c", code], env=env, capture_output=True, timeout=15,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        if probe.returncode or probe.stderr or probe.stdout.strip() != b"1":
            raise ValueError("解释器 -I -B -S 或标准库预检失败，请检查 ._pth 是否启用了 import site。")
        # 不提供 Genesis 根、批次或输出参数，真实入口应完成导入并在取根目录时停止。
        probe = subprocess.run([*cmd, str(hook)], env=env, capture_output=True, timeout=15,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        if probe.returncode != 1 or probe.stdout or probe.stderr.strip() != b"xytd_excellon: 'GENESIS_DIR'":
            raise ValueError("独立机台 Hook 入口自检失败，请核对解释器和依赖。")
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("独立机台解释器或 Hook 自检超时。") from exc


def _write(path: Path, raw: bytes, timestamp: int | None = None) -> None:
    with path.open("xb") as stream:
        if stream.write(raw) != len(raw):
            raise OSError(f"写入不完整：{path}")
        stream.flush()
        os.fsync(stream.fileno())
    if timestamp is not None:
        os.utime(path, ns=(timestamp, timestamp))
    if site.read(path) != raw or (timestamp is not None and path.stat().st_mtime_ns != timestamp):
        raise OSError(f"写入后复核失败：{path}")


LOCK = Path("sys/.xytd-install.lock")


def _id(path: Path, *, directory: bool = False) -> list[int]:
    info = site.plain(path, directory=directory)
    return [info.st_dev, info.st_ino]


def _fingerprint(path: Path) -> list:
    return [*_id(path), path.stat().st_mtime_ns, sha256(site.read(path)).hexdigest()]


def _replace(path: Path, before: bytes, after: bytes, timestamp: int | None = None) -> None:
    # 两方向的文件均在取得安装锁前写完整并 fsync。ReplaceFileW 保留目标 DACL。
    lock = path.parents[2] / LOCK.name
    staged = [lock / (path.name + suffix) for suffix in (".new", ".undo")]
    candidates = [p for p in staged if _exists(p) and site.read(p) == after]
    if len(candidates) != 1 or candidates[0].stat().st_mtime_ns != timestamp:
        raise ValueError(f"Hook 暂存文件异常：{path}")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    swap = kernel.ReplaceFileW
    swap.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                     wintypes.LPVOID, wintypes.LPVOID)
    swap.restype = wintypes.BOOL
    if site.read(path) != before:
        raise ValueError(f"写入前 Hook 已变化：{path}")
    if not swap(str(path), str(candidates[0]), None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())
    if site.read(path) != after or path.stat().st_mtime_ns != timestamp:
        raise OSError(f"写入后复核失败：{path}")


def _location(active: Path, pending: Path) -> Path:
    if _exists(active) == _exists(pending):
        raise ValueError(f"部署文件丢失或重复，保留现场：{active}")
    return active if _exists(active) else pending


def _inventory(root: Path, stage: Path) -> dict:
    folder = _location(root / site.SITE, stage / "package")
    machine = _location(root / site.DEFINITION, stage / "machine")
    site.read(machine, site.MACHINE_SHA256)
    return {"directory": _id(folder, directory=True), "machine": _fingerprint(machine),
            **{name: _fingerprint(folder / name) for name in site.INSTALLED}}


def _prepare(root: Path, stage: Path, original: dict[str, bytes], python: Path,
             package: dict[str, bytes] | None, definition: bytes) -> None:
    installing = package is not None
    if installing:
        folder = stage / "package"
        folder.mkdir()
        for name, raw in package.items():
            _write(folder / name, raw)
        _write(stage / "machine", definition)
    record = {"format": "xytd_excellon/1", "root": root.as_posix(), "id": _id(stage, directory=True),
              "installing": installing, "hooks": {}}
    for key, raw in original.items():
        path = root / site.NCD / key
        edited = site.patched(raw, key, root, python)
        before, after = (raw, edited) if installing else (edited, raw)
        if site.read(path) != before:
            raise ValueError(f"准备时 Hook 已变化：{path}")
        ts = path.stat().st_mtime_ns
        if installing:
            _write(folder / (key + ".original"), raw, ts)
        restored = None if installing else (root / site.SITE / (key + ".original")).stat().st_mtime_ns
        pair = {"old": _fingerprint(path)}
        for suffix, data, mtime in (("new", after, restored), ("undo", before, ts)):
            candidate = stage / (key + "." + suffix)
            _write(candidate, data, mtime)
            pair[suffix] = _fingerprint(candidate)
        record["hooks"][key] = pair
    record["inventory"] = _inventory(root, stage)
    raw = json.dumps(record, sort_keys=True).encode("ascii")
    _write(stage / ("xytd_excellon-" + sha256(raw).hexdigest() + ".json"), raw)


def _verify(root: Path, record: dict, marker: Path) -> dict:
    lock = root / LOCK
    if (record.get("format") != "xytd_excellon/1" or record.get("root") != root.as_posix()
            or record.get("id") != _id(lock, directory=True) or type(record.get("installing")) is not bool
            or record.get("inventory") != _inventory(root, lock)):
        raise ValueError("不是本机台的原始安装锁或站点文件已经变化。")
    allowed = {"machine", "package", marker.name}
    folder = _location(root / site.SITE, lock / "package")
    python, original = site.inspect_package(root, folder, restoring=True)
    hooks = {}
    for key, raw in original.items():
        edited = site.patched(raw, key, root, python)
        pair = record["hooks"][key]
        path = root / site.NCD / key
        before, after = (raw, edited) if record["installing"] else (edited, raw)
        remaining = set()
        for label, content in (("new", after), ("undo", before)):
            tmp = lock / (key + "." + label)
            allowed.add(tmp.name)
            if _exists(tmp):
                remaining.add(label)
                if _fingerprint(tmp) != pair[label] or site.read(tmp) != content:
                    raise ValueError(f"Hook 暂存文件已被修改：{key}")
        current = _fingerprint(path)
        if remaining == {"undo"} and current == pair["new"] and site.read(path) == after:
            hooks[key] = (True, before, after)
        elif ((remaining == {"new", "undo"} and current == pair["old"] or not remaining and current == pair["undo"])
              and site.read(path) == before):
            hooks[key] = (False, before, after)
        else:
            raise ValueError(f"Hook 已被替换或修改：{path}")
    if {p.name for p in lock.iterdir()} - allowed:
        raise ValueError("安装锁内含未知文件，保留现场。")
    return hooks


def _move_payload(root: Path, installed: bool) -> None:
    for target, name in ((root / site.SITE, "package"), (root / site.DEFINITION, "machine")):
        staged = root / LOCK / name
        current = _location(target, staged)
        desired = target if installed else staged
        if current != desired:
            current.rename(desired)


def _drive(root: Path, record: dict, marker: Path, *, undo: bool) -> bool:
    installed = record["installing"] != undo
    _verify(root, record, marker)
    if installed:
        _move_payload(root, True)
    for key in site.HOOKS:
        changed, before, after = _verify(root, record, marker)[key]
        if changed == undo:
            old, new = (after, before) if undo else (before, after)
            stamp = record["hooks"][key]["undo" if undo else "new"][2]
            _replace(root / site.NCD / key, old, new, stamp)
    if not installed:
        _move_payload(root, False)
    result = _verify(root, record, marker)
    if any(changed == undo for changed, _, _ in result.values()):
        raise RuntimeError("恢复后 Hook 状态不一致。")
    if installed:
        site.inspect_site(root, restoring=undo)
    return installed


def _run_locked(root: Path, *, recover: bool) -> str:
    lock = root / LOCK
    site.plain(lock, directory=True)
    markers = list(lock.glob("xytd_excellon-*.json"))
    if len(markers) != 1:
        raise ValueError("未找到唯一的独立机台事务，禁止清除其它安装锁。")
    marker = markers[0]
    site.plain(marker)
    failure = None
    with _exclusive(marker) as stream:
        raw = stream.read()
        if marker.name != "xytd_excellon-" + sha256(raw).hexdigest() + ".json":
            raise ValueError("独立机台事务摘要不符。")
        record = json.loads(raw)
        if not isinstance(record, dict):
            raise ValueError("独立机台事务格式无效。")
        try:
            _verify(root, record, marker)
            try:
                installed = _drive(root, record, marker, undo=recover)
            except (ValueError, RuntimeError, OSError) as exc:
                if recover:
                    raise
                failure = exc
                installed = _drive(root, record, marker, undo=True)
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError("事务字段异常，请保留现场。") from exc
    # 同卷更名为提交点。异常中断只会留下一份已完成的记录，不再占用共享锁。
    if _id(lock, directory=True) != record["id"] or site.read(marker) != raw:
        raise ValueError("事务已被替换，请保留现场。")
    retired = lock.with_name(".xytd-finished-" + os.urandom(16).hex())
    lock.rename(retired)
    if not installed:
        folder = retired / "package"
        for name in site.INSTALLED:
            (folder / name).unlink()
        folder.rmdir()
        (retired / "machine").unlink()
    for key in site.HOOKS:
        for suffix in (".new", ".undo"):
            (retired / (key + suffix)).unlink(missing_ok=True)
    (retired / marker.name).unlink()
    retired.rmdir()
    if failure:
        raise failure
    return "installed" if installed else "original"


def _change(root: Path, original: dict[str, bytes], python: Path, package: dict[str, bytes] | None,
            definition: bytes) -> None:
    lock = root / LOCK
    with tempfile.TemporaryDirectory(dir=lock.parent) as temp:
        stage = Path(temp) / "txn"
        stage.mkdir()
        _prepare(root, stage, original, python, package, definition)
        # Windows 同卷重命名，锁已存在则原子失败。
        stage.rename(lock)
    _run_locked(root, recover=False)



def _manage(root: Path, action: str, python: Path | None, hook: Path | None, machine: Path | None,
            use_verified_save: bool) -> str:
    folder = root / site.SITE
    target = root / site.DEFINITION
    installed = _exists(folder)
    if installed != _exists(target):
        raise ValueError("机台或安装记录不完整，请保留原件并复核。")
    if installed:
        interpreter, original = site.inspect_site(root, restoring=action == "restore")
        if use_verified_save:
            site.originals(root, backup=True, use_verified_save=True)
    else:
        original = site.originals(root, backup=False, use_verified_save=use_verified_save, restoring=action == "restore")
    if action == "apply":
        if not python or not hook or not machine:
            raise ValueError("apply 需提供 --python、--hook 和 --machine。")
        if python != Path(sys.executable) or sys.version_info[:2] != (3, 12) or sys.maxsize <= 2 ** 32:
            raise ValueError("必须用 --python 指定的 64 位 Python 3.12 执行安装。")
        if hook.name != site.SCRIPTS[0]:
            raise ValueError("请选择 drl_machine_hook.py。")
        scripts = {name: site.read(hook.parent / name) for name in site.SCRIPTS}
        if scripts != site.sources():
            raise ValueError("Hook 代码与本次安装器版本不符。")
        definition = site.read(machine, site.MACHINE_SHA256)
        runtime = site.manifest(python, scripts)
        _probe(python, hook)
        if site.manifest(python, scripts) != runtime:
            raise ValueError("解释器在自检期间发生变化。")
        if installed:
            if interpreter != python:
                raise ValueError("已安装的解释器不同，变更前请还原。")
        else:
            _change(root, original, python, {**scripts, "site.json": runtime}, definition)
        return "installed"
    if action == "restore" and installed:
        if site.inspect_site(root, restoring=True) != (interpreter, original):
            raise ValueError("部署在回退前已发生变化。")
        definition = site.read(target, site.MACHINE_SHA256)
        _change(root, original, interpreter, None, definition)
        return "original"
    return "installed" if installed else "original"


def manage(root: Path, action: str, *, python: Path | None = None, hook: Path | None = None,
           machine: Path | None = None, use_verified_save: bool = False) -> str:
    if action not in ("check", "apply", "restore", "recover"):
        raise ValueError("未知操作。")
    if use_verified_save and action != "apply":
        raise ValueError("--use-verified-save 仅供 apply 使用。")
    site.check_root(root)
    lock = root / LOCK
    if action == "recover":
        _require_idle(root, root)
        return _run_locked(root, recover=True)
    if _exists(lock):
        raise ValueError("安装锁存在，请核查中断现场，确认本机台事务后使用 recover。")
    if action != "check":
        _require_idle(root, root)
    return _manage(root, action, python, hook, machine, use_verified_save)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "restore", "recover"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--use-verified-save", action="store_true",
                        help="仅对已核对的原包语法错误版本，保留原件并以同包 1/out_file.save 作为分支基线。")
    for opt in ("python", "hook", "machine"):
        parser.add_argument("--" + opt, type=Path)
    args = parser.parse_args()
    try:
        print(manage(**vars(args)))
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"xytd_excellon: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
