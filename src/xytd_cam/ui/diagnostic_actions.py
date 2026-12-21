"""把一次界面操作与其后台请求绑定，不从其他窗口猜测当前工单。"""

from __future__ import annotations

import logging
import sys
from contextlib import suppress
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFileDialog

from xytd_cam.core.diagnostic_trace import failed_result
from xytd_cam.core.diagnostics import export_report, record
from .tokens import APP_VERSION, module_version


def new_task(window=None, tool=None):
    task = {"tool": "工作台", "version": APP_VERSION, "context": {}}
    if window is None:
        return task
    with suppress(Exception):
        if tool is not None:
            task.update(tool=tool.name, module_version=module_version(tool.tool_id))
        else:
            task.update(tool=getattr(window, "_tool_name", "工作台"),
                        module_version=getattr(window, "_tool_version", APP_VERSION))
        task["scale"] = f"{window.devicePixelRatioF() * 100:.0f}%"
        if hasattr(window, "_last_connected") and getattr(window, "_raw_status_text", "") != "检测连接中…":
            task["connection"] = "在线" if window._last_connected else "离线"
        ctx = getattr(window, "_context", None)
        if ctx is not None:
            task["context"] = {k: str(getattr(ctx, k, ""))[:128] for k in ("job", "step", "work_layer")}
            task["context"]["step"] = window.current_step()
    return task


def dialog_report(parent, title, message):
    task = getattr(parent, "_diagnostic_task", None) or new_task(parent)
    report = record(task, title, message, task.get("exc") or sys.exc_info()[1])
    if not report:
        with suppress(Exception):
            logging.getLogger(__name__).error("[%s] %s：%s", parent.windowTitle(), title, message)
    return report


def finish_task(task, result, exc):
    # 横幅、状态栏和已经关窗的任务没有统一弹窗，仍保留失败记录。
    with suppress(Exception):
        if "report" not in task:
            detail = (str(exc) or type(exc).__name__) if exc else failed_result(result)
            if detail:
                record(task, "后台任务失败", detail, exc)
    task.pop("exc", None)


def save_package(parent, report):
    stamp = report["time"].replace("-", "").replace(":", "").replace("T", "_")
    name = f"XYTD_故障诊断_{stamp}_{report['id'][-12:] or '未保存'}.zip"
    path, _ = QFileDialog.getSaveFileName(parent, "导出诊断包 · 分享前请核对内容", name,
                                          "ZIP 压缩包 (*.zip)", options=QFileDialog.DontConfirmOverwrite)
    if not path:
        return None
    if not path.lower().endswith(".zip"):
        path += ".zip"
    export_report(report, Path(path))
    return Path(path)


def export_feedback(parent, report):
    try:
        path = save_package(parent, report)
    except FileExistsError:
        return "文件已存在，请换一个文件名。", None
    except Exception:
        return "导出失败，请换到可写目录重试。", None
    return ("已导出诊断包，请核对内容后再分享。" if path else ""), path


def setup_notice(label, report):
    label.setProperty("role", "secondary")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if report:
        label.setText(f"已记录  {report['id']}" if report["saved"] else "记录未保存，请直接导出诊断包。")
    label.setVisible(bool(report))
