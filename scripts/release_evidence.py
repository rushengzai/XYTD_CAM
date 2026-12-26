"""按 build_installer._build_evidence 的输出核对当前候选，不执行 dist 中的程序。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


def _unique_fields(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"重复字段 {name}")
        result[name] = value
    return result


def _read_record(path):
    text = path.read_text(encoding="utf-8-sig").strip().removeprefix("构建记录 ")
    record = json.loads(text, object_pairs_hook=_unique_fields)
    if not isinstance(record, dict):
        raise ValueError("应为 JSON 对象")
    return record


def _clean_head(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=30).strip()

    if git("status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("工作区有未提交改动，不能核对候选源码")
    head = git("rev-parse", "HEAD").decode("ascii")
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head):
        raise ValueError("Git HEAD 无效")
    return head


def _enabled_tools(root, run):
    # 与构建器使用同一份 TOOLS，避免猜测 DockToolItem 的默认启用状态。
    code = ("import json; from xytd_cam.modules.dock import TOOLS; "
            "print(json.dumps([item.tool_id for item in TOOLS if item.enabled]))")
    proc = run([sys.executable, "-B", "-c", code], root.resolve(), timeout=30)
    if proc.returncode:
        raise ValueError(f"读取启用工具失败（退出码 {proc.returncode}）：{proc.stderr.strip()}")
    return json.loads(proc.stdout)


def verify_record(root: Path, path: Path | None, app_version: str, recorder_version: str,
                  artifacts: tuple[Path, ...], *, run) -> list[str]:
    if path is None:
        return ["缺少构建记录，请用 --build-record 指定完整构建的原始记录文件"]
    try:
        record = _read_record(path)
    except (OSError, ValueError, RecursionError) as exc:
        return [f"构建记录读取失败：{exc}"]
    failures = []
    expected = {"app_version": app_version, "recorder_version": recorder_version}
    try:
        expected["source_commit"] = _clean_head(root)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        failures.append(f"无法确认 source_commit：{exc}")
    try:
        expected["enabled_tools"] = _enabled_tools(root, run)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        failures.append(f"无法确认 enabled_tools：{exc}")
    for field, value in expected.items():
        if record.get(field) != value:
            failures.append(f"构建记录 {field} 缺失或与当前源码不一致")
    hashes = record.get("sha256")
    if not isinstance(hashes, dict) or hashes.keys() != {item.name for item in artifacts}:
        failures.append("构建记录 sha256 必须完整对应安装包、Dock、Runner 和采集器")
        return failures
    for item in artifacts:
        try:
            with item.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as exc:
            failures.append(f"{item.name} SHA256 读取失败：{exc}")
            continue
        if hashes[item.name] != digest:
            failures.append(f"{item.name} SHA256 与构建记录不一致")
    return failures
