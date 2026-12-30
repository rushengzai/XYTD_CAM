"""Step 语义角色配置与匹配。"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional, Sequence, Tuple

from xytd_cam.core.gateway_client import read_install_config

ROLE_ORIG = "orig"
ROLE_EDIT = "edit"
ROLE_SET = "set"
ROLE_PNL = "pnl"
STEP_ROLES = (ROLE_ORIG, ROLE_EDIT, ROLE_SET, ROLE_PNL)
ROLE_LABELS = {ROLE_ORIG: "原稿", ROLE_EDIT: "单片", ROLE_SET: "连片", ROLE_PNL: "拼板"}

PRESET_ORIG_EDIT = "orig_edit"
PRESET_NET_PCS = "net_pcs"
PRESET_CUSTOM = "custom"
STEP_NAMING_PRESETS = {
    PRESET_ORIG_EDIT: {ROLE_ORIG: ("orig",), ROLE_EDIT: ("edit",), ROLE_SET: ("set",), ROLE_PNL: ("pnl",)},
    PRESET_NET_PCS: {ROLE_ORIG: ("net",), ROLE_EDIT: ("pcs",), ROLE_SET: ("set",), ROLE_PNL: ("pnl",)},
}
PRESET_LABELS = {PRESET_ORIG_EDIT: "ORIG / EDIT / SET / PNL", PRESET_NET_PCS: "NET / PCS / SET / PNL"}
BUILTIN_ROLE_ALIASES = {
    ROLE_ORIG: ("orig", "net"),
    ROLE_EDIT: ("edit", "pcs"),
    ROLE_SET: ("set",),
    ROLE_PNL: ("pnl", "panel"),
}


def _normalize_aliases(values: Iterable[object]) -> Tuple[str, ...]:
    names = (value.strip().lower() for value in values if isinstance(value, str))
    return tuple(dict.fromkeys(name for name in names if name))


def parse_alias_text(text: str) -> Tuple[str, ...]:
    return _normalize_aliases(re.split(r"[,、，;\s]+", text))


def normalize_preset_name(value: object) -> str:
    return value if isinstance(value, str) and value in STEP_NAMING_PRESETS else PRESET_ORIG_EDIT


@dataclass(frozen=True)
class StepNamingConfig:
    preset: str = PRESET_ORIG_EDIT
    orig: Tuple[str, ...] = ("orig",)
    edit: Tuple[str, ...] = ("edit",)
    set: Tuple[str, ...] = ("set",)
    pnl: Tuple[str, ...] = ("pnl",)

    def aliases_for(self, role: str) -> Tuple[str, ...]:
        defaults = STEP_NAMING_PRESETS[normalize_preset_name(self.preset)]
        return _normalize_aliases(getattr(self, role)) or defaults[role]

    def candidates_for(self, role: str) -> Tuple[str, ...]:
        reserved = {alias for other in STEP_ROLES if other != role for alias in self.aliases_for(other)}
        fallback = tuple(alias for alias in BUILTIN_ROLE_ALIASES[role] if alias not in reserved)
        return tuple(dict.fromkeys(self.aliases_for(role) + fallback))

    def primary_name(self, role: str) -> str:
        return self.aliases_for(role)[0]

    def to_dict(self) -> Dict[str, object]:
        return {"preset": self.preset, **{role: list(self.aliases_for(role)) for role in STEP_ROLES}}

    @classmethod
    def from_preset(cls, preset: str) -> StepNamingConfig:
        preset = normalize_preset_name(preset)
        return cls(preset, **STEP_NAMING_PRESETS[preset])

    @classmethod
    def from_dict(cls, raw: object, fallback_preset: str = PRESET_ORIG_EDIT) -> StepNamingConfig:
        fallback_preset = normalize_preset_name(fallback_preset)
        if not isinstance(raw, dict):
            return cls.from_preset(fallback_preset)
        preset = raw.get("preset")
        if preset != PRESET_CUSTOM and (not isinstance(preset, str) or preset not in STEP_NAMING_PRESETS):
            preset = fallback_preset
        defaults = STEP_NAMING_PRESETS[fallback_preset if preset == PRESET_CUSTOM else preset]
        aliases = {}
        for role in STEP_ROLES:
            values = raw.get(role)
            if isinstance(values, str):
                names = parse_alias_text(values)
            elif isinstance(values, (tuple, list)):
                names = _normalize_aliases(values)
            else:
                names = ()
            aliases[role] = names or defaults[role]
        return cls(preset, **aliases)


def dock_prefs_path() -> Path:
    override = os.environ.get("XYTD_THEME_PREFS_PATH", "").strip()
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "XYTD_CAM" / "dock_prefs.json"
    return Path.home() / ".xytd_cam_dock.json"


def _read_dock_prefs(path: Path) -> Dict[str, object]:
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"偏好文件中存在重复字段 {key}，请先修复。")
            result[key] = value
        return result

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(data, dict):
        raise ValueError("偏好文件格式无效，请先修复。")
    return data


def load_dock_prefs() -> Dict[str, object]:
    try:
        return _read_dock_prefs(dock_prefs_path())
    except (OSError, RuntimeError, ValueError):
        return {}


@lru_cache(maxsize=1)
def _read_cached_config(path: Path, mtime_ns: int, size: int) -> Optional[StepNamingConfig]:
    # 文件时间和长度是缓存键。外部改写后按新键读取。
    prefs = _read_dock_prefs(path)
    return StepNamingConfig.from_dict(prefs["step_naming"]) if "step_naming" in prefs else None


def load_step_naming_config(install_dir: Optional[Path] = None) -> StepNamingConfig:
    try:
        path = dock_prefs_path().absolute()
        stat = path.stat()
        config = _read_cached_config(path, stat.st_mtime_ns, stat.st_size)
        if config is not None:
            return config
    except (OSError, RuntimeError, ValueError):
        pass
    preset = normalize_preset_name(read_install_config(install_dir).get("step_naming_preset"))
    return StepNamingConfig.from_preset(preset)


def save_step_naming_config(config: StepNamingConfig) -> None:
    owners: dict[str, str] = {}
    for role in STEP_ROLES:
        for name in config.aliases_for(role):
            if name in owners:
                raise ValueError(f"Step {name} 同时配置为{ROLE_LABELS[owners[name]]}和{ROLE_LABELS[role]}。")
            owners[name] = role
    update_dock_prefs({"step_naming": config.to_dict()})


def load_performance_mode() -> bool:
    """安全读取全局低配精简动效模式偏好（默认 False）。"""
    val = load_dock_prefs().get("performance_mode", False)
    return val if isinstance(val, bool) else False


def save_performance_mode(enabled: bool) -> None:
    """原子持久化全局低配精简动效模式偏好，保留其他偏好键。"""
    update_dock_prefs({"performance_mode": bool(enabled)})


_PREFS_IO_LOCK = threading.Lock()


def update_dock_prefs(changes: Dict[str, object], *, remove: Tuple[str, ...] = ()) -> None:
    """各入口只更新自己的键。原文件缺失时才新建，无法解析时禁止覆盖。"""
    with _PREFS_IO_LOCK:
        path = dock_prefs_path()
        try:
            existing = _read_dock_prefs(path)
        except FileNotFoundError:
            existing = {}
        existing.update(changes)
        for key in remove:
            existing.pop(key, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
        temp_path = Path(stream.name)
        try:
            with stream:
                json.dump(existing, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)
        _read_cached_config.cache_clear()


class SerialPrefsWriter:
    """单线程串行最新快照写盘协调器，避免并发写盘竞争并支持退出同步刷盘。"""

    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._pending: Optional[Tuple[Callable[[Dict[str, object]], None], Dict[str, object]]] = None
        self._worker: Optional[threading.Thread] = None
        self._busy = False

    def _invoke(self, writer_fn: Callable[[Dict[str, object]], None], payload: Dict[str, object]) -> None:
        try:
            writer_fn(payload)
        except Exception:
            self._logger.warning("写入工作台偏好文件失败", exc_info=True)

    def _start_worker_locked(self) -> None:
        worker = threading.Thread(target=self._drain, name="xytd-prefs-writer", daemon=True)
        self._worker = worker
        self._busy = True
        worker.start()

    def _drain(self) -> None:
        try:
            while True:
                with self._idle:
                    item = self._pending
                    self._pending = None
                    if item is None:
                        if self._worker is threading.current_thread():
                            self._worker = None
                        self._busy = False
                        self._idle.notify_all()
                        return
                self._invoke(item[0], item[1])
        finally:
            with self._idle:
                if self._worker is threading.current_thread():
                    self._worker = None
                if self._busy:
                    self._busy = False
                    self._idle.notify_all()

    def submit(self, writer_fn: Callable[[Dict[str, object]], None], payload: Dict[str, object]) -> None:
        with self._idle:
            self._pending = (writer_fn, payload)
            if not self._busy:
                self._start_worker_locked()

    def flush(
        self,
        writer_fn: Optional[Callable[[Dict[str, object]], None]] = None,
        payload: Optional[Dict[str, object]] = None,
        timeout: Optional[float] = 5.0,
    ) -> bool:
        deadline = None if timeout is None else (time.monotonic() + max(0.0, float(timeout)))
        with self._idle:
            if writer_fn is not None and payload is not None:
                self._pending = None
                pending_sync: Optional[Tuple[Callable[[Dict[str, object]], None], Dict[str, object]]] = (
                    writer_fn,
                    payload,
                )
            else:
                pending_sync = self._pending
                self._pending = None
            worker = self._worker
            while self._busy:
                worker = self._worker
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._idle.wait(remaining)
                else:
                    self._idle.wait()
            acquired = not self._busy
            if pending_sync is not None and acquired:
                self._busy = True
        if worker is not None and worker is not threading.current_thread():
            join_timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
            worker.join(timeout=join_timeout)
        if pending_sync is not None:
            try:
                self._invoke(pending_sync[0], pending_sync[1])
            finally:
                if acquired:
                    with self._idle:
                        if self._pending is not None:
                            self._start_worker_locked()
                        else:
                            self._busy = False
                            self._idle.notify_all()
        with self._idle:
            return not self._busy and self._pending is None


def _is_safe_variant(step_lower: str, alias_lower: str) -> bool:
    if not step_lower.startswith(alias_lower):
        return False
    next_char = step_lower[len(alias_lower):len(alias_lower) + 1]
    return next_char.isdigit() or next_char in ("-", "_")


def resolve_step_by_role(
    steps: Sequence[str], role: str, config: Optional[StepNamingConfig] = None,
) -> Optional[str]:
    config = config if config is not None else load_step_naming_config()
    candidates = config.candidates_for(role)
    names: dict[str, str] = {}
    for step in steps:
        names.setdefault(step.strip().lower(), step)
    for alias in candidates:
        if alias in names:
            return names[alias]

    all_aliases = {alias for group in STEP_ROLES for alias in config.candidates_for(group)}
    for alias in candidates:
        for name, step in names.items():
            # 如 pcs-2_1 应按 pcs-2 的角色识别，不能同时成为 pcs 的变体。
            if (name not in all_aliases and _is_safe_variant(name, alias)
                    and not any(len(other) > len(alias) and _is_safe_variant(name, other) for other in all_aliases)):
                return step
    return None


def is_step_role(step: str, role: str, config: Optional[StepNamingConfig] = None) -> bool:
    return resolve_step_by_role((step,), role, config) is not None


def primary_step_name(role: str, config: Optional[StepNamingConfig] = None) -> str:
    config = config if config is not None else load_step_naming_config()
    return config.primary_name(role)
