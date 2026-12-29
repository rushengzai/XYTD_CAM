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
    for key in ("job", "source_job", "dest_job"):
        if key in kwargs:
            _require_job(job, kwargs[key])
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
        for key in ("source_job", "dest_job"):
            if hasattr(item, key):
                _require_job(job, getattr(item, key))
        target = getattr(item, "job", None)
        place_job = getattr(getattr(item, "place", None), "job", "")
        if place_job:
            _require_job(job, place_job)
        _require_job(job, target or place_job)


@dataclass
class RunnerJob:
    """生命周期仅限一次 Runner 事务。试切失败可回退，业务中失去目标则禁止继续。"""

    job: str
    step: str
    mode: str
    grouped: bool = False
    lost: bool = False
    group: str | None = None

    def require_job(self, job):
        _require_job(self.job, job)

    def context(self):
        if self.lost:
            raise RuntimeError("已失去目标编辑页，禁止继续操作或在其他工单上清理。")
        return self.job, self.step

    def read_page(self, text):
        try:
            job, step = GatewayClient._parse_editor(text)
            self.require_job(job)
            if validate_name(step).casefold() != self.step.casefold():
                raise RuntimeError(f"当前编辑页与目标 {self.job}/{self.step} 不符，已停止操作。")
            return self.context()
        except RuntimeError:
            self.lost = True
            raise

    def verify(self, client, step):
        try:
            job, current = client.get_active_context(live=True)
            self.require_job(job)
            if not current or current.casefold() != step.casefold():
                raise RuntimeError(f"未确认目标编辑页 {self.job}/{step}，请核对后刷新。")
        except (RuntimeError, OSError, ValueError, EOFError):
            self.lost = True
            raise

    def try_group(self, client, group):
        # 已关闭的组可能令 AUX 返回非零。临时关闭 VON，保留后续重新打开目标的管道。
        notes = []
        with client.command_scope(notes):
            status, _ = client.aux("set_group", group=group)
            if not isinstance(status, str) or not status.isascii() or not status.isdigit():
                raise GenesisCommunicationError("核对编辑组时未取得有效状态。")
            self.group = None
            self.grouped = status == "0"
            if self.grouped:
                try:
                    self.verify(client, self.step)
                    self.group = group
                except GenesisCommunicationError:
                    raise
                except RuntimeError:
                    if client.communication_failed:
                        raise
                    self.grouped = self.lost = False
        if notes:
            raise GenesisCommunicationError("；".join(notes))
        return self.grouped

    def before_command(self, client, kind, command, params):
        self.context()
        for key in ("job", "source_job", "dest_job"):
            if key in params:
                self.require_job(params[key])
        if self.mode == "readonly_entity":
            if (kind, command) == ("AUX", "set_group") and not self.grouped:
                return
            if kind != "COM" or command not in ("info", "display_get_conf"):
                raise RuntimeError("只读实体查询禁止执行编辑器命令。")
        elif self.mode == "strict_existing" and (command == "open_entity" or
                                                  (self.grouped and command == "set_group")):
            raise RuntimeError("当前操作只能使用已有编辑页，请刷新。")


def bind_runner_job(client, scope, action, args, kwargs, *, tool_id=""):
    """工作台已核对实例，Runner 在自己的管道内复核会话、目标实体和可用组。"""
    if not isinstance(scope, tuple) or len(scope) != 5:
        raise RuntimeError("工单绑定信息无效。")
    session, job, step, group, mode = scope
    if mode not in ("readonly_entity", "editor", "strict_existing"):
        raise RuntimeError("工单绑定模式无效。")
    if group is not None and (not isinstance(group, str) or not group.isascii() or not group.isdigit()):
        raise RuntimeError("编辑组号无效。")
    check_request_job(job, action, args, kwargs)
    validate_name(step)
    if action in _CLEANUP or tool_id in ("select_pad", "delete_plus_layers"):
        if mode != "strict_existing":
            raise RuntimeError("当前操作必须核对已有编辑页，请刷新。")
        if action in _CLEANUP and _argument(args, kwargs, 1, "step").casefold() != step.casefold():
            raise RuntimeError("清理请求与目标编辑页不一致。")
    if mode == "strict_existing" and group is None:
        raise RuntimeError("未识别当前编辑组，请切回目标页并刷新。")
    jobs = runner_jobs(client, session)
    if job not in jobs:
        raise RuntimeError(f"工单 {job} 已关闭，请刷新后重新选择。")
    steps = client.list_steps(job, fresh=True)
    matches = [name for name in steps if name.casefold() == step.casefold()]
    if len(matches) != 1:
        raise RuntimeError(f"无法唯一确认目标编辑页 {job}/{step}，请重新选择。")
    binding = RunnerJob(job, matches[0], mode)
    client._runner_job = binding
    if group is not None and binding.try_group(client, group):
        return
    if mode == "strict_existing":
        binding.lost = True
        raise RuntimeError(f"未确认已有编辑页 {job}/{step}，请切回目标页并刷新。")
    if mode == "editor":
        client.open_step(job, binding.step, require_group=True)
