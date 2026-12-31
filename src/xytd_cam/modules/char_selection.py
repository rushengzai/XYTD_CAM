"""字符编辑的只读选区查询。仅在可核实的单页、单层上复用工作台进程。"""

from __future__ import annotations

import logging
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from xytd_cam.contracts import CharSelectionInfo
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_session import (
    EditorWindows, _gateway_read, gateway_jobs, local_instance, validate_name, window_view,
)
from xytd_cam.core.job_scope import JobScope

from .char_geometry import _FEATURE_LINE_RE
from .char_measure import selection_reading


logger = logging.getLogger(__name__)


def _same_page(gateway: GatewayClient, directory: Path, scope: JobScope, layer: str) -> bool:
    conf = _gateway_read(gateway, scope.instance.session, directory, "COM display_get_conf,file={file}")
    job, step = gateway._parse_editor(conf)
    # layers 是显示列表，不是工作层。仅接受唯一显示层与 Runner 最近确认的工作层一致。
    return (job, step) == (scope.job, scope.step) and f"layers={layer};" in conf.splitlines()


def _selected_count(raw: str, layer: str) -> int | None:
    """E105 Gateway 只回命令状态，按同一次选区文件计数，复杂记录交回 Runner 核对。"""
    rows = raw.splitlines()
    if not rows or rows[0] != f"### Layer - {layer} features data ###":
        return None
    for row in rows[1:]:
        match = _FEATURE_LINE_RE.match(row)
        if not match or match[1] not in ("L", "P", "A", "T"):
            return None
    return len(rows) - 1


def check_selection_page(
    gateway: GatewayClient, directory: Path, scope: JobScope, layer: str,
) -> EditorWindows | None:
    """可在拖动时先核对实例、唯一工单和页面。此处不读取选区。"""
    instance = scope.instance
    try:
        for name in (scope.job, scope.step, layer):
            validate_name(name)
        if gateway.current_instance != instance or gateway.unique_instance() != instance:
            return None
        view = window_view(instance)
        if not view or len(view.editors) != 1 or view.editor_icons or view.editors & view.iconic:
            return None
        if gateway_jobs(gateway, instance.session, directory) != (scope.job,):
            return None
        if not _same_page(gateway, directory, scope, layer):
            return None
        return view
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        logger.debug("选区页面未确认", exc_info=True)
        return None


def read_visible_selection(
    gateway: GatewayClient, directory: Path, scope: JobScope, layer: str, last_token: str,
    prepared: EditorWindows | None = None,
) -> tuple[CharSelectionInfo, int] | None:
    """不切组、不切层。任何不确定情况都让原来的工单绑定和测量流程处理。"""
    instance = scope.instance
    try:
        view = prepared or check_selection_page(gateway, directory, scope, layer)
        if view is None or gateway.current_instance != instance:
            return None
        # 复用独占目录和完整 ASCII 文件校验。即使数量相同，也要读取这一次的全部笔画。
        raw = _gateway_read(
            gateway, instance.session, directory,
            "COM info,out_file={file},write_mode=replace,units=mm,"
            f"args= -t layer -e {scope.job}/{scope.step}/{layer} -d FEATURES -o select",
        )
        count = _selected_count(raw, layer)
        if count is None:
            return None
        if prepared is not None:
            # FEATURES 已完成。末次页面查询和本机窗口复核、笔画计算可重叠，Gateway 命令仍然串行。
            with ThreadPoolExecutor(max_workers=1) as pool:
                same_page = pool.submit(_same_page, gateway, directory, scope, layer)
                info = selection_reading(layer, count, raw, last_token)
                if window_view(instance) != view or not same_page.result():
                    return None
        else:
            if not _same_page(gateway, directory, scope, layer) or window_view(instance) != view:
                return None
            info = selection_reading(layer, count, raw, last_token)
        if local_instance(gateway.exe, instance.session) != instance:
            return None
        if info.status != "unsupported":
            return info, next(iter(view.editors))
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        logger.debug("选区直读未确认，转由 Runner 核对", exc_info=True)
    return None
