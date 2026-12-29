"""每个工具窗口只保存已确认的目标。刷新在副本上解析，成功后才提交。"""

from __future__ import annotations

from dataclasses import dataclass, replace

from xytd_cam.ui.contracts import GEOMETRY_TOOLS, OPERATION_TOOLS

from .genesis_context import EditorGroup, NoOpenTargets, resolve_context
from .genesis_instance import GenesisInstance
from .runner_job import check_request_job

_CURRENT = {"select_pad", "delete_plus_layers"}
_READONLY_LOAD_TOOLS = {
    "output_tgz", "output_dxf", "output_gerber", "output_drl",
    "prepare_origin", "zero_point", "tidy_outline", "build_profile", "construct_pads", "copy_edit",
    "endhole", "slot_add_one", "delete_dup_hole",
    "line_check", "analyze_width_spacing",
    "align_frame", "add_mark_smt", "gold_area", "fengbian_vent_pnl", "fengbian_complex",
    "fengbian_set", "fengbian_pnl", "fengbian_mesh_pnl",
    "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
    "fill_gap", "teardrop", "chamfer", "smooth_copper",
}
_CLEANUP = {"close_results", "clear_ruler"}
_ROLE = (set(GEOMETRY_TOOLS) | set(OPERATION_TOOLS) | {
    "output_drl", "line_check", "analyze_width_spacing", "gold_area", "fengbian_set",
}) - _CURRENT
# 这些工具在窗口本地切换下拉框，无需单独加载矩阵。
_LOCAL_STEP = {"output_drl", "output_dxf", "output_gerber", "endhole"}


class JobChoiceRequired(Exception):
    """尚未派发，可以安全地交回工单选择窗口。"""


def _mode(tool, action):
    if tool in _CURRENT or action in _CLEANUP:
        return "strict_existing"
    if action in ("preview_layout", "empty_drill_layers", "load_tools") or (
            action == "load_context" and tool in _READONLY_LOAD_TOOLS):
        return "readonly_entity"
    return "editor"


def _canonical(names, name):
    return next((n for n in names if n.casefold() == name.casefold()), "")


@dataclass
class JobScope:
    instance: GenesisInstance
    jobs: tuple[str, ...]
    choices: tuple[tuple[str, tuple[str, ...]], ...] = ()
    job: str = ""
    step: str = ""
    group: str | None = None
    source: str = ""
    loaded: bool = False
    groups: tuple[EditorGroup, ...] = ()
    locked: bool = False

    @classmethod
    def discover_locked(cls, gateway, directory, job, step):
        live = _locked_context(gateway, directory, job, step)
        scope = cls.from_context(live)
        scope.job = _canonical(live.jobs, job)
        scope.select(step)
        scope.locked = True
        return scope

    @classmethod
    def discover(cls, gateway, directory):
        return cls.from_context(resolve_context(gateway, directory))

    @classmethod
    def from_context(cls, context):
        return cls(context.instance, context.jobs, context.choices, context.job, context.step,
                   context.group, context.source, groups=context.groups)

    def ask(self):
        if self.loaded:
            raise RuntimeError("无法唯一识别活动页，请在目标编辑页操作后点击「刷新」。")
        self.job = self.step = self.source = ""
        self.group = None
        raise JobChoiceRequired(self.choices)

    def choose(self, job, step):
        if self.job or step not in dict(self.choices).get(job, ()):
            raise RuntimeError("请选择清单中的工单和 Step。")
        self.job = job
        self.select(step)

    def select(self, step, *, manual=True):
        if self.locked and step.casefold() != self.step.casefold():
            raise RuntimeError(f"工作台已锁定「{self.job}/{self.step}」，请解除锁定或重新选择。")
        name = _canonical(dict(self.choices).get(self.job, ()), step)
        if not name:
            raise RuntimeError(f"工单 {self.job} 中不存在 Step「{step}」，请刷新。")
        self.step = name
        self.group = next((g.group for g in self.groups if (g.job, g.step) == (self.job, name)), None)
        if manual:
            self.source = "manual"

    def prepare(self, gateway, directory, tool, action, args, kwargs, *, confirming=False):
        loading = action in ("load_context", "run_if_ready")
        if not self.loaded and not loading:
            raise RuntimeError("请先点击「刷新」加载本窗口的工单。")
        selected = (args[0] if args else kwargs.get("step")) if loading else None
        follow = not self.locked and loading and not selected and (self.loaded or self.source != "manual")
        current = tool in _CURRENT
        live = (_locked_context(gateway, directory, self.job, self.step) if self.locked else
                resolve_context(gateway, directory, allow_display=bool(follow or confirming)))
        if live.instance != self.instance and not (follow and self.loaded):
            raise RuntimeError("Genesis 实例已变化，请刷新后重新确认。")
        if follow:
            candidate = self.from_context(live)
            if not candidate.job:
                if not self.loaded:
                    self.jobs, self.choices, self.groups = live.jobs, live.choices, live.groups
                self.ask()
        else:
            job = _canonical(live.jobs, self.job)
            if not job:
                raise RuntimeError(f"本窗口的工单「{self.job}」已关闭，请刷新。")
            candidate = replace(self, jobs=live.jobs, choices=live.choices, groups=live.groups, job=job)
            candidate.select(selected or self.step, manual=bool(selected))
        check_request_job(candidate.job, action, args, kwargs)
        if self.locked and loading and tool == "fengbian_set":
            # run_if_ready 会在返回回执前执行，必须预先阻止自动改选其他 SET。
            from .step_naming import ROLE_SET, STEP_ROLES, is_step_role, load_step_naming_config

            config = load_step_naming_config()
            if [r for r in STEP_ROLES if is_step_role(candidate.step, r, config)] != [ROLE_SET]:
                raise RuntimeError("锁定目标不是唯一的连片角色，请在工作台重新选择 SET。")
        if self.locked and action == "load_context" and not args and tool in _ROLE - {"output_drl", "fengbian_set"}:
            kwargs["step"] = candidate.step
        if not loading:
            item = args[0] if args else kwargs.get("request")
            if action in _CLEANUP or action == "load_tools":
                target = args[1] if len(args) > 1 else kwargs.get("step")
            else:
                target = getattr(item, "step", "") or getattr(getattr(item, "place", None), "step", "")
            if target and target.casefold() != candidate.step.casefold():
                if tool not in _LOCAL_STEP and action not in _CLEANUP:
                    raise RuntimeError("请求与本窗口加载的 Step 不一致，请刷新。")
                candidate.select(target)
        mode = _mode(tool, action)
        if current and (live.job, live.step) != (candidate.job, candidate.step):
            label = live.step if live.job == candidate.job else f"{live.job}/{live.step}"
            raise RuntimeError(f"当前 Genesis 活动页已切换为「{label or '无活动页'}」，"
                               f"与本窗口加载的「{candidate.step}」不一致，请切回或点击「刷新」同步后再操作。")
        if mode == "strict_existing" and not candidate.group:
            raise RuntimeError("未确认已打开的目标编辑组，请在目标页操作后刷新。")
        gateway.bind_job_instance(live.instance, fresh=True)
        route = live.instance.session, candidate.job, candidate.step, candidate.group, mode
        return candidate, route, live

    def accept(self, tool, action, result, selected):
        if action in ("load_context", "run_if_ready"):
            context = result[0] if action == "run_if_ready" else result
            job, step = getattr(context, "job", ""), getattr(context, "step", "")
            if job.casefold() != self.job.casefold():
                raise RuntimeError(getattr(context, "error_message", "") or "加载结果与目标料号不符，请刷新。")
            if step.casefold() != self.step.casefold():
                if self.locked:
                    raise RuntimeError(getattr(context, "error_message", "") or
                                       f"加载结果与工作台锁定的「{self.job}/{self.step}」不符，请重新选择。")
                if selected or tool not in _ROLE:
                    raise RuntimeError(getattr(context, "error_message", "") or "加载结果与目标 Step 不符，请刷新。")
                if not step and getattr(context, "error_message", ""):
                    return False  # 保留业务提示，允许用户从清单选择 Step。
                steps = getattr(context, "steps", dict(self.choices)[self.job])
                if sum(name.casefold() == step.casefold() for name in steps) != 1:
                    raise RuntimeError("加载结果中的 Step 无法唯一确认，请刷新。")
                self.select(step, manual=False)
            self.loaded = True
        return action not in _CLEANUP


def _locked_context(gateway, directory, job, step):
    message = f"已锁定的目标「{job}/{step}」已关闭或不存在，请解除工作台锁定或重新选择"
    try:
        live = resolve_context(gateway, directory, allow_display=False)
    except NoOpenTargets as exc:
        raise RuntimeError(message) from exc
    canonical = _canonical(live.jobs, job)
    if not canonical or not _canonical(dict(live.choices).get(canonical, ()), step):
        raise RuntimeError(message)
    return live
