"""工作台窗口独享的工单选择。自动识别只绑定现有组，手选才允许打开入口页。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .active_editor import ActiveEditor, identify_editor
from .gateway_client import GatewayClient
from .genesis_instance import GenesisInstance
from .genesis_windows import editor_windows
from .open_jobs import gateway_jobs, gateway_steps


class JobChoiceRequired(Exception):
    """仅表示还未进入业务、可以交回选择窗口的情况。"""


def _read_jobs(gateway, instance, directory):
    jobs = gateway_jobs(gateway, instance.session, directory)
    if not jobs:
        gateway.observe_empty_jobs(instance, directory)
        raise RuntimeError("请先打开工单及目标 Step 编辑页。")
    return jobs


@dataclass
class JobScope:
    instance: GenesisInstance
    jobs: tuple[str, ...]
    choices: tuple[tuple[str, tuple[str, ...]], ...] = ()
    job: str = ""
    step: str = ""
    loaded: bool = False
    binding: tuple[GenesisInstance, int] | None = None
    automatic: ActiveEditor | None = None
    pending: bool = False

    @classmethod
    def discover(cls, gateway: GatewayClient, directory: Path) -> JobScope:
        instance = gateway.unique_instance()
        jobs = _read_jobs(gateway, instance, directory)
        if len(jobs) == 1:
            return cls(instance, jobs, job=jobs[0])
        choices = tuple((job, steps) for job in jobs
                        if (steps := gateway_steps(gateway, instance.session, directory, job)))
        if not choices or gateway.unique_instance() != instance:
            raise RuntimeError("无法确认多工单的可用 Step，请重新打开工具。")
        scope = cls(instance, jobs, choices)
        found = identify_editor(instance, choices, gateway, directory, jobs)
        if found:
            scope.job, scope.step = found.job, found.step
            scope.automatic, scope.pending = found, True
        return scope

    def ask(self):
        self.job = self.step = ""
        self.automatic = self.binding = None
        self.loaded = self.pending = False
        raise JobChoiceRequired(self.choices)

    def choose(self, job: str, step: str) -> None:
        if self.job or step not in dict(self.choices).get(job, ()):
            raise RuntimeError("请选择清单中的工单和 Step，换料号请重新打开工具。")
        self.job, self.step = job, step

    def prepare(self, gateway, directory, action, args, kwargs):
        from .runner_job import check_request_job

        loading = action in ("load_context", "run_if_ready")
        if not self.job or not (loading or self.loaded):
            raise RuntimeError("尚未确认本窗口的工单，请重新打开工具。")
        check_request_job(self.job, action, args, kwargs or {})
        session = self.instance.session
        if (gateway.unique_instance() != self.instance
                or _read_jobs(gateway, self.instance, directory) != self.jobs):
            raise RuntimeError("Genesis 会话或打开的工单已变化，请重新打开工具核对料号。")
        if self.step:
            steps = gateway_steps(gateway, session, directory, self.job)
            if self.step not in steps:
                raise RuntimeError("所选编辑页已不存在，请重新打开工具。")
            if self.pending:
                if identify_editor(self.instance, self.choices, gateway, directory, self.jobs) != self.automatic:
                    self.ask()
            elif self.automatic:
                view = editor_windows(self.instance)
                if (not view or view.host != self.automatic.host
                        or self.automatic.window not in view.editors - view.iconic):
                    raise RuntimeError("自动识别的编辑页已变化，请重新打开工具。")
            gateway.bind_job_instance(self.instance, fresh=loading)
            if not loading and self.binding != gateway.editor_binding:
                raise RuntimeError("编辑窗口已变化，请重新加载工单。")
            self.binding = gateway.editor_binding
        route = session, self.jobs, self.job, self.step
        return (*route, self.automatic.group) if self.automatic else route

    def accept(self, action, result, gateway, request_name):
        if action in ("load_context", "run_if_ready"):
            context = result[0] if action == "run_if_ready" else result
            if getattr(context, "job", "") != self.job:
                detail = getattr(context, "error_message", "")
                raise RuntimeError(detail or "加载结果与本窗口的料号不符，请重新打开工具。")
            if self.pending and self.automatic and self.binding == gateway.editor_binding:
                gateway._verified_editor = self.binding, self.jobs, self.automatic, request_name
            self.loaded = True
            self.pending = False
