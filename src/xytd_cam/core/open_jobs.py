"""Gateway 和 Runner 对同一 Genesis 会话的只读工单清单核对。"""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable


def validate_name(value: str) -> str:
    """名称将直接用于 COM 参数和 INFO 的 -e 实体名，不做转义或截短。"""
    if (not isinstance(value, str) or value in (".", "..")
            or not re.fullmatch(r"[A-Za-z0-9_.+][A-Za-z0-9_.+-]*", value)):
        raise RuntimeError("料号或 Step 名称无效，无法安全核对工单。")
    return value


def _read_reply(directory: Path, session: str, issue: Callable[[str], None]) -> str:
    if not isinstance(session, str) or not re.fullmatch(r"[0-9]+@[A-Za-z0-9][A-Za-z0-9._-]*", session):
        raise RuntimeError("无法识别 Genesis 会话。")
    try:
        root = directory.resolve(strict=True)
        if not re.fullmatch(r"[A-Za-z0-9_./:~()+-]+", root.as_posix()):
            raise RuntimeError("无法安全使用工单核对目录。")
        folder = Path(tempfile.mkdtemp(dir=root, prefix="jobs_"))
        path = folder / "reply.txt"
        try:
            issue(path.as_posix())
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                raise RuntimeError("未取得有效的 Genesis 工单核对文件。")
            data = path.read_bytes()
            if data and (not data.isascii() or not data.endswith(b"\n")):
                raise RuntimeError("Genesis 工单核对文件无效或不完整。")
            return data.decode("ascii").replace("\r\n", "\n")
        finally:
            path.unlink(missing_ok=True)
            folder.rmdir()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("读取 Genesis 工单清单失败，请核对当前会话。") from exc


def _gateway_read(gateway, session: str, directory: Path, command: str) -> str:
    def issue(filename: str) -> None:
        reply = gateway._run(session, command.format(file=filename), timeout=5)
        if reply.returncode or reply.stderr.strip() or reply.stdout.strip() != "0":
            raise RuntimeError("Gateway 未能核实 Genesis 工单清单。")

    return _read_reply(directory, session, issue)


def _unique(names: list[str]) -> tuple[str, ...]:
    if len({name.casefold() for name in names}) != len(names):
        raise RuntimeError("Genesis 返回重名的工单或 Step，无法唯一确认目标。")
    return tuple(names)


def _jobs(text: str, session: str) -> tuple[str, ...]:
    jobs = []
    for line in text.split("\n")[:-1]:
        fields = re.fullmatch(r"(\S+)[ \t]+(\S+)", line)
        if not fields or fields[2] != session:
            raise RuntimeError("已打开工单的会话不一致或清单无效，请重新核对。")
        jobs.append(validate_name(fields[1]))
    return _unique(sorted(jobs, key=str.casefold))


def gateway_jobs(gateway, session: str, directory: Path) -> tuple[str, ...]:
    text = _gateway_read(gateway, session, directory, "COM list_open_jobs,file={file}")
    return _jobs(text, session)


def runner_jobs(client, session: str) -> tuple[str, ...]:
    from xytd_cam.core.genesis_transport import _temp_path

    def issue(filename: str) -> None:
        client.checked_com("list_open_jobs", file=filename)

    return _jobs(_read_reply(_temp_path("jobs").parent, session, issue), session)


def gateway_steps(gateway, session: str, directory: Path, job: str) -> tuple[str, ...]:
    text = _gateway_read(gateway, session, directory, "COM info,out_file={file},write_mode=replace,units=mm,"
                         f"args= -t job -e {validate_name(job)} -d STEPS_LIST")
    # 仅接受完整的 C shell 清单。不能从破损的回复中提取部分名称供用户确认。
    match = re.fullmatch(r"set[ \t]+gSTEPS_LIST[ \t]*=[ \t]*\(([^\r\n]*)\)[ \t]*\n", text)
    if not match:
        raise RuntimeError("未取得完整的 Step 清单，请重新核对工单。")
    steps = []
    body = match[1].strip(" \t")
    for token in re.split(r"[ \t]+", body) if body else ():
        if len(token) < 3 or token[0] != "'" or token[-1] != "'":
            raise RuntimeError("Genesis Step 清单格式无效。")
        steps.append(validate_name(token[1:-1]))
    return _unique(steps)
