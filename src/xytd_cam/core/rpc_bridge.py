"""在常驻进程与 Genesis 瞬态脚本之间交换 RPC 请求和响应。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from xytd_cam.core.editor_binding import EditorChanged
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.diagnostic_trace import note_gateway, note_request, note_result, observe_call
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam.core.rpc_proxy import RpcServiceProxy, _DrawingRpcProxy, _OutputDrlRpcProxy
from xytd_cam.ui.contracts import (
    TOOL_SPECS, AddMarkSmtContext, AlignFrameContext, MakeDwgContext, OriginContext,
    OutputDrlContext,
)

_RUNNER_NAME = "XYTD_Runner"
_RPC_LOCK = threading.Lock()
_QUERY_ACTIONS = {"load_context", "load_tools", "empty_drill_layers"}
_PAGE_CONTEXTS = {"makedwg": MakeDwgContext, "makedwg_smt": MakeDwgContext,
                  "add_mark_smt": AddMarkSmtContext, "align_frame": AlignFrameContext,
                  "output_drl": OutputDrlContext}
_LINE_CONTEXT_HINTS = {
    8008: "请在 Genesis 中打开目标 Step 编辑页，再点「重试 / 刷新」。若已打开，请核对 display_get_conf 命令支持。",
    10004: "请检查 Genesis 是否忙或有未关闭的弹窗。若持续失败，请核对启动脚本是否支持直接运行 Runner EXE。",
}


def _gateway_failure(status: int, *, line_context: bool) -> str:
    hint = _LINE_CONTEXT_HINTS.get(status) if line_context else None
    if hint:
        return f"未收到线检上下文回执（状态码 {status}）。{hint}"
    return f"Genesis 当前忙或存在未关闭弹窗（状态码 {status}）。"


def _no_reply(response: Path) -> bool:
    # 先查临时文件，避免 Runner 在两次查询之间将其改名为正式回执而两边都漏看。
    for path in (response.with_suffix(".json.tmp"), response):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        return False
    return True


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

    def _directory(self):
        return resolve_rpc_dir() if self._rpc_dir is None else _prepare_rpc_dir(self._rpc_dir)

    def call(
        self, tool_id: str, action: str, args: Sequence[object] = (),
        kwargs: Optional[Mapping[str, object]] = None, *, timeout: Optional[float] = None,
    ) -> object:
        owner = create_rpc_service(tool_id, self)
        return self._call(tool_id, action, args, kwargs, owner=owner, timeout=timeout)

    def _call(
        self, tool_id: str, action: str, args: Sequence[object], kwargs: Optional[Mapping[str, object]],
        *, owner: RpcServiceProxy, timeout: Optional[float] = None,
        confirmation: Optional[tuple[str, str]] = None,
    ) -> object:
        with self._lock, observe_call(tool_id, action, args, kwargs):
            # 刷新或重新预览一开始就作废旧凭证，不能在定位 Runner 或建请求失败后沿用。
            context = action == "load_context"
            if "_job_scope" in (kwargs or {}):
                raise RpcError("protocol_error", "工单只能从工作台清单选择。")
            drill = isinstance(owner, _OutputDrlRpcProxy)
            if tool_id == "output_drl" and "confirmed_source_step" in (kwargs or {}):
                raise RpcError("protocol_error", "钻带确认仅限本次窗口操作。")
            if drill and context:
                owner._conflict = owner._context = None
            if context or action == "preview":
                owner._editor_token = ""
            runner = self._runner_finder()
            if runner is None:
                raise RpcError("runner_missing", RpcError._MESSAGES["runner_missing"])
            directory = self._directory()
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
                if timeout is None:
                    use_query_timeout = action in _QUERY_ACTIONS and not (context and tool_id == "drill_resize")
                    timeout = self._query_timeout if use_query_timeout else self._action_timeout
                if owner._job_scope is None:
                    from .job_scope import JobScope

                    if not context and action != "run_if_ready":
                        raise RpcError("gateway_busy", "请先加载本窗口的工单。")
                    owner._job_scope = JobScope.discover(self._gateway, directory)
                    if not owner._job_scope.job:
                        owner._job_scope.ask()
                kwargs = dict(kwargs or {})
                selected = (args[0] if args else kwargs.get("step")) if context else None
                candidate, session_id, live = owner._prepare_target(action, args, kwargs, directory, confirmation)
                try:
                    text = encode_request(tool_id, action, args, kwargs)
                    with request.open("x", encoding="utf-8") as stream:
                        created = True
                        stream.write(text)
                except (OSError, ValueError, RecursionError) as exc:
                    raise RpcError("protocol_error", f"无法写入 RPC 请求：{exc}") from exc
                note_request(request, runner, self._gateway)
                line_context = context and tool_id in ("line_check", "analyze_width_spacing")
                # 显式目标会在 Runner 内打开并核实编辑组，不对切组操作重发或复用默认组。
                result = self._exchange(runner, request, response, timeout,
                                        line_context=line_context, session_id=session_id)
                kind = OriginContext if tool_id in ("select_pad", "delete_plus_layers") else _PAGE_CONTEXTS.get(tool_id)
                if context and kind and not isinstance(result, kind):
                    raise RpcError("protocol_error", "加载回执类型与工具不符，请刷新。")
                owner._accept_target(candidate, action, result, selected, live, confirmation, directory)
                note_result(result)
                return result
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                # 首次核对失败时不锁定过期实例。下一次刷新重新发现，保留手选和已加载的目标。
                scope = owner._job_scope
                if (scope and not scope.loaded and scope.source != "manual"
                        and (not created or isinstance(exc.__cause__, EditorChanged))):
                    owner._job_scope = None
                if drill and action == "run" and created:
                    owner._context = None
                owner._editor_token = ""
                if not isinstance(exc, RpcError):
                    raise RpcError("gateway_busy", str(exc)) from exc
                raise
            finally:
                if created:
                    for path in paths:
                        with suppress(OSError):
                            path.unlink(missing_ok=True)

    def _exchange(
        self, runner: Path, request: Path, response: Path, timeout: float, *,
        line_context: bool, session_id: str,
    ) -> object:
        params = f"--rpc {request.as_posix()} {response.as_posix()}"
        dev_src = _dev_src_dir()
        if dev_src is not None:
            params = f"--dev-src {dev_src.as_posix()} {params}"
        no_reply = partial(_no_reply, response)
        gateway_error = None
        try:
            status, _ = self._gateway.run_script(
                runner.as_posix(), params=params, timeout=timeout, session_id=session_id, can_dispatch=no_reply)
            note_gateway(status)
            if status != 0:
                gateway_error = RpcError("gateway_busy", _gateway_failure(status, line_context=line_context))
        except EditorChanged as exc:
            note_gateway(type(exc).__name__)
            gateway_error = RpcError("gateway_busy", f"{exc} 操作未派发。")
            if no_reply():
                raise gateway_error from exc
        except subprocess.TimeoutExpired:
            note_gateway("timeout")
            gateway_error = RpcError("timeout")
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            note_gateway(type(exc).__name__)
            if isinstance(exc, RuntimeError) and "未检测到运行中的 Genesis 会话" in str(exc):
                raise RpcError("no_session", str(exc)) from exc
            gateway_error = RpcError("gateway_busy", f"调用 Genesis 失败：{exc}")

        # Runner 先写临时文件再原子发布。Gateway 超时不代表本次动作没有执行完毕。
        # 只读对应的最终响应一次，不等待、不重发，也不使用其他请求或 .tmp 文件。
        try:
            text = response.read_text(encoding="utf-8")
            ok, result, kind, message = decode_response(text)
        except (OSError, ValueError, RecursionError) as exc:
            error = gateway_error
            if error is None or (not isinstance(exc, FileNotFoundError) and error.code != "timeout"):
                detail = ("统一执行器未写入 RPC 响应。" if isinstance(exc, FileNotFoundError)
                          else f"无法读取统一执行器的 RPC 响应：{exc}")
                error = RpcError("protocol_error", detail)
            error = RpcError(error.code, f"{error}\n执行结果未确认，操作可能已生效。请先核对 Genesis 现场和输出文件，不要重复执行。")
            raise error from exc
        if not ok:
            raise RpcError("auto_page_uncertain" if kind == "AutoPageUncertain" and not gateway_error else "remote_error", message)
        return result


def create_rpc_service(tool_id: str, bridge: GenesisRpcBridge, *, interactive: bool = False) -> RpcServiceProxy:
    spec = TOOL_SPECS.get(tool_id)
    if spec is None:
        raise ValueError(f"未知的 RPC 工具：{tool_id}")
    proxy = _OutputDrlRpcProxy if tool_id == "output_drl" else RpcServiceProxy
    if _PAGE_CONTEXTS.get(tool_id) is MakeDwgContext:
        proxy = _DrawingRpcProxy
    service = proxy(tool_id, bridge, spec.actions)
    service._interactive = interactive
    return service
