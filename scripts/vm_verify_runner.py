"""离线体检、测试介质复制和回执核验。不会启动虚拟机或执行来宾脚本。"""

import argparse
import fnmatch
from functools import cache
import hashlib
import html
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
GUEST_SCRIPTS = Path(r"C:\Users\Administrator\.gemini\config\skills\hyperv-isolated-testing\scripts")
EXCLUDED = (".git", "*.log", "*.key", "*token*", "*secret*")
REQUIRED = ("run_id", "target_version", "tool_id", "status", "proven", "skipped")
IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


def doctor():
    python_ok = sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32
    checks = {
        "project_root": (ROOT / "src/xytd_cam").is_dir() and (ROOT / "scripts").is_dir(),
        "python_312_x64": python_ok,
        "venv312": (ROOT / ".venv312/Scripts/python.exe").is_file(),
    }
    proven = [name for name, ok in checks.items() if ok]
    skipped = ["未启动或修改虚拟机，未验证来宾环境和产物功能"]
    scripts = {}
    for name in ("check_guest.ps1", "capture_guest.ps1"):
        path = GUEST_SCRIPTS / name
        scripts[name] = path.is_file()
        if scripts[name]:
            proven.append(f"存在 {name}")
        else:
            skipped.append(f"未找到或无法访问 {path}")
    dist = ROOT / "dist"
    artifacts = [
        {"path": file.name, "bytes": file.stat().st_size}
        for file in sorted(dist.glob("*.exe")) if file.is_file()
    ]
    if artifacts:
        proven.append(f"dist 下可见 {len(artifacts)} 个 EXE")
    else:
        skipped.append("dist 下未发现 EXE 产物")
    git = {"branch": None, "dirty": None}
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch", "-z"],
            cwd=ROOT, capture_output=True, check=True, timeout=15,
        )
        records = result.stdout.decode("utf-8", "replace").split("\0")
        prefix = "# branch.head "
        git["branch"] = next(line.removeprefix(prefix) for line in records if line.startswith(prefix))
        git["dirty"] = any(line and not line.startswith("# ") for line in records)
        proven.append("已查询 Git 分支和工作区状态")
        if result.stderr:
            skipped.append("Git 查询产生警告，部分路径的状态可能不完整")
    except (OSError, subprocess.SubprocessError, StopIteration):
        skipped.append("Git 分支和工作区状态不可用")
    return {
        "ok": all(checks.values()), "root": str(ROOT), "checks": checks,
        "python": sys.version.split()[0], "guest_scripts": scripts, "git": git,
        "dist": {"exists": dist.is_dir(), "artifacts": artifacts},
        "proven": proven, "skipped": skipped,
    }


def _raise_error(error):
    raise error


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _excluded(name):
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in EXCLUDED)


def _files(root, *, media=False):
    def include(path):
        return not _linked(path) and not (media and _excluded(path.name))

    for parent, dirs, files in root.walk(on_error=_raise_error):
        dirs[:] = sorted(name for name in dirs if include(parent / name))
        for name in sorted(files):
            path = parent / name
            if include(path) and path.is_file():
                yield path


def _directory(path):
    if not path.is_dir():
        raise ValueError(f"目录不存在或不可访问：{path}")
    return path.resolve(strict=True)


def _matches(rel, pattern):
    """单文件名模式匹配任意层级，含目录的模式从样本根开始，** 匹配零层或多层。"""
    parts = rel.parts
    if len(pattern) == 1:
        return fnmatch.fnmatchcase(rel.name.lower(), pattern[0])

    @cache
    def match(i, j):
        if j == len(pattern):
            return i == len(parts)
        if pattern[j] == "**":
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return (i < len(parts) and fnmatch.fnmatchcase(parts[i].lower(), pattern[j])
                and match(i + 1, j + 1))

    return match(0, 0)


def pack_media(source, out, whitelist):
    source = _directory(source)
    if _excluded(source.name) or any(part.lower() == ".git" for part in source.parts):
        raise ValueError("源目录命中敏感路径排除规则")
    out = out.resolve()
    if source.is_relative_to(out) or out.is_relative_to(source):
        raise ValueError("源目录与隔离输出目录必须独立，不能相同或互相包含")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("隔离输出目录必须为空或尚未创建")
    patterns = [PureWindowsPath(p.lower()).parts for p in whitelist or ["*"]]
    selected = []
    for file in _files(source, media=True):
        rel = file.relative_to(source)
        if not any(_matches(rel, pattern) for pattern in patterns):
            continue
        if rel.parts[0].lower() == "manifest.json":
            raise ValueError("样本路径与根目录的 manifest.json 冲突，请缩小白名单")
        selected.append(rel)
    if not selected:
        raise ValueError("没有匹配白名单且符合排除规则的样本")
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for rel in selected:
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        with (source / rel).open("rb") as reader, target.open("xb") as writer:
            while chunk := reader.read(1024 * 1024):
                writer.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        entries.append({"path": rel.as_posix(), "bytes": size, "sha256": digest.hexdigest()})
    manifest = out / "manifest.json"
    with manifest.open("x", encoding="utf-8") as stream:
        json.dump({"files": entries}, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return {"ok": True, "manifest": str(manifest), "files": entries}


def _evidence_file(root, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("证据文件名必须为非空相对路径")
    rel = PureWindowsPath(name)
    if rel.anchor or ".." in rel.parts or ":" in name:
        raise ValueError(f"证据路径必须位于证据目录内：{name}")
    path = root
    for part in rel.parts:
        path = path / part
        if _linked(path):
            raise ValueError(f"证据路径不允许使用链接：{name}")
    if not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"证据文件缺失或为空：{name}")
    return path


def _validate_receipt(receipt):
    if not isinstance(receipt, dict):
        raise ValueError("receipt.json 顶层必须是对象")
    missing = [key for key in REQUIRED if key not in receipt]
    if missing:
        raise ValueError("receipt.json 缺少字段：" + "、".join(missing))
    for key in REQUIRED:
        value = receipt[key]
        if key in ("proven", "skipped"):
            if isinstance(value, list) and all(isinstance(s, str) and s.strip() for s in value):
                continue
            raise ValueError(f"{key} 必须为字符串列表")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} 必须为非空字符串")


def _verify_image(path):
    # 项目已有的 Pillow 可同时检查文件结构和像素数据，识别截断及伪装成图片的文本。
    from PIL import Image

    try:
        with Image.open(path, formats=("PNG", "JPEG", "BMP", "WEBP")) as image:
            image.verify()
        with Image.open(path, formats=("PNG", "JPEG", "BMP", "WEBP")) as image:
            image.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f"截图损坏或格式不支持：{path.name}") from exc


def _markdown(report):
    def cell(text):
        return html.escape(" ".join(text.splitlines())).replace("|", r"\|")

    lines = ["# 隔离验收回执", "", "| 项目 | 回执内容 |", "| --- | --- |"]
    for key in REQUIRED + ("screenshots",):
        value = report[key]
        items = value if isinstance(value, list) else [value]
        lines.append(f"| {key} | {'<br>'.join(map(cell, items)) or '—'} |")
    return "\n".join(lines) + "\n"


def collect_evidence(directory, out_md):
    root = _directory(directory)
    receipt = json.loads(_evidence_file(root, "receipt.json").read_text(encoding="utf-8-sig"))
    _validate_receipt(receipt)
    if "screenshots" in receipt:
        names = receipt["screenshots"]
    else:
        names = [p.relative_to(root).as_posix() for p in _files(root) if p.suffix.lower() in IMAGES]
    if not isinstance(names, list) or not names:
        raise ValueError("需要至少一张截图，screenshots 应为相对路径列表")
    screenshots = []
    for name in names:
        path = _evidence_file(root, name)
        _verify_image(path)
        screenshots.append(path.relative_to(root).as_posix())
    report = {key: receipt[key] for key in REQUIRED}
    report.update(ok=True, screenshots=screenshots)
    report["markdown"] = _markdown(report)
    if out_md:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        with out_md.open("x", encoding="utf-8") as stream:
            stream.write(report["markdown"])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--doctor", action="store_true", help="只读检查本机环境")
    mode.add_argument("--pack-media", action="store_true", help="复制样本并生成 SHA256 清单")
    mode.add_argument("--collect-evidence", action="store_true", help="检查回执与截图，汇总验收表")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--whitelist", nargs="+", action="extend", help="文件通配符，默认 *，始终排除敏感文件")
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--out-md", type=Path, help="另存为新的 Markdown 文件")
    args = parser.parse_args(argv)
    try:
        if not args.pack_media and (args.source or args.out or args.whitelist):
            raise ValueError("只有 --pack-media 可指定 --source、--out 和 --whitelist")
        if not args.collect_evidence and (args.evidence_dir or args.out_md):
            raise ValueError("只有 --collect-evidence 可指定 --evidence-dir 和 --out-md")
        if args.doctor:
            report = doctor()
        elif args.pack_media:
            if not args.source or not args.out:
                raise ValueError("--pack-media 需要 --source 和 --out")
            report = pack_media(args.source, args.out, args.whitelist)
        else:
            if not args.evidence_dir:
                raise ValueError("--collect-evidence 需要 --evidence-dir")
            report = collect_evidence(args.evidence_dir, args.out_md)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        report = {"ok": False, "error": f"隔离验收检查失败：{exc}"}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
