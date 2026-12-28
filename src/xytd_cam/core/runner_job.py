"""在本次 Runner 管道内核实工作台选择的工单，禁止沿用其他请求的编辑组。"""

from __future__ import annotations

from dataclasses import dataclass

from .gateway_client import GatewayClient
from .genesis_transport import GenesisCommunicationError
from .open_jobs import runner_jobs, validate_name


_CLEANUP = {"close_results", "clear_ruler"}


class AutoPageUncertain(RuntimeError):
    """自动组无法确认，尚未创建业务服务或派发业务命令。"""


def _argument(args, kwargs, index, name):
    if len(args) <= index:
        return kwargs.get(name)
    if name in kwargs:
        raise RuntimeError("工单请求参数重复，未切换编辑页。")
    return args[index]


def _require_job(job, target):
    if validate_name(target).casefold() != job.casefold():
        raise RuntimeError(f"请求料号与已选工单 {job} 不一致，已停止操作。")


def check_request_job(job, action, args, kwargs):
    """工作台和 Runner 共用。恢复记录可包含其他工单，不是本次操作目标。"""
    validate_name(job)
    kwargs = kwargs or {}
    if "job" in kwargs:
        _require_job(job, kwargs["job"])
    if action in _CLEANUP or action == "load_tools":
        _require_job(job, _argument(args, kwargs, 0, "job"))
        validate_name(_argument(args, kwargs, 1, "step"))
    elif action == "load_context":
        expected = kwargs.get("expected_editor")
        if expected is not None:
            if not isinstance(expected, tuple) or len(expected) != 2:
                raise RuntimeError("独立核对的编辑页信息无效。")
            _require_job(job, expected[0])
            validate_name(expected[1])
    elif action != "run_if_ready":
        item = _argument(args, kwargs, 0, "request")
        target = getattr(item, "job", None)
        place_job = getattr(getattr(item, "place", None), "job", "")
        if place_job:
            _require_job(job, place_job)
        _require_job(job, target or place_job)


@dataclass
class RunnerJob:
    job: str
    grouped: bool
    step: str
    cleanup: bool
    lost: bool = False

    def require_job(self, job):
        _require_job(self.job, job)

    def read_page(self, text):
        try:
            job, step = GatewayClient._parse_editor(text)
            self.require_job(job)
            validate_name(step)
            if self.step and self.step.casefold() != step.casefold():
                raise RuntimeError(f"当前编辑页与目标 {self.job}/{self.step} 不符，已停止操作。")
            return job, step
        except RuntimeError:
            self.lost = True
            raise

    def verify(self, client, step):
        job, current = client.get_active_context(live=True)
        try:
            self.require_job(job)
            if not current or (step and current.casefold() != step.casefold()):
                raise RuntimeError(f"未确认目标编辑页 {self.job}/{step}，请核对后刷新。")
        except RuntimeError:
            self.lost = True
            raise

    def bind_automatic(self, client, group):
        # 只切入已存在的组。不能用 open_entity 创建或复活目标页来证明自动定位正确。
        status, _ = client.aux("set_group", group=group)
        if status != "0":
            if not isinstance(status, str) or not status.isascii() or not status.isdigit():
                raise GenesisCommunicationError("自动核对编辑组时未取得有效状态。")
            raise AutoPageUncertain("未能切入已识别的编辑组，请重新核对工单和 Step。")
        try:
            self.verify(client, self.step)
        except GenesisCommunicationError:
            raise
        except RuntimeError as exc:
            if not self.lost or client.communication_failed:
                raise
            raise AutoPageUncertain("自动识别的编辑页未通过核对，请重新选择工单和 Step。") from exc

    def before_command(self, client, kind, command, params):
        from .genesis_editor import _is_readonly_command

        if self.lost:
            raise RuntimeError("已失去目标编辑页，禁止继续操作或在其他工单上清理。")
        for key in ("job", "source_job", "dest_job"):
            if key in params:
                self.require_job(params[key])
        if not self.grouped or _is_readonly_command(kind, command=command):
            return
        # open_step 对这两条命令成对核验。切组途中不能用旧组回显验证新页。
        if (kind, command) in (("COM", "open_entity"), ("AUX", "set_group")):
            return
        try:
            self.verify(client, self.step)
        except Exception:
            self.lost = True
            raise


def bind_runner_job(client, scope, action, args, kwargs):
    if not isinstance(scope, tuple) or len(scope) not in (4, 5):
        raise RuntimeError("工单绑定信息无效。")
    session, jobs, job, step = scope[:4]
    if (not isinstance(jobs, tuple) or job not in jobs or not isinstance(step, str)
            or (len(jobs) > 1) != bool(step)):
        raise RuntimeError("工单绑定与已打开的料号清单不一致。")
    if len(scope) == 5:
        group = scope[4]
        if not step or not isinstance(group, str) or not group.isascii() or not group.isdigit():
            raise RuntimeError("自动识别的编辑组号无效。")
    check_request_job(job, action, args, kwargs)
    if step:
        validate_name(step)
    if runner_jobs(client, session) != jobs:
        raise RuntimeError("打开的工单清单已变化，请重新选择工单。")
    cleanup = _argument(args, kwargs, 1, "step") if action in _CLEANUP else ""
    binding = RunnerJob(job, bool(step), cleanup or step, bool(cleanup))
    if step and not cleanup:
        steps = client.list_steps(job, fresh=True)
        if sum(name.casefold() == step.casefold() for name in steps) != 1:
            raise RuntimeError(f"无法唯一确认目标编辑页 {job}/{step}，请重新选择。")
        if len(scope) == 5:
            client._runner_job = binding
            binding.bind_automatic(client, group)
            return
        client.open_step(job, step, require_group=True)
    client._runner_job = binding
    binding.verify(client, cleanup or step)
