"""工作台每个工具窗口独享的 RPC 代理和选择记录。"""

from __future__ import annotations

from typing import Optional

from xytd_cam.ui.contracts import MakeDwgContext, OutputDrlContext, OutputDrlRequest


class RpcServiceProxy:
    def __init__(self, tool_id, bridge, allowed_actions):
        self._interactive = False
        self._bound = tool_id in getattr(type(bridge), "_bound_tools", ())
        self._tool_id = tool_id
        self._bridge = bridge
        self._actions = allowed_actions
        self._editor_instance = None
        self._window_instance = None
        self._editor_job = self._source_step = self._editor_step = ""
        self._editor_token = ""
        self._job_scope = None

    def _job_options(self):
        from .job_scope import JobScope

        with self._bridge._lock:
            self._job_scope = JobScope.discover(self._bridge._gateway, self._bridge._directory())
        return () if self._job_scope.job else self._job_scope.choices

    def _choose_job(self, job, step):
        self._job_scope.choose(job, step)

    def _prepare_target(self, action, args, kwargs, directory, confirmation):
        candidate, route, live = self._job_scope.prepare(
            self._bridge._gateway, directory, self._tool_id, action, args, kwargs,
            confirming=confirmation is not None)
        if isinstance(self, _DrawingRpcProxy) and action == "load_context":
            kwargs["expected_editor"] = candidate.job, candidate.step
        if isinstance(self, _OutputDrlRpcProxy) and action != "load_context":
            item = args[0] if args else kwargs.get("request")
            self._check_drill(action, item, confirmation, live, kwargs)
        if self._tool_id in ("select_pad", "delete_plus_layers") and action != "load_context":
            from xytd_cam.ui.contracts import OriginRequest

            item = args[0] if args else kwargs.get("request")
            if (not isinstance(item, OriginRequest) or item.action != self._tool_id
                    or item.step.casefold() != candidate.step.casefold()):
                raise RuntimeError("请求与本窗口加载的活动页不符，请刷新。")
            if self._tool_id == "delete_plus_layers" and action == "run" and item.confirmed:
                if not self._editor_token or self._editor_token != (item.token, candidate.group):
                    raise RuntimeError("删层预览已失效，请重新预览并确认。")
                self._editor_token = ""
        kwargs["_job_scope"] = route
        return candidate, route[:3], live

    def _accept_target(self, candidate, action, result, selected, live, confirmation, directory):
        source = candidate.step
        if not candidate.accept(self._tool_id, action, result, selected):
            return
        if isinstance(self, _OutputDrlRpcProxy):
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
        if action == "preview" and getattr(result, "ok", False) and getattr(result, "token", ""):
            self._editor_token = result.token, candidate.group
        self._job_scope = candidate

    def __dir__(self):
        return sorted(set(super().__dir__()).union(self._actions))

    def __getattr__(self, action):
        if action not in self._actions:
            raise AttributeError(action)

        def invoke(*args, **kwargs):
            if self._bound or self._job_scope is not None or (self._interactive and hasattr(type(self._bridge), "_call")):
                try:
                    return self._bridge._call(self._tool_id, action, args, kwargs, owner=self)
                except RuntimeError as exc:
                    if (getattr(exc, "code", None) == "auto_page_uncertain" and self._job_scope
                            and not self._job_scope.loaded and len(self._job_scope.jobs) > 1
                            and self._job_scope.source == "log_group" and action in ("load_context", "run_if_ready")):
                        self._job_scope.ask()
                    raise
            return self._bridge.call(self._tool_id, action, args, kwargs)

        return invoke


class _DrawingRpcProxy(RpcServiceProxy):
    def _select_drawing_step(self, context: MakeDwgContext) -> None:
        if self._job_scope is not None:
            scope = self._job_scope
            if scope.loaded and context.job.casefold() == scope.job.casefold() and context.step in context.steps:
                scope.select(context.step)
            return
        # 图纸手选复用矩阵，只在本窗记录当前选择，不向 Runner 追加动作。
        step = context.step.strip().casefold()
        if not self._editor_instance or context.job.strip().casefold() != self._editor_job:
            return
        if step != self._editor_step and step not in {name.strip().casefold() for name in context.steps}:
            self._editor_instance = None
            return
        self._editor_step = step


class _OutputDrlRpcProxy(RpcServiceProxy):
    """选层与导出分属两次 Runner 调用，保留本窗口最近一次成功加载的矩阵。"""

    _context: Optional[OutputDrlContext] = None
    _conflict: tuple[str, str] | None = None

    @property
    def drill_step_conflict(self) -> tuple[str, str] | None:
        return self._conflict

    def run_confirmed_drill(self, request: OutputDrlRequest, conflict: tuple[str, str]):
        """确认只在本窗使用，不能通过 RPC 请求中的同名字段代替。"""
        if not self._bound or not self._interactive or conflict is None:
            raise RuntimeError("未取得本窗口的钻带确认，请刷新。")
        return self._bridge._call(self._tool_id, "run", (request,), {}, owner=self, confirmation=conflict)

    def _confirm_source(self, candidate, context, source, directory):
        from .genesis_context import resolve_context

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
            if (live.job != self._job_scope.job or live.step not in confirmation
                    or item.step != confirmation[1] or live.view != self._conflict_view):
                raise RuntimeError("钻带确认期间活动页已变化，未清孔，请刷新。")
            self._conflict = confirmation[0], confirmation[1]
            kwargs["confirmed_source_step"] = confirmation[0]
        kwargs["expected_layer_types"] = self._layer_types(item)

    def _layer_types(self, request: OutputDrlRequest):
        types = {layer.name: layer.layer_type for layer in self._context.layers}
        return {name: types.get(name, "") for name in request.layers}

    def __getattr__(self, action):
        invoke = super().__getattr__(action)

        def with_context(*args, **kwargs):
            context = self._context
            request = args[0] if args else kwargs.get("request")
            if (action == "run" and context is not None and isinstance(request, OutputDrlRequest)
                    and request.job.strip().casefold() == context.job.strip().casefold()):
                kwargs["expected_layer_types"] = self._layer_types(request)
            result = invoke(*args, **kwargs)
            if action == "load_context" and isinstance(result, OutputDrlContext):
                self._context = result
            return result

        return with_context
