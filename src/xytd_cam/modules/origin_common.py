"""原稿工具共用的工单校验、矩阵筛选及临时层命名。"""

import hashlib
import os
import re
from typing import Sequence, Tuple

from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, load_step_naming_config, primary_step_name, resolve_step_by_role,
)
from xytd_cam.ui.contracts import LayerMeta, OriginContext, OriginRequest


def plus_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(layer.name for layer in layers if re.search(r"[^+]\+{3}\Z", layer.name))


def copper_layers(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    return tuple(layer for layer in layers
                 if layer.context.strip().lower() == "board"
                 and layer.layer_type.strip().lower() in ("signal", "mixed")
                 and layer.name.strip() and not layer.name.lower().startswith("xytd_")
                 and not layer.name.endswith("+++"))


def temporary_name(client, job: str, kind: str) -> str:
    return temporary_names(client, job, (kind,))[0]


def temporary_names(client, job: str, kinds: Sequence[str]) -> Tuple[str, ...]:
    """一次分配只读一份实时矩阵。已分配名称在本批次内也视为占用。"""
    if any(not re.fullmatch("[a-z0-9]{1,6}", kind) for kind in kinds):
        raise ValueError("临时层用途无效。")
    names = {layer.name.casefold() for layer in client.list_layers(job)}
    allocated = []
    for kind in kinds:
        for _ in range(16):
            name = f"xytd_{kind}_{os.urandom(4).hex()}"
            if name not in names:
                names.add(name)
                allocated.append(name)
                break
        else:
            raise RuntimeError("无法分配独立的临时层名称。")
    return tuple(allocated)


def fingerprint(*values) -> str:
    return hashlib.sha256(repr(values).encode("utf-8")).hexdigest()


def live_editor(client):
    return client.get_active_context(live=True)


def require_active(client, job: str, step: str) -> None:
    current_job, current_step = live_editor(client)
    if (current_job.casefold(), current_step.casefold()) != (job.casefold(), step.casefold()):
        raise RuntimeError("活动料号或 Step 已切换，已停止操作，请检查并刷新。")


def load_origin_context(client, job=None, step=None, preferred=None, action="", *, resume_keys=()) -> OriginContext:
    steps = ()
    try:
        job, active = (client.resolve_context(job, step) if job or step else live_editor(client))
        steps = tuple(client.list_steps(job))
        names = {s.casefold(): s for s in steps}
        config = load_step_naming_config()
        if action in ("select_pad", "delete_plus_layers"):
            preferred = active
        source = (names.get(preferred.casefold(), "") if preferred
                  else resolve_step_by_role(steps, ROLE_ORIG, config) or "")
        if action == "prepare_origin" and not preferred and resume_keys:
            # 原稿默认按角色定位，可能与编辑器当前 Step 不同。不要因自动预览切回旧进度。
            key = job.strip().casefold(), active.strip().casefold()
            if key in resume_keys:
                source = names.get(key[1], "")
            elif (key[0], source.casefold()) in resume_keys:
                source = ""
        if action == "delete_plus_layers":
            layers = tuple(client.list_layers(job, check_optional_metadata=True))
        else:
            layers = tuple(client.list_layers(job))
        outline = next((l.name for l in layers if l.name.casefold() == "gko"), "")
        existing = resolve_step_by_role(steps, ROLE_EDIT, config)
        target = existing or primary_step_name(ROLE_EDIT, config)
        work = ""
        if action == "select_pad":
            status, answer = client.com("get_work_layer")
            if status == "0":
                work = next((l.name for l in layers if l.name.casefold() == answer.strip().casefold()), "")
            if not work:
                raise ValueError("请先在 Genesis 指定工作层。")
        error = "" if source else "请选择要处理的 Step。"
        return OriginContext(job, source, steps, layers, outline, target, bool(existing), work, error)
    except (ValueError, RuntimeError, OSError) as exc:
        return OriginContext(job or "", "", steps, error_message=str(exc))


def validate_origin(client, request: OriginRequest) -> OriginContext:
    context = load_origin_context(client, preferred=request.step, action=request.action)
    if not context.ready:
        raise ValueError(context.error_message or "未找到活动工单。")
    if context.job != request.job or context.step != request.step:
        raise ValueError("当前料号或 Step 已变化，请刷新后重新确认。")
    names = {l.name for l in context.layers}
    if (request.outline and request.outline not in names) or not names.issuperset(request.layers):
        raise ValueError("目标图层已变化，请刷新后重新确认。")
    return context
