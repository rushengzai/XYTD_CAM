"""只读分诊 XYTD_CAM 诊断包，生成脱敏报告和离线复现测试骨架。"""

import argparse
from collections import deque
import hashlib
import json
from pathlib import Path, PureWindowsPath
from pprint import pformat
import re
import stat
import sys
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
FILES = ("故障摘要.txt", "运行环境.json", "操作记录.json", "异常堆栈.txt",
         "Genesis通信.log", "应用日志.log", "Genesis原生日志.log", "现场快照.json")
MAX_BYTES = 8 * 1024 * 1024  # 仅解码固定的八个文本条目，每项限额。


class InvalidPackage(ValueError):
    pass


def linked(path):
    return path.is_symlink() or path.is_junction()


def read_files(path, *, require_native=False):
    """ZIP 在内存中解压。先校验全部路径，未知文件也不能夹带越界条目。"""
    files = {}
    parents = set()

    def add(parent, name, stream):
        parents.add(parent)
        if name in files or len(parents) != 1:
            raise InvalidPackage("诊断条目重复或分属多个目录，请一次提供一个包。")
        data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise InvalidPackage(f"{name} 超过 8 MiB。")
        files[name] = data.decode("utf-8-sig")

    if path.is_dir():
        for directory, dirs, names in path.walk(on_error=raise_io):
            dirs[:] = [d for d in dirs if not linked(directory / d)]
            for name in sorted(set(names).intersection(FILES)):
                item = directory / name
                if linked(item) or not item.is_file():
                    raise InvalidPackage("诊断条目必须为普通文件。")
                with item.open("rb") as stream:
                    add(directory, name, stream)
    elif path.is_file():
        with zipfile.ZipFile(path) as archive:
            entries = []
            for info in archive.infolist():
                name = PureWindowsPath(info.orig_filename)
                if (name.anchor or ":" in info.orig_filename or "\0" in info.orig_filename
                        or any(p.rstrip() == ".." for p in name.parts)
                        or stat.S_ISLNK(info.external_attr >> 16)):
                    raise InvalidPackage("拒绝不安全的 ZIP 路径或链接。")
                if not info.is_dir() and name.name in FILES:
                    entries.append((name, info))
            for name, info in entries:
                with archive.open(info) as stream:
                    add(name.parent, name.name, stream)
    else:
        raise InvalidPackage("找不到输入的诊断包或目录。")
    if require_native and not files.get("Genesis原生日志.log", "").strip():
        raise InvalidPackage("Genesis原生日志.log 缺失或为空，无法提取回放。")
    if not files:
        raise InvalidPackage("未找到 XYTD_CAM 诊断条目。")
    return files


def raise_io(error):
    raise error


FIELD = (r"(?:(?:client|server|local|remote)[_ -]?)?"
         r"(?:host(?:[_ -]?name)?|computer(?:[_ -]?name)?|machine[_ -]?name|主机名?|计算机名|"
         r"ip(?:v[46])?(?:[_ -]?address)?|IP地址|"
         r"e[-_]?mail|邮箱|user(?:[_ -]?name)?|用户名|job(?:[_ -]?name)?|料号|"
         r"password|token|secret|api[_ -]?key)")
MASKS = (
    (re.compile(r"""(?i)[a-z]:[\\/]+users[\\/]+[^\\/\s,;，；'"<>]+"""), "<USER_DIR>"),
    (re.compile(r"(?i)(?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}"), "<EMAIL>"),
    (re.compile(r"(?<![Vv\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), "<IP>"),
    (re.compile(r"(?i)(?<![\w:])(?=[a-f0-9:]*::|(?:[a-f0-9]{1,4}:){7})"
                r"(?:[a-f0-9]{0,4}:){2,7}[a-f0-9]{0,4}(?![\w:])"), "<IP>"),
    (re.compile(rf"""(?i)(?<![a-z0-9])({FIELD}["']?\s*[:=：]\s*["']?)[^\s,，；;"'<>}}\]]+"""),
     r"\1<REDACTED>"),
)


class Redactor:
    def __init__(self):
        self.applied = False
        self.secrets = set()
        self.jobs = set()
        self.pattern = None

    def collect(self, value):
        """对结构化字段之外再次出现的主机名、工单等做相同处理。"""
        if isinstance(value, dict):
            for key, item in value.items():
                if re.fullmatch(r"job(?:[_ -]?name)?|料号", key, re.I) and isinstance(item, str) and item.strip():
                    self.jobs.add(item.strip())
                if re.fullmatch(FIELD, key, re.I) and isinstance(item, str) and len(item) >= 3:
                    self.secrets.add(item)
                elif isinstance(item, (dict, list)):
                    self.collect(item)
        elif isinstance(value, list):
            for item in value:
                self.collect(item)

    def clean(self, value):
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if re.fullmatch(FIELD, key, re.I):
                    self.applied = True
                    item = "<REDACTED>"
                result[self.clean(key)] = self.clean(item)
            return result
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        if isinstance(value, str):
            for pattern, replacement in MASKS:
                value, count = pattern.subn(replacement, value)
                self.applied |= bool(count)
            if self.secrets:
                if self.pattern is None:
                    secrets = sorted(self.secrets, key=lambda s: (-len(s), s))
                    self.pattern = re.compile("|".join(map(re.escape, secrets)), re.I)
                value, count = self.pattern.subn("<REDACTED>", value)
                self.applied |= bool(count)
        return value


JOB_ARG = re.compile(r"""(?i)\bjob\s*=\s*["']?([^\s,;"'()]+)""")
LOCAL_PATH = re.compile(r"""(?i)(?:[a-z]:[\\/]|[\\/]{2})[^,;"'\r\n]*""")
COMMAND = re.compile(
    r"(?m)^(\*{11}COMMAND[^\r\n]*)\r?\n[ \t]*([a-zA-Z_]\w*)"
    r"([, \t][^\r\n]*?)??([ \t]+\(-?\d+\))?\r?$"
)


def extract_replay(native, redact, fingerprint, limit):
    """按完整的 COMMAND 头和命令行成对截尾，不把响应、注释或半条命令写入回放。"""
    if not native.strip():
        raise InvalidPackage("Genesis原生日志.log 缺失或为空，无法提取回放。")
    records = deque(COMMAND.finditer(native), maxlen=limit)
    if not records:
        raise InvalidPackage("Genesis原生日志.log 中未找到有效的 E105 命令记录。")
    redact.jobs.update(JOB_ARG.findall(native))
    jobs = sorted(redact.jobs, key=len, reverse=True)
    job_pattern = re.compile("|".join(map(re.escape, jobs)), re.I) if jobs else None

    def clean(value):
        value, count = LOCAL_PATH.subn("<PATH>", value)
        redact.applied |= bool(count)
        parts = job_pattern.split(value) if job_pattern else [value]
        redact.applied |= len(parts) > 1
        return "DEMO_BOARD".join(redact.clean(part) for part in parts)

    lines = [f"# 故障指纹 {fingerprint}", "# 脱敏来源 Genesis原生日志.log（E105）"]
    for record in records:
        header, name, args, group = record.groups("")
        # 命令名、参数键和数字组号不参与自由文本替换，避免短料号误伤协议。
        fields = []
        step_entity = name == "open_entity" and re.search(r"(?i),\s*type\s*=\s*step\s*(?:,|$)", args)
        for field in args.split(","):
            key, sep, value = field.partition("=")
            kind = key.strip().lower()
            if not sep:
                fields.append(clean(field))
            elif kind == "job" and value.strip():
                redact.applied = True
                fields.append(key + "=DEMO_BOARD")
            elif (kind == "group" and value.strip().isdigit()
                  or (kind == "step" or (step_entity and kind == "name"))
                  and re.fullmatch(r"[\w.-]+", value)):
                fields.append(field)
            elif re.fullmatch(FIELD, kind, re.I):
                redact.applied = True
                fields.append(key + "=<REDACTED>")
            else:
                fields.append(key + "=" + clean(value))
        lines.extend(("***********COMMAND" + clean(header[len("***********COMMAND"):]),
                      name + ",".join(fields) + group))
    return "\n".join(lines) + "\n"


def parse(files, redact, skipped):
    documents = {}
    for name in FILES:
        if name not in files:
            continue
        value = files[name]
        if name.endswith(".json"):
            try:
                value = json.loads(value)
                if not isinstance(value, dict):
                    raise ValueError
                # 非有限数不是可直接复制到测试中的 Python 字面量。
                json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
            except ValueError:
                skipped.append(f"{name} 不是有效的 JSON 对象，已忽略。")
                continue
            redact.collect(value)
        documents[name] = value
    if not documents:
        raise InvalidPackage("没有可解析的诊断记录。")
    return {key: redact.clean(value) for key, value in documents.items()}


def match(pattern, text):
    found = re.search(pattern, text, re.I | re.M)
    return found[1].strip() if found else ""


def first(*values):
    return next((v.strip() for v in values if isinstance(v, str) and v.strip()), "")


def extract(docs):
    summary = docs.get("故障摘要.txt", "")
    env = docs.get("运行环境.json", {})
    snapshot = docs.get("现场快照.json", {})
    ops = docs.get("操作记录.json", {})
    context = ops.get("context") if isinstance(ops.get("context"), dict) else {}
    error = snapshot.get("error") if isinstance(snapshot.get("error"), dict) else {}
    calls = ops.get("calls")
    calls = [c for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []
    call = next((c for c in reversed(calls) if c.get("tool") or c.get("tool_id")), {})
    log = docs.get("应用日志.log", "")
    stack = docs.get("异常堆栈.txt", "")
    native = docs.get("Genesis原生日志.log", "")
    lines = summary.splitlines()
    label = title = message = ""
    if len(lines) >= 2 and "·" in lines[1]:
        label, title = map(str.strip, lines[1].split("·", 1))
        title = re.sub(r"\s+\d{4}-\d\d-\d\d \d\d:\d\d:\d\d.*$", "", title)
        message = re.split(r"(?m)^工作台版本\s+", "\n".join(lines[2:]), maxsplit=1)[0].strip()
    text = "\n".join((summary, log, stack, native, docs.get("Genesis通信.log", "")))
    log_tools = re.findall(r"^Dock \S+ ([a-z_]\w*)\.\w+ ", log, re.M)
    tool = first(snapshot.get("tool_id"), ops.get("tool_id"), call.get("tool_id"), call.get("tool"),
                 context.get("tool_id"), env.get("tool_id"),
                 snapshot.get("tool"), match(r"""\btool_id["']?\s*[:=]\s*["']?([\w-]+)""", text),
                 log_tools[-1] if log_tools else "", label)
    version = first(env.get("工作台版本"), snapshot.get("app_version"), env.get("app_version"),
                    snapshot.get("version"), match(r"""(?:工作台版本|app_version)["'\s:=：]+([.\w-]+)""", text))
    title = first(title, snapshot.get("error_title"), error.get("title"), snapshot.get("title"),
                  match(r"^(?:错误标题|报错标题|error_title)\s*[:=：]\s*(.+)", text),
                  match(r"^Dock (?:执行错误|严重故障) (.+)", log))
    message = first(message, snapshot.get("error_summary"), error.get("message"), snapshot.get("message"),
                    snapshot.get("error"),
                    match(r"^(?:错误摘要|error_summary|message)\s*[:=：]\s*(.+)", text),
                    match(r"^(.{0,160}(?:error|exception|失败|异常|错误).*)$", text),
                    summary, title)
    if not stack or stack == "未捕获异常堆栈":
        stack = "\n".join(line for line in log.splitlines() if ".py" in line)
    return tool, version, title, message, stack


def locate(root, tool, error, stack, skipped):
    """堆栈优先，其次匹配工具表、模块名和错误原文，仅返回本地存在的路径。"""
    root = root.resolve()
    sources, specs = {}, {}
    for folder, pattern, dest in (("src/xytd_cam", "*.py", sources), ("specs", "*.md", specs)):
        base = root / folder
        if not base.is_dir() or not base.resolve().is_relative_to(root):
            skipped.append(f"无法检索 {folder}。")
            continue
        for directory, dirs, files in base.walk(on_error=raise_io):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not linked(directory / d))
            for name in sorted(files):
                path = directory / name
                if path.match(pattern) and not linked(path) and path.is_file():
                    dest[path.relative_to(root).as_posix()] = path

    def read(path):
        try:
            return path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            skipped.append(f"未能读取 {path.name}。")
            return ""

    dock = sources.get("src/xytd_cam/modules/dock.py")
    if dock:
        tools = re.findall(r"""DockToolItem\(\s*(?:tool_id\s*=\s*)?["'](\w+)["'],\s*"""
                           r"""(?:name\s*=\s*)?["']([^"']+)["']""", read(dock))
        tool = next((key for key, label in tools if label == tool), tool)
        if not tool or tool == "工作台":
            matches = {key for key, label in tools if label in error}
            if len(matches) == 1:
                tool = matches.pop()

    modules = {tool} if tool else set()
    contracts = sources.get("src/xytd_cam/contracts/tools.py")
    if contracts and tool:
        module = match(rf"""["']{re.escape(tool)}["']\s*:\s*ToolSpec\(\s*["']xytd_cam\.modules\.([\w.]+)""",
                       read(contracts))
        if module:
            modules.add(module)
    normalized = stack.replace("\\", "/")
    paths = set(re.findall(r"xytd_cam/(?:[\w-]+/)*[\w-]+\.py\b", normalized))
    names = set(re.findall(r"(?<![\w/])([\w-]+\.py)\b", normalized))
    keywords = set(re.findall(r"[a-zA-Z_]\w{3,}|[\u4e00-\u9fff]{4,}", error[:1024], re.ASCII))
    keywords.update(re.findall(r"\b(\w{4,})\.py\b", normalized))
    keywords -= {"执行错误", "执行失败", "后台任务失败", "Error", "Exception", "RuntimeError"}

    def ranked(files):
        hits = []
        for rel, path in files.items():
            if rel.removeprefix("src/") in paths or path.name in names:
                score = 0
            elif path.stem in modules or rel.removeprefix("src/xytd_cam/modules/").removesuffix(
                ".py").replace("/", ".") in modules:
                score = 1
            elif (path.stem in keywords or path.parent.name in keywords
                  or any(path.stem.startswith(m + "_") for m in modules)):
                score = 2
            elif tool or keywords:
                content = read(path)
                if tool and (f'"{tool}"' in content or f"'{tool}'" in content or
                             (path.suffix == ".md" and tool in content)):
                    score = 3
                elif any(word in content for word in keywords):
                    score = 4
                else:
                    continue
            else:
                continue
            hits.append((score, rel))
        return [rel for _, rel in sorted(hits)[:12]]

    found = ranked(sources)
    modules.update(Path(rel).stem for rel in found if rel.startswith("src/xytd_cam/modules/"))
    return tool, found, ranked(specs)


def triage(path, root, report, redact, *, files=None):
    if files is None:
        files = read_files(path)
    report["files_found"] = [name for name in FILES if name in files]
    skipped = report["skipped"]
    missing = [name for name in FILES if name not in files]
    if missing:
        skipped.append("缺少 " + "、".join(missing))
    docs = parse(files, redact, skipped)
    tool, version, title, message, stack = extract(docs)
    tool, sources, specs = locate(root, tool, title + "\n" + message, stack, skipped)
    # 导出包没有数据库内部去重指纹。排除输入路径、故障编号、时间和请求编号。
    frames = [line for line in stack.splitlines() if not line.startswith("Runner ")]
    signature = [tool, version, title, message, frames]
    fingerprint = hashlib.sha256(json.dumps(signature, ensure_ascii=False).encode()).hexdigest()
    report.update(fingerprint=fingerprint, app_version=version, tool_id=tool,
                  error_title=title, error_summary=message, candidate_sources=sources,
                  candidate_specs=specs)
    report["proven"].append(f"已解析 {len(docs)} 项诊断记录并计算脱敏故障指纹。")
    if sources or specs:
        report["proven"].append("候选路径已核对文件存在性。")
    skipped.append("未连接 Genesis，未验证根因及现场写入结果。")
    return docs.get("现场快照.json", {})


def markdown(report):
    def short(text, limit=240):
        text = " ".join(text.split()).replace("`", "'")
        return (text[:limit] + "…" if len(text) > limit else text) or "未知"

    lines = ["# XYTD_CAM 故障分诊单", ""]
    for key, label in (("fingerprint", "故障指纹"), ("app_version", "工作台版本"),
                       ("tool_id", "工具"), ("error_title", "错误标题"), ("error_summary", "错误摘要")):
        lines.append(f"- {label}　`{short(report[key])}`")
    lines.extend([f"- 已脱敏替换　{'是' if report['redaction_applied'] else '否'}",
                  "- 已找到　" + "、".join(report["files_found"]), "", "## 候选位置（按匹配优先级）", ""])
    for key, label in (("candidate_sources", "源码"), ("candidate_specs", "规格")):
        lines.append(f"- {label}　" + ("、".join(report[key][:5]) or "未匹配"))
    lines += ["", "## 已核实", *("- " + item for item in report["proven"]),
              "", "## 缺失或未验证", *("- " + item for item in report["skipped"][:10])]
    return "\n".join(lines) + "\n"


def repro(fingerprint, snapshot):
    literal = pformat(snapshot, sort_dicts=True)
    if literal.count("\n") > 480:
        literal = repr(snapshot)
    return f'''# 故障指纹 {fingerprint}
import unittest


SNAPSHOT = {literal}


class DiagnosticRepro(unittest.TestCase):
    def test_reproduce(self):
        self.fail("先红后绿：用 SNAPSHOT 构造离线调用和断言，确认复现原故障后再修复。")


if __name__ == "__main__":
    unittest.main()
'''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="诊断 ZIP 或解压目录")
    parser.add_argument("--root", type=Path, default=ROOT, help="源码和规格所在的仓库")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--out-md", type=Path, help="新建 Markdown 分诊单，拒绝覆盖")
    parser.add_argument("--emit-repro", type=Path, help="新建先红后绿的离线单测骨架")
    parser.add_argument("--extract-replay", type=Path, help="新建脱敏的 E105 回放 .log 文件")
    parser.add_argument("--replay-lines", type=int, default=30, help="末尾有效命令条数（10..120，默认 30）")
    args = parser.parse_args(argv)
    if not 10 <= args.replay_lines <= 120:
        parser.error("--replay-lines 必须在 10..120 范围内")
    redact = Redactor()
    report = dict(ok=False, input=redact.clean(str(args.input)), fingerprint="", app_version="",
                  tool_id="", error_title="", error_summary="", files_found=[], candidate_sources=[],
                  candidate_specs=[], redaction_applied=False, proven=[], skipped=[])
    try:
        targets = [p for p in (args.emit_repro, args.out_md, args.extract_replay) if p]
        if len({p.resolve() for p in targets}) != len(targets):
            raise InvalidPackage("复现脚本、分诊单与回放必须使用不同文件。")
        if any(p.exists() or linked(p) for p in targets):
            raise FileExistsError
        if args.extract_replay and args.extract_replay.suffix.lower() != ".log":
            raise InvalidPackage("回放目标必须为 .log 文件。")
        files = read_files(args.input, require_native=bool(args.extract_replay))
        snapshot = triage(args.input, args.root, report, redact, files=files)
        if args.extract_replay:
            redact.jobs.update(JOB_ARG.findall(files.get("Genesis通信.log", "")))
            replay = extract_replay(files.get("Genesis原生日志.log", ""), redact,
                                    report["fingerprint"], args.replay_lines)
        report["input"] = redact.clean(report["input"])
        report["redaction_applied"] = redact.applied
        if args.emit_repro:
            body = repro(report["fingerprint"], snapshot)
            compile(body, "<repro>", "exec")
            with args.emit_repro.open("x", encoding="utf-8") as stream:
                stream.write(body)
            report["proven"].append("已生成复现骨架，尚未验证故障。")
        if args.extract_replay:
            with args.extract_replay.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(replay)
            report["proven"].append("已提取脱敏 E105 回放片段。")
        if args.out_md:
            with args.out_md.open("x", encoding="utf-8") as stream:
                stream.write(markdown(report))
        report["ok"] = True
    except InvalidPackage as exc:
        report["skipped"].append(str(exc))
    except FileExistsError:
        report["skipped"].append("目标文件已存在，拒绝覆盖。")
    except (zipfile.BadZipFile, zlib.error, EOFError):
        report["skipped"].append("ZIP 文件损坏或格式无效。")
    except (OSError, ValueError, RuntimeError, SyntaxError, OverflowError) as exc:
        report["skipped"].append(f"读取诊断包或写入结果失败（{type(exc).__name__}）。")
    report["redaction_applied"] = redact.applied
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["ok"]:
        print(markdown(report), end="")
    else:
        print("分诊失败：" + report["skipped"][-1], file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    for output in (sys.stdout, sys.stderr):
        if not output.isatty():
            output.reconfigure(encoding="utf-8")
    sys.exit(main())
