"""通过 Genesis Gateway 查找会话并调度脚本。"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional, Tuple, Union

from xytd_cam.core.editor_binding import EditorBinding, EditorChanged
from xytd_cam.core.genesis_instance import GenesisInstance, local_instance

DEFAULT_ROOT = Path("C:/genesis")
DEFAULT_GATEWAY = DEFAULT_ROOT / "e105/misc/gateway.exe"
GENESIS_ROOTS = (DEFAULT_ROOT, Path("D:/genesis"), Path("E:/genesis"))
INSTALL_CONFIG_NAME = "install_config.json"


class DrillStepConflict(EditorChanged):
    """仅限原会话、同料号、两次稳定来页和唯一的清单目标。"""


def read_install_config(directory: Optional[Path] = None) -> dict:
    if directory is None:
        directory = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                     else Path(__file__).resolve().parents[3])
    try:
        config = json.loads((directory / INSTALL_CONFIG_NAME).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def configured_genesis_dir() -> str:
    value = read_install_config().get("genesis_dir")
    return value.strip() if isinstance(value, str) else ""


class GatewayClient:
    def __init__(self, gateway_exe: Optional[Union[str, Path]] = None) -> None:
        self._session = None
        self._instance: Optional[GenesisInstance] = None
        self._windows = EditorBinding()
        self._verified_editor = None
        self.exe = Path(gateway_exe) if gateway_exe is not None else self._discover()

    @staticmethod
    def _discover() -> Path:
        root_env = os.getenv("GENESIS_DIR")
        edir_env = os.getenv("GENESIS_EDIR")
        root = Path(root_env) if root_env else DEFAULT_ROOT
        if edir_env:
            exact = root / edir_env / "misc/gateway.exe"
            if exact.is_file():
                return exact
        configured = configured_genesis_dir()
        roots = dict.fromkeys([Path(value) for value in (root_env, configured) if value] + list(GENESIS_ROOTS))
        for candidate in roots:
            preferred = candidate / "e105/misc/gateway.exe"
            if preferred.is_file():
                return preferred
            for exe in sorted(candidate.glob("e*/misc/gateway.exe"), reverse=True):
                if exe.is_file():
                    return exe
        return DEFAULT_GATEWAY

    def _run(self, *args: str, timeout: Optional[float]) -> subprocess.CompletedProcess:
        if not self.exe.is_file():
            raise FileNotFoundError(f"未找到 Genesis Gateway：{self.exe}")
        return subprocess.run(
            [str(self.exe), *args], capture_output=True, text=True, errors="replace",
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    @staticmethod
    def _combined_output(result: subprocess.CompletedProcess) -> str:
        return "\n".join(output for output in (result.stdout.strip(), result.stderr.strip()) if output)

    def list_sessions(self, timeout: float = 5.0) -> Tuple[str, ...]:
        result = self._run("WHO", timeout=timeout)
        if result.returncode != 0:
            output = self._combined_output(result)
            raise RuntimeError(f"Gateway WHO 失败（退出码 {result.returncode}）{f'：{output}' if output else ''}")
        return self._sessions(result.stdout)

    @staticmethod
    def _sessions(output: str) -> Tuple[str, ...]:
        return tuple(token for token in output.split() if not re.match(r"^gateway\d+@", token, re.IGNORECASE))

    @property
    def current_session(self) -> Optional[str]:
        return self._session

    @property
    def current_instance(self) -> Optional[GenesisInstance]:
        # 其他工具的只读重试可能只更新路由。路由相同也不能作为实例相同的证据。
        return self._instance if self._instance and self._instance.session == self._session else None

    @property
    def editor_binding(self) -> Optional[tuple[GenesisInstance, int]]:
        instance = self.current_instance
        return (instance, self._windows.epoch) if instance else None

    def unique_instance(self) -> GenesisInstance:
        who = self._run("WHO", timeout=5)
        sessions = self._sessions(who.stdout)
        if (who.returncode or who.stderr.strip() or len(sessions) != 1
                or not re.fullmatch(r"[0-9]+@[A-Za-z0-9][A-Za-z0-9._-]*", sessions[0])):
            raise EditorChanged("无法确认唯一的 Genesis 会话，请核对后重试。")
        return local_instance(self.exe, sessions[0])

    def bind_job_instance(self, instance: GenesisInstance, *, fresh: bool) -> None:
        # 显式选择时默认组可能是另一工单。这里只绑定实例，组号由本次 Runner 取得并核实。
        if (not fresh and self.current_instance != instance) or local_instance(self.exe, instance.session) != instance:
            raise EditorChanged("Genesis 实例已变化，请重新打开工具。")
        self._windows.check(instance, fresh=fresh, begin=True)
        self._session, self._instance = instance.session, instance

    def observe_empty_jobs(self, instance: GenesisInstance, directory: Path) -> None:
        # 工单选择先于默认页查询。无工单时仍须保留关页后同名重开的双重核实。
        try:
            self._windows.check(instance, fresh=True, begin=True)
        except EditorChanged:
            if self._windows.needs_idle_check:
                with tempfile.TemporaryDirectory(dir=directory, prefix="idle_") as folder:
                    self._check_idle(instance, Path(folder) / "jobs", 5, lambda: None)

    def _check_idle(self, instance, path, limit, require_clear) -> None:
        # 关掉所有工单后刷新才允许清除同名旧页记录，空目录、缺回执和残留图标均不算。
        require_clear()
        reply = self._run(instance.session, f"COM list_open_jobs,file={path.as_posix()}", timeout=limit)
        require_clear()
        if (reply.returncode == 0 and reply.stdout.strip() == "0" and not reply.stderr.strip()
                and path.is_file() and not path.is_symlink() and path.stat().st_size == 0
                and local_instance(self.exe, instance.session) == instance):
            self._windows.confirm_idle(instance)

    def observe_completion(self, job: str, step: str, *, confirmed_conflict: bool = False) -> bool:
        """手选目标可能在 Runner 内新开。保留已完成的回执，只决定下一次可否沿用。"""
        if not self._windows.tracked:
            return True
        instance = self.current_instance
        try:
            if instance and local_instance(self.exe, instance.session) == instance:
                self._windows.check(instance, begin=True)
                self._windows.bind(job, step)
                if confirmed_conflict:
                    # Runner 已核实目标，但独立回显可能还在来页。只跟踪失窗，不锁定下一次刷新。
                    self._windows.discard_pending()
                return True
        except (RuntimeError, OSError):
            pass
        self._windows.revoke(job, step)
        return False

    def confirm_editor(
        self, job: str, step: str, directory: Path, *, timeout: float, can_dispatch: Callable[[], bool],
    ) -> str:
        """单独向 Gateway 查当前页，不能用同一 Runner 重读、日志或其他会话替代。"""
        session, _, _ = self.probe_editor(directory, timeout=timeout, can_dispatch=can_dispatch,
                                          expected=(job.casefold(), step.casefold()))
        return session

    def defer_editor_binding(self):
        return self._windows.defer_binding()

    def explicit_job(self, job, jobs):
        return self._windows.explicit_job(job, jobs)

    def check_drill_target(self, job: str, step: str) -> None:
        self._windows.require_not_lost(job, step)
        self._windows.discard_pending()

    def recheck_loaded_step(self, directory: Path, page: tuple[str, str, str], job: str, step: str,
                            steps: Tuple[str, ...], *, timeout: float) -> tuple[str, str, str]:
        """只读回包已收到。仅同料号的 Step 分歧可再独立查一次，不能用日志替代。"""
        session, source_job, source_step = page
        target = step.strip().casefold()
        if (job.strip().casefold() != source_job.casefold() or target == source_step.casefold()
                or not target or sum(name.casefold() == target for name in steps) != 1):
            return page  # 由调用方统一校验原回显和回包。
        binding = self.editor_binding
        if binding is None:
            raise EditorChanged("无法核实原编辑页会话，请刷新。")
        current = self.probe_editor(directory, timeout=timeout, can_dispatch=lambda: self.editor_binding == binding)
        if (current[0] != session or current[1].casefold() != source_job.casefold()
                or self.editor_binding != binding):
            raise EditorChanged("复核期间会话或料号已变化，请刷新。")
        if current[2].casefold() != target:
            message = f"Genesis 当前页回报「{current[2]}」，钻带加载为「{step}」。请切回目标编辑页再刷新，未清孔。"
            source = source_step.casefold()
            if current[2].casefold() != source or sum(name.casefold() == source for name in steps) != 1:
                raise EditorChanged(message)
            self.check_drill_target(job, step)
            raise DrillStepConflict(message)
        return current

    def probe_editor(
        self, directory: Path, *, timeout: float, can_dispatch: Callable[[], bool], fresh: bool = False,
        expected: Optional[tuple[str, str]] = None,
    ) -> tuple[str, str, str]:
        """仅新加载允许重新绑定唯一会话。执行与重试必须沿用原会话。"""
        from xytd_cam.core.genesis_text import ENCODING, read_genesis_text

        cached, previous = self._session, self._instance

        def require_clear() -> None:
            if not can_dispatch():
                raise RuntimeError("核对编辑页期间回执状态变化。")

        require_clear()
        limit = min(5.0, timeout)
        who = self._run("WHO", timeout=limit)
        require_clear()
        if who.returncode or who.stderr.strip():
            raise RuntimeError("无法确认 Genesis 会话。")
        sessions = self._sessions(who.stdout)
        if not sessions:
            raise RuntimeError("未检测到运行中的 Genesis 会话。")
        if len(sessions) != 1 or (not fresh and cached and cached != sessions[0]):
            raise RuntimeError("Genesis 会话已变化或不唯一。")
        session = sessions[0]
        if not re.fullmatch(r"[0-9]+@[A-Za-z0-9][A-Za-z0-9._-]*", session):
            raise RuntimeError("无法识别 Genesis 会话。")
        instance = local_instance(self.exe, session)
        if not fresh and previous is not None and instance != previous:
            raise RuntimeError("Genesis 实例已变化，请刷新后重新确认。")
        # 独占新目录，不能读取上次的同名文件。只移除本次查询的文件和空目录。
        folder = Path(tempfile.mkdtemp(dir=directory, prefix="page_"))
        path = folder / "live.conf"
        issued = False
        try:
            if any(folder.iterdir()) or any(char in path.as_posix() for char in ";,="):
                raise RuntimeError("当前页临时目录不可用。")
            try:
                self._windows.check(instance, fresh=fresh, begin=True)
            except EditorChanged:
                if fresh and self._windows.needs_idle_check:
                    issued = True
                    self._check_idle(instance, path, limit, require_clear)
                raise
            require_clear()
            issued = True
            reply = self._run(session, f"COM display_get_conf,file={path.as_posix()}", timeout=limit)
            require_clear()
            if reply.returncode or reply.stdout.strip() != "0" or reply.stderr.strip():
                raise RuntimeError("无法读取当前编辑页。")
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 1024 * 1024:
                raise RuntimeError("未取得有效的当前页文件。")
            job, step = self._parse_editor(read_genesis_text(path, ENCODING))
            self._windows.bind(job, step)
            if expected is not None and (job.casefold(), step.casefold()) != expected:
                raise RuntimeError("活动料号或 Step 与本次操作不一致。")
        finally:
            if issued:
                path.unlink(missing_ok=True)
            folder.rmdir()
        require_clear()
        if (local_instance(self.exe, session) != instance
                or (self._session, self._instance) != (cached, previous)):
            raise RuntimeError("核对编辑页期间会话已变化。")
        self._windows.check(instance)
        require_clear()
        self._session, self._instance = session, instance
        return session, job, step

    @staticmethod
    def _parse_editor(text: str) -> tuple[str, str]:
        # E105 的 display_get_conf 以换行结束。仅有 job/step 的截断文件不能放行。
        fields = {}
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            key = key.strip().casefold()
            if not sep or not key or key in fields:
                raise RuntimeError("当前编辑页字段缺失或重复。")
            fields[key] = value.strip()
        required = {"job", "step", "layers", "x1", "y1", "x2", "y2", "width", "sr", "profile", "negative"}
        if (not text.endswith("\n") or "\0" in text or not required.issubset(fields)
                or any(not fields[k] for k in required - {"layers"})):
            raise RuntimeError("当前编辑页信息不完整。")
        if (fields["width"] not in {"on", "off"}
                or any(fields[k] not in {"yes", "no"} for k in ("sr", "profile", "negative"))):
            raise RuntimeError("当前编辑页显示设置无效。")
        try:
            bounds = [float(fields[k]) for k in ("x1", "y1", "x2", "y2")]
        except ValueError as exc:
            raise RuntimeError("当前编辑页视野范围无效。") from exc
        if (not all(math.isfinite(value) for value in bounds)
                or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]):
            raise RuntimeError("当前编辑页视野范围无效。")
        return fields["job"], fields["step"]

    def run_script(
        self, script_path: str, params: str = "", session_id: Optional[str] = None,
        timeout: Optional[float] = None, *, retry_query: bool = False,
        can_dispatch: Optional[Callable[[], bool]] = None,
    ) -> Tuple[int, str]:
        automatic = session_id is None
        cached = automatic and self._session
        if cached:
            session_id = cached
        if session_id is None:
            sessions = self.list_sessions()
            # 上一次失败可能已清空缓存，桥接层重试时 WHO 期间仍可能收到回执。
            if can_dispatch is not None and not can_dispatch():
                raise RuntimeError("会话查询期间回执状态变化，停止派发。")
            if not sessions:
                raise RuntimeError("未检测到运行中的 Genesis 会话，请先启动 Genesis 并打开工单。")
            session_id = sessions[0]
        if not automatic and can_dispatch is not None:
            if not can_dispatch():
                raise RuntimeError("派发前回执状态变化。")
            try:
                current = local_instance(self.exe, session_id)
            except RuntimeError as exc:
                raise EditorChanged(str(exc)) from exc
            if self.current_instance != current:
                raise EditorChanged("Genesis 实例已变化，请刷新后重新确认。")
            self._windows.check(current)
            if not can_dispatch():
                raise RuntimeError("核对实例期间回执状态变化。")
        posix_path = str(script_path).replace("\\", "/")
        result = self._run(session_id, self._script_command(posix_path, params), timeout=timeout)
        if automatic:
            self._session = None if result.returncode else session_id
        if cached and result.returncode and not self._combined_output(result):
            sessions = self.list_sessions()
            # 仅在旧会话消失且请求为只读时重试，避免重复执行写操作。
            if (cached not in sessions and len(sessions) == 1 and retry_query
                    and (can_dispatch is None or can_dispatch())):
                result = self._run(sessions[0], self._script_command(posix_path, params), timeout=timeout)
                if not result.returncode:
                    self._session = sessions[0]
        first_line, _, _ = result.stdout.strip().partition("\n")
        first_line = first_line.strip()
        status = int(first_line) if re.fullmatch(r"[+-]?[0-9]+", first_line) else 0
        return result.returncode or status, self._combined_output(result)

    @staticmethod
    def _script_command(posix_path: str, params: str) -> str:
        """返回 Genesis COM 命令：执行器本体必须直接作为 name 传入，不能再套 csh。

        `script_run` 把被调进程的 stdin/stdout 直接接到 Genesis 的 COM 通道，执行器靠这条
        管道收发 `@%#%@` 协议。若中间套一层 .csh，子进程继承的是 csh 的重定向句柄而不是
        Genesis 管道，所有 COM 请求立刻 EOF（表现为「未检测到当前打开的编辑器窗口」）。
        """
        return f"COM script_run,name={posix_path},params={params}"
