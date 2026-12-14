"""通过 Genesis Gateway 查找会话并调度脚本。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple, Union

DEFAULT_ROOT = Path("C:/genesis")
DEFAULT_GATEWAY = DEFAULT_ROOT / "e105/misc/gateway.exe"
GENESIS_ROOTS = (DEFAULT_ROOT, Path("D:/genesis"), Path("E:/genesis"))
INSTALL_CONFIG_NAME = "install_config.json"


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
        return tuple(
            token for token in result.stdout.split()
            if not re.match(r"^gateway\d+@", token, re.IGNORECASE)
        )

    def run_script(
        self, script_path: str, params: str = "", session_id: Optional[str] = None,
        timeout: Optional[float] = None, *, retry_query: bool = False,
    ) -> Tuple[int, str]:
        automatic = session_id is None
        cached = automatic and self._session
        if cached:
            session_id = cached
        if session_id is None:
            sessions = self.list_sessions()
            if not sessions:
                raise RuntimeError("未检测到运行中的 Genesis 会话，请先启动 Genesis 并打开工单。")
            session_id = sessions[0]
        posix_path = str(script_path).replace("\\", "/")
        result = self._run(session_id, self._script_command(posix_path, params), timeout=timeout)
        if automatic:
            self._session = None if result.returncode else session_id
        if cached and result.returncode and not self._combined_output(result):
            sessions = self.list_sessions()
            # 仅在旧会话消失且请求为只读时重试，避免重复执行写操作。
            if cached not in sessions and len(sessions) == 1 and retry_query:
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
