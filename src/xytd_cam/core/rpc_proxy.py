"""工作台每个工具窗口独享的 RPC 代理和选择记录。"""

from __future__ import annotations

from typing import Optional

from xytd_cam.ui.contracts import MakeDwgContext, OutputDrlContext, OutputDrlRequest


class RpcServiceProxy:
    def __init__(self, tool_id, bridge, allowed_actions):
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
        return () if self._job_scope.automatic else self._job_scope.choices

    def _choose_job(self, job, step):
        self._job_scope.choose(job, step)

    def __dir__(self):
        return sorted(set(super().__dir__()).union(self._actions))

    def __getattr__(self, action):
        if action not in self._actions:
            raise AttributeError(action)

        def invoke(*args, **kwargs):
            if self._bound or self._job_scope is not None:
                try:
                    return self._bridge._call(self._tool_id, action, args, kwargs, owner=self)
                except RuntimeError as exc:
                    if (getattr(exc, "code", None) == "auto_page_uncertain" and self._job_scope
                            and self._job_scope.pending and action in ("load_context", "run_if_ready")):
                        self._job_scope.ask()
                    raise
            return self._bridge.call(self._tool_id, action, args, kwargs)

        return invoke


class _DrawingRpcProxy(RpcServiceProxy):
    def _select_drawing_step(self, context: MakeDwgContext) -> None:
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
    _interactive = False
    _conflict: tuple[str, str] | None = None

    @property
    def drill_step_conflict(self) -> tuple[str, str] | None:
        return self._conflict

    def run_confirmed_drill(self, request: OutputDrlRequest, conflict: tuple[str, str]):
        """确认只在本窗使用，不能通过 RPC 请求中的同名字段代替。"""
        if not self._bound or not self._interactive or conflict is None:
            raise RuntimeError("未取得本窗口的钻带确认，请刷新。")
        return self._bridge._call(self._tool_id, "run", (request,), {}, owner=self, confirmation=conflict)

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
