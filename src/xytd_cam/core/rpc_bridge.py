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
from contextlib import ExitStack, suppress
from functools import partial
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from xytd_cam.core.gateway_client import DrillStepConflict, EditorChanged, GatewayClient
from xytd_cam.core.diagnostic_trace import note_gateway, note_request, note_result, observe_call
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam.core.rpc_proxy import RpcServiceProxy, _DrawingRpcProxy, _OutputDrlRpcProxy
from xytd_cam.ui.contracts import (
    TOOL_SPECS, AddMarkSmtContext, AlignFrameContext, MakeDwgContext, OriginContext, OriginRequest,
    OutputDrlContext, OutputDrlRequest, OutputDrlResult,
)

logger = logging.getLogger(__name__)

_RUNNER_NAME = "XYTD_Runner"
_RPC_LOCK = threading.Lock()
_QUERY_ACTIONS = {"load_context", "load_tools", "empty_drill_layers"}
# 图纸加载可能先清理未用符号，拉边会打开 Step 并可能创建、删除 Profile 临时层。
_NON_REPLAYABLE_CONTEXTS = {"makedwg", "makedwg_smt", "stretch_edge", "drill_resize"}
# 这两个入口只能操作当前页。允许主动切换 Step 的工具仍按各自工艺复核。
_CURRENT_PAGE_ACTIONS = {("delete_plus_layers", "preview"), ("delete_plus_layers", "run"), ("select_pad", "run")}
_PAGE_CONTEXTS = {"makedwg": MakeDwgContext, "makedwg_smt": MakeDwgContext,
                  "add_mark_smt": AddMarkSmtContext, "align_frame": AlignFrameContext,
                  "output_drl": OutputDrlContext}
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
    _bound_tools = frozenset(_PAGE_CONTEXTS) | {"select_pad", "delete_plus_layers"}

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
        return self._call(tool_id, action, args, kwargs, timeout=timeout)

    def _probe_page(self, response, timeout, fresh, *, page=None, loaded=None, owner=None):
        try:
            if loaded is not None:
                return self._gateway.recheck_loaded_step(
                    response.parent, page, loaded.job, loaded.step, loaded.steps, timeout=timeout)
            return self._gateway.probe_editor(response.parent, timeout=timeout,
                                              can_dispatch=partial(_no_reply, response), fresh=fresh)
        except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
            if (isinstance(exc, DrillStepConflict) and loaded is not None
                    and isinstance(owner, _OutputDrlRpcProxy) and owner._interactive):
                owner._conflict = (page[2], loaded.step)
                return page
            note_gateway(type(exc).__name__)
            if isinstance(exc, EditorChanged):
                raise RpcError("gateway_busy", str(exc) if loaded is not None else f"{exc} 操作未派发。") from exc
            raise RpcError("gateway_busy", "无法确认唯一的 Genesis 编辑页，请核对当前页后刷新。") from exc

    def _check_page_request(self, owner, item, page):
        _, job, live_step = page
        job, live_step = job.casefold(), live_step.casefold()
        target = getattr(item, "step", "").strip().casefold()
        if not target or getattr(item, "job", "").strip().casefold() != job:
            raise RpcError("gateway_busy", "料号与当前编辑页不一致，操作未派发，请刷新。")
        if owner is None:
            if target != live_step:
                raise RpcError("gateway_busy", "缺少所选 Step 的加载记录，请刷新。")
            return
        if owner._editor_instance != self._gateway.editor_binding or owner._editor_job != job:
            raise RpcError("gateway_busy", "编辑页会话或料号已变化，操作未派发，请刷新。")
        if isinstance(owner, _OutputDrlRpcProxy):
            # 钻带下拉直接使用已加载的 Step 清单，选择后不另发 RPC。清孔前核对本窗原始凭证。
            context = owner._context
            if not isinstance(item, OutputDrlRequest) or context is None or item.step not in context.steps:
                raise RpcError("gateway_busy", "未在本窗口加载所选钻带 Step，未派发清孔，请刷新。")
        elif target != owner._editor_step:
            raise RpcError("gateway_busy", "请求与上次加载的 Step 不一致，请刷新。")
        if live_step not in (owner._source_step, target):
            raise RpcError("gateway_busy", "当前编辑页已变化，操作未派发，请刷新。")

    def _call(
        self, tool_id: str, action: str, args: Sequence[object], kwargs: Optional[Mapping[str, object]],
        *, timeout: Optional[float] = None, owner: Optional[RpcServiceProxy] = None,
        confirmation: Optional[tuple[str, str]] = None,
    ) -> object:
        with self._lock, observe_call(tool_id, action, args, kwargs), ExitStack() as scope:
            # 刷新或重新预览一开始就作废旧凭证，不能在定位 Runner 或建请求失败后沿用。
            context = action == "load_context"
            jobs = owner._job_scope if owner else None
            if jobs and (context or action == "run_if_ready"):
                jobs.loaded = False
            if "_job_scope" in (kwargs or {}):
                raise RpcError("protocol_error", "工单只能从工作台清单选择。")
            drill = isinstance(owner, _OutputDrlRpcProxy)
            selecting = drill and action == "empty_drill_layers"
            if tool_id == "output_drl" and "confirmed_source_step" in (kwargs or {}):
                raise RpcError("protocol_error", "钻带确认仅限本次窗口操作。")
            if drill and context:
                owner._conflict = owner._context = None
            if owner is not None and (context or action == "preview"):
                owner._editor_token = ""
                if context:
                    owner._editor_instance = None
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
                native = issubclass(type(self._gateway), GatewayClient)
                if timeout is None:
                    use_query_timeout = action in _QUERY_ACTIONS and not (context and tool_id == "drill_resize")
                    timeout = self._query_timeout if use_query_timeout else self._action_timeout
                page = None
                if jobs and jobs.step:
                    scope.enter_context(self._gateway.explicit_job(jobs.job, jobs.jobs))
                route = jobs.prepare(self._gateway, directory, action, args, kwargs) if jobs else None
                explicit = (route[0], jobs.job, jobs.step) if jobs and jobs.step else None
                origin = context and owner is not None and tool_id in ("select_pad", "delete_plus_layers")
                kind = OriginContext if origin else _PAGE_CONTEXTS.get(tool_id)
                if native and kind and (owner is not None or tool_id != "output_drl"):
                    if not context and owner is not None and (
                            not owner._editor_instance or owner._editor_instance != self._gateway.editor_binding):
                        raise RpcError("gateway_busy", "编辑页会话已变化，操作未派发，请刷新。")
                    if drill and (context or selecting or confirmation is not None):
                        scope.enter_context(self._gateway.defer_editor_binding())
                    # 查空层只读取已加载的目标 Step，不消费或替代清孔确认。
                    if drill and not context and not selecting and confirmation is not owner._conflict:
                        raise RpcError("gateway_busy", "钻带 Step 尚未确认或确认已过期，请刷新后重试。")
                    page = explicit or self._probe_page(response, timeout, context)
                    if jobs and page[1] != jobs.job:
                        raise RpcError("gateway_busy", "当前编辑页与工单清单不符，请重新核对。")
                    if context:
                        selected = args[0] if args else (kwargs or {}).get("step")
                        if selected and owner is not None and owner._window_instance and (
                                owner._window_instance != self._gateway.editor_binding
                                or owner._editor_job != page[1].casefold()):
                            raise RpcError("gateway_busy", "手选 Step 的料号或会话已变化，请先刷新。")
                        if kind is OriginContext and selected and selected.strip().casefold() != page[2].casefold():
                            raise RpcError("gateway_busy", "请选择当前编辑页并刷新。")
                        if kind is MakeDwgContext:
                            # 清理发生在回包之前，必须把独立核对结果交给 Runner。
                            kwargs = dict(kwargs or {}, expected_editor=page[1:])
                    else:
                        item = args[0] if args else (kwargs or {}).get("request")
                        self._check_page_request(owner, item, page)
                        if drill and confirmation is not None:
                            # 即使下次刷新或重试的两项名称相同，也必须重新确认。
                            owner._conflict = (confirmation[0], confirmation[1])
                            if sum(s.casefold() == item.step.casefold() for s in owner._context.steps) != 1:
                                raise RpcError("gateway_busy", "无法唯一核实钻带 Step，请刷新。")
                            try:
                                self._gateway.check_drill_target(item.job, item.step)
                            except EditorChanged as exc:
                                raise RpcError("gateway_busy", f"{exc} 未派发清孔。") from exc
                            kwargs = dict(expected_layer_types=owner._layer_types(item), confirmed_source_step=confirmation[0])
                try:
                    if route:
                        kwargs = dict(kwargs or {}, _job_scope=route)
                    text = encode_request(tool_id, action, args, kwargs)
                    with request.open("x", encoding="utf-8") as stream:
                        created = True
                        stream.write(text)
                except (OSError, ValueError, RecursionError) as exc:
                    raise RpcError("protocol_error", f"无法写入 RPC 请求：{exc}") from exc
                # 钻孔取整加载时即运行检查表，沿用执行超时。其他读取沿用查询超时，独立判断重发。
                read_only = action in _QUERY_ACTIONS and not (context and tool_id in _NON_REPLAYABLE_CONTEXTS)
                note_request(request, runner, self._gateway)
                line_context = context and tool_id in ("line_check", "analyze_width_spacing")
                target = None
                if (tool_id, action) in _CURRENT_PAGE_ACTIONS and native:
                    item = args[0] if args else (kwargs or {}).get("request")
                    if (not isinstance(item, OriginRequest) or item.action != tool_id
                            or not all(isinstance(name, str) and name.strip() for name in (item.job, item.step))):
                        raise RpcError("protocol_error", "无法确认操作的料号和 Step，未发送请求。")
                    if owner is not None:
                        # 其他工具的只读重试能更新共享缓存。旧窗口必须先刷新，再重新预览。
                        if not owner._editor_instance or owner._editor_instance != self._gateway.editor_binding:
                            raise RpcError("gateway_busy", "编辑页会话已变化，操作未派发，请先刷新。")
                        if (item.job.strip().casefold(), item.step.strip().casefold()) != (
                                owner._editor_job, owner._editor_step):
                            raise RpcError("gateway_busy", "请求并非本窗口加载的料号和 Step，请刷新。")
                        if tool_id == "delete_plus_layers" and action == "run" and item.confirmed:
                            if not owner._editor_token or item.token != owner._editor_token:
                                raise RpcError("protocol_error", "删层预览已失效，请重新预览并确认。")
                            owner._editor_token = ""
                    if not explicit:
                        target = item.job, item.step
                # 显式目标会在 Runner 内打开并核实编辑组，不对切组操作重发或复用默认组。
                result = self._exchange(runner, request, response, timeout, read_only and not explicit,
                                        line_context=line_context, target=target, page=explicit or page)
                if context and page is not None:
                    if kind is OutputDrlContext and isinstance(result, kind) and not selected and not explicit:
                        page = self._probe_page(response, timeout, False, page=page, loaded=result, owner=owner)
                        if drill and owner._conflict:
                            selected = owner._conflict[1]
                    expected = (selected or "").strip() or page[2]
                    if not isinstance(result, kind) or (
                            result.job.strip().casefold(), result.step.strip().casefold()
                    ) != (page[1].casefold(), expected.casefold()):
                        raise RpcError("gateway_busy", "加载结果与当前料号或所选 Step 不一致，请核对编辑页后刷新。")
                    if owner is not None:
                        owner._window_instance = self._gateway.editor_binding
                        owner._editor_job = page[1].casefold()
                        owner._source_step = page[2].casefold()
                        owner._editor_step = expected.casefold()
                if owner is not None and native:
                    if context:
                        ready = isinstance(result, (MakeDwgContext, OutputDrlContext)) or getattr(result, "ready", False)
                        owner._editor_instance = self._gateway.editor_binding if ready else None
                    elif action == "preview" and getattr(result, "ok", False):
                        owner._editor_token = getattr(result, "token", "")
                    elif tool_id == "output_drl" and action == "run" and (
                            not isinstance(result, OutputDrlResult) or result.requires_refresh):
                        owner._editor_instance = None
                    elif page and not explicit and action in ("run", "export_dwg") and getattr(result, "ok", False):
                        if not self._gateway.observe_completion(
                                item.job, item.step, confirmed_conflict=confirmation is not None):
                            owner._editor_instance = None
                        elif confirmation is None or page[2].casefold() == item.step.strip().casefold():
                            owner._source_step = item.step.strip().casefold()
                            if drill:
                                owner._conflict = None
                        # 仅 Runner 切到了目标，独立回显仍在来页时，下一批继续要求新的确认。
                if jobs:
                    jobs.accept(action, result, self._gateway, request.name)
                note_result(result)
                return result
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                if jobs:
                    jobs.loaded = False
                if owner is not None:
                    if tool_id in _PAGE_CONTEXTS or getattr(exc, "code", "") != "protocol_error":
                        owner._editor_instance = None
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
        self, runner: Path, request: Path, response: Path, timeout: float, read_only: bool, *, line_context: bool,
        target: Optional[tuple[str, str]] = None, page: Optional[tuple[str, str, str]] = None,
    ) -> object:
        params = f"--rpc {request.as_posix()} {response.as_posix()}"
        dev_src = _dev_src_dir()
        if dev_src is not None:
            params = f"--dev-src {dev_src.as_posix()} {params}"
        no_reply = partial(_no_reply, response)
        options = {}
        if page is not None:
            options = {"session_id": page[0], "can_dispatch": no_reply}
        elif read_only and type(self._gateway) is GatewayClient:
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
                if page is not None and attempt:
                    self._gateway.confirm_editor(*page[1:], request.parent, timeout=timeout, can_dispatch=no_reply)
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
            break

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
            if not read_only:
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
    if isinstance(service, _OutputDrlRpcProxy):
        service._interactive = interactive
    return service
