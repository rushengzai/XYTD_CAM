"""工作台工具启动判断。仅读取进度快照和上下文，不调用服务或创建窗体。"""

from xytd_cam.contracts import FengbianRequest, OriginRequest, OriginResult


FENGBIAN_TOOLS = ("fengbian_pnl", "fengbian_mesh_pnl", "fengbian_set")
RESUME_TOOLS = ("prepare_origin", "makedwg", "makedwg_smt")
LINE_TOOLS = ("line_check", "analyze_width_spacing")


def launch_progress(tool_id, progress):
    """在线程启动前复制当前工具的进度。空线检记忆仍须等待清理。"""
    if tool_id in RESUME_TOOLS:
        return tuple(progress), None
    if tool_id in LINE_TOOLS:
        return (), dict(progress)
    return (), None


def direct_launch_action(tool_id: str, context) -> FengbianRequest | OriginRequest | OriginResult | None:
    """普通 load_context 后返回待执行请求、即时结果或 None（打开窗体）。

    支持 run_if_ready 的封边服务已经自行判断，不能在这里二次发起执行。
    """
    if tool_id in FENGBIAN_TOOLS:
        if not getattr(context, "missing_layers", ()) and getattr(context, "active_pairs", ()):
            return FengbianRequest(context.job, context.step, context.mode)
    elif tool_id == "select_pad":
        if context.ready and context.work_layer:
            return OriginRequest(context.job, context.step, tool_id, layers=(context.work_layer,))
        return OriginResult(False, context.error_message or "请先指定工作层。")
    elif tool_id == "delete_plus_layers" and context.ready:
        from xytd_cam.modules.origin_common import plus_layers
        if not plus_layers(context.layers):
            return OriginResult(True, "当前料号没有以三个加号结尾的图层。")
    return None
