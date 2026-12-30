"""工作台本地故障库。与正常应用日志和用户导出的诊断包分开维护。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from contextlib import closing, contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple, cast
from zipfile import ZIP_DEFLATED, ZipFile

from xytd_cam.contracts import get_rpc_policy

from .diagnostic_trace import recent_actions, runner_details, stack_lines
from .logging_utils import active_log_directory

_MAX_BYTES = 100 * 1024 * 1024
_MAX_AGE = 30 * 86400
_LOG = logging.getLogger(__name__)
_REMINDERS = ("未选择图层", "刀具表未就绪", "网络检测配置无效", "未选择工作层")
_UNCERTAIN = ("未确认", "可能已", "无法确认", "不要重复执行", "回执不明")
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_INITIALIZED: Dict[str, Tuple[int, int, int]] = {}


def _directory():
    directory = active_log_directory()
    if directory is None:
        raise RuntimeError("应用日志未初始化")
    return directory


def _db_file_signature(path: Path) -> Optional[Tuple[int, int, int]]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    if st.st_size <= 0:
        return None
    return (st.st_dev, st.st_ino, st.st_ctime_ns)


@contextmanager
def _database(*, autocommit: bool = False):
    import sqlite3

    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True)
    db_path = directory / "xytd_faults.sqlite3"
    key = os.path.normcase(os.path.abspath(str(db_path)))
    sig_before = _db_file_signature(db_path)
    with _SCHEMA_LOCK:
        initialized = sig_before is not None and _SCHEMA_INITIALIZED.get(key) == sig_before
    with closing(sqlite3.connect(str(db_path), timeout=0.25)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=250")
        if not initialized:
            with _SCHEMA_LOCK:
                sig_now = _db_file_signature(db_path)
                initialized = sig_now is not None and _SCHEMA_INITIALIZED.get(key) == sig_now
                if not initialized:
                    db.execute("PRAGMA auto_vacuum=INCREMENTAL")
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("PRAGMA synchronous=NORMAL")
                    page_size = db.execute("PRAGMA page_size").fetchone()[0]
                    db.execute(f"PRAGMA max_page_count={max(1, _MAX_BYTES // page_size)}")
                    with db:
                        db.execute("""CREATE TABLE IF NOT EXISTS faults (
                            id TEXT PRIMARY KEY, occurred REAL, tool TEXT, category TEXT, title TEXT,
                            fingerprint TEXT, repeats INTEGER, body TEXT)""")
                        db.execute("CREATE INDEX IF NOT EXISTS faults_time ON faults(occurred)")
                    sig_after = _db_file_signature(db_path)
                    if sig_after is not None:
                        if len(_SCHEMA_INITIALIZED) >= 64:
                            _SCHEMA_INITIALIZED.clear()
                        _SCHEMA_INITIALIZED[key] = sig_after
        if initialized:
            db.execute("PRAGMA synchronous=NORMAL")
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={max(1, _MAX_BYTES // page_size)}")
        if autocommit:
            yield db
        else:
            with db:
                yield db


def prune_history():
    import sqlite3

    with suppress(Exception):
        if (_directory() / "xytd_faults.sqlite3").is_file():
            with _database(autocommit=True) as db:
                with db:
                    deleted = db.execute(
                        "DELETE FROM faults WHERE occurred < ?",
                        (time.time() - _MAX_AGE,),
                    ).rowcount
                if deleted and deleted > 0:
                    with suppress(sqlite3.Error):
                        db.execute("PRAGMA incremental_vacuum(64)")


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
    import sqlite3

    now = time.time()
    stamp = datetime.fromtimestamp(now)
    signature = [report[k] for k in ("tool", "title", "message", "context", "version", "category", "code")]
    signature.append([line for line in report["stack"] if not line.startswith("Runner ")])
    signature.append([(c["tool"], c["action"], c.get("parameters"), c.get("outcome")) for c in report["calls"]])
    if report.get("drl_feature"):
        signature.append(report["drl_feature"])
    if report.get("drl_nc_table"):
        signature.append(report["drl_nc_table"])
    fingerprint = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    evicted = 0
    with _database(autocommit=True) as db:
        with db:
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
                evicted += 1
            if repeated:
                db.execute("DELETE FROM faults WHERE id=?", (fault_id,))
            db.execute("INSERT INTO faults VALUES(?,?,?,?,?,?,?,?)",
                       (fault_id, now, report["tool"], report["category"], report["title"],
                        fingerprint, report["repeats"], body))
        if evicted:
            with suppress(sqlite3.Error):
                db.execute("PRAGMA incremental_vacuum(64)")


def _environment(task, snapshot=None, genesis_log=None):
    version = sys.getwindowsversion() if hasattr(sys, "getwindowsversion") else None
    calls = task.get("calls", [])
    gateway = calls[-1].get("gateway") if calls else None
    connection = task.get("connection", "未知")
    if gateway == 0:
        connection = "Gateway 调用成功"
    elif getattr(task.get("exc"), "code", None) == "no_session":
        connection = "无活动会话"
    env = {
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
    if isinstance(genesis_log, dict) and genesis_log.get("version"):
        env["Genesis 版本"] = genesis_log["version"]
    genv = snapshot.get("genesis_env") if isinstance(snapshot, dict) else None
    if isinstance(genv, dict):
        label = f"已解析（{genv.get('root_label') or genv.get('root_source')}）" if genv.get("root_resolved") else "未定位"
        env["Genesis 根目录状态"] = label
        env["可读日志目录数"] = genv.get("readable_log_dirs", 0)
        if isinstance(genv.get("tools_in_path"), dict):
            env["关键工具可见性"] = genv["tools_in_path"]
    return env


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
        commands: list[str] = []
        feature = []
        nc_table = []
        genesis_log = None
        snapshot = {}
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
            if data.get("drl_nc_table"):
                nc_table = data["drl_nc_table"]
                events.append(f"Runner {key} 钻带 NC 刀表见日志末尾")
            commands.extend(f"{key} {s}" for s in data.get("commands", []))
            if data.get("stack"):
                stack.extend([f"Runner {key}", *data["stack"]])
            if isinstance(data.get("genesis_log"), dict):
                genesis_log = data["genesis_log"]
            if isinstance(data.get("snapshot"), dict):
                snapshot.update(data["snapshot"])
        code = getattr(exc, "code", "") if exc else ""
        category = "严重故障" if critical or uncertain else "执行错误"
        events.append(f"Dock {category} {title} {code}")
        report = dict(tool=task["tool"], version=task.get("version"), title=title, category=category,
                      message=message, context=task.get("context", {}),
                      environment=_environment(task, snapshot, genesis_log),
                      stack=stack, calls=calls, events=events, commands=commands, recent=recent_actions(),
                      exception=type(exc).__name__ if exc else "", code=code,
                      result="结果未确认，请先核对 Genesis 现场和输出文件，勿重复执行" if uncertain
                      else "执行失败，写入和清理状态见错误详情，未说明的部分未知")
        if feature:
            report["drl_feature"] = feature
        if nc_table:
            report["drl_nc_table"] = nc_table
        if genesis_log is not None:
            report["genesis_log"] = genesis_log
        if snapshot:
            report["snapshot"] = snapshot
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


def _format_genesis_log(glog):
    if not isinstance(glog, dict):
        return "未采集到本次请求的 Genesis 原生日志（旧记录或未触发执行器采集）"
    header = [f"# 模式: {glog.get('mode') or '未知'}"]
    if glog.get("version"):
        header.append(f"# Genesis 版本: {glog['version']}")
    if glog.get("note"):
        header.append(f"# 说明: {glog['note']}")
    lines = glog.get("lines") or []
    if not lines:
        return "\n".join(header)
    return "\n".join([*header, "", *lines])


def detail_summary(report):
    """故障诊断中心详情预览：在原有摘要下补充脱敏后的诊断关键摘录，兼容旧记录。"""
    base = summary(report)
    safe = _redacted(report)
    extras = []
    snapshot = safe.get("snapshot") if isinstance(safe.get("snapshot"), dict) else {}
    stage_snap = cast(dict, snapshot.get("stage_snapshot")) if isinstance(snapshot.get("stage_snapshot"), dict) else {}
    if stage_snap.get("stage"):
        extras.append(f"失败阶段    {stage_snap['stage']}")
    failed_coms = [cmd for cmd in safe.get("commands", []) if "status=" in cmd and "status=0 " not in cmd]
    if failed_coms:
        extras.append(f"异常 COM    {failed_coms[-1]}")
    hooks = cast(dict, snapshot.get("drl_hooks")) if isinstance(snapshot.get("drl_hooks"), dict) else {}
    hook_files = cast(dict, hooks.get("files")) if isinstance(hooks.get("files"), dict) else {}
    if hook_files:
        present = sum(1 for item in hook_files.values() if isinstance(item, dict) and item.get("exists"))
        missing = [name for name, item in hook_files.items() if isinstance(item, dict) and not item.get("exists")]
        brief = f"{hooks.get('machine', '')}  {present}/{len(hook_files)} 项就绪"
        if missing:
            brief += "（缺失：" + "、".join(missing) + "）"
        extras.append(f"机台 Hook   {brief}")
    genv = cast(dict, snapshot.get("genesis_env")) if isinstance(snapshot.get("genesis_env"), dict) else {}
    tools = cast(dict, genv.get("tools_in_path")) if isinstance(genv.get("tools_in_path"), dict) else {}
    if tools:
        status = "  ".join(f"{k}={'可用' if v else '缺失'}" for k, v in tools.items())
        extras.append(f"运行依赖    {status}")
    glog = safe.get("genesis_log") if isinstance(safe.get("genesis_log"), dict) else None
    if glog is not None:
        note = glog.get("note") or glog.get("mode") or "已检查"
        ver = f"（{glog['version']}）" if glog.get("version") else ""
        extras.append(f"原生日志    {note}{ver}")
        highlights = glog.get("error_highlights") or []
        if highlights:
            extras.append("关键报错行：")
            extras.extend(f"  {line}" for line in highlights[:5])
    if not extras:
        return base
    return base + "\n\n【诊断关键摘录】\n" + "\n".join(extras)


_PRIVATE_FIELD = re.compile(
    r"job|料号|工单|用户名|username|password|passwd|密码|口令|密钥|(?:access[_-]|refresh[_-])?token|api[ _-]?key",
    re.I,
)
_PRIVATE_ARG = re.compile(
    rf"""(?<![a-z0-9_])(?:\\?["'“‘])?(?:{_PRIVATE_FIELD.pattern})(?:\\?["'”’])?"""
    r"(?:[ \t]*[:=：][ \t]*|[ \t]+)",
    re.I,
)
_QUOTE_PAIRS = {'"': '"', "'": "'", "“": "”", "‘": "’"}


def _mask_arguments(text):
    """按参数边界遮盖整个值。引号内允许空格、标点和转义，未闭合时保留遮盖到行末。"""
    pieces: list[str] = []
    start = 0
    while match := _PRIVATE_ARG.search(text, start):
        pieces.extend((text[start:match.start()], "[隐藏]"))
        pos = match.end()
        quote = ""
        while pos < len(text) and text[pos] not in "\r\n":
            char = text[pos]
            if quote and text.startswith(quote, pos):
                pos += len(quote)
                quote = ""
                continue
            if not quote:
                if char.isspace() or char in ",;，；。":
                    break
                if text.startswith(r'\"', pos):
                    quote = r'\"'
                    pos += 2
                    continue
                quote = _QUOTE_PAIRS.get(char, "")
            if char == "\\" and pos + 1 < len(text) and text[pos + 1] not in "\r\n":
                pos += 1
            pos += 1
        start = pos
    return "".join((*pieces, text[start:])) if pieces else text


def _redacted(report):
    secrets = [os.environ.get("USERNAME"), report.get("context", {}).get("job")]
    secrets.extend(c.get("parameters", {}).get("job") for c in report.get("calls", []))
    names = sorted({s for s in secrets if isinstance(s, str) and s}, key=len, reverse=True)

    def clean(value):
        if isinstance(value, dict):
            return {k: "[隐藏]" if isinstance(k, str) and _PRIVATE_FIELD.fullmatch(k) else clean(v)
                    for k, v in value.items() if k not in ("job", "gateway_path")}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if not isinstance(value, str):
            return value
        value = _mask_arguments(value)
        value = re.sub(
            r"(?i)(?:[a-z]:[\\/]|\\\\|//|/Users/|/home/|/tmp/|/var/|/opt/)[^\r\n，；。\"']*",
            "[路径]", value,
        )
        for name in names:
            pattern = re.escape(name) if len(name) >= 3 else rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])"
            value = re.sub(pattern, "[隐藏]", value, flags=re.I)
        return value

    return clean(report)


def _review_id(message: str) -> str:
    label = "复核编号 "
    matches = [line[len(label):] for line in message.splitlines() if line.startswith(label)]
    return matches[0] if len(matches) == 1 and re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{12}", matches[0]) else ""


def _drl_export_summary(report):
    """分级回执含本地复核明细。导出只重建类别与建议，不解析或替换各类坐标写法。"""
    message = report.get("message", "")
    grades = ("【确认异常】", "【待人工复核】")
    if not message.startswith(grades) or not (
        report.get("tool") == "导出钻带" or any(
            get_rpc_policy(str(c.get("tool") or "")).diagnostic_profile == "drl" for c in report.get("calls", [])
        )
    ):
        return report

    grade = next(label for label in grades if message.startswith(label))
    issues = ("预检", "注册", "定位基准", "涨缩", "双单位", "极性", "图元", "孔位", "槽方向", "端点",
              "加工次数", "尾孔", "钻径", "刀径", "刀号", "刀表", "文字", "格式", "收尾", "通信")
    labels = "、".join(key for key in issues if key in message) or "钻带核验"
    lines = [f"{grade}{labels}。请核对同版源层、注册参数和 NC 刀表。"]
    if "定位基准" in message:
        lines.append("请核对 LT 注册原点与变换顺序，不要平移补偿。")
    if "尾孔" in message:
        lines.append("请核对尾孔属性及加工顺序。")
    if "删除重孔可能已修改工单" in message:
        lines.append("删除重孔可能已修改工单，未回滚，请先核对现场，不要重复执行。")
    elif "未执行删除重孔" in message:
        lines.append("预检未通过，未执行删除重孔。")
    if "隔离记录保存失败" in message:
        lines.append("隔离记录保存失败，请保留现场并核对磁盘与目录权限。")
    elif identifier := _review_id(message):
        lines.extend(("请在本机「钻带复核」查看同批明细。", f"复核编号 {identifier}"))
    excerpts = [label for key, label in (("drl_feature", "首组异常图元"), ("drl_nc_table", "NC 刀表"))
                if report.get(key)]
    if excerpts:
        lines.append("应用日志含" + "、".join(excerpts) + "摘录，分享前请核对内容。")
    # Runner 事件可能只保留了回执的第一行，不能依赖完整编号或完整的坐标对。
    events: list[str] = []
    for event in report.get("events", []):
        if (any(label in event for label in grades) or "xytd_cam.core.drl_verify:" in event
                or "xytd_cam.modules.output_drl:" in event or "xytd_cam.modules.drl.service:" in event
                or "xytd_cam.core.drl_review:" in event
                or "xytd_cam.modules.drl.verify:" in event or "xytd_cam.modules.drl.review:" in event):
            request = re.match(r"Runner [0-9]+_[0-9a-f]{8} ", event)
            note = (request[0] if request else "") + "钻带核验事件明细已省略。"
            if not events or events[-1] != note:
                events.append(note)
        else:
            events.append(event)
    return dict(report, message="\n".join(lines), events=events)


def export_report(report, path):
    """固定八个文本条目，不遍历目录，不包含整天日志、客户文件或进程环境。"""
    safe = _redacted(_drl_export_summary(report))
    operations = {k: safe[k] for k in ("context", "calls", "recent")}
    snapshot = safe.get("snapshot") if isinstance(safe.get("snapshot"), dict) else {}
    content = {
        "故障摘要.txt": summary(safe),
        "运行环境.json": json.dumps(safe["environment"], ensure_ascii=False, indent=2),
        "操作记录.json": json.dumps(operations, ensure_ascii=False, indent=2),
        "异常堆栈.txt": "\n".join(safe["stack"]) or "未捕获异常堆栈",
        "Genesis通信.log": "\n".join(safe["commands"]) or "未获取到本次请求的命令记录",
        "应用日志.log": "\n".join([
            *safe["events"],
            *safe.get("drl_feature", []),
            *safe.get("drl_nc_table", []),
        ]),
        "Genesis原生日志.log": _format_genesis_log(safe.get("genesis_log")),
        "现场快照.json": json.dumps(snapshot, ensure_ascii=False, indent=2),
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
