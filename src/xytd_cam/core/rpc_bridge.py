"""在常驻进程与 Genesis 瞬态脚本之间交换 RPC 请求和响应。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Callable, Generic, Mapping, Optional, Sequence, Tuple, TypeVar, cast

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam.ui.contracts import (
    EndholeContext, EndholeRequest, EndholeResult,
    GoldAreaContext, GoldAreaRequest, GoldAreaResult,
    NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult,
    LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckRequest, LineCheckResult,
    MakeDwgContext, MakeDwgExportRequest, MakeDwgExportResult, MakeDwgRequest, MakeDwgResult,
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, SlotTool,
)

_RUNNER_NAME = "XYTD_Runner"
_RPC_LOCK = threading.Lock()
_QUERY_ACTIONS = {"load_context", "load_tools"}
# 执行器由 Genesis 内的 csh 后台拉起，需轮询等待其写出响应文件
_POLL_INTERVAL = 0.05


class RpcError(RuntimeError):
    _MESSAGES = {
        "runner_missing": "未找到统一执行器 XYTD_Runner.exe，请先执行打包。",
        "no_session": "未检测到运行中的 Genesis 会话。",
        "timeout": "Genesis 响应超时，请确认 Genesis 中没有未关闭的交互弹窗后重试。",
        "gateway_busy": "Genesis 当前忙，请先完成或取消当前操作后重试。",
        "remote_error": "Genesis 执行工具时发生错误。",
        "protocol_error": "无法交换 Genesis RPC 数据。",
    }

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail or self._MESSAGES.get(code, "Genesis RPC 调用失败。"))


def _valid_rpc_path(path: str) -> bool:
    return path.isascii() and not any(char.isspace() for char in path)


def _prepare_rpc_dir(path: Path) -> Path:
    try:
        path = path.resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise RpcError("protocol_error", f"无法解析 RPC 交换目录：{exc}") from exc
    if not _valid_rpc_path(path.as_posix()):
        raise RpcError("protocol_error", f"RPC 交换目录必须仅含 ASCII 字符且无空白：{path}")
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
            candidates = (dist / "XYTD_CAM_Suite" / filename, *candidates)
    return next((path for path in candidates if path.is_file()), None)


def find_runner_executable() -> Optional[Path]:
    return find_executable(_RUNNER_NAME, Path(__file__).resolve().parents[3])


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
        with self._lock:
            runner = self._runner_finder()
            if runner is None:
                raise RpcError("runner_missing", RpcError._MESSAGES["runner_missing"])
            directory = resolve_rpc_dir() if self._rpc_dir is None else _prepare_rpc_dir(self._rpc_dir)
            suffix = f"{os.getpid()}_{uuid.uuid4().hex[:8]}.json"
            request = directory / f"req_{suffix}"
            response = directory / f"res_{suffix}"
            try:
                try:
                    request.write_text(encode_request(tool_id, action, args, kwargs), encoding="utf-8")
                except (OSError, ValueError, RecursionError) as exc:
                    raise RpcError("protocol_error", f"无法写入 RPC 请求：{exc}") from exc
                if timeout is None:
                    timeout = self._query_timeout if action in _QUERY_ACTIONS else self._action_timeout
                return self._exchange(runner, request, response, timeout)
            finally:
                for path in (request, response, request.with_suffix(".json.tmp"), response.with_suffix(".json.tmp")):
                    with suppress(OSError):
                        path.unlink(missing_ok=True)

    def _exchange(self, runner: Path, request: Path, response: Path, timeout: float) -> object:
        params = f"--rpc {request.as_posix()} {response.as_posix()}"
        try:
            status, output = self._gateway.run_script(runner.as_posix(), params=params, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise RpcError("timeout", RpcError._MESSAGES["timeout"]) from exc
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            if isinstance(exc, RuntimeError) and "未检测到运行中的 Genesis 会话" in str(exc):
                raise RpcError("no_session", str(exc)) from exc
            raise RpcError("gateway_busy", f"调用 Genesis 失败：{exc}") from exc

        try:
            text = response.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            # 执行器在 Genesis 侧由 csh 后台拉起，响应文件晚于 gateway 返回才出现
            deadline = time.monotonic() + timeout
            while True:
                if status != 0:
                    raise RpcError(
                        "gateway_busy",
                        f"Genesis 当前忙或存在未关闭弹窗（状态码 {status}），"
                        f"请先在 Genesis 中完成或取消当前操作后重试。{output}",
                    ) from exc
                if time.monotonic() >= deadline:
                    raise RpcError(
                        "timeout",
                        f"统一执行器未在 {timeout:.0f} 秒内写出 RPC 响应，"
                        "请确认 Genesis 中没有未关闭的交互弹窗后重试。",
                    ) from exc
                time.sleep(_POLL_INTERVAL)
                try:
                    text = response.read_text(encoding="utf-8")
                    break
                except FileNotFoundError:
                    continue
                except (OSError, ValueError, RecursionError) as retry_exc:
                    raise RpcError("protocol_error", f"无法读取统一执行器的 RPC 响应：{retry_exc}") from retry_exc
        except (OSError, ValueError, RecursionError) as exc:
            raise RpcError("protocol_error", f"无法读取统一执行器的 RPC 响应：{exc}") from exc

        try:
            ok, result, _, message = decode_response(text)
        except (ValueError, RecursionError) as exc:
            raise RpcError("protocol_error", f"无法读取统一执行器的 RPC 响应：{exc}") from exc
        if not ok:
            raise RpcError("remote_error", message)
        return result


_Context = TypeVar("_Context")
_Request = TypeVar("_Request")
_Result = TypeVar("_Result")


class RpcServiceProxy(Generic[_Context]):
    def __init__(self, tool_id: str, bridge: GenesisRpcBridge) -> None:
        self._tool_id = tool_id
        self._bridge = bridge

    def load_context(self) -> _Context:
        return cast(_Context, self._bridge.call(self._tool_id, "load_context"))


class _RunProxy(RpcServiceProxy[_Context], Generic[_Context, _Request, _Result]):
    def run(self, request: _Request) -> _Result:
        return cast(_Result, self._bridge.call(self._tool_id, "run", (request,)))


class _StepRunProxy(_RunProxy[_Context, _Request, _Result]):
    def load_context(self, step: Optional[str] = None) -> _Context:
        if step is None:
            return super().load_context()
        return cast(_Context, self._bridge.call(self._tool_id, "load_context", kwargs={"step": step}))


class _MakeDwgProxy(_RunProxy[MakeDwgContext, MakeDwgRequest, MakeDwgResult]):
    def export_dwg(self, request: MakeDwgExportRequest) -> MakeDwgExportResult:
        return cast(MakeDwgExportResult, self._bridge.call(self._tool_id, "export_dwg", (request,)))


class _EndholeProxy(RpcServiceProxy[EndholeContext]):
    def load_tools(self, job: str, step: str, drill_layer: str) -> Tuple[float, ...]:
        return cast(Tuple[float, ...], self._bridge.call(self._tool_id, "load_tools", (job, step, drill_layer)))

    def apply(self, request: EndholeRequest) -> EndholeResult:
        return cast(EndholeResult, self._bridge.call(self._tool_id, "apply", (request,)))


class _LineCheckProxy(_StepRunProxy[LineCheckContext, LineCheckRequest, LineCheckResult]):
    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        return cast(LineCheckLocateResult, self._bridge.call(self._tool_id, "locate", (request,)))


class _GoldAreaProxy(_StepRunProxy[GoldAreaContext, GoldAreaRequest, GoldAreaResult]):
    def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
        return cast(GoldAreaResult, self._bridge.call(self._tool_id, "compute", (request,)))


class _NetlistCompareProxy(_StepRunProxy[NetlistCompareContext, NetlistCompareRequest, NetlistCompareResult]):
    pass


class _SlotAddOneProxy(_StepRunProxy[SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult]):
    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        return cast(Tuple[SlotTool, ...],
                    self._bridge.call(self._tool_id, "load_tools", (job, step, layer)))

    def apply(self, request: SlotAddOneRequest) -> SlotAddOneResult:
        return cast(SlotAddOneResult, self._bridge.call(self._tool_id, "apply", (request,)))


_PROXY_TYPES = {
    "makedwg": _MakeDwgProxy,
    "fengbian_2l": _RunProxy,
    "fengbian_4l": _RunProxy,
    "output_tgz": _RunProxy,
    "output_dxf": _RunProxy,
    "output_gerber": _RunProxy,
    "output_drl": _RunProxy,
    "endhole": _EndholeProxy,
    "align_frame": _StepRunProxy,
    "add_mark_smt": _StepRunProxy,
    "stretch_edge": _StepRunProxy,
    "gold_area": _GoldAreaProxy,
    "netlist_compare": _NetlistCompareProxy,
    "slot_add_one": _SlotAddOneProxy,
    "delete_dup_hole": _StepRunProxy,
    "line_check": _LineCheckProxy,
}


def create_rpc_service(tool_id: str, bridge: GenesisRpcBridge) -> RpcServiceProxy:
    proxy_type = _PROXY_TYPES.get(tool_id)
    if proxy_type is None:
        raise ValueError(f"未知的 RPC 工具：{tool_id}")
    return proxy_type(tool_id, bridge)
