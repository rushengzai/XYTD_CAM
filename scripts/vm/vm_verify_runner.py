"""离线体检、测试介质制作、批跑计划和回执核验。不会操作虚拟机或执行来宾脚本。"""

import argparse
import fnmatch
from functools import cache
import hashlib
import html
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
from uuid import UUID, uuid4

if __package__:
    from .iso_builder import write_iso
else:
    from iso_builder import write_iso


ROOT = Path(__file__).resolve().parents[2]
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


def _select_media(source, whitelist, *, reserve_manifest=False):
    if _excluded(source.name) or any(part.lower() == ".git" for part in source.parts):
        raise ValueError("源目录命中敏感路径排除规则")
    patterns = [PureWindowsPath(p.lower()).parts for p in whitelist or ["*"]]
    selected = []
    for file in _files(source, media=True):
        rel = file.relative_to(source)
        if not any(_matches(rel, pattern) for pattern in patterns):
            continue
        if reserve_manifest and rel.parts[0].lower() == "manifest.json":
            raise ValueError("样本路径与根目录的 manifest.json 冲突，请缩小白名单")
        selected.append(rel)
    if not selected:
        raise ValueError("没有匹配白名单且符合排除规则的样本")
    return selected


def pack_media(source, out, whitelist):
    source = _directory(source)
    out = out.resolve()
    if source.is_relative_to(out) or out.is_relative_to(source):
        raise ValueError("源目录与隔离输出目录必须独立，不能相同或互相包含")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError("隔离输出目录必须为空或尚未创建")
    selected = _select_media(source, whitelist, reserve_manifest=True)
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


def build_iso(source, out_iso, whitelist=None, volume_label="XYTD_VERIFY"):
    source = _directory(source)
    if any(_excluded(part) for part in source.parts):
        raise ValueError("源目录命中敏感路径排除规则")
    if out_iso.suffix.lower() != ".iso" or _linked(out_iso) or ":" in out_iso.name:
        raise ValueError("请指定新的 .iso 文件路径")
    out_iso = out_iso.resolve()
    manifest = out_iso.with_suffix(".manifest.json")
    if out_iso.is_relative_to(source) or manifest.resolve().is_relative_to(source):
        raise ValueError("ISO 和清单必须位于源目录之外")
    if out_iso.exists() or manifest.exists() or _linked(manifest):
        raise ValueError("ISO 或清单已存在，拒绝覆盖")
    selected = _select_media(source, whitelist)
    out_iso.parent.mkdir(parents=True, exist_ok=True)
    created = []
    try:
        with out_iso.open("x+b") as stream:
            created.append(out_iso)
            entries, size, digest = write_iso(stream, source, selected, volume_label)
        report = {
            "iso_path": str(out_iso), "iso_bytes": size, "iso_sha256": digest,
            "volume_label": volume_label, "file_count": len(entries), "files": entries,
        }
        with manifest.open("x", encoding="utf-8") as stream:
            created.append(manifest)
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise
    return {"ok": True, "manifest": str(manifest), **report}


def _features(tools):
    folder = ROOT / ".gemini/skills/verify-xytd-cam/features"
    features = []
    for name in tools.split(","):
        tool = name.strip().replace("-", "_")
        if not re.fullmatch("[a-z][a-z0-9_]*", tool) or tool == "readme":
            raise ValueError(f"无效的工具 ID：{name}")
        if any(item["tool_id"] == tool for item in features):
            raise ValueError(f"重复的工具 ID：{tool}")
        path = folder / (tool.replace("_", "-") + ".md")
        if not path.is_file() or _linked(path) or path.resolve().parent != folder:
            raise ValueError(f"缺少工具验收地图：{tool}")
        detail = next((s.split("：", 1)[1] for s in path.read_text("utf-8").splitlines()
                       if s.startswith("- **实机（Hyper-V）**：")), None)
        if not detail:
            raise ValueError(f"缺少实机验收步骤：{tool}")
        features.append({"tool_id": tool, "feature": path.relative_to(ROOT).as_posix(), "verify": detail})
    return features


def _ps_quote(value):
    text = str(value)
    if not text.strip() or not text.isprintable() or any(c in text for c in "‘’‚‛"):
        raise ValueError("命令参数包含空值、控制字符或特殊引号")
    return "'" + text.replace("'", "''") + "'"


def plan_vm_run(vm_id, vm_name, iso, evidence_dir, tools, out_md):
    if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", vm_id) or not UUID(vm_id).int:
        raise ValueError("--vm-id 必须为非空 GUID")
    if not iso.is_file() or ":" in iso.name:
        raise ValueError("ISO 文件不存在")
    if evidence_dir.exists() and not evidence_dir.is_dir():
        raise ValueError("证据路径必须为目录")
    if out_md and (":" in out_md.name or _linked(out_md) or out_md.exists()):
        raise ValueError("批跑清单必须是新文件")
    iso = iso.resolve(strict=True)
    with iso.open("rb") as stream:
        size = iso.stat().st_size
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    features = _features(tools)
    run_id = uuid4().hex
    evidence = evidence_dir.resolve() / run_id
    target = f"-Id '{vm_id}' -Name {_ps_quote(vm_name)} -ExpectedChain $chain"
    check = f"& {_ps_quote(GUEST_SCRIPTS / 'check_guest.ps1')} {target} -ExpectedState"
    capture = f"$png = & {_ps_quote(GUEST_SCRIPTS / 'capture_guest.ps1')} {target}"
    drive = f"Get-VMDvdDrive -VM (Get-VM -Id '{vm_id}')"
    steps = {
        "preflight": [
            "仅在另获授权的独立断网单盘副本上执行。按授权清单设置 $initialState 和从活动盘到根盘的 $chain，"
            "核对磁盘来源、检查点、全部网卡无交换机及资源余量。身份不符或来源不明立即停止。",
            f"{check} $initialState", drive,
            f"记录系统、普通用户、安装版本和基线，使用全新证据目录 {_ps_quote(evidence)}。",
        ],
        "media": [
            f"Get-FileHash -Algorithm SHA256 -LiteralPath {_ps_quote(iso)}",
            f"比对 {size} B 和 SHA256 {digest}。只允许在已登记的空闲光驱挂载本轮只读 ISO，"
            "复查光驱路径，来宾内逐文件对照独立清单的大小和 SHA256，不符即停。",
            drive,
        ],
        "acceptance": [
            "单人串行操作，每批先复核运行状态和断网。仅在获准的来宾副本走安装版真实入口，结果不明禁止重发。",
            f"{check} Running",
            *(f"{item['tool_id']} ({item['feature']}) {item['verify']}" for item in features),
            "逐工具在无敏感画面时无焦点截屏，不切换宿主窗口或注入输入。检查非空 PNG 字节并以 CreateNew "
            "保存到各工具证据子目录，逐项保留带 run_id 的 receipt.json、实际产物及副作用记录。",
            capture,
        ],
        "cleanup": [
            "等待异步清理，依次关闭工具、工作台和本轮工单，正常退出 Genesis，核对临时层、进程和锁。",
            "按登记的控制器类型 $type、编号 $number 和位置 $slot 复查光驱，确认唯一匹配才弹盘。",
            f"{check} Running",
            f"$dvd = @({drive} | Where-Object {{ $_.ControllerType -eq $type -and $_.ControllerNumber -eq $number "
            f"-and $_.ControllerLocation -eq $slot -and $_.Path -eq {_ps_quote(iso)} }})",
            "if ($dvd.Count -ne 1) { throw 'DVD mismatch' } else { $dvd[0] | Set-VMDvdDrive -Path $null }",
            drive, "按授权恢复初始状态并复查身份、磁盘链与断网，退出控制会话，保留证据。",
            f"Get-VM -Id '{vm_id}' | Select-Object Id,Name,State", f"{check} $initialState",
        ],
    }
    report = {
        "ok": True, "vm_id": vm_id, "vm_name": vm_name, "run_id": run_id, "evidence_dir": str(evidence),
        "iso_path": str(iso), "iso_bytes": size, "iso_sha256": digest, "tools": features, "steps": steps,
        "proven": ["已检查 GUID 格式、读取本地 ISO 并计算 SHA256、核对工具验收地图"],
        "skipped": ["仅生成计划，未执行真实 VM 操作，未预检、启动、挂载、实测、截屏或弹盘"],
    }
    if out_md:
        lines = ["# Hyper-V 隔离批跑计划", "", f"run_id = {run_id}", ""]
        for title, items in [*steps.items(), ("proven", report["proven"]), ("skipped", report["skipped"])]:
            lines.extend([f"## {title}", ""])
            for line in items:
                if line.startswith(("& ", "Get-", "$", "if (")):
                    lines.extend(["~~~powershell", line, "~~~", ""])
                else:
                    lines.extend([f"- {line}", ""])
        out_md.parent.mkdir(parents=True, exist_ok=True)
        with out_md.open("x", encoding="utf-8") as stream:
            stream.write("\n".join(lines))
        report["out_md"] = str(out_md)
    return report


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
    mode.add_argument("--build-iso", action="store_true", help="生成只读 ISO 9660 和 SHA256 清单")
    mode.add_argument("--plan-vm-run", action="store_true", help="生成 Hyper-V 验收计划，不操作虚拟机")
    mode.add_argument("--collect-evidence", action="store_true", help="检查回执与截图，汇总验收表")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--out-iso", type=Path)
    parser.add_argument("--volume-label", help="ISO 卷标，默认 XYTD_VERIFY")
    parser.add_argument("--vm-id")
    parser.add_argument("--vm-name")
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--tools", help="逗号分隔的工具 ID，默认 line_check,makedwg")
    parser.add_argument("--whitelist", nargs="+", action="extend", help="文件通配符，默认 *，始终排除敏感文件")
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--out-md", type=Path, help="另存为新的 Markdown 文件")
    args = parser.parse_args(argv)
    try:
        groups = [
            (args.pack_media or args.build_iso, ("source", "whitelist")),
            (args.pack_media, ("out",)), (args.build_iso, ("out_iso", "volume_label")),
            (args.plan_vm_run, ("vm_id", "vm_name", "iso", "tools")),
            (args.collect_evidence or args.plan_vm_run, ("evidence_dir", "out_md")),
        ]
        for enabled, names in groups:
            for name in names:
                if not enabled and getattr(args, name) is not None:
                    raise ValueError(f"当前模式不支持 --{name.replace('_', '-')}")
        if args.doctor:
            report = doctor()
        elif args.build_iso:
            if not args.source or not args.out_iso:
                raise ValueError("--build-iso 需要 --source 和 --out-iso")
            label = "XYTD_VERIFY" if args.volume_label is None else args.volume_label
            report = build_iso(args.source, args.out_iso, args.whitelist, label)
        elif args.plan_vm_run:
            if not all((args.vm_id, args.vm_name, args.iso, args.evidence_dir)):
                raise ValueError("--plan-vm-run 需要 --vm-id、--vm-name、--iso 和 --evidence-dir")
            tools = "line_check,makedwg" if args.tools is None else args.tools
            report = plan_vm_run(args.vm_id, args.vm_name, args.iso, args.evidence_dir, tools, args.out_md)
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
