"""在常驻进程与 Genesis 瞬态脚本之间交换 RPC 请求和响应。"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.diagnostic_trace import note_gateway, note_request, note_result, observe_call
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam.ui.contracts import TOOL_SPECS, OutputDrlContext, OutputDrlRequest

logger = logging.getLogger(__name__)

_RUNNER_NAME = "XYTD_Runner"
_RPC_LOCK = threading.Lock()
_QUERY_ACTIONS = {"load_context", "load_tools"}
_SCRIPT_BUSY_RETRY_STATUS = 10004
_SCRIPT_BUSY_RETRIES = 3
_SCRIPT_BUSY_DELAY = 0.2


def _path_absent(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


class RpcError(RuntimeError):
    _MESSAGES = {
        "runner_missing": "未找到统一执行器 XYTD_Runner.exe，请先执行打包。",
        "no_session": "未检测到运行中的 Genesis 会话。",
        "timeout": "Genesis 响应超时，请检查是否存在未关闭的交互弹窗。",
        "gateway_busy": "Genesis 当前忙，请先检查当前操作。",
        "remote_error": "Genesis 执行工具时发生错误。",
        "protocol_error": "无法交换 Genesis RPC 数据。",
    }

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail or self._MESSAGES.get(code, "Genesis RPC 调用失败。"))


def _valid_rpc_path(path: str) -> bool:
    return path.isascii() and "," not in path and not any(char.isspace() for char in path)


def _prepare_rpc_dir(path: Path) -> Path:
    try:
        path = path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise RpcError("protocol_error", f"无法解析 RPC 交换目录：{exc}") from exc
    if not _valid_rpc_path(path.as_posix()):
        raise RpcError("protocol_error", f"RPC 交换目录必须仅含 ASCII 字符且无空白或逗号：{path}")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RpcError("protocol_error", f"无法创建 RPC 交换目录：{exc}") from exc
    return path


def resolve_rpc_dir() -> Path:
    override = os.getenv("XYTD_RPC_DIR")
    if override:
        return _prepare_rpc_dir(Path(override))
    try:
        temp = tempfile.gettempdir()
    except OSError as exc:
        raise RpcError("protocol_error", f"无法定位 RPC 交换目录：{exc}") from exc
    path = Path(temp) / "xytd_rpc" if _valid_rpc_path(temp) else Path("C:/tmp/xytd_rpc")
    return _prepare_rpc_dir(path)


def find_executable(name: str, repo_root: Path) -> Optional[Path]:
    filename = f"{name}.exe"
    relative = Path(name) / filename
    if getattr(sys, "frozen", False):
        folder = Path(sys.executable).resolve().parent
        candidates = (
            folder / filename,
            folder / relative,
            folder.parent / relative,
            folder / "tools" / relative,
        )
    else:
        dist = repo_root / "dist"
        candidates = (dist / relative,)
        if name == _RUNNER_NAME:
            override = os.environ.get("XYTD_RUNNER_EXE")
            if override:
                candidate = Path(override)
                with suppress(OSError):
                    if candidate.is_file():
                        return candidate
            candidates = (dist / "XYTD_CAM_Suite" / filename, *candidates)
    return next((path for path in candidates if path.is_file()), None)


def find_runner_executable() -> Optional[Path]:
    return find_executable(_RUNNER_NAME, Path(__file__).resolve().parents[3])


def _dev_src_dir() -> Optional[Path]:
    if getattr(sys, "frozen", False):
        return None
    value = os.environ.get("XYTD_DEV_SRC", "").strip()
    if not value:
        return None

    path = Path(value)
    try:
        path = path.absolute()
        if not _valid_rpc_path(path.as_posix()):
            raise RpcError("protocol_error", f"XYTD_DEV_SRC 必须仅含 ASCII 字符且无空白或逗号：{path}")
        if not path.is_dir():
            raise RpcError("protocol_error", f"XYTD_DEV_SRC 目录不存在：{path}")
    except OSError as exc:
        raise RpcError("protocol_error", f"无法访问 XYTD_DEV_SRC 目录：{exc}") from exc
    return path


class GenesisRpcBridge:
    def __init__(
        self, gateway: Optional[GatewayClient] = None,
        runner_finder: Optional[Callable[[], Optional[Path]]] = None,
        rpc_dir: Optional[Path] = None, query_timeout: float = 60.0, action_timeout: float = 300.0,
    ) -> None:
        self._gateway = gateway if gateway is not None else GatewayClient()
        self._runner_finder = runner_finder if runner_finder is not None else find_runner_executable
        self._rpc_dir = rpc_dir
        self._query_timeout = query_timeout
        self._action_timeout = action_timeout
        self._lock = _RPC_LOCK

    def call(
        self, tool_id: str, action: str, args: Sequence[object] = (),
        kwargs: Optional[Mapping[str, object]] = None, *, timeout: Optional[float] = None,
    ) -> object:
        with self._lock, observe_call(tool_id, action, args, kwargs):
            runner = self._runner_finder()
            if runner is None:
                raise RpcError("runner_missing", RpcError._MESSAGES["runner_missing"])
            directory = resolve_rpc_dir() if self._rpc_dir is None else _prepare_rpc_dir(self._rpc_dir)
            suffix = f"{os.getpid()}_{uuid.uuid4().hex[:8]}.json"
            request = directory / f"req_{suffix}"
            response = directory / f"res_{suffix}"
            paths = (request, response, request.with_suffix(".json.tmp"), response.with_suffix(".json.tmp"))
            # 旧响应或尚在写入的同名临时文件都不能算作本次凭证。
            for path in paths:
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise RpcError("protocol_error", f"无法检查 RPC 交换文件：{exc}") from exc
                raise RpcError("protocol_error", "RPC 交换文件重名，未发送请求。")
            created = False
            try:
                try:
                    text = encode_request(tool_id, action, args, kwargs)
                    with request.open("x", encoding="utf-8") as stream:
                        created = True
                        stream.write(text)
                except (OSError, ValueError, RecursionError) as exc:
                    raise RpcError("protocol_error", f"无法写入 RPC 请求：{exc}") from exc
                # 合并入口加载时即运行 Genesis 检查表，含临时层清理，不能按普通查询重发。
                query = action in _QUERY_ACTIONS and (tool_id, action) != ("drill_resize", "load_context")
                if timeout is None:
                    timeout = self._query_timeout if query else self._action_timeout
                note_request(request, runner, self._gateway)
                result = self._exchange(runner, request, response, timeout, query)
                note_result(result)
                return result
            finally:
                if created:
                    for path in paths:
                        with suppress(OSError):
                            path.unlink(missing_ok=True)

    def _exchange(self, runner: Path, request: Path, response: Path, timeout: float, query: bool) -> object:
        params = f"--rpc {request.as_posix()} {response.as_posix()}"
        dev_src = _dev_src_dir()
        if dev_src is not None:
            params = f"--dev-src {dev_src.as_posix()} {params}"
        pending = response.with_suffix(".json.tmp")
        options = {"retry_query": True} if query and type(self._gateway) is GatewayClient else {}
        for attempt in range(_SCRIPT_BUSY_RETRIES + 1):
            gateway_error = None
            try:
                status, output = self._gateway.run_script(runner.as_posix(), params=params, timeout=timeout, **options)
                note_gateway(status)
                # Runner 在执行完工艺后才创建响应文件，缺少文件不能证明写操作未执行。
                if (query and status == _SCRIPT_BUSY_RETRY_STATUS
                        and attempt < _SCRIPT_BUSY_RETRIES
                        and _path_absent(response)
                        and _path_absent(pending)):
                    logger.warning(
                        "Genesis script_run 瞬时返回 %s 且无响应/临时文件，第 %d/%d 次重试。",
                        status, attempt + 1, _SCRIPT_BUSY_RETRIES,
                    )
                    time.sleep(_SCRIPT_BUSY_DELAY)
                    if _path_absent(response) and _path_absent(pending):
                        continue
                if status != 0:
                    detail = f"Genesis 当前忙或存在未关闭弹窗（状态码 {status}）。"
                    gateway_error = RpcError("gateway_busy", detail + (output if query else ""))
            except subprocess.TimeoutExpired:
                note_gateway("timeout")
                gateway_error = RpcError("timeout")
            except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                note_gateway(type(exc).__name__)
                if isinstance(exc, RuntimeError) and "未检测到运行中的 Genesis 会话" in str(exc):
                    raise RpcError("no_session", str(exc)) from exc
                gateway_error = RpcError("gateway_busy", f"调用 Genesis 失败：{exc}")
            break

        # Runner 先写临时文件再原子发布。Gateway 超时不代表本次动作没有执行完毕。
        # 只读对应的最终响应一次，不等待、不重发，也不使用其他请求或 .tmp 文件。
        try:
            text = response.read_text(encoding="utf-8")
            ok, result, _, message = decode_response(text)
        except (OSError, ValueError, RecursionError) as exc:
            error = gateway_error
            if error is None or (not isinstance(exc, FileNotFoundError) and error.code != "timeout"):
                detail = ("统一执行器未写入 RPC 响应。" if isinstance(exc, FileNotFoundError)
                          else f"无法读取统一执行器的 RPC 响应：{exc}")
                error = RpcError("protocol_error", detail)
            if not query:
                error = RpcError(error.code, f"{error}\n执行结果未确认，操作可能已生效。请先核对 Genesis 现场和输出文件，不要重复执行。")
            raise error from exc
        if not ok:
            raise RpcError("remote_error", message)
        return result


class RpcServiceProxy:
    def __init__(self, tool_id, bridge, allowed_actions):
        self._tool_id = tool_id
        self._bridge = bridge
        self._actions = allowed_actions

    def __dir__(self):
        return sorted(set(super().__dir__()).union(self._actions))

    def __getattr__(self, action):
        if action not in self._actions:
            raise AttributeError(action)

        def invoke(*args, **kwargs):
            return self._bridge.call(self._tool_id, action, args, kwargs)

        return invoke


class _OutputDrlRpcProxy(RpcServiceProxy):
    """选层与导出分属两次 Runner 调用，保留本窗口最近一次成功加载的矩阵。"""

    _context: Optional[OutputDrlContext] = None

    def __getattr__(self, action):
        invoke = super().__getattr__(action)

        def with_context(*args, **kwargs):
            context = self._context
            request = args[0] if args else kwargs.get("request")
            if (action == "run" and context is not None and isinstance(request, OutputDrlRequest)
                    and request.job.strip().casefold() == context.job.strip().casefold()):
                types = {layer.name: layer.layer_type for layer in context.layers}
                kwargs["expected_layer_types"] = {name: types.get(name, "") for name in request.layers}
            result = invoke(*args, **kwargs)
            if action == "load_context" and isinstance(result, OutputDrlContext):
                self._context = result
            return result

        return with_context


def create_rpc_service(tool_id: str, bridge: GenesisRpcBridge) -> RpcServiceProxy:
    spec = TOOL_SPECS.get(tool_id)
    if spec is None:
        raise ValueError(f"未知的 RPC 工具：{tool_id}")
    proxy = _OutputDrlRpcProxy if tool_id == "output_drl" else RpcServiceProxy
    return proxy(tool_id, bridge, spec.actions)
