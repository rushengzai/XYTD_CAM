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
from xytd_cam.ui.contracts import TOOL_SPECS, OriginRequest, OutputDrlContext, OutputDrlRequest

logger = logging.getLogger(__name__)

_RUNNER_NAME = "XYTD_Runner"
_RPC_LOCK = threading.Lock()
_QUERY_ACTIONS = {"load_context", "load_tools"}
# 图纸加载可能先清理未用符号，拉边会打开 Step 并可能创建、删除 Profile 临时层。
_NON_REPLAYABLE_CONTEXTS = {"makedwg", "makedwg_smt", "stretch_edge", "drill_resize"}
# 这两个入口只能操作当前页。允许主动切换 Step 的工具仍按各自工艺复核。
_CURRENT_PAGE_ACTIONS = {("delete_plus_layers", "preview"), ("delete_plus_layers", "run"), ("select_pad", "run")}
_SCRIPT_BUSY_RETRY_STATUS = 10004
_SCRIPT_BUSY_RETRIES = 3
_SCRIPT_BUSY_DELAY = 0.2
_LINE_CONTEXT_HINTS = {
    8008: "请在 Genesis 中打开目标 Step 编辑页，再点「重试 / 刷新」。若已打开，请核对 display_get_conf 命令支持。",
    10004: "请检查 Genesis 是否忙或有未关闭的弹窗。若持续失败，请核对启动脚本是否支持直接运行 Runner EXE。",
}


def _gateway_failure(status: int, output: str, *, line_context: bool) -> str:
    hint = _LINE_CONTEXT_HINTS.get(status) if line_context else None
    if not hint:
        return f"Genesis 当前忙或存在未关闭弹窗（状态码 {status}）。" + output
    # Gateway 可能同时在返回值和标准输出首行报告状态码。
    first, _, rest = output.partition("\n")
    if first.strip() == str(status):
        output = rest
    detail = f"未收到线检上下文回执（状态码 {status}）。{hint}"
    return f"{detail}\n{output}" if output else detail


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
        return self._call(tool_id, action, args, kwargs, timeout=timeout)

    def _call(
        self, tool_id: str, action: str, args: Sequence[object], kwargs: Optional[Mapping[str, object]],
        *, timeout: Optional[float] = None, owner: Optional[RpcServiceProxy] = None,
    ) -> object:
        with self._lock, observe_call(tool_id, action, args, kwargs):
            # 刷新或重新预览一开始就作废旧凭证，不能在定位 Runner 或建请求失败后沿用。
            if owner is not None and action in ("load_context", "preview"):
                owner._editor_token = ""
                if action == "load_context":
                    owner._editor_session = None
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
                # 钻孔取整加载时即运行检查表，沿用执行超时。其他读取沿用查询超时，独立判断重发。
                context = action == "load_context"
                read_only = action in _QUERY_ACTIONS and not (context and tool_id in _NON_REPLAYABLE_CONTEXTS)
                if timeout is None:
                    use_query_timeout = action in _QUERY_ACTIONS and not (context and tool_id == "drill_resize")
                    timeout = self._query_timeout if use_query_timeout else self._action_timeout
                note_request(request, runner, self._gateway)
                line_context = context and tool_id in ("line_check", "analyze_width_spacing")
                target = None
                native = issubclass(type(self._gateway), GatewayClient)
                if (tool_id, action) in _CURRENT_PAGE_ACTIONS and native:
                    item = args[0] if args else (kwargs or {}).get("request")
                    if (not isinstance(item, OriginRequest) or item.action != tool_id
                            or not all(isinstance(name, str) and name.strip() for name in (item.job, item.step))):
                        raise RpcError("protocol_error", "无法确认操作的料号和 Step，未发送请求。")
                    if owner is not None:
                        # 其他工具的只读重试能更新共享缓存。旧窗口必须先刷新，再重新预览。
                        if not owner._editor_session or owner._editor_session != self._gateway.current_session:
                            raise RpcError("gateway_busy", "编辑页会话已变化，操作未派发，请先刷新。")
                        if tool_id == "delete_plus_layers" and action == "run" and item.confirmed:
                            if not owner._editor_token or item.token != owner._editor_token:
                                raise RpcError("protocol_error", "删层预览已失效，请重新预览并确认。")
                            owner._editor_token = ""
                    target = item.job, item.step
                result = self._exchange(runner, request, response, timeout, read_only,
                                        line_context=line_context, target=target)
                if owner is not None and native:
                    if context:
                        owner._editor_session = self._gateway.current_session if getattr(result, "ready", False) else None
                    elif action == "preview" and getattr(result, "ok", False):
                        owner._editor_token = getattr(result, "token", "")
                note_result(result)
                return result
            finally:
                if created:
                    for path in paths:
                        with suppress(OSError):
                            path.unlink(missing_ok=True)

    def _exchange(
        self, runner: Path, request: Path, response: Path, timeout: float, read_only: bool, *, line_context: bool,
        target: Optional[tuple[str, str]] = None,
    ) -> object:
        params = f"--rpc {request.as_posix()} {response.as_posix()}"
        dev_src = _dev_src_dir()
        if dev_src is not None:
            params = f"--dev-src {dev_src.as_posix()} {params}"
        pending = response.with_suffix(".json.tmp")

        def no_reply() -> bool:
            # 先查临时文件，避免 Runner 在两次查询之间将其改名为正式回执而两边都漏看。
            return _path_absent(pending) and _path_absent(response)

        options = {}
        if read_only and type(self._gateway) is GatewayClient:
            options = {"retry_query": True, "can_dispatch": no_reply}
        gateway_error = None
        if target is not None:
            # 关页后脚本内可能继续读到旧 Step。独立查询且只向已核实的会话派发一次。
            try:
                session = self._gateway.confirm_editor(*target, request.parent, timeout=timeout, can_dispatch=no_reply)
                options = {"session_id": session, "can_dispatch": no_reply}
            except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
                note_gateway(type(exc).__name__)
                detail = "当前页核对超时。" if isinstance(exc, subprocess.TimeoutExpired) else str(exc)
                gateway_error = RpcError("gateway_busy", f"{detail} 操作未派发，请核对 Genesis 当前页并刷新。")
                if no_reply():
                    raise gateway_error from exc
        for attempt in range(_SCRIPT_BUSY_RETRIES + 1):
            if target is not None and (gateway_error is not None or not no_reply()):
                break  # 核页时已经收到响应，仅读取本次正式回执。
            gateway_error = None
            try:
                status, output = self._gateway.run_script(runner.as_posix(), params=params, timeout=timeout, **options)
                note_gateway(status)
                # Runner 在执行完工艺后才创建响应文件，缺少文件不能证明写操作未执行。
                if (read_only and status == _SCRIPT_BUSY_RETRY_STATUS
                        and attempt < _SCRIPT_BUSY_RETRIES
                        and no_reply()):
                    logger.warning(
                        "Genesis script_run 瞬时返回 %s 且无响应/临时文件，第 %d/%d 次重试。",
                        status, attempt + 1, _SCRIPT_BUSY_RETRIES,
                    )
                    time.sleep(_SCRIPT_BUSY_DELAY)
                    if no_reply():
                        continue
                if status != 0:
                    detail = _gateway_failure(status, output if read_only else "", line_context=line_context)
                    gateway_error = RpcError("gateway_busy", detail)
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
            if not read_only:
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
        self._editor_session = None
        self._editor_token = ""

    def __dir__(self):
        return sorted(set(super().__dir__()).union(self._actions))

    def __getattr__(self, action):
        if action not in self._actions:
            raise AttributeError(action)

        def invoke(*args, **kwargs):
            if self._tool_id in ("select_pad", "delete_plus_layers") and issubclass(type(self._bridge), GenesisRpcBridge):
                return self._bridge._call(self._tool_id, action, args, kwargs, owner=self)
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
