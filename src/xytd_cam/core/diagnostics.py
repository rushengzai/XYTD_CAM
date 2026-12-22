"""工作台本地故障库。与正常应用日志和用户导出的诊断包分开维护。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import time
import uuid
from contextlib import closing, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .diagnostic_trace import recent_actions, runner_details, stack_lines
from .logging_utils import active_log_directory

_MAX_BYTES = 100 * 1024 * 1024
_MAX_AGE = 30 * 86400
_LOG = logging.getLogger(__name__)
_REMINDERS = ("未选择图层", "刀具表未就绪", "网络检测配置无效", "未选择工作层")
_UNCERTAIN = ("未确认", "可能已", "无法确认", "不要重复执行", "回执不明")


def _directory():
    directory = active_log_directory()
    if directory is None:
        raise RuntimeError("应用日志未初始化")
    return directory


@contextmanager
def _database():
    import sqlite3

    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(directory / "xytd_faults.sqlite3"), timeout=0.25)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        db.execute(f"PRAGMA max_page_count={max(1, _MAX_BYTES // page_size)}")
        db.execute("PRAGMA secure_delete=ON")
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS faults (
                id TEXT PRIMARY KEY, occurred REAL, tool TEXT, category TEXT, title TEXT,
                fingerprint TEXT, repeats INTEGER, body TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS faults_time ON faults(occurred)")
            db.execute("DELETE FROM faults WHERE occurred < ?", (time.time() - _MAX_AGE,))
            yield db
        with suppress(sqlite3.Error):
            db.execute("PRAGMA incremental_vacuum(128)")


def prune_history():
    with suppress(Exception):
        if (_directory() / "xytd_faults.sqlite3").is_file():
            with _database():
                pass


def history():
    with _database() as db:
        return [dict(row) for row in db.execute(
            "SELECT id, occurred, tool, category, title, repeats FROM faults ORDER BY occurred DESC"
        )]


def load_report(fault_id):
    with _database() as db:
        row = db.execute("SELECT body FROM faults WHERE id=?", (fault_id,)).fetchone()
    if not row:
        raise LookupError("记录已过期或不存在，请刷新。")
    return json.loads(row[0])


def _save(report):
    now = time.time()
    stamp = datetime.fromtimestamp(now)
    signature = [report[k] for k in ("tool", "title", "message", "context", "version", "category", "code")]
    signature.append([line for line in report["stack"] if not line.startswith("Runner ")])
    signature.append([(c["tool"], c["action"], c.get("parameters"), c.get("outcome")) for c in report["calls"]])
    if report.get("drl_feature"):
        signature.append(report["drl_feature"])
    fingerprint = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    with _database() as db:
        row = db.execute("SELECT id,repeats FROM faults WHERE fingerprint=? AND occurred BETWEEN ? AND ? "
                         "ORDER BY occurred DESC LIMIT 1", (fingerprint, now - 60, now)).fetchone()
        prefix = stamp.strftime("XY-%Y%m%d-")
        repeated = row and row["id"].startswith(prefix)
        fault_id = row["id"] if repeated else prefix + uuid.uuid4().hex[:12].upper()
        report.update(id=fault_id, time=stamp.isoformat(timespec="seconds"),
                      repeats=row["repeats"] + 1 if repeated else 1)
        body = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        # 为新记录、索引与页分裂预留空间。仅回收这个库内最旧的故障。
        page = db.execute("PRAGMA page_size").fetchone()[0]
        required = len(body.encode("utf-8")) + 8 * page
        while True:
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            if (pages - free) * page + required <= _MAX_BYTES:
                break
            if not db.execute("DELETE FROM faults WHERE id=(SELECT id FROM faults ORDER BY occurred LIMIT 1)").rowcount:
                raise OSError("诊断记录超过容量限制")
        if repeated:
            db.execute("DELETE FROM faults WHERE id=?", (fault_id,))
        db.execute("INSERT INTO faults VALUES(?,?,?,?,?,?,?,?)",
                   (fault_id, now, report["tool"], report["category"], report["title"],
                    fingerprint, report["repeats"], body))


def _environment(task):
    version = sys.getwindowsversion() if hasattr(sys, "getwindowsversion") else None
    calls = task.get("calls", [])
    gateway = calls[-1].get("gateway") if calls else None
    connection = task.get("connection", "未知")
    if gateway == 0:
        connection = "Gateway 调用成功"
    elif getattr(task.get("exc"), "code", None) == "no_session":
        connection = "无活动会话"
    return {
        "系统": f"Windows {version.major}.{version.minor}.{version.build}" if version else sys.platform,
        "系统位数": 64 if sys.maxsize > 2**32 or os.getenv("PROCESSOR_ARCHITEW6432") else 32,
        "进程位数": 64 if sys.maxsize > 2**32 else 32,
        "显示缩放": task.get("scale", "未知"),
        "运行方式": "安装版" if getattr(sys, "frozen", False) else "源码",
        "Genesis 最近检测": connection,
        "Gateway 状态": gateway if gateway is not None else "未知",
        "工作台版本": task.get("version", "未知"),
        "工具版本": task.get("module_version", "未知"),
    }


def record(task, title, message, exc=None, *, critical=False, tb=None):
    """每个任务只建一次记录。即使存盘失败，弹窗仍可直接导出内存副本。"""
    if "report" in task:
        return task["report"]
    task["report"] = None
    try:
        if (title in _REMINDERS or str(message).startswith(("请先指定工作层", "请至少勾选", "请先选择图层"))) and exc is None:
            return None
        if active_log_directory() is None and not critical:
            return None
        original = message = str(message)
        uncertain = any(word in title + message for word in _UNCERTAIN)
        if len(message) > 8192:
            message = message[:6144] + "\n…中间内容已省略…\n" + message[-2048:]
        calls = []
        stack = stack_lines(exc, tb) if exc else []
        events = []
        commands = []
        feature = []
        for call in task.get("calls", [])[-8:]:
            data = runner_details(call)
            key = call.get("request", "未发送")
            calls.append({k: v for k, v in call.items() if k != "runner_logs"})
            events.append(f"Dock {key} {call['tool']}.{call['action']} {call.get('ms', '?')}ms "
                          f"Gateway={call.get('gateway', '未知')}")
            events.extend(f"Runner {key} {s}" for s in data.get("events", []))
            if data.get("drl_feature"):
                feature = data["drl_feature"]
                events.append(f"Runner {key} 钻带异常图元见日志末尾")
            commands.extend(f"{key} {s}" for s in data.get("commands", []))
            if data.get("stack"):
                stack.extend([f"Runner {key}", *data["stack"]])
        code = getattr(exc, "code", "") if exc else ""
        category = "严重故障" if critical or uncertain else "执行错误"
        events.append(f"Dock {category} {title} {code}")
        report = dict(tool=task["tool"], version=task.get("version"), title=title, category=category,
                      message=message, context=task.get("context", {}), environment=_environment(task),
                      stack=stack, calls=calls, events=events, commands=commands, recent=recent_actions(),
                      exception=type(exc).__name__ if exc else "", code=code,
                      result="结果未确认，请先核对 Genesis 现场和输出文件，勿重复执行" if uncertain
                      else "执行失败，写入和清理状态见错误详情，未说明的部分未知")
        if feature:
            report["drl_feature"] = feature
        try:
            _save(report)
            report["saved"] = True
        except Exception:
            report.update(saved=False, id="", repeats=1, time=datetime.now().isoformat(timespec="seconds"))
        task["report"] = report
        _LOG.error("[%s] %s %s：%s", report["id"] or "诊断未保存", task["tool"], title, original,
                   exc_info=(type(exc), exc, tb or exc.__traceback__) if exc else None)
        return report
    except Exception:
        return task["report"]


def summary(report):
    ctx = report["context"]
    call = report["calls"][-1] if report["calls"] else {}
    params = call.get("parameters", {})
    layer = params.get("layer") or params.get("drill_layer") or params.get("work_layer") or ctx.get("work_layer")
    return "\n".join((
        f"故障编号    {report['id'] or '未保存'}    出现 {report['repeats']} 次",
        f"{report['tool']}  ·  {report['title']}    {report['time'].replace('T', ' ')}",
        report["message"], "",
        f"工作台版本    {report['version']}",
        f"操作阶段    {call.get('action', report['title'])}    {report['category']}",
        f"当前 Step    {params.get('step') or ctx.get('step') or '未知'}    工作层    {layer or '未知'}",
        f"异常类型    {report['exception'] or report['title']}    {report['code']}",
        f"执行状态    {report['result']}",
    ))


def _redacted(report):
    secrets = [os.environ.get("USERNAME"), report["context"].get("job")]
    secrets.extend(c.get("parameters", {}).get("job") for c in report["calls"])
    names = sorted({s for s in secrets if isinstance(s, str) and s}, key=len, reverse=True)

    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k not in ("job", "gateway_path")}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if not isinstance(value, str):
            return value
        value = re.sub(r"(?i)(?:[a-z]:[\\/]|\\\\|//|/Users/|/home/)[^\r\n，；。]*", "[路径]", value)
        for name in names:
            pattern = re.escape(name) if len(name) >= 3 else rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])"
            value = re.sub(pattern, "[隐藏]", value, flags=re.I)
        value = re.sub(r"(?i)(?:job|料号|工单|用户名|password|token|密码|api[_-]?key)['\"]?\s*[:=：]?\s*"
                       r"['\"]?[a-z0-9._@+-]+", "[隐藏]", value)
        return value

    return clean(report)


def export_report(report, path):
    """固定六个文本条目，不遍历目录，不包含日志原文、客户文件或进程环境。"""
    safe = _redacted(report)
    operations = {k: safe[k] for k in ("context", "calls", "recent")}
    content = {
        "故障摘要.txt": summary(safe),
        "运行环境.json": json.dumps(safe["environment"], ensure_ascii=False, indent=2),
        "操作记录.json": json.dumps(operations, ensure_ascii=False, indent=2),
        "异常堆栈.txt": "\n".join(safe["stack"]) or "未捕获异常堆栈",
        "Genesis通信.log": "\n".join(safe["commands"]) or "未获取到本次请求的命令记录",
        "应用日志.log": "\n".join([*safe["events"], *safe.get("drl_feature", [])]),
    }
    path = Path(path)
    with path.open("xb") as stream:
        try:
            with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
                for name, text in content.items():
                    archive.writestr(name, text.encode("utf-8"))
            stream.flush()
        except Exception:
            stream.close()
            with suppress(OSError):
                path.unlink()
            raise
