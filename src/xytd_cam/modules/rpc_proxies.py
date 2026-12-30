"""工作台 RPC 代理的工具专属校验与窗口状态。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from xytd_cam.contracts import MakeDwgContext, OriginRequest, OutputDrlContext, OutputDrlRequest
from xytd_cam.core.rpc_bridge import RpcError, RpcServiceProxy


class DrawingRpcProxy(RpcServiceProxy):
    @property
    def drawing_step_locked(self) -> bool:
        return bool(self._job_scope and self._job_scope.locked)

    def _select_drawing_step(self, context: MakeDwgContext) -> None:
        scope = self._job_scope
        if scope and scope.loaded and context.job.casefold() == scope.job.casefold() and context.step in context.steps:
            scope.select(context.step)

    def _prepare_proxy_target(self, action, args, kwargs, candidate, live, confirmation):
        if action == "load_context":
            kwargs["expected_editor"] = candidate.job, candidate.step


class OutputDrlRpcProxy(RpcServiceProxy):
    """选层与导出分属两次 Runner 调用，保留本窗口最近一次成功加载的矩阵。"""

    _context: Optional[OutputDrlContext] = None
    _conflict: tuple[str, str] | None = None

    @property
    def drill_step_conflict(self) -> tuple[str, str] | None:
        return self._conflict

    def run_confirmed_drill(self, request: OutputDrlRequest, conflict: tuple[str, str]):
        """确认只在本窗使用，不能通过 RPC 请求中的同名字段代替。"""
        if not self._interactive or conflict is None:
            raise RuntimeError("未取得本窗口的钻带确认，请刷新。")
        return self._bridge._call(self._tool_id, "run", (request,), {}, owner=self, confirmation=conflict)

    def _confirm_source(self, candidate, context, source, directory):
        from xytd_cam.core.genesis_session import resolve_context

        live = resolve_context(self._bridge._gateway, directory)
        if (live.instance != candidate.instance or live.job != candidate.job
                or live.step not in (source, candidate.step)):
            raise RuntimeError("核对钻带期间活动页已变化，未清孔，请刷新。")
        if live.step == candidate.step:
            return
        if not self._interactive or sum(n.casefold() == source.casefold() for n in context.steps) != 1:
            raise RuntimeError(f"当前页「{source}」与钻带 Step「{candidate.step}」不一致，请刷新。")
        self._conflict = source, candidate.step
        self._conflict_view = live.view

    def _check_drill(self, action, item, confirmation, live, kwargs):
        if (self._context is None or not isinstance(item, OutputDrlRequest)
                or sum(n.casefold() == item.step.casefold() for n in self._context.steps) != 1):
            raise RuntimeError("未在本窗口加载所选钻带 Step，请刷新。")
        if action == "empty_drill_layers":
            return
        if confirmation is not self._conflict:
            raise RuntimeError("钻带确认已过期，请重新确认。")
        if confirmation is not None:
            if TYPE_CHECKING:
                assert self._job_scope is not None
            if (live.job != self._job_scope.job or live.step not in confirmation
                    or item.step != confirmation[1] or live.view != self._conflict_view):
                raise RuntimeError("钻带确认期间活动页已变化，未清孔，请刷新。")
            self._conflict = confirmation[0], confirmation[1]
            kwargs["confirmed_source_step"] = confirmation[0]
        kwargs["expected_layer_types"] = self._layer_types(item)

    def _layer_types(self, request: OutputDrlRequest):
        if TYPE_CHECKING:
            assert self._context is not None
        types = {layer.name: layer.layer_type for layer in self._context.layers}
        return {name: types.get(name, "") for name in request.layers}

    def _before_call(self, action, kwargs):
        if "confirmed_source_step" in (kwargs or {}):
            raise RpcError("protocol_error", "钻带确认仅限本次窗口操作。")
        if action == "load_context":
            self._conflict = self._context = None

    def _prepare_proxy_target(self, action, args, kwargs, candidate, live, confirmation):
        if action != "load_context":
            item = args[0] if args else kwargs.get("request")
            self._check_drill(action, item, confirmation, live, kwargs)

    def _accept_proxy_target(self, candidate, action, result, source, live, confirmation, directory):
        if action == "load_context":
            if not isinstance(result, OutputDrlContext):
                raise RuntimeError("钻带加载回执无效，请刷新。")
            if source != candidate.step:
                self._confirm_source(candidate, result, source, directory)
            self._context = result
        elif action == "run":
            if getattr(result, "requires_refresh", True):
                self._context = None
            elif confirmation and live.step == candidate.step:
                self._conflict = None

    def _on_call_failed(self, action, created):
        if action == "run" and created:
            self._context = None


class OriginEditorRpcProxy(RpcServiceProxy):
    _editor_token: str | tuple[str, str | None] = ""

    def _before_call(self, action, kwargs):
        if action in ("load_context", "preview"):
            self._editor_token = ""

    def _prepare_proxy_target(self, action, args, kwargs, candidate, live, confirmation):
        if action != "load_context":
            item = args[0] if args else kwargs.get("request")
            if (not isinstance(item, OriginRequest) or item.action != self._tool_id
                    or item.step.casefold() != candidate.step.casefold()):
                raise RuntimeError("请求与本窗口加载的活动页不符，请刷新。")
            if self._tool_id == "delete_plus_layers" and action == "run" and item.confirmed:
                if not self._editor_token or self._editor_token != (item.token, candidate.group):
                    raise RuntimeError("删层预览已失效，请重新预览并确认。")
                self._editor_token = ""

    def _accept_proxy_target(self, candidate, action, result, source, live, confirmation, directory):
        if action == "preview" and getattr(result, "ok", False) and getattr(result, "token", ""):
            self._editor_token = result.token, candidate.group

    def _on_call_failed(self, action, created):
        self._editor_token = ""
