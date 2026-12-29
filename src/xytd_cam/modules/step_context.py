"""检查工具的严格 Step 选择和读取失败回显。"""

from __future__ import annotations

from xytd_cam.core.step_naming import ROLE_PNL, resolve_step_by_role


def load_step_context(service, step, context_type, read, logger, operation, *,
                      live=False, catch_eof=False, preferred_pnl=""):
    """仅在 Step 核对成功后读取业务数据，失败时保留已确定的工单和 Step。"""
    job = step_hint = ""
    client = service._client
    errors = (OSError, RuntimeError, ValueError)
    if catch_eof:
        errors += (EOFError,)
    try:
        if live and service._job is None and service._step is None:
            job, active = client.get_active_context(live=True)
        else:
            job, active = client.resolve_context(
                service._job, service._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
        requested = (step or "").strip()
        target, steps = client.resolve_step_context(
            job, active, preferred=requested or preferred_pnl, strict=True,
        )
        extra = {}
        if preferred_pnl:
            pnl = resolve_step_by_role(steps, ROLE_PNL)
            extra["pnl_available"] = bool(pnl)
            if not requested:
                target = pnl or target
        if requested and target.casefold() != requested.casefold():
            return context_type(job, requested, steps, **extra,
                                error_message=f"工单 {job} 中不存在 Step {requested}。")
        step_hint = target
        return read(job, target, steps, **extra)
    except errors as exc:
        logger.exception(f"读取{operation}上下文失败")
        return context_type(job, step_hint, error_message=str(exc))
